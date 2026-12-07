"""Unit tests for the /webhook endpoint (signature verification, payload handling, routing).

Tests:
  * Webhook signature verification accepts valid signatures and rejects invalid ones.
  * PR opened/synchronize/reopened events are accepted and enqueued.
  * Non-PR events are ignored gracefully.
  * Merged PRs are handled as a special action.
  * Missing or malformed payloads return appropriate errors.
"""
import hashlib
import hmac
import json
import os

import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, MagicMock

# Patch DATABASE_URL before app imports to avoid real database connections
os.environ.setdefault("DATABASE_URL", "")
os.environ.setdefault("GITHUB_WEBHOOK_SECRET", "test-secret-123")
os.environ.setdefault("INLINE_WORKER", "false")


def _sign(body: bytes, secret: str = "test-secret-123") -> str:
    """Generate a valid GitHub webhook signature."""
    sig = hmac.new(secret.encode("utf-8"), msg=body, digestmod=hashlib.sha256)
    return "sha256=" + sig.hexdigest()


_dumps = json.dumps


class _SigningClient:
    """TestClient wrapper that signs `json=` bodies like GitHub does."""

    def __init__(self, client):
        self._client = client

    def post(self, url, json=None, headers=None, **kwargs):
        if json is None:
            return self._client.post(url, headers=headers, **kwargs)
        body = _dumps(json).encode("utf-8")
        headers = dict(headers or {})
        headers["Content-Type"] = "application/json"
        headers["X-Hub-Signature-256"] = _sign(body)
        return self._client.post(url, content=body, headers=headers, **kwargs)


def _pr_payload(action="opened", pr_number=42, repo="test/repo", sha="abc1234567890",
                merged=False):
    """Build a minimal PR webhook payload."""
    return {
        "action": action,
        "repository": {"full_name": repo},
        "pull_request": {
            "number": pr_number,
            "title": "Test PR",
            "user": {"login": "testuser"},
            "html_url": f"https://github.com/{repo}/pull/{pr_number}",
            "head": {"sha": sha},
            "merged": merged,
        },
        "installation": {"id": 12345},
    }


# ---- tests ------------------------------------------------------------------

class TestSignatureVerification:
    """Tests that webhook signature verification works correctly."""

    def test_valid_signature_accepted(self, monkeypatch):
        monkeypatch.setattr("app.main.GITHUB_WEBHOOK_SECRET", "test-secret-123")
        from app.main import verify_signature
        body = b'{"test": "payload"}'
        sig = _sign(body)
        assert verify_signature(body, sig) is True

    def test_invalid_signature_rejected(self):
        from app.main import verify_signature
        body = b'{"test": "payload"}'
        assert verify_signature(body, "sha256=0000000000invalid") is False

    def test_missing_signature_rejected(self):
        from app.main import verify_signature
        body = b'{"test": "payload"}'
        assert verify_signature(body, "") is False
        assert verify_signature(body, None) is False

    def test_tampered_body_rejected(self):
        from app.main import verify_signature
        body = b'{"test": "payload"}'
        sig = _sign(body)
        tampered = b'{"test": "TAMPERED"}'
        assert verify_signature(tampered, sig) is False


class TestWebhookEndpoint:
    """Tests the /webhook POST endpoint."""

    @pytest.fixture
    def client(self, monkeypatch):
        """TestClient with database and worker disabled."""
        monkeypatch.setenv("INLINE_WORKER", "false")
        # Patch SessionLocal to None so the webhook falls back to background_tasks
        monkeypatch.setattr("app.main.SessionLocal", None)
        monkeypatch.setattr("app.database.SessionLocal", None)
        # Signatures are always required; requests in these tests are signed by _SigningClient
        monkeypatch.setattr("app.main.GITHUB_WEBHOOK_SECRET", "test-secret-123")
        # Patch the background review to just record the call
        self.bg_calls = []
        monkeypatch.setattr(
            "app.main.process_pr_review_background",
            lambda payload: self.bg_calls.append(payload),
        )
        from app.main import app
        return _SigningClient(TestClient(app))

    def test_pr_opened_accepted(self, client):
        payload = _pr_payload(action="opened")
        resp = client.post(
            "/webhook",
            json=payload,
            headers={"X-GitHub-Event": "pull_request"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "accepted"
        assert data["action"] == "opened"
        assert data["pr_number"] == 42

    def test_pr_synchronize_accepted(self, client):
        payload = _pr_payload(action="synchronize")
        resp = client.post(
            "/webhook",
            json=payload,
            headers={"X-GitHub-Event": "pull_request"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "accepted"
        assert resp.json()["action"] == "synchronize"

    def test_pr_reopened_accepted(self, client):
        payload = _pr_payload(action="reopened")
        resp = client.post(
            "/webhook",
            json=payload,
            headers={"X-GitHub-Event": "pull_request"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "accepted"

    def test_pr_merged_accepted(self, client):
        payload = _pr_payload(action="closed", merged=True)
        resp = client.post(
            "/webhook",
            json=payload,
            headers={"X-GitHub-Event": "pull_request"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "accepted"
        assert data["action"] == "merged"

    def test_pr_closed_without_merge_ignored(self, client):
        payload = _pr_payload(action="closed", merged=False)
        resp = client.post(
            "/webhook",
            json=payload,
            headers={"X-GitHub-Event": "pull_request"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "ignored"

    def test_non_pr_event_ignored(self, client):
        resp = client.post(
            "/webhook",
            json={"action": "created"},
            headers={"X-GitHub-Event": "issues"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "ignored"

    def test_pr_labeled_ignored(self, client):
        payload = _pr_payload(action="labeled")
        resp = client.post(
            "/webhook",
            json=payload,
            headers={"X-GitHub-Event": "pull_request"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "ignored"

    def test_signature_enforcement(self, client, monkeypatch):
        """When GITHUB_WEBHOOK_SECRET is set, invalid signatures are rejected."""
        monkeypatch.setattr("app.main.GITHUB_WEBHOOK_SECRET", "test-secret-123")
        payload = _pr_payload(action="opened")
        body = json.dumps(payload).encode("utf-8")

        # No signature -> 403
        resp = client.post(
            "/webhook",
            content=body,
            headers={"X-GitHub-Event": "pull_request", "Content-Type": "application/json"},
        )
        assert resp.status_code == 403

        # Valid signature -> 200
        sig = _sign(body)
        resp = client.post(
            "/webhook",
            content=body,
            headers={
                "X-GitHub-Event": "pull_request",
                "Content-Type": "application/json",
                "X-Hub-Signature-256": sig,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "accepted"

    def test_missing_secret_rejects_everything(self, client, monkeypatch):
        """Without GITHUB_WEBHOOK_SECRET the endpoint must not accept any request, signed or not."""
        monkeypatch.setattr("app.main.GITHUB_WEBHOOK_SECRET", "")
        resp = client.post(
            "/webhook",
            json=_pr_payload(action="opened"),
            headers={"X-GitHub-Event": "pull_request"},
        )
        assert resp.status_code == 503
        assert self.bg_calls == []

    def test_draft_pr_skipped_and_ready_for_review_accepted(self, client, monkeypatch):
        monkeypatch.setenv("SKIP_DRAFT_PRS", "true")
        draft_payload = _pr_payload(action="opened")
        draft_payload["pull_request"]["draft"] = True
        r1 = client.post("/webhook", json=draft_payload, headers={"X-GitHub-Event": "pull_request"})
        assert r1.status_code == 200 and r1.json() == {"status": "ignored", "reason": "draft"}
        assert len(self.bg_calls) == 0

        ready_payload = _pr_payload(action="ready_for_review")
        ready_payload["pull_request"]["draft"] = False
        r2 = client.post("/webhook", json=ready_payload, headers={"X-GitHub-Event": "pull_request"})
        assert r2.status_code == 200 and r2.json()["status"] == "accepted"
        assert r2.json()["action"] == "ready_for_review"
        assert len(self.bg_calls) == 1

        # Can be disabled via SKIP_DRAFT_PRS=false
        monkeypatch.setenv("SKIP_DRAFT_PRS", "false")
        r3 = client.post("/webhook", json=draft_payload, headers={"X-GitHub-Event": "pull_request"})
        assert r3.status_code == 200 and r3.json()["status"] == "accepted"

    def test_duplicate_github_delivery_id_ignored(self, client):
        import app.main as m
        m._SEEN_DELIVERIES.clear()
        payload = _pr_payload(action="synchronize")
        hdrs = {"X-GitHub-Event": "pull_request", "X-GitHub-Delivery": "deliv-uuid-1234"}
        r1 = client.post("/webhook", json=payload, headers=hdrs)
        r2 = client.post("/webhook", json=payload, headers=hdrs)
        assert r1.status_code == 200 and r1.json()["status"] == "accepted"
        assert r2.status_code == 200 and r2.json()["status"] == "duplicate"
        assert len(self.bg_calls) == 1
        m._SEEN_DELIVERIES.clear()


class TestHealthEndpoint:
    """Tests the /health endpoint."""

    @pytest.fixture
    def client(self, monkeypatch):
        monkeypatch.setenv("INLINE_WORKER", "false")
        monkeypatch.setattr("app.main.SessionLocal", None)
        monkeypatch.setattr("app.database.SessionLocal", None)
        from app.main import app
        return TestClient(app)

    def test_health_returns_ok(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert "database_connected" in data

    def test_root_get_and_head_return_ok(self, client):
        get_resp = client.get("/")
        assert get_resp.status_code == 200
        assert get_resp.json() == {"status": "ok"}

        head_resp = client.head("/")
        assert head_resp.status_code == 200
        assert head_resp.content == b""
