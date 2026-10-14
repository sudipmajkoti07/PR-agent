from typing import Optional, List
from sqlalchemy.orm import Session
from app.models import PullRequest, PRReview, PRFile, StaticAnalysisResult

def _get_or_create_pr(db: Session, repo_name: str, pr_number: int, title=None, author=None, pr_url=None) -> PullRequest:
    pr = db.query(PullRequest).filter(
        PullRequest.repo_name == repo_name,
        PullRequest.pr_number == pr_number
    ).first()
    if not pr:
        pr = PullRequest(repo_name=repo_name, pr_number=pr_number, title=title, author=author, pr_url=pr_url)
        db.add(pr)
        db.flush()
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
) -> None:
    """Stores the PR code base (changed files: patch + content) for a commit."""
    pr = _get_or_create_pr(db, repo_name, pr_number, title, author, pr_url)
    # Replace any earlier snapshot of the same commit
    db.query(PRFile).filter(
        PRFile.repo_name == repo_name,
        PRFile.pr_number == pr_number,
        PRFile.commit_sha == commit_sha
    ).delete()
    for f in files:
        db.add(PRFile(
            pull_request_id=pr.id, repo_name=repo_name, pr_number=pr_number,
            commit_sha=commit_sha, filename=f["filename"], status=f.get("status"),
            patch=f.get("patch"), content=f.get("content"),
        ))
    db.commit()

def save_static_results(
    db: Session,
    repo_name: str,
    pr_number: int,
    commit_sha: Optional[str],
    results: dict,
) -> None:
    """Stores static analysis tool outputs, e.g. {"ruff": "...", "semgrep": "..."}."""
    pr = _get_or_create_pr(db, repo_name, pr_number)
    for tool, output in results.items():
        db.add(StaticAnalysisResult(
            pull_request_id=pr.id, repo_name=repo_name, pr_number=pr_number,
            commit_sha=commit_sha, tool=tool, output=output,
        ))
    db.commit()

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
    summary_report: str = "",
    status: str = "posted"
) -> PRReview:
    """Creates or updates the PullRequest and records a new PRReview entry."""
    # Find or create parent PullRequest record
    pr = db.query(PullRequest).filter(
        PullRequest.repo_name == repo_name,
        PullRequest.pr_number == pr_number
    ).first()

    if not pr:
        pr = PullRequest(
            repo_name=repo_name,
            pr_number=pr_number,
            title=title,
            author=author,
            pr_url=pr_url
        )
        db.add(pr)
        db.flush()
    else:
        if title:
            pr.title = title
        if author:
            pr.author = author
        if pr_url:
            pr.pr_url = pr_url

    review = PRReview(
        pull_request_id=pr.id,
        repo_name=repo_name,
        pr_number=pr_number,
        action=action,
        commit_sha=commit_sha,
        code_quality_feedback=code_quality_feedback,
        bug_logic_feedback=bug_logic_feedback,
        security_feedback=security_feedback,
        summary_report=summary_report,
        status=status
    )
    db.add(review)
    db.commit()
    db.refresh(review)
    return review

def get_recent_reviews(db: Session, limit: int = 20) -> List[PRReview]:
    """Retrieves recent reviews ordered by created date."""
    return db.query(PRReview).order_by(PRReview.created_at.desc()).limit(limit).all()

def get_reviews_for_pr(db: Session, repo_name: str, pr_number: int) -> List[PRReview]:
    """Retrieves all review entries for a given repository and pull request number."""
    return db.query(PRReview).filter(
        PRReview.repo_name == repo_name,
        PRReview.pr_number == pr_number
    ).order_by(PRReview.created_at.desc()).all()
