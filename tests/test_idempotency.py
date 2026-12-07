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


def test_missing_github_app_config_raises_instead_of_silently_skipping(monkeypatch):
    monkeypatch.delenv("GITHUB_APP_ID", raising=False)
    monkeypatch.delenv("GITHUB_PRIVATE_KEY", raising=False)
    monkeypatch.setenv("GITHUB_PRIVATE_KEY_PATH", "does-not-exist.pem")
    with pytest.raises(RuntimeError, match="not configured"):
        gi.fetch_pr_files(PAYLOAD)
    with pytest.raises(RuntimeError, match="not configured"):
        gi.post_pr_review(PAYLOAD, "S", [])


def test_inline_failure_falls_back_to_summary_only(pr, monkeypatch):
    from github import GithubException

    def boom(**kw):
        raise GithubException(422, {"message": "bad line"}, None)

    monkeypatch.setattr(pr, "create_review", boom)
    assert gi.post_pr_review(PAYLOAD, "S", [C("a" * 12)]) is False
    assert len(pr.issue_comments) == 1


def test_inline_422_retries_individually_and_keeps_valid_comments(pr, monkeypatch):
    from github import GithubException

    real_create = pr.create_review

    def partial_fail(commit, event, comments, body):
        if any(c["line"] == 99 for c in comments):
            raise GithubException(422, {"message": "line 99 not in diff"}, None)
        return real_create(commit=commit, event=event, comments=comments, body=body)

    monkeypatch.setattr(pr, "create_review", partial_fail)
    items = [C("a" * 12, line=3), C("b" * 12, line=99), C("c" * 12, line=5)]
    assert gi.post_pr_review(PAYLOAD, "S", items) is True
    posted_lines = [c["line"] for rev in pr.reviews for c in rev["comments"]]
    assert posted_lines == [3, 5]
    assert len(pr.issue_comments) == 1


def test_inline_non_422_does_not_retry_individually(pr, monkeypatch):
    from github import GithubException

    calls = {"n": 0}

    def server_err(**kw):
        calls["n"] += 1
        raise GithubException(500, {"message": "boom"}, None)

    monkeypatch.setattr(pr, "create_review", server_err)
    assert gi.post_pr_review(PAYLOAD, "S", [C("a" * 12, line=3), C("b" * 12, line=5)]) is False
    assert calls["n"] == 1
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


def test_fingerprint_distinguishes_repeated_identical_lines():
    v1 = {"content": "def f(a):\n    if not a:\n        return None\ndef g(b):\n    if not b:\n        return None\n"}
    fp1 = _fingerprint("a.py", 3, v1)
    fp2 = _fingerprint("a.py", 6, v1)
    assert fp1 != fp2
    # Shifting both down preserves each occurrence's fingerprint
    v2 = {"content": "# header\n\n" + v1["content"]}
    assert _fingerprint("a.py", 5, v2) == fp1
    assert _fingerprint("a.py", 8, v2) == fp2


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


def test_job_queue_claim_retry_and_stale_recovery(db_factory):
    from datetime import timedelta
    from app.job_queue import claim_next_job, mark_done, mark_failed, recover_stale_jobs, _now

    db = db_factory()
    j1 = enqueue_review(db, _job_payload(10, "opened"))
    j2 = enqueue_review(db, _job_payload(11, "opened"))

    claimed = claim_next_job(db)
    assert claimed.id == j1.id and claimed.status == "running" and claimed.attempts == 1

    # Fail once -> re-queued (attempts=1 < MAX_ATTEMPTS=3)
    mark_failed(db, j1.id, "temporary error")
    db.refresh(j1)
    assert j1.status == "queued" and j1.last_error == "temporary error"

    # Simulate stale running job exceeding timeout
    j2.status = "running"
    j2.attempts = 3
    j2.locked_at = _now() - timedelta(seconds=2000)
    db.commit()
    recovered = recover_stale_jobs(db)
    db.refresh(j2)
    assert recovered == 1 and j2.status == "failed"

    # Mark done
    claimed_again = claim_next_job(db)
    assert claimed_again.id == j1.id
    mark_done(db, j1.id)
    db.refresh(j1)
    assert j1.status == "done" and j1.finished_at is not None


def test_job_queue_exponential_retry_backoff(db_factory, monkeypatch):
    from datetime import timedelta
    from app.job_queue import claim_next_job, mark_failed, _now

    monkeypatch.setenv("JOB_RETRY_BACKOFF_SECONDS", "30")
    db = db_factory()
    job = enqueue_review(db, _job_payload(12, "opened"))
    claimed = claim_next_job(db)
    assert claimed.id == job.id

    mark_failed(db, job.id, "rate limit")
    db.refresh(job)
    assert job.status == "queued" and job.run_after is not None
    assert claim_next_job(db) is None  # not eligible until run_after expires

    job.run_after = _now() - timedelta(seconds=1)
    db.commit()
    assert claim_next_job(db).id == job.id


def test_heartbeat_keeps_long_job_from_being_recovered(db_factory):
    from datetime import timedelta
    from app.job_queue import claim_next_job, heartbeat, recover_stale_jobs, _now

    db = db_factory()
    job = enqueue_review(db, _job_payload(20, "opened"))
    claim_next_job(db)
    job.locked_at = _now() - timedelta(seconds=2000)
    db.commit()
    heartbeat(db, job.id)
    assert recover_stale_jobs(db) == 0
    db.refresh(job)
    assert job.status == "running"


def test_finished_jobs_drop_payload_and_are_purged(db_factory):
    from datetime import timedelta
    from app.job_queue import CLEARED_PAYLOAD, claim_next_job, mark_done, purge_old_jobs, _now

    db = db_factory()
    old = enqueue_review(db, _job_payload(30, "opened"))
    superseded = enqueue_review(db, _job_payload(31, "opened"))
    enqueue_review(db, _job_payload(31, "synchronize"))
    claim_next_job(db)
    mark_done(db, old.id)
    db.refresh(old)
    db.refresh(superseded)
    assert old.payload == CLEARED_PAYLOAD and superseded.payload == CLEARED_PAYLOAD

    old_id, superseded_id = old.id, superseded.id
    old.finished_at = _now() - timedelta(days=60)
    db.commit()
    assert purge_old_jobs(db) == 1
    db.expire_all()
    remaining = {j.id for j in db.query(ReviewJob).all()}
    assert old_id not in remaining and superseded_id in remaining   # recent finished job kept


def test_db_service_filters_and_static_deduplication(db_factory):
    from app.db_service import get_recent_jobs, get_recent_reviews, save_pr_review, save_static_results
    from app.models import StaticAnalysisResult

    db = db_factory()
    save_pr_review(db, "org/alpha", 1, "opened", summary_report="ok", status="posted")
    save_pr_review(db, "org/beta", 2, "opened", summary_report="err", status="failed_to_post")

    assert len(get_recent_reviews(db, repo="alpha")) == 1
    assert len(get_recent_reviews(db, status="failed_to_post")) == 1

    enqueue_review(db, _job_payload(1, "opened"))
    assert len(get_recent_jobs(db, repo="o/r")) == 1
    assert len(get_recent_jobs(db, repo="nonexistent")) == 0

    # Retrying static analysis on same commit replaces rows instead of duplicating
    save_static_results(db, "org/alpha", 1, "sha1", {"ruff": "out1", "semgrep": "out1"})
    save_static_results(db, "org/alpha", 1, "sha1", {"ruff": "out2", "semgrep": "out2"})
    rows = db.query(StaticAnalysisResult).filter_by(repo_name="org/alpha", commit_sha="sha1").all()
    assert len(rows) == 2
    assert {r.output for r in rows} == {"out2"}


def test_resolve_related_python_and_js():
    from app.agents.context import resolve_related

    tree = {"app/db.py", "app/utils/helpers.py", "web/lib/api.js", "web/app.js"}
    py_rel = resolve_related("app/main.py", "from app.db import x\nfrom .utils import helpers\n", tree)
    assert py_rel == {"app/db.py", "app/utils/helpers.py"}

    js_rel = resolve_related("web/app.js", "import api from './lib/api'\n", tree)
    assert js_rel == {"web/lib/api.js"}


def test_review_and_finding_telemetry_persisted(db_factory, monkeypatch):
    from app.models import ReviewFinding

    def fake_run(payload):
        return {
            "final_summary": "Summary",
            "final_findings": [
                {
                    "file": "app/main.py",
                    "line": 10,
                    "severity": "high",
                    "category": "security",
                    "agent": "security",
                    "agents": ["security", "bug_logic"],
                    "confidence": 0.92,
                    "message": "Hardcoded secret",
                    "suggestion": "Use env var",
                    "tool_ref": "semgrep hardcoded-secret",
                    "resolution_note": "also reported by bug_logic; needs human review",
                    "needs_human_review": True,
                    "inline_line": 10,
                }
            ],
            "inline_comments": [{"path": "app/main.py", "line": 10, "body": "x", "fingerprint": "abc"}],
            "elapsed_seconds": 14.5,
            "usage": {"llm_calls": 4, "input_tokens": 5200, "output_tokens": 1100},
        }

    monkeypatch.setattr(rs, "SessionLocal", db_factory)
    monkeypatch.setattr(rs, "run_pr_review", fake_run)
    monkeypatch.setattr(rs, "post_pr_review", lambda *a, **kw: True)
    monkeypatch.setattr(rs, "get_head_sha", lambda payload: payload["pull_request"]["head"]["sha"])

    rs.process_pr_review(_job_payload(5, "opened", sha="telem123"))

    db = db_factory()
    review = db.query(PRReview).filter_by(pr_number=5, commit_sha="telem123").one()
    assert review.elapsed_seconds == 14.5
    assert review.llm_calls == 4
    assert review.input_tokens == 5200
    assert review.output_tokens == 1100

    finding = db.query(ReviewFinding).filter_by(review_id=review.id).one()
    assert finding.confidence == 0.92
    assert finding.needs_human_review is True
    assert finding.posted_inline is True
    assert finding.agent == "security, bug_logic"


def test_pr_code_context_and_static_cache_persisted_and_reused(db_factory, monkeypatch):
    import app.agents.orchestrator as orch
    from app.db_service import get_pr_code, get_static_results, save_pr_code, save_static_results

    db = db_factory()
    files = [{"filename": "app/main.py", "status": "modified", "patch": "@@ -1 +1 @@\n+x = 1", "content": "x = 1\n"}]
    related = [{"filename": "requirements.txt", "content": "requests==2.32.0\n"}]
    save_pr_code(db, "o/r", 7, "sha777", files, related_files=related)
    save_static_results(db, "o/r", 7, "sha777", {name: "No issues" for name in orch.TOOLS})

    cached_files, cached_rel = get_pr_code(db, "o/r", 7, "sha777")
    assert len(cached_files) == 1 and cached_files[0]["filename"] == "app/main.py"
    assert len(cached_rel) == 1 and cached_rel[0]["filename"] == "requirements.txt"
    assert get_static_results(db, "o/r", 7, "sha777")["ruff"] == "No issues"

    # fetch_code_node and static_analysis_node reuse Postgres cache without calling GitHub or tools
    monkeypatch.setattr(orch, "SessionLocal", db_factory)
    monkeypatch.setattr(orch, "fetch_pr_files", lambda p: (_ for _ in ()).throw(AssertionError("should use DB cache")))
    payload = {"repository": {"full_name": "o/r"}, "pull_request": {"number": 7, "head": {"sha": "sha777"}}}
    fetched = orch.fetch_code_node({"payload": payload, "repo_config": {}})
    assert len(fetched["files"]) == 1
    assert len(fetched["related_files"]) == 1
    assert "requirements.txt" in fetched["related_context"]

    static_out = orch.static_analysis_node({"payload": payload, "files": fetched["files"]})
    assert static_out["static_results"]["ruff"] == "No issues"


def test_cached_retry_does_not_flag_literal_redacted_marker(db_factory, monkeypatch):
    import app.agents.orchestrator as orch
    from app.db_service import save_pr_code

    raw_files = [
        {
            "filename": "tests/test_mask.py",
            "status": "added",
            "patch": '@@ -0,0 +1,2 @@\n+def test_mask():\n+    assert "[REDACTED]" in out\n',
            "content": 'def test_mask():\n    assert "[REDACTED]" in out\n',
        },
        {
            "filename": "app/cfg.py",
            "status": "added",
            "patch": "@@ -0,0 +1,2 @@\n+x = 1\n+api_key = 'sk-proj-abc123defghijklmnopqrstuvwxyz'\n",
            "content": "x = 1\napi_key = 'sk-proj-abc123defghijklmnopqrstuvwxyz'\n",
        },
    ]
    orch._redact_files(raw_files)
    assert raw_files[0]["redacted_lines"] == []
    assert raw_files[1]["redacted_lines"] == [2]

    db = db_factory()
    save_pr_code(db, "o/r", 9, "sha999", raw_files)

    monkeypatch.setattr(orch, "SessionLocal", db_factory)
    monkeypatch.setattr(orch, "TOOLS", {"semgrep": lambda d: "No Semgrep issues found."})
    payload = {"repository": {"full_name": "o/r"}, "pull_request": {"number": 9, "head": {"sha": "sha999"}}}

    fetched = orch.fetch_code_node({"payload": payload, "repo_config": {}})
    by_name = {f["filename"]: f for f in fetched["files"]}
    assert by_name["tests/test_mask.py"]["redacted_lines"] == []
    assert by_name["app/cfg.py"]["redacted_lines"] == [2]

    static_out = orch.static_analysis_node({"payload": payload, "files": fetched["files"]})
    semgrep_out = static_out["static_results"]["semgrep"]
    assert "app/cfg.py:2: [ERROR] hardcoded-secret" in semgrep_out
    assert "tests/test_mask.py" not in semgrep_out


def test_github_review_session_reuses_repo_and_pr_except_fresh_head(monkeypatch):
    counts = {"repo": 0, "pr": 0}

    class FakePull:
        def __init__(self, sha):
            self.head = type("H", (), {"sha": sha})()

    class FakeGhRepo:
        def get_pull(self, num):
            counts["pr"] += 1
            return FakePull(f"sha{counts['pr']}")

    class FakeGh:
        def get_repo(self, name):
            counts["repo"] += 1
            return FakeGhRepo()

    monkeypatch.setattr(gi, "_get_github_client", lambda payload: FakeGh())
    payload = {"installation": {"id": 1}, "repository": {"full_name": "o/r"}, "pull_request": {"number": 7}}
    with gi.github_review_session():
        r1, p1 = gi._get_repo_and_pr(payload)
        r2, p2 = gi._get_repo_and_pr(payload)
        assert r1 is r2 and p1 is p2
        assert counts == {"repo": 1, "pr": 1}
        assert gi.get_head_sha(payload) == "sha2"
        assert counts == {"repo": 1, "pr": 2}


def test_count_findings_group_by_and_purge_old_snapshots(db_factory):
    from datetime import timedelta
    from app.db_service import count_findings_by_review, purge_old_snapshots, save_findings, save_pr_code, save_pr_review, save_static_results
    from app.job_queue import _now
    from app.models import PRFile, StaticAnalysisResult

    db = db_factory()
    r1 = save_pr_review(db, "o/r", 1, "opened", summary_report="s1")
    r2 = save_pr_review(db, "o/r", 2, "opened", summary_report="s2")
    save_findings(db, r1.id, [
        {"file": "a.py", "line": 1, "severity": "high", "message": "m1"},
        {"file": "a.py", "line": 2, "severity": "high", "message": "m2"},
        {"file": "a.py", "line": 3, "severity": "low", "message": "m3"},
    ])
    save_findings(db, r2.id, [{"file": "b.py", "line": 1, "severity": "critical", "message": "m4"}])
    assert count_findings_by_review(db, [r1.id, r2.id]) == {
        r1.id: {"high": 2, "low": 1},
        r2.id: {"critical": 1},
    }

    save_pr_code(db, "o/r", 1, "oldsha", [{"filename": "a.py", "status": "added", "patch": None, "content": "x"}])
    save_pr_code(db, "o/r", 2, "newsha", [{"filename": "b.py", "status": "added", "patch": None, "content": "y"}])
    save_static_results(db, "o/r", 1, "oldsha", {"ruff": "ok"})
    save_static_results(db, "o/r", 2, "newsha", {"ruff": "ok"})

    old_ts = _now() - timedelta(days=45)
    db.query(PRFile).filter_by(commit_sha="oldsha").update({"created_at": old_ts})
    db.query(StaticAnalysisResult).filter_by(commit_sha="oldsha").update({"created_at": old_ts})
    db.commit()

    df, ds = purge_old_snapshots(db, retention_days=30)
    assert (df, ds) == (1, 1)
    assert db.query(PRFile).count() == 1
    assert db.query(StaticAnalysisResult).count() == 1


def test_enqueue_review_deduplicates_by_delivery_id(db_factory):
    db = db_factory()
    j1 = enqueue_review(db, _job_payload(40, "opened"), delivery_id="uuid-aaa")
    j2 = enqueue_review(db, _job_payload(40, "opened"), delivery_id="uuid-aaa")
    assert j1.id == j2.id
    assert db.query(ReviewJob).count() == 1
    assert j1.status == "queued"  # duplicate did NOT supersede itself


def test_post_check_run_gates_on_severity_and_handles_403(monkeypatch):
    from github import GithubException

    created = []

    class FakeCheckRepo:
        full_name = "o/r"

        def create_check_run(self, **kw):
            created.append(kw)

    monkeypatch.setattr(gi, "_get_repo_and_pr", lambda p: (FakeCheckRepo(), None))
    monkeypatch.setenv("ENABLE_CHECK_RUNS", "true")

    c1 = gi.post_check_run(PAYLOAD, [{"file": "a.py", "line": 3, "severity": "high", "message": "bug"}], "S", fail_on="high")
    assert c1 == "failure" and created[-1]["conclusion"] == "failure"
    assert created[-1]["output"]["annotations"][0]["annotation_level"] == "failure"

    c2 = gi.post_check_run(PAYLOAD, [{"file": "a.py", "line": 3, "severity": "medium", "message": "warn"}], "S", fail_on="high")
    assert c2 == "success" and created[-1]["conclusion"] == "success"

    c3 = gi.post_check_run(PAYLOAD, [], "S", skipped=True)
    assert c3 == "neutral"

    class ForbiddenRepo:
        full_name = "o/r"

        def create_check_run(self, **kw):
            raise GithubException(403, {"message": "Resource not accessible by integration"}, None)

    monkeypatch.setattr(gi, "_get_repo_and_pr", lambda p: (ForbiddenRepo(), None))
    assert gi.post_check_run(PAYLOAD, [], "S") is None





