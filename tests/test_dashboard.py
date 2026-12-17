"""Unit tests for the /dashboard HTML endpoints (no real database).

Tests:
  * Dashboard list page renders correctly with reviews.
  * Dashboard list page handles empty state.
  * Dashboard detail page renders review with findings.
  * Dashboard detail page returns 404 for missing reviews.
  * Severity pills render correctly.
"""
import pytest
from unittest.mock import MagicMock, patch
from datetime import datetime, timezone
from fastapi.testclient import TestClient


# ---- fakes ------------------------------------------------------------------

class FakePullRequest:
    def __init__(self, title="Test PR", pr_url="https://github.com/test/repo/pull/1", installation_id=None):
        self.title = title
        self.pr_url = pr_url
        self.installation_id = installation_id


class FakeReview:
    def __init__(self, id, repo_name, pr_number, action="opened", status="posted",
                 commit_sha="abc1234", summary_report="All good.",
                 elapsed_seconds=12.4, llm_calls=4, input_tokens=4200, output_tokens=800,
                 has_merge_conflict=None, conflict_analysis=None, installation_id=42):
        self.id = id
        self.repo_name = repo_name
        self.pr_number = pr_number
        self.action = action
        self.status = status
        self.commit_sha = commit_sha
        self.summary_report = summary_report
        self.elapsed_seconds = elapsed_seconds
        self.llm_calls = llm_calls
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.has_merge_conflict = has_merge_conflict
        self.conflict_analysis = conflict_analysis
        self.created_at = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)
        self.pull_request = FakePullRequest(installation_id=installation_id)


class FakeFinding:
    def __init__(self, id, severity, file, line, category, agent, message,
                 suggestion=None, tool_ref=None, resolution_note=None, posted_inline=False,
                 confidence=0.85, needs_human_review=False):
        self.id = id
        self.severity = severity
        self.file = file
        self.line = line
        self.category = category
        self.agent = agent
        self.message = message
        self.suggestion = suggestion
        self.tool_ref = tool_ref
        self.resolution_note = resolution_note
        self.posted_inline = posted_inline
        self.confidence = confidence
        self.needs_human_review = needs_human_review


SAMPLE_REVIEWS = [
    FakeReview(1, "org/repo-a", 10, "opened", "posted"),
    FakeReview(2, "org/repo-a", 11, "synchronize", "posted"),
    FakeReview(3, "org/repo-b", 5, "merged", "posted",
               summary_report="Post-merge review\n\nNo critical issues."),
]

SAMPLE_FINDINGS = [
    FakeFinding(1, "critical", "src/app.py", 22, "security", "security",
                "SQL injection via string format", suggestion="Use parameterized queries",
                tool_ref="semgrep sql-injection", posted_inline=True),
    FakeFinding(2, "high", "src/app.py", 35, "bug", "bug_logic",
                "Division by zero when input is empty"),
    FakeFinding(3, "medium", "src/utils.py", 10, "quality", "code_quality",
                "Variable 'x' should have a more descriptive name",
                resolution_note="also reported by bug_logic"),
    FakeFinding(4, "low", "README.md", None, "quality", "code_quality",
                "Typo in documentation"),
]

SAMPLE_COUNTS = {
    1: {"critical": 1, "high": 1},
    2: {"medium": 2},
    3: {},
}


# ---- fixtures ---------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    """TestClient with mocked database queries."""
    # Patch the db_service functions used by the dashboard
    monkeypatch.setattr("app.dashboard.get_recent_reviews",
                        lambda db, limit=50, repo=None, status=None: SAMPLE_REVIEWS)
    monkeypatch.setattr("app.dashboard.get_recent_jobs",
                        lambda db, limit=10, repo=None: [])
    monkeypatch.setattr("app.dashboard.count_findings_by_review",
                        lambda db, ids: {k: v for k, v in SAMPLE_COUNTS.items() if k in ids})
    monkeypatch.setattr("app.dashboard.get_review", lambda db, rid: next(
        (r for r in SAMPLE_REVIEWS if r.id == rid), None))
    monkeypatch.setattr("app.dashboard.get_findings_for_review",
                        lambda db, rid: SAMPLE_FINDINGS if rid == 1 else [])

    # Override FastAPI get_db dependency to yield a fake session (never touch a real DB)
    def fake_get_db():
        yield MagicMock()

    from app.database import get_db
    from app.main import app
    monkeypatch.setattr("app.dashboard.get_db", fake_get_db)
    monkeypatch.setenv("INLINE_WORKER", "false")
    monkeypatch.setattr("app.main.SessionLocal", None)
    monkeypatch.setattr("app.database.SessionLocal", None)
    monkeypatch.setitem(app.dependency_overrides, get_db, fake_get_db)
    return TestClient(app, headers={"Authorization": "Bearer test-dashboard-token"})


# ---- tests ------------------------------------------------------------------

class TestDashboardList:
    """Tests the /dashboard listing page."""

    def test_dashboard_renders_html(self, client):
        resp = client.get("/dashboard")
        assert resp.status_code == 200
        assert "text/html" in resp.headers["content-type"]

    def test_dashboard_contains_reviews(self, client):
        resp = client.get("/dashboard")
        html = resp.text
        assert "org/repo-a" in html
        assert "PR #10" in html
        assert "PR #11" in html
        assert "org/repo-b" in html
        assert "PR #5" in html

    def test_dashboard_shows_severity_pills(self, client):
        resp = client.get("/dashboard")
        html = resp.text
        assert "critical" in html
        assert "medium" in html

    def test_dashboard_shows_status_pills(self, client):
        resp = client.get("/dashboard")
        html = resp.text
        assert "posted" in html

    def test_dashboard_shows_dates(self, client):
        resp = client.get("/dashboard")
        html = resp.text
        assert "2026-10-22" in html

    def test_dashboard_has_links_to_detail(self, client):
        resp = client.get("/dashboard")
        html = resp.text
        assert "/dashboard/review/1" in html
        assert "/dashboard/review/2" in html

    def test_dashboard_empty_state(self, client, monkeypatch):
        monkeypatch.setattr("app.dashboard.get_recent_reviews", lambda db, limit=50: [])
        monkeypatch.setattr("app.dashboard.count_findings_by_review", lambda db, ids: {})
        resp = client.get("/dashboard")
        assert resp.status_code == 200
        assert "No reviews yet" in resp.text

    def test_dashboard_uses_clipout_theme_and_kpi_strip(self, client):
        resp = client.get("/dashboard")
        assert resp.status_code == 200
        html = resp.text
        assert "data-theme='light'" in html
        assert "#f8f9fc" in html
        assert "#1062d4" in html
        assert "#0c0d12" in html
        assert "#eef4ff" in html
        assert "id='theme-toggle'" in html
        assert "Total Findings" in html
        assert "Merge Conflicts" in html
        assert "Avg Latency" in html
        assert "12.4s" in html

    def test_dashboard_filter_chips_and_reset_link(self, client):
        unfiltered = client.get("/dashboard").text
        assert "Reset</a>" not in unfiltered

        filtered = client.get("/dashboard?repo=org/repo-a&status=posted").text
        assert "repo: org/repo-a" in filtered
        assert "status: posted" in filtered
        assert "Reset</a>" in filtered

    def test_dashboard_escapes_html_in_repo_and_job_errors(self, client, monkeypatch):
        class FakeJob:
            id = 9
            repo_name = "org/<script>alert(1)</script>"
            pr_number = 4
            action = "opened"
            status = "failed"
            attempts = 2
            last_error = "<img src=x onerror=alert(1)>"

        evil_review = FakeReview(44, "org/<script>alert(1)</script>", 4, "opened", "posted")
        monkeypatch.setattr("app.dashboard.get_recent_reviews", lambda db, limit=50, repo=None, status=None: [evil_review])
        monkeypatch.setattr("app.dashboard.get_recent_jobs", lambda db, limit=10, repo=None: [FakeJob()])
        resp = client.get("/dashboard")
        assert resp.status_code == 200
        assert "<script>alert(1)</script>" not in resp.text
        assert "<img src=x onerror=alert(1)>" not in resp.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in resp.text


class TestDashboardDetail:
    """Tests the /dashboard/review/{id} detail page."""

    def test_detail_renders_review(self, client):
        resp = client.get("/dashboard/review/1")
        assert resp.status_code == 200
        html = resp.text
        assert "org/repo-a" in html
        assert "PR #10" in html

    def test_detail_shows_findings(self, client):
        resp = client.get("/dashboard/review/1")
        html = resp.text
        assert "SQL injection via string format" in html
        assert "Division by zero" in html
        assert "Variable" in html

    def test_detail_shows_severity_icons(self, client):
        resp = client.get("/dashboard/review/1")
        html = resp.text
        assert "critical" in html
        assert "high" in html
        assert "medium" in html

    def test_detail_shows_suggestions(self, client):
        resp = client.get("/dashboard/review/1")
        html = resp.text
        assert "Use parameterized queries" in html

    def test_detail_shows_tool_ref(self, client):
        resp = client.get("/dashboard/review/1")
        html = resp.text
        assert "semgrep sql-injection" in html

    def test_detail_shows_resolution_note(self, client):
        resp = client.get("/dashboard/review/1")
        html = resp.text
        assert "also reported by bug_logic" in html

    def test_detail_shows_inline_indicator(self, client):
        resp = client.get("/dashboard/review/1")
        html = resp.text
        assert "class='inline-tag'" in html
        assert "<span>Inline</span>" in html
        assert "Posted as an inline GitHub PR comment" in html

    def test_detail_shows_summary_report(self, client):
        resp = client.get("/dashboard/review/1")
        html = resp.text
        assert "All good." in html

    def test_detail_shows_commit_sha(self, client):
        resp = client.get("/dashboard/review/1")
        html = resp.text
        assert "abc1234" in html

    def test_detail_shows_github_link(self, client):
        resp = client.get("/dashboard/review/1")
        html = resp.text
        assert "open on GitHub" in html
        assert "noopener noreferrer" in html

    @pytest.mark.parametrize("bad_url", [
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "http://github.com/test/repo/pull/1",
        "//evil.example/pull/1",
        "https://",
        "https://github.com/a\njavascript:alert(1)",
    ])
    def test_detail_drops_unsafe_pr_url_schemes(self, client, monkeypatch, bad_url):
        bad_review = FakeReview(99, "org/repo-a", 1, "opened", "posted")
        bad_review.pull_request = FakePullRequest(pr_url=bad_url)
        monkeypatch.setattr("app.dashboard.get_review", lambda db, rid: bad_review if rid == 99 else None)
        resp = client.get("/dashboard/review/99")
        assert resp.status_code == 200
        assert "open on GitHub" not in resp.text
        assert "javascript:" not in resp.text.lower()

    def test_detail_shows_back_link(self, client):
        resp = client.get("/dashboard/review/1")
        html = resp.text
        assert "/dashboard" in html
        assert "All reviews" in html

    def test_detail_shows_telemetry_and_confidence(self, client):
        resp = client.get("/dashboard/review/1")
        html = resp.text
        assert "12.4s" in html
        assert "4,200 in / 800 out" in html
        assert "confidence: 0.85" in html

    def test_detail_empty_findings(self, client):
        resp = client.get("/dashboard/review/2")
        assert resp.status_code == 200
        assert "No findings stored" in resp.text

    def test_detail_404_missing_review(self, client):
        resp = client.get("/dashboard/review/999")
        assert resp.status_code == 404

    def test_detail_shows_stored_pr_and_context_files_and_snippets(self, client, monkeypatch):
        class FakePRFile:
            def __init__(self, filename, status, patch, content):
                self.filename = filename
                self.status = status
                self.patch = patch
                self.content = content

        monkeypatch.setattr("app.dashboard.get_pr_files_for_review", lambda db, repo, pr, sha=None: [
            FakePRFile("src/app.py", "modified", "@@ -20,3 +20,3 @@\n+cursor.execute(f'SELECT {uid}')",
                       "\n".join(f"line {i}" for i in range(1, 30))),
            FakePRFile("requirements.txt", "context", None, "flask==3.0.0\n"),
        ])
        resp = client.get("/dashboard/review/1")
        assert resp.status_code == 200
        html = resp.text
        assert "Stored PR &amp; Context Files" in html
        assert "requirements.txt" in html
        assert "context" in html
        assert "  22 | line 22" in html
        assert "snip-hl" in html

    def test_detail_renders_severity_filter_tabs_and_copy_summary(self, client):
        resp = client.get("/dashboard/review/1")
        assert resp.status_code == 200
        html = resp.text
        assert "data-sev='all'" in html
        assert "data-sev='critical'" in html
        assert "data-sev='high'" in html
        assert "id='copy-summary-btn'" in html
        assert "id='summary-text'" in html



class TestDashboardAuth:
    """Dashboard and /reviews require DASHBOARD_TOKEN."""

    @pytest.mark.parametrize("path", ["/dashboard", "/dashboard/review/1", "/reviews"])
    def test_rejects_missing_token(self, client, path):
        client.headers.pop("Authorization")
        resp = client.get(path)
        assert resp.status_code == 401
        assert "Basic" in resp.headers["www-authenticate"]

    def test_rejects_wrong_token(self, client):
        resp = client.get("/dashboard", headers={"Authorization": "Bearer nope"})
        assert resp.status_code == 401

    def test_accepts_basic_auth_password(self, client):
        client.headers.pop("Authorization")
        resp = client.get("/dashboard", auth=("anyone", "test-dashboard-token"))
        assert resp.status_code == 200

    def test_closed_when_token_unset(self, client, monkeypatch):
        monkeypatch.delenv("DASHBOARD_TOKEN")
        resp = client.get("/dashboard")
        assert resp.status_code == 503


class TestSeverityPills:
    """Tests the severity pill rendering helper."""

    def test_sev_pills_with_counts(self):
        from app.dashboard import _sev_pills
        result = _sev_pills({"critical": 2, "low": 1})
        assert "critical" in result
        assert "low" in result
        assert "2 critical" in result
        assert "1 low" in result

    def test_sev_pills_empty(self):
        from app.dashboard import _sev_pills
        result = _sev_pills({})
        assert "no findings" in result

    def test_sev_pills_order(self):
        from app.dashboard import _sev_pills
        result = _sev_pills({"low": 1, "critical": 1, "medium": 2})
        crit_pos = result.index("critical")
        med_pos = result.index("medium")
        low_pos = result.index("low")
        assert crit_pos < med_pos < low_pos


# ---- merge conflict dashboard & resolve actions -----------------------------

SAMPLE_CONFLICT_JSON = """[
  {
    "filename": "src/pricing.py",
    "conflict_type": "content",
    "hunk_count": 1,
    "file_summary": "Both branches updated tax calculation.",
    "has_redacted_secret": false,
    "syntax_error": null,
    "resolution_error": null,
    "needs_human_review": false,
    "safe_to_commit": true,
    "hunks": [
      {
        "hunk_index": 0,
        "conflict_type": "content",
        "ours_start_line": 10,
        "ours_end_line": 12,
        "theirs_start_line": 10,
        "theirs_end_line": 11,
        "ours_label": "feat/tax",
        "theirs_label": "main",
        "ours_code": "tax = subtotal * 0.08",
        "theirs_code": "tax = subtotal * rate"
      }
    ],
    "resolutions": [
      {
        "hunk_index": 0,
        "strategy": "combine",
        "confidence": 0.91,
        "needs_human_review": false,
        "explanation": "Use configurable rate with 0.08 default.",
        "resolved_code": "tax = subtotal * (rate or 0.08)"
      }
    ]
  }
]"""


class FakeResolution:
    def __init__(self, id, status="pr_created", source="dashboard", mode="helper",
                 branch="pragent/resolve-pr-10", commit_sha="deadbeef1234",
                 resolution_pr_url="https://github.com/org/repo-a/pull/99",
                 message=None, conflict_analysis=None):
        self.id = id
        self.status = status
        self.source = source
        self.mode = mode
        self.branch = branch
        self.commit_sha = commit_sha
        self.resolution_pr_url = resolution_pr_url
        self.message = message
        self.conflict_analysis = conflict_analysis
        self.created_at = datetime(2026, 10, 22, 13, 0, tzinfo=timezone.utc)


class TestDashboardConflicts:
    """Tests conflict badge, filter, detail rendering, and Resolve POST endpoint."""

    def test_list_shows_conflict_badge_and_filters_conflicts(self, client, monkeypatch):
        reviews = [
            FakeReview(1, "org/repo-a", 10, "opened", "posted",
                       has_merge_conflict=True, conflict_analysis=SAMPLE_CONFLICT_JSON),
            FakeReview(2, "org/repo-a", 11, "synchronize", "posted", has_merge_conflict=False),
        ]
        monkeypatch.setattr("app.dashboard.get_recent_reviews",
                            lambda db, limit=50, repo=None, status=None, conflicts_only=False: reviews)
        resp = client.get("/dashboard")
        assert resp.status_code == 200
        assert "1 conflict file" in resp.text
        assert "PR #10" in resp.text and "PR #11" in resp.text

        filtered = client.get("/dashboard?conflicts=1")
        assert filtered.status_code == 200
        assert "PR #10" in filtered.text
        assert "PR #11" not in filtered.text

    def test_detail_renders_conflicts_hunks_ai_suggestions_and_safe_actions(self, client, monkeypatch):
        rev = FakeReview(10, "org/repo-a", 10, "opened", "posted",
                         has_merge_conflict=True, conflict_analysis=SAMPLE_CONFLICT_JSON)
        monkeypatch.setattr("app.dashboard.get_review", lambda db, rid: rev if rid == 10 else None)
        monkeypatch.setattr("app.dashboard.get_conflict_resolutions", lambda db, repo, pr, limit=10: [
            FakeResolution(7, status="pr_created", resolution_pr_url="https://github.com/org/repo-a/pull/99"),
            FakeResolution(6, status="pr_created", resolution_pr_url="javascript:alert(1)"),
        ])
        resp = client.get("/dashboard/review/10")
        assert resp.status_code == 200
        body = resp.text
        assert "Merge Conflicts" in body
        assert "src/pricing.py" in body
        assert "tax = subtotal * 0.08" in body
        assert "tax = subtotal * rate" in body
        assert "tax = subtotal * (rate or 0.08)" in body
        assert "Use configurable rate with 0.08 default." in body
        assert "Analyze conflicts (dry-run)" in body
        assert "Resolve via Helper PR" in body
        assert "value='pr'" not in body
        assert "https://github.com/org/repo-a/pull/99" in body
        assert "javascript:alert(1)" not in body

    def test_detail_hides_resolve_buttons_when_merged_or_job_active(self, client, monkeypatch):
        # Merged PR -> no resolve buttons
        resp_merged = client.get("/dashboard/review/3")
        assert resp_merged.status_code == 200
        assert "Resolve via Helper PR" not in resp_merged.text

        # Active job -> shows job status instead of buttons
        class FakeJob:
            id = 55
            status = "running"

        monkeypatch.setattr("app.dashboard.get_active_resolve_job", lambda db, repo, pr: FakeJob())
        resp_active = client.get("/dashboard/review/1")
        assert resp_active.status_code == 200
        assert "Resolve job #55 (running)" in resp_active.text
        assert "Resolve via Helper PR" not in resp_active.text

    def test_resolve_post_queues_helper_and_dry_run_jobs(self, client, monkeypatch):
        queued = []

        class FakeJob:
            id = 88

        def fake_enqueue(db, payload, action=None, delivery_id=None):
            queued.append((action, payload))
            return FakeJob()

        monkeypatch.setattr("app.dashboard.enqueue_review", fake_enqueue)
        monkeypatch.setattr("app.dashboard.get_active_resolve_job", lambda db, repo, pr: None)

        r_helper = client.post("/dashboard/review/1/resolve", data={"mode": "helper"}, follow_redirects=False)
        assert r_helper.status_code == 303
        assert r_helper.headers["location"] == "/dashboard/review/1?notice=queued_helper&job_id=88"
        assert queued[0][0] == "resolve_conflicts"
        assert queued[0][1]["command"]["mode"] == "helper"
        assert queued[0][1]["command"]["source"] == "dashboard"
        assert queued[0][1]["installation"]["id"] == 42

        r_dry = client.post("/dashboard/review/1/resolve", data={"mode": "dry_run"}, follow_redirects=False)
        assert r_dry.status_code == 303
        assert r_dry.headers["location"] == "/dashboard/review/1?notice=queued_dry_run&job_id=88"
        assert queued[1][1]["command"]["mode"] == "dry_run"

    @pytest.mark.parametrize("bad_mode", ["pr", "direct", "default", "anything"])
    def test_resolve_post_blocks_direct_push_and_invalid_modes(self, client, bad_mode):
        resp = client.post("/dashboard/review/1/resolve", data={"mode": bad_mode}, follow_redirects=False)
        assert resp.status_code == 400

    def test_resolve_post_blocks_cross_origin_and_requires_auth(self, client):
        r_cors = client.post(
            "/dashboard/review/1/resolve",
            data={"mode": "helper"},
            headers={"Origin": "https://evil.example"},
            follow_redirects=False,
        )
        assert r_cors.status_code == 403

        client.headers.pop("Authorization")
        r_unauth = client.post("/dashboard/review/1/resolve", data={"mode": "helper"}, follow_redirects=False)
        assert r_unauth.status_code == 401

    def test_resolve_post_handles_merged_active_and_missing_installation(self, client, monkeypatch):
        r_merged = client.post("/dashboard/review/3/resolve", data={"mode": "helper"}, follow_redirects=False)
        assert r_merged.status_code == 303
        assert "error=merged" in r_merged.headers["location"]

        class FakeJob:
            id = 77
            status = "queued"

        monkeypatch.setattr("app.dashboard.get_active_resolve_job", lambda db, repo, pr: FakeJob())
        r_dup = client.post("/dashboard/review/1/resolve", data={"mode": "helper"}, follow_redirects=False)
        assert r_dup.status_code == 303
        assert "notice=already_running&job_id=77" in r_dup.headers["location"]

        rev_no_inst = FakeReview(20, "org/repo-a", 20, "opened", "posted", installation_id=None)
        monkeypatch.setattr("app.dashboard.get_review", lambda db, rid: rev_no_inst if rid == 20 else None)
        monkeypatch.setattr("app.dashboard.get_active_resolve_job", lambda db, repo, pr: None)
        monkeypatch.setattr("app.dashboard.get_pr_installation_id", lambda db, repo, pr: None)
        monkeypatch.setattr("app.dashboard.get_installation_id_for_repo", lambda repo: None)
        r_no_inst = client.post("/dashboard/review/20/resolve", data={"mode": "helper"}, follow_redirects=False)
        assert r_no_inst.status_code == 303
        assert "error=no_installation" in r_no_inst.headers["location"]


class TestDashboardConflictPersistence:
    """SQLite DB persistence, secret redaction, and dashboard source in process_conflict_resolution."""

    def _make_db(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from app.database import Base
        import app.models  # noqa: F401
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        return sessionmaker(bind=engine)

    def test_db_stores_conflicts_redacts_secrets_and_filters(self):
        from app.db_service import (
            save_pr_review, get_recent_reviews, get_pr_installation_id,
            save_conflict_resolution, get_conflict_resolutions, parse_conflict_analysis,
        )
        Session = self._make_db()
        db = Session()
        try:
            analysis = [{
                "filename": "cfg.py",
                "conflict_type": "content",
                "hunks": [{"hunk_index": 0, "ours_code": 'API_KEY = "sk-proj-1234567890abcdefghij12345"'}],
                "resolutions": [{"hunk_index": 0, "resolved_code": 'API_KEY = "sk-proj-1234567890abcdefghij12345"'}],
            }]
            r1 = save_pr_review(
                db, "org/repo", 1, "opened", summary_report="s1",
                has_merge_conflict=True, conflict_analysis=analysis, installation_id=9001,
            )
            save_pr_review(db, "org/repo", 2, "opened", summary_report="s2", has_merge_conflict=False)

            assert get_pr_installation_id(db, "org/repo", 1) == 9001
            only_c = get_recent_reviews(db, conflicts_only=True)
            assert [r.id for r in only_c] == [r1.id]

            stored = parse_conflict_analysis(r1.conflict_analysis)
            assert "sk-proj-" not in r1.conflict_analysis
            assert "[REDACTED]" in stored[0]["hunks"][0]["ours_code"]

            save_conflict_resolution(
                db, "org/repo", 1,
                {"status": "pr_created", "branch": "pragent/resolve-pr-1", "resolution_pr_url": "https://github.com/org/repo/pull/9"},
                source="dashboard", requested_by="dashboard", mode="helper", conflict_analysis=analysis,
            )
            res = get_conflict_resolutions(db, "org/repo", 1)
            assert len(res) == 1
            assert res[0].source == "dashboard"
            assert res[0].resolution_pr_url == "https://github.com/org/repo/pull/9"
            assert "sk-proj-" not in (res[0].conflict_analysis or "")
        finally:
            db.close()

    def test_process_conflict_resolution_dashboard_source_rules(self, monkeypatch):
        from contextlib import nullcontext
        from app import review_service as rs
        from app.db_service import get_conflict_resolutions
        from app.repo_config import RepoConfig

        Session = self._make_db()
        monkeypatch.setattr(rs, "SessionLocal", Session)
        monkeypatch.setattr(rs, "github_review_session", nullcontext)
        monkeypatch.setattr(rs, "load_repo_config", lambda p: RepoConfig())
        monkeypatch.setattr(rs, "fetch_pull_request_payload", lambda p: {
            "number": 7, "state": "open", "merged": False,
            "base": {"ref": "main"}, "head": {"ref": "feat", "sha": "abc1234"},
            "user": {"login": "alice"},
        })
        monkeypatch.setattr(rs, "fetch_pr_files", lambda p: [])
        monkeypatch.setattr(rs, "fetch_conflict_context", lambda p, pr_files=None: {
            "candidates": [{
                "filename": "a.py", "ancestor": "x = 1\n", "ours": "x = 2\n", "theirs": "x = 3\n",
            }]
        })
        monkeypatch.setattr(rs, "analyze_and_resolve_conflicts", lambda cfs, **kw: cfs)
        posted = []
        monkeypatch.setattr(rs, "post_pr_comment", lambda p, body: posted.append(body))

        # 1. Dashboard blocks direct push (`mode="pr"`) without touching GitHub
        blocked = rs.process_conflict_resolution({
            "repository": {"full_name": "org/repo"},
            "pull_request": {"number": 7},
            "command": {"name": "resolve", "mode": "pr", "source": "dashboard", "user": "dashboard"},
        })
        assert blocked["status"] == "error"
        assert posted == []

        # 2. Dashboard dry_run succeeds without commenter write check and without spamming PR comments
        dry = rs.process_conflict_resolution({
            "repository": {"full_name": "org/repo"},
            "pull_request": {"number": 7},
            "command": {"name": "resolve", "mode": "dry_run", "source": "dashboard", "user": "dashboard"},
        })
        assert dry["status"] == "dry_run"
        assert posted == []

        db = Session()
        try:
            rows = get_conflict_resolutions(db, "org/repo", 7)
            assert len(rows) == 2
            assert rows[0].status == "dry_run"
            assert "a.py" in (rows[0].conflict_analysis or "")
        finally:
            db.close()


class TestDashboardEnterpriseUI:
    """Tests enterprise UX/UI features: safe Markdown rendering, diff highlighting, KPI breakdown, diagnostics."""

    def test_kpi_shows_full_severity_breakdown_and_queue_filters(self, client, monkeypatch):
        class FakeJob:
            def __init__(self, id, status, last_error=None):
                self.id = id
                self.repo_name = "sudipmajkoti07/Portfolio"
                self.pr_number = 14
                self.action = "synchronize"
                self.status = status
                self.attempts = 3 if status == "failed" else 1
                self.last_error = last_error
                self.created_at = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)

        long_err = "ReviewIncompleteError: every agent failed: bug_logic agent: OpenAIAuthenticationError: invalid key 401"
        monkeypatch.setattr("app.dashboard.get_recent_jobs", lambda db, limit=10, repo=None: [
            FakeJob(1, "done"),
            FakeJob(2, "failed", long_err),
        ])
        resp = client.get("/dashboard")
        assert resp.status_code == 200
        body = resp.text
        # Complete severity breakdown (critical, high, medium) shown in Total Findings KPI
        assert "1 critical · 1 high · 2 medium" in body
        # Queue status tabs and full untruncated error inside expandable diagnostics
        assert "data-job-filter='failed'" in body
        assert "OpenAIAuthenticationError: invalid key 401" in body
        assert "Copy error" in body

    def test_summary_renders_gfm_markdown_safely_and_preserves_raw_toggle(self, client, monkeypatch):
        md_summary = (
            "## PR Review Summary\n\n"
            "> Warning: **Merge conflict detected** with `main`.\n\n"
            "| File | Type | Status |\n"
            "|---|---|---|\n"
            "| `src/app.js` | `content` | Ready |\n\n"
            "<details><summary><code>src/app.js</code> — 1 hunk</summary>\n\n"
            "```js\nconst ok = true;\n```\n"
            "</details>\n\n"
            "Evil: <script>alert(9)</script> [click](javascript:alert(1)) [docs](https://example.com/docs)"
        )
        rev = FakeReview(50, "org/repo-a", 15, "opened", "posted", summary_report=md_summary)
        monkeypatch.setattr("app.dashboard.get_review", lambda db, rid: rev if rid == 50 else None)
        resp = client.get("/dashboard/review/50")
        assert resp.status_code == 200
        body = resp.text
        assert "<h2 class='md-h2'>PR Review Summary</h2>" in body
        assert "<table class='md-table'>" in body
        assert "<blockquote class='md-quote md-quote-warn'>" in body
        assert "<details class='md-details'>" in body
        assert "data-summary-view='rendered'" in body
        assert "data-summary-view='raw'" in body
        assert "https://example.com/docs" in body
        # XSS vectors strictly neutralized
        assert "<script>alert(9)</script>" not in body
        assert "href='javascript:" not in body.lower()

    def test_findings_format_inline_code_and_escape_html(self, client, monkeypatch):
        findings = [
            FakeFinding(
                10, "critical", "src/utils/projectHelpers.js", 12, "bug", "bug_logic, security",
                "Loop `i <= projects.length` reads `projects[projects.length]` <script>x()</script>",
                suggestion="Change loop condition to `i < projects.length`.",
                needs_human_review=True,
                posted_inline=True,
            )
        ]
        monkeypatch.setattr("app.dashboard.get_findings_for_review", lambda db, rid: findings)
        resp = client.get("/dashboard/review/1")
        assert resp.status_code == 200
        body = resp.text
        assert "<code class='inline-code'>i &lt;= projects.length</code>" in body
        assert "<code class='inline-code'>i &lt; projects.length</code>" in body
        assert "<script>x()</script>" not in body
        assert "id='finding-search'" in body
        assert "id='human-review-toggle'" in body

    def test_diff_highlighting_and_diagnostics_drawer(self, client, monkeypatch):
        class FakePRFile:
            def __init__(self, filename, status, patch, content):
                self.filename = filename
                self.status = status
                self.patch = patch
                self.content = content

        rev = FakeReview(60, "org/repo-a", 16, "opened", "posted")
        rev.security_feedback = "### Security Check\nNo secrets found."
        monkeypatch.setattr("app.dashboard.get_review", lambda db, rid: rev if rid == 60 else None)
        monkeypatch.setattr("app.dashboard.get_pr_files_for_review", lambda db, repo, pr, sha=None: [
            FakePRFile("src/a.py", "modified", "@@ -1,2 +1,2 @@\n-old = 1\n+new = 2", "new = 2\n"),
        ])
        monkeypatch.setattr("app.dashboard.get_static_results", lambda db, repo, pr, sha=None: {
            "ruff": "All checks passed!"
        })
        resp = client.get("/dashboard/review/60")
        assert resp.status_code == 200
        body = resp.text
        assert "diff-hunk" in body
        assert "diff-add" in body
        assert "diff-del" in body
        assert "+1</span><span class='stat-del'>-1</span>" in body
        assert "Agent &amp; Static Analysis Diagnostics" in body
        assert "Static: ruff" in body
        assert "All checks passed!" in body

    def test_inline_scripts_have_valid_js_syntax(self, client):
        import re
        import shutil
        import subprocess
        import tempfile

        for path in ("/dashboard", "/dashboard/review/1"):
            resp = client.get(path)
            assert resp.status_code == 200
            scripts = re.findall(r"<script>([\s\S]*?)</script>", resp.text)
            assert len(scripts) >= 2
            for idx, script in enumerate(scripts):
                # Regression guard against unescaped Python '\n' inside JS string literals
                assert ".join('\n')" not in script
                node = shutil.which("node")
                if node:
                    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
                        tf.write(script)
                        tmp_path = tf.name
                    try:
                        proc = subprocess.run([node, "--check", tmp_path], capture_output=True, text=True)
                        assert proc.returncode == 0, f"JS syntax error in {path} script #{idx}: {proc.stderr}"
                    finally:
                        import os
                        os.unlink(tmp_path)

    def test_markdown_renders_underscore_italics_and_upgrades_severity_tables(self, client, monkeypatch):
        md_summary = (
            "## 🤖 PR Review Summary\n\n"
            "Summary mentions `bug_logic` and failed_to_post safely alongside _needs human review_.\n\n"
            "| Severity | Location | Finding |\n"
            "|---|---|---|\n"
            "| 🔴 critical | `src/app.js:12` 💬 | Bad loop condition |\n\n"
            "_Tip: comment `/pragent resolve` to open a helper PR._"
        )
        rev = FakeReview(51, "org/repo-a", 16, "opened", "posted", summary_report=md_summary)
        monkeypatch.setattr("app.dashboard.get_review", lambda db, rid: rev if rid == 51 else None)
        resp = client.get("/dashboard/review/51")
        assert resp.status_code == 200
        body = resp.text
        assert "<h2 class='md-h2'>PR Review Summary</h2>" in body
        assert "<em>needs human review</em>" in body
        assert "failed_to_post" in body and "<em>to</em>" not in body
        assert "<span class='pill critical'><span class='dot'></span>critical</span>" in body
        assert "<em>Tip: comment <code class='inline-code'>/pragent resolve</code> to open a helper PR.</em>" in body
        # Raw markdown remains intact in hidden raw view for Copy / Raw toggle
        assert "## 🤖 PR Review Summary" in body

    def test_code_disables_ligatures_and_conflict_zero_findings_bar_is_neutral(self, client, monkeypatch):
        rev = FakeReview(70, "org/repo-a", 17, "opened", "posted", has_merge_conflict=True)
        monkeypatch.setattr("app.dashboard.get_review", lambda db, rid: rev if rid == 70 else None)
        monkeypatch.setattr("app.dashboard.get_findings_for_review", lambda db, rid: [])
        resp = client.get("/dashboard/review/70")
        assert resp.status_code == 200
        body = resp.text
        assert "font-variant-ligatures: none" in body
        assert "seg-neutral" in body


# ---- dashboard merge PR action ----------------------------------------------

class TestDashboardMergePR:
    """Tests Merge PR button, modal, POST /dashboard/review/{id}/merge endpoint, and banners."""

    def test_detail_renders_merge_button_and_modal_with_findings_ack_on_open_pr(self, client):
        # Review #1 has critical + high findings -> modal requires acknowledgment checkbox
        resp = client.get("/dashboard/review/1")
        assert resp.status_code == 200
        body = resp.text
        assert "id='merge-pr-open'" in body
        assert "id='merge-modal'" in body
        assert "action='/dashboard/review/1/merge'" in body
        assert "value='merge'" in body
        assert "value='squash'" in body
        assert "value='rebase'" in body
        assert "name='allow_with_findings'" in body
        assert "Blocking findings detected (1 critical and 1 high)" in body

        # Review #2 has no findings -> modal renders without blocking-findings checkbox
        resp_clean = client.get("/dashboard/review/2")
        assert resp_clean.status_code == 200
        assert "id='merge-pr-open'" in resp_clean.text
        assert "name='allow_with_findings'" not in resp_clean.text

        # Review #2 after check_failed redirect -> modal renders failed-check acknowledgment checkbox
        resp_chk = client.get("/dashboard/review/2?error=check_failed")
        assert resp_chk.status_code == 200
        assert "PR Agent Check Run failed on this commit" in resp_chk.text
        assert "name='allow_with_findings'" in resp_chk.text

    def test_detail_disables_or_hides_merge_button_on_conflict_active_job_or_merged(self, client, monkeypatch):
        # Merged review -> shows Merged pill, no Merge PR button or modal
        r_merged = client.get("/dashboard/review/3")
        assert r_merged.status_code == 200
        assert "id='merge-pr-open'" not in r_merged.text
        assert "id='merge-modal'" not in r_merged.text
        assert ">Merged</span>" in r_merged.text

        # Open review whose PR already has a post-merge review in DB -> Merged pill
        monkeypatch.setattr("app.dashboard.has_merged_review", lambda db, repo, pr: True)
        r_db_merged = client.get("/dashboard/review/2")
        assert r_db_merged.status_code == 200
        assert "id='merge-pr-open'" not in r_db_merged.text
        assert ">Merged</span>" in r_db_merged.text
        monkeypatch.setattr("app.dashboard.has_merged_review", lambda db, repo, pr: False)

        # Unresolved merge conflict -> Merge button disabled with tooltip
        rev_conf = FakeReview(71, "org/repo-a", 18, "opened", "posted",
                              has_merge_conflict=True, conflict_analysis=SAMPLE_CONFLICT_JSON)
        monkeypatch.setattr("app.dashboard.get_review", lambda db, rid: rev_conf if rid == 71 else None)
        r_conf = client.get("/dashboard/review/71")
        assert r_conf.status_code == 200
        assert "id='merge-pr-open'" not in r_conf.text
        assert "Resolve merge conflicts before merging" in r_conf.text

        # If latest conflict resolution says no_conflicts, Merge button is re-enabled
        monkeypatch.setattr("app.dashboard.get_conflict_resolutions",
                            lambda db, repo, pr, limit=10: [FakeResolution(9, status="no_conflicts")])
        r_cleared = client.get("/dashboard/review/71")
        assert r_cleared.status_code == 200
        assert "id='merge-pr-open'" in r_cleared.text

        # Active conflict resolution job -> Merge button disabled
        class FakeJob:
            id = 55
            status = "running"

        monkeypatch.setattr("app.dashboard.get_active_resolve_job", lambda db, repo, pr: FakeJob())
        r_job = client.get("/dashboard/review/71")
        assert r_job.status_code == 200
        assert "id='merge-pr-open'" not in r_job.text
        assert "Wait for active conflict resolution job to finish" in r_job.text

    def test_merge_post_succeeds_for_form_and_json_and_pins_sha(self, client, monkeypatch):
        calls = []

        def fake_merge(payload, **kw):
            calls.append((payload, kw))
            return {
                "status": "merged",
                "merge_sha": "deadbeef1234567",
                "merge_method": kw["merge_method"],
                "message": "Pull Request successfully merged",
            }

        monkeypatch.setattr("app.dashboard.merge_pull_request", fake_merge)
        monkeypatch.setattr("app.dashboard.get_active_resolve_job", lambda db, repo, pr: None)
        monkeypatch.setattr("app.dashboard.has_merged_review", lambda db, repo, pr: False)

        # Clean review #2 via form POST (squash + custom title/message)
        r1 = client.post(
            "/dashboard/review/2/merge",
            data={"merge_method": "squash", "commit_title": "feat: add merge", "commit_message": "body text"},
            follow_redirects=False,
        )
        assert r1.status_code == 303
        loc = r1.headers["location"]
        assert loc.startswith("/dashboard/review/2?")
        assert "notice=merged" in loc
        assert "merge_method=squash" in loc
        assert "merge_sha=deadbeef1234567" in loc
        assert calls[0][0]["installation"]["id"] == 42
        assert calls[0][0]["pull_request"]["number"] == 11
        assert calls[0][1]["merge_method"] == "squash"
        assert calls[0][1]["expected_head_sha"] == "abc1234"
        assert calls[0][1]["commit_title"] == "feat: add merge"
        assert calls[0][1]["commit_message"] == "body text"
        assert calls[0][1]["allow_failed_check"] is False

        # Review #1 (has critical/high findings) blocked without acknowledgment, succeeds with allow_with_findings
        r_blocked = client.post(
            "/dashboard/review/1/merge",
            json={"merge_method": "rebase"},
            follow_redirects=False,
        )
        assert r_blocked.status_code == 303
        assert "error=blocking_findings" in r_blocked.headers["location"]
        assert len(calls) == 1

        r_ack = client.post(
            "/dashboard/review/1/merge",
            json={"merge_method": "rebase", "allow_with_findings": True},
            follow_redirects=False,
        )
        assert r_ack.status_code == 303
        assert "notice=merged" in r_ack.headers["location"]
        assert "merge_method=rebase" in r_ack.headers["location"]
        assert calls[1][1]["allow_failed_check"] is True

    @pytest.mark.parametrize("bad_method", ["fast-forward", "force", "direct", "invalid"])
    def test_merge_post_rejects_invalid_method_csrf_unauth_and_404(self, client, bad_method):
        resp = client.post("/dashboard/review/2/merge", data={"merge_method": bad_method}, follow_redirects=False)
        assert resp.status_code == 400

    def test_merge_post_security_and_precondition_guards(self, client, monkeypatch):
        # Cross-origin rejected
        r_cors = client.post(
            "/dashboard/review/2/merge",
            data={"merge_method": "merge"},
            headers={"Origin": "https://evil.example"},
            follow_redirects=False,
        )
        assert r_cors.status_code == 403

        # Missing review -> 404
        assert client.post("/dashboard/review/999/merge", data={"merge_method": "merge"}).status_code == 404

        # Already merged review -> redirect error=already_merged
        r_merged = client.post("/dashboard/review/3/merge", data={"merge_method": "merge"}, follow_redirects=False)
        assert r_merged.status_code == 303
        assert "error=already_merged" in r_merged.headers["location"]

        # Active conflict resolution job -> redirect error=resolve_running
        class FakeJob:
            id = 77
            status = "running"

        monkeypatch.setattr("app.dashboard.get_active_resolve_job", lambda db, repo, pr: FakeJob())
        r_run = client.post("/dashboard/review/2/merge", data={"merge_method": "merge"}, follow_redirects=False)
        assert r_run.status_code == 303
        assert "error=resolve_running&job_id=77" in r_run.headers["location"]

        # Missing installation ID -> redirect error=no_installation
        rev_no_inst = FakeReview(21, "org/repo-a", 21, "opened", "posted", installation_id=None)
        monkeypatch.setattr("app.dashboard.get_review", lambda db, rid: rev_no_inst if rid == 21 else None)
        monkeypatch.setattr("app.dashboard.get_active_resolve_job", lambda db, repo, pr: None)
        monkeypatch.setattr("app.dashboard.get_pr_installation_id", lambda db, repo, pr: None)
        monkeypatch.setattr("app.dashboard.get_installation_id_for_repo", lambda repo: None)
        r_no_inst = client.post("/dashboard/review/21/merge", data={"merge_method": "merge"}, follow_redirects=False)
        assert r_no_inst.status_code == 303
        assert "error=no_installation" in r_no_inst.headers["location"]

        # Unauthenticated -> 401
        client.headers.pop("Authorization")
        r_unauth = client.post("/dashboard/review/2/merge", data={"merge_method": "merge"}, follow_redirects=False)
        assert r_unauth.status_code == 401

    @pytest.mark.parametrize("outcome,expected_err,expected_banner", [
        ({"status": "conflict", "code": "conflict"}, "conflict", "has merge conflicts on GitHub"),
        ({"status": "draft", "code": "draft"}, "draft", "draft pull request"),
        ({"status": "closed", "code": "closed"}, "closed", "closed pull request"),
        ({"status": "already_merged", "code": "already_merged"}, "already_merged", "already merged on GitHub"),
        ({"status": "check_failed", "code": "check_failed"}, "check_failed", "Check Run failed"),
        ({"status": "head_mismatch", "code": "head_mismatch", "live_sha": "fedcba9876"}, "head_mismatch", "fedcba9"),
        ({"status": "error", "code": "merge_forbidden"}, "merge_forbidden", "HTTP 403"),
        ({"status": "error", "code": "merge_not_allowed"}, "merge_not_allowed", "HTTP 405"),
        ({"status": "error", "code": "merge_conflict_409"}, "merge_conflict_409", "HTTP 409"),
        ({"status": "error", "code": "merge_invalid_422"}, "merge_invalid_422", "HTTP 422"),
        ({"status": "error", "code": "merge_failed"}, "merge_failed", "Could not merge pull request"),
    ])
    def test_merge_post_maps_github_errors_and_renders_banners(self, client, monkeypatch, outcome, expected_err, expected_banner):
        monkeypatch.setattr("app.dashboard.merge_pull_request", lambda payload, **kw: outcome)
        monkeypatch.setattr("app.dashboard.get_active_resolve_job", lambda db, repo, pr: None)
        monkeypatch.setattr("app.dashboard.has_merged_review", lambda db, repo, pr: False)

        resp = client.post("/dashboard/review/2/merge", data={"merge_method": "merge"}, follow_redirects=False)
        assert resp.status_code == 303
        loc = resp.headers["location"]
        assert f"error={expected_err}" in loc

        page = client.get(loc)
        assert page.status_code == 200
        assert expected_banner in page.text

    def test_merge_banner_sanitizes_sha_and_method_query_params(self, client):
        # Valid notice=merged shows method, short SHA, and Merged badge
        ok = client.get("/dashboard/review/2?notice=merged&merge_method=squash&merge_sha=a1b2c3d4e5f6")
        assert ok.status_code == 200
        assert "squash and merge" in ok.text
        assert "a1b2c3d" in ok.text
        assert "id='merge-pr-open'" not in ok.text

        # Non-hex / XSS query parameters are ignored cleanly
        evil = client.get("/dashboard/review/2?notice=merged&merge_method=<script>alert(1)</script>&merge_sha=<img/src=x>")
        assert evil.status_code == 200
        assert "<script>alert(1)</script>" not in evil.text
        assert "<img/src=x>" not in evil.text
        assert "Pull request merged" in evil.text


class TestMergePullRequestGitHubIntegration:
    """Offline unit tests for app.github_integration.merge_pull_request and db_service.has_merged_review."""

    def _setup_pr(self, monkeypatch, *, state="open", merged=False, draft=False,
                  head_sha="abc1234567", mergeable=True, mergeable_state="clean",
                  check_runs=None, merge_result=None, merge_exc=None):
        from types import SimpleNamespace
        import app.github_integration as gi

        pr = MagicMock()
        pr.number = 10
        pr.title = "Feature"
        pr.state = state
        pr.merged = merged
        pr.draft = draft
        pr.html_url = "https://github.com/org/repo/pull/10"
        pr.mergeable = mergeable
        pr.mergeable_state = mergeable_state
        pr.user = SimpleNamespace(login="alice")
        pr.head = SimpleNamespace(sha=head_sha, ref="feat", repo=SimpleNamespace(full_name="org/repo"))
        pr.base = SimpleNamespace(sha="base0001", ref="main", repo=SimpleNamespace(full_name="org/repo"))
        if merge_exc is not None:
            pr.merge.side_effect = merge_exc
        else:
            pr.merge.return_value = merge_result or SimpleNamespace(
                merged=True, sha="999888777666", message="Pull Request successfully merged"
            )

        repo = MagicMock()
        repo.full_name = "org/repo"
        commit_obj = MagicMock()
        commit_obj.get_check_runs.return_value = list(check_runs or [])
        repo.get_commit.return_value = commit_obj

        monkeypatch.setattr(gi, "_get_repo_and_pr", lambda payload: (repo, pr))
        return gi, repo, pr

    def _payload(self):
        return {
            "repository": {"full_name": "org/repo"},
            "installation": {"id": 42},
            "pull_request": {"number": 10},
        }

    def test_merge_pull_request_happy_path_and_rebase_omits_commit_fields(self, monkeypatch):
        gi, _, pr = self._setup_pr(monkeypatch)
        out = gi.merge_pull_request(
            self._payload(),
            merge_method="squash",
            expected_head_sha="abc1234567",
            commit_title="Custom title",
            commit_message="Custom body",
        )
        assert out["status"] == "merged"
        assert out["merge_sha"] == "999888777666"
        assert out["merge_method"] == "squash"
        pr.merge.assert_called_once_with(
            merge_method="squash",
            sha="abc1234567",
            commit_title="Custom title",
            commit_message="Custom body",
        )

        # Rebase must not pass commit_title / commit_message
        gi2, _, pr2 = self._setup_pr(monkeypatch)
        out_rb = gi2.merge_pull_request(
            self._payload(),
            merge_method="rebase",
            expected_head_sha="abc1234567",
            commit_title="Ignored on rebase",
            commit_message="Ignored body",
        )
        assert out_rb["status"] == "merged"
        pr2.merge.assert_called_once_with(merge_method="rebase", sha="abc1234567")

    def test_merge_pull_request_guards_state_draft_sha_conflict_and_check_run(self, monkeypatch):
        from types import SimpleNamespace

        # Already merged
        gi, _, pr = self._setup_pr(monkeypatch, state="closed", merged=True)
        assert gi.merge_pull_request(self._payload())["code"] == "already_merged"
        pr.merge.assert_not_called()

        # Closed unmerged
        gi, _, pr = self._setup_pr(monkeypatch, state="closed", merged=False)
        assert gi.merge_pull_request(self._payload())["code"] == "closed"
        pr.merge.assert_not_called()

        # Draft
        gi, _, pr = self._setup_pr(monkeypatch, draft=True)
        assert gi.merge_pull_request(self._payload())["code"] == "draft"
        pr.merge.assert_not_called()

        # Head SHA mismatch
        gi, _, pr = self._setup_pr(monkeypatch, head_sha="newsha9999")
        mismatch = gi.merge_pull_request(self._payload(), expected_head_sha="oldsha1111")
        assert mismatch["code"] == "head_mismatch"
        assert mismatch["live_sha"] == "newsha9999"
        pr.merge.assert_not_called()

        # Live merge conflict
        gi, _, pr = self._setup_pr(monkeypatch, mergeable=False, mergeable_state="dirty")
        assert gi.merge_pull_request(self._payload(), expected_head_sha="abc1234567")["code"] == "conflict"
        pr.merge.assert_not_called()

        # Failing PR Agent Review Check Run blocks unless allow_failed_check=True
        failed_run = SimpleNamespace(id=5, conclusion="failure")
        gi, _, pr = self._setup_pr(monkeypatch, check_runs=[failed_run])
        assert gi.merge_pull_request(self._payload(), expected_head_sha="abc1234567")["code"] == "check_failed"
        pr.merge.assert_not_called()

        allowed = gi.merge_pull_request(
            self._payload(), expected_head_sha="abc1234567", allow_failed_check=True
        )
        assert allowed["status"] == "merged"
        pr.merge.assert_called_once()

    @pytest.mark.parametrize("http_status,expected_code", [
        (403, "merge_forbidden"),
        (405, "merge_not_allowed"),
        (409, "merge_conflict_409"),
        (422, "merge_invalid_422"),
        (500, "merge_failed"),
    ])
    def test_merge_pull_request_maps_github_exceptions(self, monkeypatch, http_status, expected_code):
        from github import GithubException

        gi, _, _ = self._setup_pr(
            monkeypatch,
            merge_exc=GithubException(http_status, {"message": f"error {http_status}"}, None),
        )
        out = gi.merge_pull_request(self._payload(), expected_head_sha="abc1234567")
        assert out["status"] == "error"
        assert out["code"] == expected_code

    def test_has_merged_review_sqlite_and_mock_safety(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from app.database import Base
        from app.db_service import save_pr_review, has_merged_review
        import app.models  # noqa: F401

        assert has_merged_review(MagicMock(), "org/repo", 1) is False

        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine)
        db = Session()
        try:
            save_pr_review(db, "org/repo", 1, "opened", summary_report="open review")
            assert has_merged_review(db, "org/repo", 1) is False
            save_pr_review(db, "org/repo", 1, "merged", summary_report="post-merge review")
            assert has_merged_review(db, "org/repo", 1) is True
            assert has_merged_review(db, "org/repo", 2) is False
        finally:
            db.close()


