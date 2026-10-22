"""Offline tests for idempotent reviewing on `synchronize` (no network, no LLM, no Postgres)."""
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.github_integration as gi
import app.review_service as rs
from app.agents.orchestrator import _fingerprint
from app.database import Base
from app.job_queue import enqueue_review
from app.models import PRReview, ReviewJob


# --------------------------------------------------------------------------- fakes
class FakeComment:
    def __init__(self, body):
        self.body = body

    def edit(self, body):
        self.body = body


class FakePR:
    number = 7

    def __init__(self):
        self.review_comments, self.issue_comments, self.reviews = [], [], []

    def get_review_comments(self):
        return list(self.review_comments)

    def get_issue_comments(self):
        return list(self.issue_comments)

    def create_issue_comment(self, body):
        self.issue_comments.append(FakeComment(body))

    def create_review(self, commit, event, comments, body):
        self.reviews.append({"commit": commit, "comments": comments, "body": body})
        self.review_comments += [FakeComment(c["body"]) for c in comments]  # what GitHub would store


class FakeRepo:
    full_name = "o/r"

    def get_commit(self, sha):
        return sha


@pytest.fixture
def pr(monkeypatch):
    fake = FakePR()
    monkeypatch.setattr(gi, "_get_repo_and_pr", lambda payload: (FakeRepo(), fake))
    return fake


PAYLOAD = {"repository": {"full_name": "o/r"}, "pull_request": {"number": 7, "head": {"sha": "abcdef1234"}}}


def C(fp, line=3):
    return {"path": "a.py", "line": line, "body": f"issue {fp}", "fingerprint": fp}


# --------------------------------------------------------------------------- posting
def test_second_push_posts_only_new_inline_comments_and_edits_summary(pr):
    assert gi.post_pr_review(PAYLOAD, "SUMMARY 1", [C("a" * 12), C("b" * 12)]) is True
    assert len(pr.reviews) == 1 and len(pr.reviews[0]["comments"]) == 2
    assert all(c["body"].count("pr-agent:fp=") == 1 for c in pr.reviews[0]["comments"])

    # push 2: 'a' still there (even if its line moved), 'c' is new
    assert gi.post_pr_review(PAYLOAD, "SUMMARY 2", [C("a" * 12, line=9), C("c" * 12)]) is True
    assert len(pr.reviews) == 2
    assert [c["body"] for c in pr.reviews[1]["comments"]] == [f"issue {'c' * 12}\n\n<!-- pr-agent:fp={'c' * 12} -->"]

    assert len(pr.issue_comments) == 1                      # summary edited in place, not duplicated
    body = pr.issue_comments[0].body
    assert "SUMMARY 2" in body and "SUMMARY 1" not in body and "pr-agent:summary:review" in body
    assert "abcdef1" in body                                # footer shows the reviewed commit


def test_identical_push_posts_nothing_new(pr):
    gi.post_pr_review(PAYLOAD, "S", [C("a" * 12)])
    assert gi.post_pr_review(PAYLOAD, "S", [C("a" * 12)]) is True
    assert len(pr.reviews) == 1 and len(pr.issue_comments) == 1


def test_no_inline_comments_still_updates_summary(pr):
    assert gi.post_pr_review(PAYLOAD, "S1", []) is False
    assert gi.post_pr_review(PAYLOAD, "S2", []) is False
    assert not pr.reviews and len(pr.issue_comments) == 1 and "S2" in pr.issue_comments[0].body


def test_merged_review_has_its_own_summary_comment(pr):
    gi.post_pr_review(PAYLOAD, "normal", [])
    gi.post_pr_review(PAYLOAD, "post-merge", [], summary_key="merged")
    assert len(pr.issue_comments) == 2
    gi.post_pr_review(PAYLOAD, "post-merge 2", [], summary_key="merged")
    assert len(pr.issue_comments) == 2


def test_inline_failure_falls_back_to_summary_only(pr, monkeypatch):
    from github import GithubException

    def boom(**kw):
        raise GithubException(422, {"message": "bad line"}, None)

    monkeypatch.setattr(pr, "create_review", boom)
    assert gi.post_pr_review(PAYLOAD, "S", [C("a" * 12)]) is False
    assert len(pr.issue_comments) == 1


# --------------------------------------------------------------------------- fingerprints
def test_fingerprint_follows_line_text_not_line_number_or_wording():
    v1 = {"content": "x = 1\nquery = 'SELECT ' + name\n"}
    v2 = {"content": "import os\nx = 1\n\nquery = 'SELECT ' + name\n"}   # same line, moved from 2 to 4
    assert _fingerprint("a.py", 2, v1, "SQL injection") == _fingerprint("a.py", 4, v2, "Possible SQLi via concat")
    v3 = {"content": "x = 1\nquery = 'SELECT ?'\n"}
    assert _fingerprint("a.py", 2, v1) != _fingerprint("a.py", 2, v3)
    assert _fingerprint("b.py", 2, v1) != _fingerprint("a.py", 2, v1)
    assert len(_fingerprint("a.py", 99, None, "msg")) == 12          # falls back to the message


# --------------------------------------------------------------------------- queue + service (SQLite)
@pytest.fixture
def db_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def _job_payload(pr_number, action, sha="abc1234"):
    return {"action": action, "repository": {"full_name": "o/r"},
            "pull_request": {"number": pr_number, "title": "t", "user": {"login": "u"}, "html_url": "u",
                             "head": {"sha": sha}, "merged": action == "merged"}}


def test_new_push_supersedes_queued_jobs_only(db_factory):
    db = db_factory()
    first = enqueue_review(db, _job_payload(1, "opened"))
    other_pr = enqueue_review(db, _job_payload(2, "synchronize"))
    running = enqueue_review(db, _job_payload(1, "synchronize"))   # supersedes `first`
    running.status = "running"
    db.commit()
    newest = enqueue_review(db, _job_payload(1, "synchronize"))    # must not touch the running job
    merged = enqueue_review(db, _job_payload(1, "merged"))         # does not supersede anything
    status = {j.id: j.status for j in db.query(ReviewJob).all()}
    assert status[first.id] == "superseded"
    assert status[other_pr.id] == "queued"
    assert status[running.id] == "running"
    assert status[newest.id] == "queued" and status[merged.id] == "queued"


@pytest.fixture
def service(db_factory, monkeypatch):
    calls = {"run": 0, "post": []}

    def fake_run(payload):
        calls["run"] += 1
        return {"final_summary": "S", "final_findings": [], "inline_comments": []}

    def fake_post(payload, summary, inline, summary_key="review"):
        calls["post"].append(summary_key)
        return False

    monkeypatch.setattr(rs, "SessionLocal", db_factory)
    monkeypatch.setattr(rs, "run_pr_review", fake_run)
    monkeypatch.setattr(rs, "post_pr_review", fake_post)
    monkeypatch.setattr(rs, "get_head_sha", lambda payload: payload["pull_request"]["head"]["sha"])
    calls["db"] = db_factory
    return calls


def test_same_commit_is_reviewed_once(service):
    p = _job_payload(1, "synchronize")
    rs.process_pr_review(p)
    rs.process_pr_review(p)                       # webhook redelivery
    rs.process_pr_review(_job_payload(1, "reopened"))   # reopened, no new commits
    assert service["run"] == 1 and service["post"] == ["review"]


def test_new_commit_is_reviewed_again(service):
    rs.process_pr_review(_job_payload(1, "synchronize", sha="aaa1111"))
    rs.process_pr_review(_job_payload(1, "synchronize", sha="bbb2222"))
    assert service["run"] == 2


def test_post_merge_review_runs_once_on_same_commit(service):
    rs.process_pr_review(_job_payload(1, "synchronize"))
    rs.process_pr_review(_job_payload(1, "merged"))
    rs.process_pr_review(_job_payload(1, "merged"))
    assert service["run"] == 2 and service["post"] == ["review", "merged"]


def test_stale_result_is_not_posted(service, monkeypatch):
    monkeypatch.setattr(rs, "get_head_sha", lambda payload: "newer999")   # author pushed during the run
    rs.process_pr_review(_job_payload(1, "synchronize", sha="older111"))
    assert service["run"] == 1 and service["post"] == []
    db = service["db"]()
    assert db.query(PRReview).count() == 0
