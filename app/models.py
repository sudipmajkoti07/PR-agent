from datetime import datetime, timezone
from sqlalchemy import BigInteger, Column, Integer, Float, String, Text, DateTime, ForeignKey, Boolean, UniqueConstraint
from sqlalchemy.orm import relationship
from app.database import Base

def utcnow():
    return datetime.now(timezone.utc)

class PullRequest(Base):
    __tablename__ = "pull_requests"
    __table_args__ = (
        UniqueConstraint("repo_name", "pr_number", name="uq_pull_requests_repo_pr"),
    )

    id = Column(Integer, primary_key=True, index=True)
    repo_name = Column(String(255), nullable=False, index=True)
    pr_number = Column(Integer, nullable=False, index=True)
    title = Column(String(500), nullable=True)
    author = Column(String(255), nullable=True)
    pr_url = Column(String(500), nullable=True)
    # GitHub App installation that delivered this PR's webhooks (lets the dashboard act on the PR).
    installation_id = Column(BigInteger, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    reviews = relationship("PRReview", back_populates="pull_request", cascade="all, delete-orphan")


class PRReview(Base):
    __tablename__ = "pr_reviews"

    id = Column(Integer, primary_key=True, index=True)
    pull_request_id = Column(Integer, ForeignKey("pull_requests.id", ondelete="CASCADE"), nullable=True, index=True)
    repo_name = Column(String(255), nullable=False, index=True)
    pr_number = Column(Integer, nullable=False, index=True)
    action = Column(String(50), nullable=False)
    commit_sha = Column(String(100), nullable=True)
    code_quality_feedback = Column(Text, nullable=True)
    bug_logic_feedback = Column(Text, nullable=True)
    security_feedback = Column(Text, nullable=True)
    dependency_audit_feedback = Column(Text, nullable=True)
    summary_report = Column(Text, nullable=False)
    status = Column(String(50), default="posted")
    elapsed_seconds = Column(Float, nullable=True)
    llm_calls = Column(Integer, nullable=True)
    input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)
    # JSON list of files fully covered by this review (reviewed now or carried over); used by the
    # next push's incremental review. NULL = unknown (forces a full review next time).
    reviewed_files = Column(Text, nullable=True)
    # Merge conflict state at review time: NULL = unknown (older reviews).
    has_merge_conflict = Column(Boolean, nullable=True)
    # JSON list of ConflictFile.to_dict() (conflicting files, hunks and AI suggestions).
    conflict_analysis = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    pull_request = relationship("PullRequest", back_populates="reviews")


class ConflictResolution(Base):
    """Outcome of one conflict-resolution run (`/pragent resolve` comment or dashboard button)."""
    __tablename__ = "conflict_resolutions"

    id = Column(Integer, primary_key=True, index=True)
    repo_name = Column(String(255), nullable=False, index=True)
    pr_number = Column(Integer, nullable=False, index=True)
    source = Column(String(20), nullable=False, default="comment")  # comment | dashboard
    requested_by = Column(String(255), nullable=True)
    mode = Column(String(20), nullable=True)  # dry_run | helper | pr
    status = Column(String(30), nullable=False)  # dry_run | pr_created | committed | blocked | no_conflicts | ...
    message = Column(Text, nullable=True)
    branch = Column(String(255), nullable=True)
    commit_sha = Column(String(100), nullable=True)
    resolution_pr_url = Column(String(500), nullable=True)
    conflict_analysis = Column(Text, nullable=True)  # JSON list of ConflictFile.to_dict()
    created_at = Column(DateTime(timezone=True), default=utcnow)


class ReviewFinding(Base):
    """A single de-duplicated finding of a review (shown in the dashboard)."""
    __tablename__ = "review_findings"

    id = Column(Integer, primary_key=True, index=True)
    review_id = Column(Integer, ForeignKey("pr_reviews.id", ondelete="CASCADE"), nullable=False, index=True)
    file = Column(String(1000), nullable=False)
    line = Column(Integer, nullable=True)
    severity = Column(String(20), nullable=False)
    category = Column(String(100), nullable=True)
    agent = Column(String(50), nullable=True)
    confidence = Column(Float, nullable=True)
    message = Column(Text, nullable=False)
    suggestion = Column(Text, nullable=True)
    tool_ref = Column(String(500), nullable=True)
    resolution_note = Column(Text, nullable=True)
    needs_human_review = Column(Boolean, default=False)
    posted_inline = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class FindingFeedback(Base):
    """Reviewer feedback (reactions / replies) on one finding inside an inline comment of this app."""
    __tablename__ = "finding_feedback"
    __table_args__ = (
        UniqueConstraint("comment_id", "finding_index", name="uq_finding_feedback_comment_idx"),
    )

    id = Column(Integer, primary_key=True, index=True)
    repo_name = Column(String(255), nullable=False, index=True)
    pr_number = Column(Integer, nullable=True)
    comment_id = Column(BigInteger, nullable=False)
    finding_index = Column(Integer, nullable=False, default=0)
    category = Column(String(100), nullable=True)
    tool_ref = Column(String(500), nullable=True)
    severity = Column(String(20), nullable=True)
    message = Column(Text, nullable=False)
    upvotes = Column(Integer, nullable=False, default=0)
    downvotes = Column(Integer, nullable=False, default=0)
    dismissed = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class PRFile(Base):
    """Code base snapshot: changed PR files (diff + full content) and related context files (status='context') at a commit."""
    __tablename__ = "pr_files"

    id = Column(Integer, primary_key=True, index=True)
    pull_request_id = Column(Integer, ForeignKey("pull_requests.id", ondelete="CASCADE"), nullable=True, index=True)
    repo_name = Column(String(255), nullable=False, index=True)
    pr_number = Column(Integer, nullable=False, index=True)
    commit_sha = Column(String(100), nullable=True, index=True)
    filename = Column(String(1000), nullable=False)
    status = Column(String(50), nullable=True)
    patch = Column(Text, nullable=True)
    content = Column(Text, nullable=True)
    redacted_lines = Column(Text, nullable=True)  # JSON list of 1-based lines redacted by redact_secrets
    created_at = Column(DateTime(timezone=True), default=utcnow)


class StaticAnalysisResult(Base):
    """Output of a static analysis tool (ruff, semgrep) for a PR commit."""
    __tablename__ = "static_analysis_results"

    id = Column(Integer, primary_key=True, index=True)
    pull_request_id = Column(Integer, ForeignKey("pull_requests.id", ondelete="CASCADE"), nullable=True, index=True)
    repo_name = Column(String(255), nullable=False, index=True)
    pr_number = Column(Integer, nullable=False, index=True)
    commit_sha = Column(String(100), nullable=True, index=True)
    tool = Column(String(50), nullable=False)
    output = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class ReviewJob(Base):
    """Queued webhook review job, processed by a separate worker process."""
    __tablename__ = "review_jobs"

    id = Column(Integer, primary_key=True, index=True)
    delivery_id = Column(String(100), nullable=True, unique=True, index=True)
    repo_name = Column(String(255), nullable=True, index=True)
    pr_number = Column(Integer, nullable=True)
    action = Column(String(50), nullable=True)
    payload = Column(Text, nullable=False)  # JSON webhook payload
    status = Column(String(20), nullable=False, default="queued", index=True)  # queued|running|done|failed|superseded
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    locked_at = Column(DateTime(timezone=True), nullable=True)
    run_after = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
