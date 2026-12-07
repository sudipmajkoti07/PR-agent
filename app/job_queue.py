"""Database-backed job queue for review jobs (12-factor VI/VIII/IX).

The web process only enqueues a job; one or more worker processes claim jobs with
`FOR UPDATE SKIP LOCKED`, so workers can be scaled out. Jobs left `running` by a crashed or
killed worker are re-queued once they exceed JOB_TIMEOUT_SECONDS, so no review is lost.
"""
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import ReviewJob

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = int(os.getenv("JOB_MAX_ATTEMPTS", "3"))
JOB_TIMEOUT_SECONDS = int(os.getenv("JOB_TIMEOUT_SECONDS", "900"))
JOB_RETENTION_DAYS = int(os.getenv("JOB_RETENTION_DAYS", "30"))


def _retry_backoff_seconds(attempts: int) -> float:
    base = float(os.getenv("JOB_RETRY_BACKOFF_SECONDS", "15"))
    if base <= 0:
        return 0.0
    return min(300.0, base * (2 ** max(0, attempts - 1)))

# Finished jobs never need the webhook payload again (it holds PR metadata); keep only the row.
CLEARED_PAYLOAD = "{}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


# Actions that review the PR's current head; a newer one makes an older, not-yet-started one pointless.
# ('merged' is excluded: a post-merge review is wanted in addition to the last push's review.)
COALESCE_ACTIONS = ("opened", "synchronize", "reopened", "ready_for_review")


def get_job_by_delivery_id(db: Session, delivery_id: Optional[str]) -> Optional[ReviewJob]:
    """Returns an existing ReviewJob for the given `X-GitHub-Delivery` UUID, if any."""
    cleaned = (delivery_id or "").strip()[:100]
    if not cleaned:
        return None
    return db.query(ReviewJob).filter(ReviewJob.delivery_id == cleaned).first()


def enqueue_review(
    db: Session,
    payload: dict,
    action: Optional[str] = None,
    delivery_id: Optional[str] = None,
) -> ReviewJob:
    repo_name = payload.get("repository", {}).get("full_name")
    pr_number = payload.get("pull_request", {}).get("number")
    action = action or payload.get("action")
    clean_delivery = (delivery_id or "").strip()[:100] or None

    if clean_delivery:
        existing = get_job_by_delivery_id(db, clean_delivery)
        if existing is not None:
            logger.info("Ignoring duplicate webhook delivery %s (existing job %s).", clean_delivery, existing.id)
            return existing

    if action in COALESCE_ACTIONS and repo_name and pr_number is not None:
        superseded = (
            db.query(ReviewJob)
            .filter(
                ReviewJob.repo_name == repo_name,
                ReviewJob.pr_number == pr_number,
                ReviewJob.status == "queued",
                ReviewJob.action.in_(COALESCE_ACTIONS),
            )
            .update(
                {"status": "superseded", "finished_at": _now(), "last_error": "superseded by a newer push",
                 "payload": CLEARED_PAYLOAD},
                synchronize_session=False,
            )
        )
        if superseded:
            logger.info("Superseded %d queued job(s) for %s#%s.", superseded, repo_name, pr_number)

    job = ReviewJob(
        delivery_id=clean_delivery,
        repo_name=repo_name,
        pr_number=pr_number,
        action=action,
        payload=json.dumps(payload),
        status="queued",
    )
    try:
        with db.begin_nested():
            db.add(job)
            db.flush()
    except IntegrityError:
        db.rollback()
        if clean_delivery:
            existing = get_job_by_delivery_id(db, clean_delivery)
            if existing is not None:
                logger.info("Deduplicated concurrent webhook delivery %s (job %s).", clean_delivery, existing.id)
                return existing
        raise
    db.commit()
    db.refresh(job)
    return job


def recover_stale_jobs(db: Session) -> int:
    """Re-queues (or fails) jobs whose worker died while they were running."""
    cutoff = _now() - timedelta(seconds=JOB_TIMEOUT_SECONDS)
    stale = (
        db.query(ReviewJob)
        .filter(ReviewJob.status == "running", ReviewJob.locked_at < cutoff)
        .with_for_update(skip_locked=True)
        .all()
    )
    for job in stale:
        if job.attempts >= MAX_ATTEMPTS:
            job.status = "failed"
            job.last_error = job.last_error or "worker died / timed out"
            job.finished_at = _now()
            job.payload = CLEARED_PAYLOAD
        else:
            job.status = "queued"
        job.locked_at = None
        logger.warning("Recovered stale job %s -> %s", job.id, job.status)
    db.commit()
    return len(stale)


def claim_next_job(db: Session) -> Optional[ReviewJob]:
    """Atomically claims the oldest eligible queued job (safe with several workers)."""
    now = _now()
    job = (
        db.query(ReviewJob)
        .filter(
            ReviewJob.status == "queued",
            or_(ReviewJob.run_after.is_(None), ReviewJob.run_after <= now),
        )
        .order_by(ReviewJob.id)
        .with_for_update(skip_locked=True)
        .first()
    )
    if not job:
        db.rollback()
        return None
    job.status = "running"
    job.attempts += 1
    job.locked_at = now
    job.run_after = None
    db.commit()
    db.refresh(job)
    return job


def heartbeat(db: Session, job_id: int) -> None:
    """Refreshes `locked_at` so a long-running job is not mistaken for a crashed one."""
    db.query(ReviewJob).filter(ReviewJob.id == job_id, ReviewJob.status == "running").update(
        {"locked_at": _now()}, synchronize_session=False
    )
    db.commit()


def purge_old_jobs(db: Session) -> int:
    """Deletes finished jobs older than JOB_RETENTION_DAYS."""
    cutoff = _now() - timedelta(days=JOB_RETENTION_DAYS)
    deleted = (
        db.query(ReviewJob)
        .filter(ReviewJob.status.in_(("done", "failed", "superseded")), ReviewJob.finished_at < cutoff)
        .delete(synchronize_session=False)
    )
    db.commit()
    if deleted:
        logger.info("Purged %d finished job(s) older than %d days.", deleted, JOB_RETENTION_DAYS)
    return deleted


def mark_done(db: Session, job_id: int) -> None:
    job = db.get(ReviewJob, job_id)
    if job:
        job.status = "done"
        job.finished_at = _now()
        job.locked_at = None
        job.payload = CLEARED_PAYLOAD
        db.commit()


def mark_failed(db: Session, job_id: int, error: str) -> None:
    """Re-queues the job with exponential backoff until MAX_ATTEMPTS is reached, then marks it failed."""
    job = db.get(ReviewJob, job_id)
    if not job:
        return
    job.last_error = error[:2000]
    job.locked_at = None
    if job.attempts >= MAX_ATTEMPTS:
        job.status = "failed"
        job.finished_at = _now()
        job.run_after = None
        job.payload = CLEARED_PAYLOAD
    else:
        delay = _retry_backoff_seconds(job.attempts)
        job.status = "queued"
        job.run_after = (_now() + timedelta(seconds=delay)) if delay > 0 else None
    db.commit()
