from collections import OrderedDict
import json
import os
import hmac
import hashlib
import logging
import threading
from contextlib import asynccontextmanager

from typing import Optional
from fastapi import FastAPI, Request, Response, HTTPException, Depends, BackgroundTasks, Query
from sqlalchemy.orm import Session
from dotenv import load_dotenv

load_dotenv()

from app.logging_config import setup_logging  # noqa: E402

setup_logging()

from app.auth import require_dashboard_auth  # noqa: E402
from app.conflict_resolver import parse_pragent_command  # noqa: E402
from app.database import get_db, SessionLocal  # noqa: E402
from app.db_service import get_recent_reviews  # noqa: E402
from app.job_queue import enqueue_review, get_job_by_delivery_id  # noqa: E402
from app.review_service import process_pr_review  # noqa: E402
from app.dashboard import router as dashboard_router  # noqa: E402

logger = logging.getLogger(__name__)

# Default: the worker loop runs inside this web service (single-service deployment).
# Set INLINE_WORKER=false to run it as a separate process instead (`python -m app.worker`).
INLINE_WORKER = os.getenv("INLINE_WORKER", "true").lower() in ("1", "true", "yes")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Schema changes are an admin process: run `alembic upgrade head` (never at app startup).
    if not GITHUB_WEBHOOK_SECRET:
        logger.error("GITHUB_WEBHOOK_SECRET is not set: every webhook request will be rejected.")
    stop = threading.Event()
    thread = None
    inline_enabled = INLINE_WORKER and os.getenv("INLINE_WORKER", "true").lower() in ("1", "true", "yes")
    if inline_enabled and SessionLocal:
        from app.worker import run_worker
        thread = threading.Thread(target=run_worker, args=(stop,), name="inline-worker", daemon=True)
        thread.start()
        logger.info("Inline worker started.")
    yield
    # Graceful shutdown: let the inline worker finish its current job.
    stop.set()
    if thread:
        thread.join(timeout=30)


app = FastAPI(title="PR Agent", lifespan=lifespan)
app.include_router(dashboard_router)

GITHUB_WEBHOOK_SECRET = os.getenv("GITHUB_WEBHOOK_SECRET")
_SEEN_DELIVERIES: "OrderedDict[str, None]" = OrderedDict()
_SEEN_DELIVERIES_LOCK = threading.Lock()
_MAX_SEEN_DELIVERIES = 1024


def _skip_draft_prs() -> bool:
    return os.getenv("SKIP_DRAFT_PRS", "true").lower() in ("1", "true", "yes")


def _record_delivery_in_memory(delivery_id: Optional[str]) -> bool:
    """Returns True if `delivery_id` was already seen (used when no DB queue is configured)."""
    cleaned = (delivery_id or "").strip()[:100]
    if not cleaned:
        return False
    with _SEEN_DELIVERIES_LOCK:
        if cleaned in _SEEN_DELIVERIES:
            return True
        _SEEN_DELIVERIES[cleaned] = None
        if len(_SEEN_DELIVERIES) > _MAX_SEEN_DELIVERIES:
            _SEEN_DELIVERIES.popitem(last=False)
    return False

def verify_signature(payload_body: bytes, signature_header: str) -> bool:
    if not signature_header or not GITHUB_WEBHOOK_SECRET:
        return False
    hash_object = hmac.new(GITHUB_WEBHOOK_SECRET.encode('utf-8'), msg=payload_body, digestmod=hashlib.sha256)
    expected_signature = "sha256=" + hash_object.hexdigest()
    return hmac.compare_digest(expected_signature, signature_header)

def process_pr_review_background(payload: dict):
    """Fallback used only when no database is configured (no queue): runs in-process."""
    try:
        process_pr_review(payload)
    except Exception:
        logger.exception("Error processing background PR review")

@app.api_route("/", methods=["GET", "HEAD"])
def root(request: Request):
    """Lightweight liveness endpoint for Render and uptime monitors (no DB query)."""
    if request.method == "HEAD":
        return Response(status_code=200)
    return {"status": "ok"}


@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    """Health check endpoint that also verifies database connectivity."""
    db_connected = False
    if db:
        try:
            from sqlalchemy import text
            db.execute(text("SELECT 1"))
            db_connected = True
        except Exception as e:
            logger.error("Database health check failed: %s", e)
    return {"status": "ok", "database_connected": db_connected}

@app.get("/reviews", dependencies=[Depends(require_dashboard_auth)])
def list_reviews(
    limit: int = Query(20, ge=1, le=200),
    repo: Optional[str] = None,
    status: Optional[str] = None,
    conflicts_only: bool = False,
    db: Session = Depends(get_db),
):
    """Endpoint to inspect recent reviews stored in the database."""
    if not db:
        raise HTTPException(status_code=503, detail="Database session unavailable")
    try:
        reviews = get_recent_reviews(db, limit=limit, repo=repo, status=status, conflicts_only=conflicts_only)
    except TypeError:
        reviews = get_recent_reviews(db, limit=limit, repo=repo, status=status)
    return [
        {
            "id": r.id,
            "repo_name": r.repo_name,
            "pr_number": r.pr_number,
            "action": r.action,
            "commit_sha": r.commit_sha,
            "status": r.status,
            "has_merge_conflict": getattr(r, "has_merge_conflict", None),
            "elapsed_seconds": getattr(r, "elapsed_seconds", None),
            "llm_calls": getattr(r, "llm_calls", None),
            "input_tokens": getattr(r, "input_tokens", None),
            "output_tokens": getattr(r, "output_tokens", None),
            "summary_report": r.summary_report,
            "created_at": r.created_at.isoformat() if r.created_at else None
        }
        for r in reviews
    ]

@app.post("/webhook")
async def github_webhook(request: Request, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    signature = request.headers.get("X-Hub-Signature-256")
    body = await request.body()

    # Verify the request came from GitHub. Never accept unsigned requests: without a configured
    # secret there is nothing to verify against, so the endpoint is closed.
    if not GITHUB_WEBHOOK_SECRET:
        logger.error("Rejected webhook: GITHUB_WEBHOOK_SECRET is not configured.")
        raise HTTPException(status_code=503, detail="Webhook secret not configured")
    if not verify_signature(body, signature):
        raise HTTPException(status_code=403, detail="Invalid signature")

    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")
    event_type = request.headers.get("X-GitHub-Event")
    delivery_id = (request.headers.get("X-GitHub-Delivery") or "").strip()[:100] or None

    if event_type == "pull_request":
        action = payload.get("action")
        pr_data = payload.get("pull_request", {})
        is_merged = action == "closed" and pr_data.get("merged") is True
        if action in ("opened", "synchronize", "reopened", "ready_for_review") or is_merged:
            if not is_merged and _skip_draft_prs() and pr_data.get("draft") is True:
                logger.info("Skipping draft PR #%s (%s) on %s.",
                            pr_data.get("number"), action, payload.get("repository", {}).get("full_name"))
                return {"status": "ignored", "reason": "draft"}
            if is_merged:
                action = "merged"
            pr_number = pr_data.get("number")
            repo_name = payload.get("repository", {}).get("full_name")

            if db:
                if delivery_id and get_job_by_delivery_id(db, delivery_id) is not None:
                    logger.info("Duplicate webhook delivery %s for %s#%s; ignoring.", delivery_id, repo_name, pr_number)
                    return {
                        "status": "duplicate",
                        "delivery_id": delivery_id,
                        "pr_number": pr_number,
                        "action": action,
                    }
                # Durable queue: survives restarts; a separate worker process runs the review.
                job = enqueue_review(db, payload, action, delivery_id=delivery_id)
                logger.info("Received PR %s: #%s on %s. Enqueued job %s.", action, pr_number, repo_name, job.id)
            else:
                if _record_delivery_in_memory(delivery_id):
                    logger.info("Duplicate webhook delivery %s for %s#%s; ignoring.", delivery_id, repo_name, pr_number)
                    return {
                        "status": "duplicate",
                        "delivery_id": delivery_id,
                        "pr_number": pr_number,
                        "action": action,
                    }
                logger.info("Received PR %s: #%s on %s. No database; running in-process.", action, pr_number, repo_name)
                background_tasks.add_task(process_pr_review_background, payload)
            return {
                "status": "accepted",
                "message": "PR review queued for background processing",
                "pr_number": pr_number,
                "action": action
            }

    if event_type == "issue_comment" and payload.get("action") == "created":
        issue = payload.get("issue") or {}
        comment = payload.get("comment") or {}
        user = comment.get("user") or {}
        if issue.get("pull_request") and user.get("type") != "Bot":
            cmd = parse_pragent_command(comment.get("body"))
            if cmd and cmd.get("name") == "resolve":
                pr_number = issue.get("number")
                repo_name = (payload.get("repository") or {}).get("full_name")
                action = "resolve_conflicts"
                job_payload = {
                    "action": action,
                    "repository": payload.get("repository") or {},
                    "installation": payload.get("installation") or {},
                    "pull_request": {
                        "number": pr_number,
                        "title": issue.get("title"),
                        "html_url": issue.get("html_url"),
                        "user": issue.get("user") or {},
                    },
                    "command": {
                        "name": cmd["name"],
                        "mode": cmd["mode"],
                        "raw": cmd["raw"],
                        "comment_id": comment.get("id"),
                        "user": user.get("login"),
                        "author_association": comment.get("author_association"),
                    },
                }
                if db:
                    if delivery_id and get_job_by_delivery_id(db, delivery_id) is not None:
                        logger.info("Duplicate webhook delivery %s for %s#%s; ignoring.", delivery_id, repo_name, pr_number)
                        return {
                            "status": "duplicate",
                            "delivery_id": delivery_id,
                            "pr_number": pr_number,
                            "action": action,
                        }
                    job = enqueue_review(db, job_payload, action, delivery_id=delivery_id)
                    logger.info("Received %s on %s#%s from %s. Enqueued job %s.",
                                cmd["raw"], repo_name, pr_number, user.get("login"), job.id)
                else:
                    if _record_delivery_in_memory(delivery_id):
                        logger.info("Duplicate webhook delivery %s for %s#%s; ignoring.", delivery_id, repo_name, pr_number)
                        return {
                            "status": "duplicate",
                            "delivery_id": delivery_id,
                            "pr_number": pr_number,
                            "action": action,
                        }
                    logger.info("Received %s on %s#%s from %s. No database; running in-process.",
                                cmd["raw"], repo_name, pr_number, user.get("login"))
                    background_tasks.add_task(process_pr_review_background, job_payload)
                return {
                    "status": "accepted",
                    "message": "Conflict resolution queued for background processing",
                    "pr_number": pr_number,
                    "action": action,
                    "mode": cmd["mode"],
                }

    return {"status": "ignored"}
