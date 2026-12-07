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
    def __init__(self, title="Test PR", pr_url="https://github.com/test/repo/pull/1"):
        self.title = title
        self.pr_url = pr_url


class FakeReview:
    def __init__(self, id, repo_name, pr_number, action="opened", status="posted",
                 commit_sha="abc1234", summary_report="All good.",
                 elapsed_seconds=12.4, llm_calls=4, input_tokens=4200, output_tokens=800):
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
        self.created_at = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)
        self.pull_request = FakePullRequest()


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
        assert "💬" in html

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
