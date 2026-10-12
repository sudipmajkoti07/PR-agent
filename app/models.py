from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from app.database import Base

def utcnow():
    return datetime.now(timezone.utc)

class PullRequest(Base):
    __tablename__ = "pull_requests"

    id = Column(Integer, primary_key=True, index=True)
    repo_name = Column(String(255), nullable=False, index=True)
    pr_number = Column(Integer, nullable=False, index=True)
    title = Column(String(500), nullable=True)
    author = Column(String(255), nullable=True)
    pr_url = Column(String(500), nullable=True)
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
    summary_report = Column(Text, nullable=False)
    status = Column(String(50), default="posted")
    created_at = Column(DateTime(timezone=True), default=utcnow)

    pull_request = relationship("PullRequest", back_populates="reviews")
