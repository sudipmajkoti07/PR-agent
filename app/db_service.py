from datetime import datetime, timedelta, timezone
import json
import logging
import os
from typing import Optional, List, Tuple, Dict
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from app.models import (
    ConflictResolution, PullRequest, PRReview, PRFile, StaticAnalysisResult, ReviewFinding, ReviewJob, FindingFeedback,
)
from app.security import redact_secrets

MAX_CONFLICT_JSON_CHARS = 400_000
_CONFLICT_CODE_KEYS = ("ancestor_code", "ours_code", "theirs_code", "context_before", "context_after")
_RES_TEXT_KEYS = ("resolved_code", "explanation")


def _redact_conflict_analysis(conflict_analysis: List[dict]) -> List[dict]:
    """Returns a copy of `conflict_analysis` with any literal secrets redacted before DB storage."""
    cleaned: List[dict] = []
    for cf in conflict_analysis:
        if not isinstance(cf, dict):
            continue
        item = dict(cf)
        if item.get("file_summary"):
            item["file_summary"] = redact_secrets(item["file_summary"])
        hunks = []
        for h in item.get("hunks") or ():
            if not isinstance(h, dict):
                continue
            hc = dict(h)
            for k in _CONFLICT_CODE_KEYS:
                if hc.get(k):
                    hc[k] = redact_secrets(hc[k])
            hunks.append(hc)
        item["hunks"] = hunks
        resolutions = []
        for r in item.get("resolutions") or ():
            if not isinstance(r, dict):
                continue
            rc = dict(r)
            for k in _RES_TEXT_KEYS:
                if rc.get(k):
                    rc[k] = redact_secrets(rc[k])
            resolutions.append(rc)
        item["resolutions"] = resolutions
        cleaned.append(item)
    return cleaned

logger = logging.getLogger(__name__)
DEFAULT_SNAPSHOT_RETENTION_DAYS = int(os.getenv("SNAPSHOT_RETENTION_DAYS", os.getenv("JOB_RETENTION_DAYS", "30")))


def _clip(value: Optional[str], limit: int) -> Optional[str]:
    """LLM free text can exceed a VARCHAR limit, which would make PostgreSQL reject every finding."""
    return value[:limit] if value else value


def save_findings(db: Session, review_id: int, findings: List[dict], posted_inline: bool = False) -> None:
    """Stores the final de-duplicated findings of a review."""
    for f in findings:
        agents = f.get("agents") or ([f["agent"]] if f.get("agent") else [])
        agent_str = ", ".join(agents)[:50] if agents else None
        raw_conf = f.get("confidence")
        try:
            confidence = float(raw_conf) if raw_conf is not None else None
        except (TypeError, ValueError):
            confidence = None
        needs_human = bool(
            f.get("needs_human_review")
            or "needs human review" in (f.get("resolution_note") or "").lower()
        )
        db.add(ReviewFinding(
            review_id=review_id,
            file=(f.get("file") or "")[:1000],
            line=f.get("line"),
            severity=f.get("severity") or "info",
            category=_clip(f.get("category"), 100),
            agent=agent_str,
            confidence=confidence,
            message=f.get("message") or "",
            suggestion=f.get("suggestion"),
            tool_ref=_clip(f.get("tool_ref"), 500),
            resolution_note=f.get("resolution_note"),
            needs_human_review=needs_human,
            posted_inline=bool(posted_inline and f.get("inline_line") is not None),
        ))
    db.commit()

def get_review(db: Session, review_id: int) -> Optional[PRReview]:
    return (
        db.query(PRReview)
        .options(joinedload(PRReview.pull_request))
        .filter(PRReview.id == review_id)
        .first()
    )

def get_findings_for_review(db: Session, review_id: int) -> List[ReviewFinding]:
    return db.query(ReviewFinding).filter(ReviewFinding.review_id == review_id).all()

def count_findings_by_review(db: Session, review_ids: List[int]) -> dict:
    if not review_ids:
        return {}
    rows = (
        db.query(ReviewFinding.review_id, ReviewFinding.severity, func.count(ReviewFinding.id))
        .filter(ReviewFinding.review_id.in_(review_ids))
        .group_by(ReviewFinding.review_id, ReviewFinding.severity)
        .all()
    )
    counts: dict = {}
    for review_id, severity, total in rows:
        counts.setdefault(review_id, {})[severity] = int(total)
    return counts


def purge_old_snapshots(db: Session, retention_days: Optional[int] = None) -> Tuple[int, int]:
    """Deletes `pr_files` and `static_analysis_results` rows older than `retention_days`."""
    days = DEFAULT_SNAPSHOT_RETENTION_DAYS if retention_days is None else retention_days
    if days <= 0:
        return 0, 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    deleted_files = (
        db.query(PRFile)
        .filter(PRFile.created_at < cutoff)
        .delete(synchronize_session=False)
    )
    deleted_static = (
        db.query(StaticAnalysisResult)
        .filter(StaticAnalysisResult.created_at < cutoff)
        .delete(synchronize_session=False)
    )
    db.commit()
    if deleted_files or deleted_static:
        logger.info(
            "Purged %d PR file(s) and %d static analysis result(s) older than %d days.",
            deleted_files, deleted_static, days,
        )
    return int(deleted_files), int(deleted_static)

def _conflict_json(conflict_analysis: Optional[List[dict]]) -> Optional[str]:
    """Serializes a conflict analysis list; redacts secrets and drops hunk code if too large."""
    if not conflict_analysis:
        return None
    sanitized = _redact_conflict_analysis(conflict_analysis)
    text = json.dumps(sanitized, default=str)
    if len(text) <= MAX_CONFLICT_JSON_CHARS:
        return text
    slim = []
    for cf in sanitized:
        item = {k: v for k, v in cf.items() if k not in ("hunks", "resolutions")}
        item["hunks"] = [
            {k: h.get(k) for k in ("hunk_index", "conflict_type", "ours_start_line", "ours_end_line",
                                   "theirs_start_line", "theirs_end_line", "ours_label", "theirs_label")}
            for h in (cf.get("hunks") or [])
        ]
        item["truncated"] = True
        slim.append(item)
    return json.dumps(slim, default=str)[:MAX_CONFLICT_JSON_CHARS]


def parse_conflict_analysis(raw: Optional[str]) -> List[dict]:
    """Inverse of `_conflict_json`; returns [] for NULL or malformed JSON."""
    if not raw or not isinstance(raw, str):
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def _get_or_create_pr(db: Session, repo_name: str, pr_number: int, title=None, author=None, pr_url=None,
                      installation_id: Optional[int] = None) -> PullRequest:
    pr = db.query(PullRequest).filter(
        PullRequest.repo_name == repo_name,
        PullRequest.pr_number == pr_number
    ).first()
    if not pr:
        try:
            with db.begin_nested():
                pr = PullRequest(repo_name=repo_name, pr_number=pr_number, title=title, author=author, pr_url=pr_url)
                db.add(pr)
                db.flush()
        except IntegrityError:
            pr = db.query(PullRequest).filter(
                PullRequest.repo_name == repo_name,
                PullRequest.pr_number == pr_number
            ).first()
    else:
        if title:
            pr.title = title
        if author:
            pr.author = author
        if pr_url:
            pr.pr_url = pr_url
    if pr is not None and installation_id:
        pr.installation_id = int(installation_id)
    return pr

def save_pr_code(
    db: Session,
    repo_name: str,
    pr_number: int,
    commit_sha: Optional[str],
    files: List[dict],
    title: Optional[str] = None,
    author: Optional[str] = None,
    pr_url: Optional[str] = None,
    related_files: Optional[List[dict]] = None,
) -> None:
    """Stores the PR code base (changed files + surrounding context files) for a commit."""
    pr = _get_or_create_pr(db, repo_name, pr_number, title, author, pr_url)
    # Replace any earlier snapshot of the same commit
    db.query(PRFile).filter(
        PRFile.repo_name == repo_name,
        PRFile.pr_number == pr_number,
        PRFile.commit_sha == commit_sha
    ).delete()
    seen = set()
    for f in files:
        fn = f["filename"]
        seen.add(fn)
        raw_redacted = f.get("redacted_lines")
        redacted_json = json.dumps([int(x) for x in raw_redacted]) if raw_redacted is not None else None
        db.add(PRFile(
            pull_request_id=pr.id, repo_name=repo_name, pr_number=pr_number,
            commit_sha=commit_sha, filename=fn, status=f.get("status"),
            patch=f.get("patch"), content=f.get("content"),
            redacted_lines=redacted_json,
        ))
    for rf in related_files or ():
        fn = rf.get("filename")
        if not fn or fn in seen:
            continue
        seen.add(fn)
        db.add(PRFile(
            pull_request_id=pr.id, repo_name=repo_name, pr_number=pr_number,
            commit_sha=commit_sha, filename=fn, status="context",
            patch=None, content=rf.get("content"),
        ))
    db.commit()


def get_pr_code(
    db: Session,
    repo_name: str,
    pr_number: int,
    commit_sha: Optional[str],
) -> Tuple[List[dict], List[dict]]:
    """Loads cached changed files and related context files for a PR commit from PostgreSQL."""
    if not repo_name or pr_number is None or not commit_sha:
        return [], []
    rows = db.query(PRFile).filter(
        PRFile.repo_name == repo_name,
        PRFile.pr_number == pr_number,
        PRFile.commit_sha == commit_sha,
    ).order_by(PRFile.id.asc()).all()
    changed_files: List[dict] = []
    related_files: List[dict] = []
    for r in rows:
        if r.status == "context":
            if r.content:
                related_files.append({"filename": r.filename, "content": r.content})
        else:
            parsed_redacted: List[int] = []
            if r.redacted_lines:
                try:
                    loaded = json.loads(r.redacted_lines)
                    if isinstance(loaded, list):
                        parsed_redacted = [int(x) for x in loaded]
                except (ValueError, TypeError):
                    parsed_redacted = []
            changed_files.append({
                "filename": r.filename,
                "status": r.status,
                "patch": r.patch,
                "content": r.content,
                "redacted_lines": parsed_redacted,
            })
    return changed_files, related_files


def get_pr_files_for_review(
    db: Session,
    repo_name: str,
    pr_number: int,
    commit_sha: Optional[str] = None,
) -> List[PRFile]:
    """Retrieves stored PRFile rows (changed + context files) for displaying on the dashboard."""
    q = db.query(PRFile).filter(
        PRFile.repo_name == repo_name,
        PRFile.pr_number == pr_number,
    )
    if commit_sha:
        q = q.filter(PRFile.commit_sha == commit_sha)
    return q.order_by(PRFile.id.asc()).all()


def save_static_results(
    db: Session,
    repo_name: str,
    pr_number: int,
    commit_sha: Optional[str],
    results: dict,
) -> None:
    """Stores static analysis tool outputs, e.g. {"ruff": "...", "semgrep": "..."}."""
    pr = _get_or_create_pr(db, repo_name, pr_number)
    db.query(StaticAnalysisResult).filter(
        StaticAnalysisResult.repo_name == repo_name,
        StaticAnalysisResult.pr_number == pr_number,
        StaticAnalysisResult.commit_sha == commit_sha,
    ).delete()
    for tool, output in results.items():
        db.add(StaticAnalysisResult(
            pull_request_id=pr.id, repo_name=repo_name, pr_number=pr_number,
            commit_sha=commit_sha, tool=tool, output=output,
        ))
    db.commit()


def get_static_results(
    db: Session,
    repo_name: str,
    pr_number: int,
    commit_sha: Optional[str],
) -> Dict[str, str]:
    """Loads cached static analysis outputs for a PR commit from PostgreSQL."""
    if not repo_name or pr_number is None or not commit_sha:
        return {}
    rows = db.query(StaticAnalysisResult).filter(
        StaticAnalysisResult.repo_name == repo_name,
        StaticAnalysisResult.pr_number == pr_number,
        StaticAnalysisResult.commit_sha == commit_sha,
    ).all()
    return {r.tool: r.output for r in rows if r.tool and r.output is not None}


def save_pr_review(
    db: Session,
    repo_name: str,
    pr_number: int,
    action: str,
    title: Optional[str] = None,
    author: Optional[str] = None,
    pr_url: Optional[str] = None,
    commit_sha: Optional[str] = None,
    code_quality_feedback: Optional[str] = None,
    bug_logic_feedback: Optional[str] = None,
    security_feedback: Optional[str] = None,
    dependency_audit_feedback: Optional[str] = None,
    summary_report: str = "",
    status: str = "posted",
    elapsed_seconds: Optional[float] = None,
    llm_calls: Optional[int] = None,
    input_tokens: Optional[int] = None,
    output_tokens: Optional[int] = None,
    reviewed_files: Optional[List[str]] = None,
    has_merge_conflict: Optional[bool] = None,
    conflict_analysis: Optional[List[dict]] = None,
    installation_id: Optional[int] = None,
) -> PRReview:
    """Creates or updates the PullRequest and records a new PRReview entry."""
    pr = _get_or_create_pr(db, repo_name, pr_number, title=title, author=author, pr_url=pr_url,
                           installation_id=installation_id)

    review = PRReview(
        pull_request_id=pr.id,
        repo_name=repo_name,
        pr_number=pr_number,
        action=action,
        commit_sha=commit_sha,
        code_quality_feedback=code_quality_feedback,
        bug_logic_feedback=bug_logic_feedback,
        security_feedback=security_feedback,
        dependency_audit_feedback=dependency_audit_feedback,
        summary_report=summary_report,
        status=status,
        elapsed_seconds=elapsed_seconds,
        llm_calls=llm_calls,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        reviewed_files=json.dumps(sorted(set(reviewed_files))) if reviewed_files is not None else None,
        has_merge_conflict=has_merge_conflict,
        conflict_analysis=_conflict_json(conflict_analysis),
    )
    db.add(review)
    db.commit()
    db.refresh(review)
    return review

def get_recent_reviews(
    db: Session,
    limit: int = 20,
    repo: Optional[str] = None,
    status: Optional[str] = None,
    conflicts_only: bool = False,
) -> List[PRReview]:
    """Retrieves recent reviews ordered by created date, optionally filtered by repo, status or conflicts."""
    q = db.query(PRReview).options(joinedload(PRReview.pull_request))
    if repo:
        q = q.filter(PRReview.repo_name.ilike(f"%{repo}%"))
    if status:
        q = q.filter(PRReview.status == status)
    if conflicts_only:
        q = q.filter(PRReview.has_merge_conflict.is_(True))
    return q.order_by(PRReview.created_at.desc()).limit(limit).all()


def get_pr_installation_id(db: Session, repo_name: str, pr_number: int) -> Optional[int]:
    pr = db.query(PullRequest).filter(
        PullRequest.repo_name == repo_name, PullRequest.pr_number == pr_number
    ).first()
    raw = getattr(pr, "installation_id", None) if pr is not None else None
    if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
        return raw
    return None


def save_conflict_resolution(
    db: Session,
    repo_name: str,
    pr_number: int,
    outcome: dict,
    source: str = "comment",
    requested_by: Optional[str] = None,
    mode: Optional[str] = None,
    conflict_analysis: Optional[List[dict]] = None,
) -> ConflictResolution:
    """Records the outcome of one conflict-resolution run (shown in the dashboard)."""
    row = ConflictResolution(
        repo_name=repo_name,
        pr_number=pr_number,
        source=_clip(source, 20) or "comment",
        requested_by=_clip(requested_by, 255),
        mode=_clip(mode, 20),
        status=_clip(outcome.get("status") or "unknown", 30),
        message=outcome.get("message") or outcome.get("fallback_reason"),
        branch=_clip(outcome.get("branch"), 255),
        commit_sha=_clip(outcome.get("commit_sha"), 100),
        resolution_pr_url=_clip(outcome.get("resolution_pr_url"), 500),
        conflict_analysis=_conflict_json(conflict_analysis),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_conflict_resolutions(db: Session, repo_name: str, pr_number: int, limit: int = 10) -> List[ConflictResolution]:
    return (
        db.query(ConflictResolution)
        .filter(ConflictResolution.repo_name == repo_name, ConflictResolution.pr_number == pr_number)
        .order_by(ConflictResolution.id.desc())
        .limit(limit)
        .all()
    )


def get_active_resolve_job(db: Session, repo_name: str, pr_number: int) -> Optional[ReviewJob]:
    """A queued or running conflict-resolution job for this PR, if any (prevents double submits)."""
    return (
        db.query(ReviewJob)
        .filter(
            ReviewJob.repo_name == repo_name,
            ReviewJob.pr_number == pr_number,
            ReviewJob.action == "resolve_conflicts",
            ReviewJob.status.in_(("queued", "running")),
        )
        .order_by(ReviewJob.id.desc())
        .first()
    )


def get_recent_jobs(
    db: Session,
    limit: int = 10,
    repo: Optional[str] = None,
) -> List[ReviewJob]:
    """Retrieves recent background queue jobs ordered by id desc, optionally filtered by repo."""
    q = db.query(ReviewJob)
    if repo:
        q = q.filter(ReviewJob.repo_name.ilike(f"%{repo}%"))
    return q.order_by(ReviewJob.id.desc()).limit(limit).all()

def get_reviews_for_pr(db: Session, repo_name: str, pr_number: int) -> List[PRReview]:
    """Retrieves all review entries for a given repository and pull request number."""
    return db.query(PRReview).filter(
        PRReview.repo_name == repo_name,
        PRReview.pr_number == pr_number
    ).order_by(PRReview.created_at.desc()).all()


def has_merged_review(db: Session, repo_name: str, pr_number: int) -> bool:
    """True if this PR already has a post-merge (`action='merged'`) review recorded."""
    row_id = (
        db.query(PRReview.id)
        .filter(
            PRReview.repo_name == repo_name,
            PRReview.pr_number == pr_number,
            PRReview.action == "merged",
        )
        .scalar()
    )
    return isinstance(row_id, int) and not isinstance(row_id, bool)

def has_posted_review(db: Session, repo_name: str, pr_number: int, commit_sha: str, merged: bool = False) -> bool:
    """True if this commit already has a successfully posted review.

    Post-merge reviews (action 'merged') are tracked separately from normal ones, because a merged
    PR is reviewed again on the same head commit by design.
    """
    q = db.query(PRReview.id).filter(
        PRReview.repo_name == repo_name,
        PRReview.pr_number == pr_number,
        PRReview.commit_sha == commit_sha,
        PRReview.status == "posted",
    )
    q = q.filter(PRReview.action == "merged") if merged else q.filter(PRReview.action != "merged")
    return q.first() is not None


# --------------------------------------------------------------------------- incremental review
def get_last_posted_review(
    db: Session, repo_name: str, pr_number: int, exclude_sha: Optional[str] = None,
) -> Optional[PRReview]:
    """Most recent successfully posted (pre-merge) review of a PR, excluding `exclude_sha`."""
    q = db.query(PRReview).filter(
        PRReview.repo_name == repo_name,
        PRReview.pr_number == pr_number,
        PRReview.status == "posted",
        PRReview.action != "merged",
    )
    if exclude_sha:
        q = q.filter(PRReview.commit_sha != exclude_sha)
    return q.order_by(PRReview.id.desc()).first()


def reviewed_files_of(review: Optional[PRReview]) -> Optional[List[str]]:
    """Files fully covered by `review`, or None when unknown (older reviews)."""
    raw = getattr(review, "reviewed_files", None) if review is not None else None
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return [str(x) for x in data] if isinstance(data, list) else None


def finding_dicts_for_review(db: Session, review_id: int) -> List[dict]:
    """Stored findings of a review in the orchestrator's finding-dict shape."""
    out = []
    for r in get_findings_for_review(db, review_id):
        agents = [a.strip() for a in (r.agent or "").split(",") if a.strip()]
        out.append({
            "file": r.file,
            "line": r.line,
            "severity": r.severity,
            "category": r.category,
            "agent": agents[0] if agents else None,
            "agents": agents or None,
            "confidence": r.confidence,
            "message": r.message,
            "suggestion": r.suggestion,
            "tool_ref": r.tool_ref,
            "resolution_note": r.resolution_note,
            "needs_human_review": bool(r.needs_human_review),
        })
    return out


# --------------------------------------------------------------------------- feedback learning
def save_feedback(db: Session, repo_name: str, rows: List[dict]) -> int:
    """Upserts feedback rows by (comment_id, finding_index); counts are replaced, not added."""
    changed = 0
    for row in rows:
        existing = db.query(FindingFeedback).filter(
            FindingFeedback.comment_id == int(row["comment_id"]),
            FindingFeedback.finding_index == int(row.get("finding_index") or 0),
        ).first()
        values = dict(
            repo_name=repo_name,
            pr_number=row.get("pr_number"),
            category=_clip(row.get("category"), 100),
            tool_ref=_clip(row.get("tool_ref"), 500),
            severity=_clip(row.get("severity"), 20),
            message=row.get("message") or "",
            upvotes=int(row.get("upvotes") or 0),
            downvotes=int(row.get("downvotes") or 0),
            dismissed=bool(row.get("dismissed")),
        )
        if existing is None:
            db.add(FindingFeedback(
                comment_id=int(row["comment_id"]), finding_index=int(row.get("finding_index") or 0), **values,
            ))
            changed += 1
        elif any(getattr(existing, k) != v for k, v in values.items()):
            for k, v in values.items():
                setattr(existing, k, v)
            changed += 1
    db.commit()
    return changed


def load_feedback(db: Session, repo_name: str, limit: int = 500) -> List[dict]:
    """Most recent feedback rows of a repository."""
    rows = (
        db.query(FindingFeedback)
        .filter(FindingFeedback.repo_name == repo_name)
        .order_by(FindingFeedback.id.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "comment_id": r.comment_id, "finding_index": r.finding_index, "pr_number": r.pr_number,
            "category": r.category, "tool_ref": r.tool_ref, "severity": r.severity, "message": r.message,
            "upvotes": r.upvotes or 0, "downvotes": r.downvotes or 0, "dismissed": bool(r.dismissed),
        }
        for r in rows
    ]
