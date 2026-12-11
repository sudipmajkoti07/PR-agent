"""Unit and integration tests for incremental PR reviews and reviewer feedback learning."""
import types

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.agents.orchestrator as orch
import app.feedback as fb
import app.github_integration as gi
import app.review_service as rs
from app.database import Base
from app.db_service import (
    get_last_posted_review,
    load_feedback,
    reviewed_files_of,
    save_feedback,
    save_findings,
    save_pr_review,
)
from app.models import FindingFeedback, PRReview
from app.repo_config import RepoConfig, parse_config
from app.schemas import AgentFindings, Finding, ReconciledReview


@pytest.fixture
def db_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def _pr_payload(action="opened", sha="1111111aaaa", pr_number=12, repo="org/repo"):
    return {
        "action": action,
        "installation": {"id": 1},
        "repository": {"full_name": repo},
        "pull_request": {
            "number": pr_number,
            "title": "Demo PR",
            "user": {"login": "alice"},
            "html_url": f"https://github.com/{repo}/pull/{pr_number}",
            "head": {"sha": sha},
            "base": {"ref": "main", "sha": "0000000base"},
            "merged": action == "merged",
        },
    }


def _file(name, line_text="x = 1", status="modified"):
    return {
        "filename": name,
        "status": status,
        "patch": f"@@ -1,1 +1,1 @@\n-old = 0\n+{line_text}",
        "content": f"{line_text}\n",
    }


class _FakeLLM:
    """Stub structured-output LLM that records prompts and returns scripted findings."""

    def __init__(self, findings_by_file, summary="Overall review summary."):
        self.findings_by_file = findings_by_file
        self.summary = summary
        self.prompts = []

    def with_structured_output(self, schema, **kwargs):
        parent = self

        class _Bound:
            def invoke(self, messages):
                text = "\n".join(body for _, body in messages)
                parent.prompts.append(text)
                if schema is ReconciledReview:
                    # Return deterministic pass-through by parsing nothing extra: raise to use deterministic merge
                    # or return findings directly when simple.
                    raise RuntimeError("skip reconcile llm in unit test")
                found = []
                for fname, items in parent.findings_by_file.items():
                    if f"### File: {fname} " in text:
                        for item in items:
                            found.append(Finding(**item))
                return AgentFindings(findings=found)

        return _Bound()


# --------------------------------------------------------------------------- repo_config
def test_repo_config_parses_incremental_and_learn_from_feedback():
    default = parse_config("")
    assert default.incremental is True
    assert default.learn_from_feedback is True

    cfg = parse_config("incremental: false\nlearn_from_feedback: false\n")
    assert cfg.incremental is False
    assert cfg.learn_from_feedback is False
    assert cfg.warnings == ()
    assert RepoConfig.from_dict(cfg.to_dict()) == cfg

    bad = parse_config("incremental: 'yes'\nlearn_from_feedback: 1\n")
    assert bad.incremental is True
    assert bad.learn_from_feedback is True
    assert len(bad.warnings) == 2


# --------------------------------------------------------------------------- compare API helper
def test_fetch_changed_files_between_ahead_and_fallbacks(monkeypatch):
    def fake_compare(status, files):
        class _Repo:
            def compare(self, base, head):
                return types.SimpleNamespace(status=status, files=files)

        monkeypatch.setattr(gi, "_get_repo_and_pr", lambda payload: (_Repo(), None))

    payload = _pr_payload("synchronize", sha="2222222bbbb")
    fake_compare("ahead", [
        types.SimpleNamespace(filename="b.py", previous_filename=None),
        types.SimpleNamespace(filename="new.py", previous_filename="old.py"),
    ])
    assert gi.fetch_changed_files_between(payload, "1111111aaaa", "2222222bbbb") == {"b.py", "new.py", "old.py"}

    # Force-push / rebase -> diverged -> full review (None)
    fake_compare("diverged", [types.SimpleNamespace(filename="b.py", previous_filename=None)])
    assert gi.fetch_changed_files_between(payload, "1111111aaaa", "2222222bbbb") is None

    # Identical SHAs -> None
    assert gi.fetch_changed_files_between(payload, "2222222bbbb", "2222222bbbb") is None

    # Truncated compare list (>= MAX_COMPARE_FILES) -> None
    too_many = [types.SimpleNamespace(filename=f"f{i}.py", previous_filename=None) for i in range(gi.MAX_COMPARE_FILES)]
    fake_compare("ahead", too_many)
    assert gi.fetch_changed_files_between(payload, "1111111aaaa", "2222222bbbb") is None

    # API error -> None
    monkeypatch.setattr(gi, "_get_repo_and_pr", lambda payload: (_ for _ in ()).throw(RuntimeError("api down")))
    assert gi.fetch_changed_files_between(payload, "1111111aaaa", "2222222bbbb") is None


# --------------------------------------------------------------------------- incremental review E2E
def test_incremental_synchronize_reviews_only_changed_file_and_carries_findings(db_factory, monkeypatch):
    monkeypatch.setattr(orch, "SessionLocal", db_factory)
    monkeypatch.setattr(rs, "SessionLocal", db_factory)
    monkeypatch.setattr(orch, "load_repo_config", lambda payload: RepoConfig(agents=("code_quality",)))
    monkeypatch.setattr(orch, "fetch_related_files", lambda payload, files: [])
    monkeypatch.setattr(orch, "fetch_review_feedback", lambda payload: [])
    monkeypatch.setattr(orch, "TOOLS", {"ruff": lambda d: "No Ruff issues found."})
    monkeypatch.setattr(rs, "get_head_sha", lambda payload: payload["pull_request"]["head"]["sha"])
    monkeypatch.setattr(rs, "post_check_run", lambda *a, **kw: "success")

    posted = []

    def fake_post(payload, summary, inline, summary_key="review"):
        posted.append({"sha": payload["pull_request"]["head"]["sha"], "summary": summary, "inline": inline})
        return bool(inline)

    monkeypatch.setattr(rs, "post_pr_review", fake_post)

    # Push 1 (opened): a.py has a high bug/quality finding, b.py is clean
    llm1 = _FakeLLM({
        "a.py": [{"file": "a.py", "line": 1, "severity": "high", "category": "quality",
                  "message": "Avoid bare mutable default argument", "confidence": 0.9}],
    })
    monkeypatch.setattr(orch, "_get_llm", lambda: llm1)
    monkeypatch.setattr(orch, "fetch_pr_files", lambda payload: [_file("a.py"), _file("b.py")])

    rs.process_pr_review(_pr_payload("opened", sha="sha1111111"))
    db = db_factory()
    prev = get_last_posted_review(db, "org/repo", 12)
    assert prev is not None
    assert reviewed_files_of(prev) == ["a.py", "b.py"]
    db.close()

    # Push 2 (synchronize): only b.py changed; a.py is unchanged
    llm2 = _FakeLLM({
        "b.py": [{"file": "b.py", "line": 1, "severity": "medium", "category": "quality",
                  "message": "Shadowed built-in name in b.py", "confidence": 0.85}],
    })
    monkeypatch.setattr(orch, "_get_llm", lambda: llm2)
    monkeypatch.setattr(orch, "fetch_pr_files", lambda payload: [_file("a.py"), _file("b.py", "id = 2")])
    monkeypatch.setattr(orch, "fetch_changed_files_between", lambda payload, base, head: {"b.py"})

    rs.process_pr_review(_pr_payload("synchronize", sha="sha2222222"))

    # LLM on push 2 only saw b.py, NEVER a.py
    assert len(llm2.prompts) >= 1
    assert all("### File: a.py " not in p for p in llm2.prompts)
    assert any("### File: b.py " in p for p in llm2.prompts)

    # Summary carries over a.py's finding AND reports b.py's new finding; inline only posts b.py
    p2 = posted[-1]
    assert "Incremental review" in p2["summary"]
    assert "Avoid bare mutable default argument" in p2["summary"]
    assert "Shadowed built-in name in b.py" in p2["summary"]
    assert [c["path"] for c in p2["inline"]] == ["b.py"]

    # Stored review for push 2 retains both files as covered and both findings
    db = db_factory()
    latest = get_last_posted_review(db, "org/repo", 12)
    assert latest.commit_sha == "sha2222222"
    assert reviewed_files_of(latest) == ["a.py", "b.py"]
    db.close()


def test_incremental_zero_changed_reviewable_files_skips_llm_calls(db_factory, monkeypatch):
    monkeypatch.setattr(orch, "SessionLocal", db_factory)
    monkeypatch.setattr(orch, "load_repo_config", lambda payload: RepoConfig(agents=("code_quality",), exclude=("docs/**",)))
    monkeypatch.setattr(orch, "fetch_related_files", lambda payload, files: [])
    monkeypatch.setattr(orch, "fetch_review_feedback", lambda payload: [])
    monkeypatch.setattr(orch, "TOOLS", {"ruff": lambda d: "No Ruff issues found."})

    # Seed previous posted review covering a.py with 0 findings
    db = db_factory()
    save_pr_review(db, "org/repo", 12, "opened", commit_sha="sha1111111", summary_report="ok",
                   status="posted", reviewed_files=["a.py"])
    db.close()

    llm = _FakeLLM({})
    monkeypatch.setattr(orch, "_get_llm", lambda: llm)
    monkeypatch.setattr(orch, "fetch_pr_files", lambda payload: [_file("a.py"), _file("docs/guide.md")])
    monkeypatch.setattr(orch, "fetch_changed_files_between", lambda payload, base, head: {"docs/guide.md"})

    res = orch.run_pr_review(_pr_payload("synchronize", sha="sha2222222"))
    assert llm.prompts == []
    assert res["usage"]["llm_calls"] == 0
    assert "no reviewable files changed since `sha1111`" in res["final_summary"]
    assert res["reviewed_files"] == ["a.py"]


def test_incremental_fallbacks_force_push_uncovered_merged_and_disabled(db_factory, monkeypatch):
    monkeypatch.setattr(orch, "SessionLocal", db_factory)
    monkeypatch.setattr(orch, "fetch_related_files", lambda payload, files: [])
    monkeypatch.setattr(orch, "fetch_review_feedback", lambda payload: [])
    monkeypatch.setattr(orch, "TOOLS", {"ruff": lambda d: "No Ruff issues found."})
    monkeypatch.setattr(orch, "fetch_pr_files", lambda payload: [_file("a.py"), _file("b.py")])

    db = db_factory()
    # Previous review only covered a.py (e.g. b.py was truncated previously)
    save_pr_review(db, "org/repo", 12, "opened", commit_sha="sha1111111", summary_report="ok",
                   status="posted", reviewed_files=["a.py"])
    db.close()

    # 1. Uncovered file b.py is reviewed even though compare says only a.py? Suppose compare says neither changed -> b.py still reviewed!
    llm = _FakeLLM({})
    monkeypatch.setattr(orch, "_get_llm", lambda: llm)
    monkeypatch.setattr(orch, "load_repo_config", lambda payload: RepoConfig(agents=("code_quality",)))
    monkeypatch.setattr(orch, "fetch_changed_files_between", lambda payload, base, head: set())
    res = orch.run_pr_review(_pr_payload("synchronize", sha="sha2222222"))
    assert any("### File: b.py " in p for p in llm.prompts)
    assert all("### File: a.py " not in p for p in llm.prompts)
    assert res["reviewed_files"] == ["a.py", "b.py"]

    # 2. Force-push (compare returns None) -> full review of both files
    llm_fp = _FakeLLM({})
    monkeypatch.setattr(orch, "_get_llm", lambda: llm_fp)
    monkeypatch.setattr(orch, "fetch_changed_files_between", lambda payload, base, head: None)
    res_fp = orch.run_pr_review(_pr_payload("synchronize", sha="sha3333333"))
    assert any("### File: a.py " in p and "### File: b.py " in p for p in llm_fp.prompts)
    assert "Incremental review" not in res_fp["final_summary"]

    # 3. Disabled in .pragent.yml (`incremental: false`) -> full review
    llm_dis = _FakeLLM({})
    monkeypatch.setattr(orch, "_get_llm", lambda: llm_dis)
    monkeypatch.setattr(orch, "load_repo_config", lambda payload: RepoConfig(agents=("code_quality",), incremental=False))
    monkeypatch.setattr(orch, "fetch_changed_files_between", lambda payload, base, head: set())
    orch.run_pr_review(_pr_payload("synchronize", sha="sha4444444"))
    assert any("### File: a.py " in p and "### File: b.py " in p for p in llm_dis.prompts)

    # 4. Post-merge (`action="merged"`) -> full review
    llm_m = _FakeLLM({})
    monkeypatch.setattr(orch, "_get_llm", lambda: llm_m)
    monkeypatch.setattr(orch, "load_repo_config", lambda payload: RepoConfig(agents=("code_quality",)))
    orch.run_pr_review(_pr_payload("merged", sha="sha5555555"))
    assert any("### File: a.py " in p and "### File: b.py " in p for p in llm_m.prompts)


def test_skip_on_conflict_and_agent_error_coverage():
    res = orch.run_review_offline(
        [_file("a.py")],
        repo_config=RepoConfig(agents=("code_quality",), skip_on_conflict=True),
        pr_data={"mergeable": False, "mergeable_state": "dirty"},
    )
    assert res["skipped_on_conflict"] is True
    assert res["reviewed_files"] is None


# --------------------------------------------------------------------------- feedback learning unit tests
def test_meta_marker_round_trip_and_corrupt_input():
    marker = fb.meta_marker([
        {"category": "style", "tool_ref": "ruff F401", "severity": "low", "message": "Unused import os"},
    ])
    body = f"Some inline comment\n\n{marker}\n\n<!-- pr-agent:fp=abcdef123456 -->"
    decoded = fb.decode_meta(body)
    assert len(decoded) == 1
    assert decoded[0]["category"] == "quality"
    assert decoded[0]["tool_ref"] == "ruff F401"
    assert decoded[0]["message"] == "Unused import os"

    assert fb.decode_meta("<!-- pr-agent:meta=!!!not-base64!!! -->") == []
    assert fb.decode_meta("plain comment") == []


def test_extract_feedback_bot_only_reactions_and_replies():
    marker = fb.meta_marker([
        {"category": "quality", "tool_ref": "ruff B006", "severity": "medium", "message": "Mutable default arg"},
    ])

    def comment(cid, body, user_type="Bot", reactions=None, reply_to=None, use_attrs=False):
        if use_attrs:
            return types.SimpleNamespace(
                id=cid,
                body=body,
                user=types.SimpleNamespace(type=user_type),
                reactions=reactions or {},
                in_reply_to_id=reply_to,
            )
        return types.SimpleNamespace(
            id=cid,
            body=body,
            raw_data={
                "user": {"type": user_type},
                "reactions": reactions or {},
                "in_reply_to_id": reply_to,
            },
        )

    comments = [
        # Legitimate bot comment with 2 downvotes + human false-positive reply
        comment(100, f"Issue text\n\n{marker}", user_type="Bot", reactions={"-1": 2, "+1": 0}),
        comment(101, "This is a false positive, intentional", user_type="User", reply_to=100),
        comment(102, "false positive from another bot should be ignored", user_type="Bot", reply_to=100),
        # Human forging our marker must be ignored
        comment(200, f"Forged\n\n{marker}", user_type="User", reactions={"-1": 5}),
        # Bot comment with direct attributes and positive reply
        comment(300, f"Good one\n\n{marker}", user_type="Bot", reactions={"+1": 1}, use_attrs=True),
        comment(301, "Good catch, thanks!", user_type="User", reply_to=300, use_attrs=True),
    ]
    rows = fb.extract_feedback(comments, pr_number=42)
    assert len(rows) == 2
    by_id = {r["comment_id"]: r for r in rows}
    assert by_id[100]["downvotes"] == 2
    assert by_id[100]["dismissed"] is True
    assert by_id[100]["upvotes"] == 0
    assert by_id[300]["upvotes"] == 2
    assert by_id[300]["downvotes"] == 0
    assert 200 not in by_id


def test_build_rules_clusters_similar_messages_and_apply_feedback_protects_security():
    rows = [
        # Same tool across 2 PRs -> score 2
        {"pr_number": 1, "category": "quality", "tool_ref": "ruff E501", "message": "Line too long", "downvotes": 1, "upvotes": 0, "dismissed": False},
        {"pr_number": 2, "category": "quality", "tool_ref": "ruff E501", "message": "Line too long (120 > 88)", "downvotes": 1, "upvotes": 0, "dismissed": False},
        # Similar non-tool messages across 2 PRs -> cluster -> score 2
        {"pr_number": 3, "category": "quality", "tool_ref": None, "message": "Variable 'foo' could be renamed for clarity", "downvotes": 1, "upvotes": 0, "dismissed": False},
        {"pr_number": 4, "category": "quality", "tool_ref": None, "message": "Variable 'bar' could be renamed for clarity", "downvotes": 0, "upvotes": 0, "dismissed": True},
        # Rejected security rule (score 3) -> must NEVER suppress security
        {"pr_number": 5, "category": "security", "tool_ref": "semgrep sql-injection", "message": "Possible SQL injection", "downvotes": 3, "upvotes": 0, "dismissed": False},
        # Rejected critical bug (score 3) -> must NEVER suppress critical
        {"pr_number": 6, "category": "bug", "tool_ref": None, "message": "Division by zero in payout", "downvotes": 3, "upvotes": 0, "dismissed": False},
    ]
    rules = fb.build_rules(rows)

    findings = [
        {"file": "a.py", "line": 1, "severity": "low", "category": "quality", "tool_ref": "ruff E501", "message": "Line exceeds limit"},
        {"file": "a.py", "line": 2, "severity": "low", "category": "quality", "tool_ref": None, "message": "Variable 'baz' could be renamed for clarity"},
        {"file": "a.py", "line": 3, "severity": "high", "category": "security", "tool_ref": "semgrep sql-injection", "message": "Possible SQL injection"},
        {"file": "a.py", "line": 4, "severity": "critical", "category": "bug", "tool_ref": None, "message": "Division by zero in payout"},
        {"file": "a.py", "line": 5, "severity": "medium", "category": "bug", "tool_ref": None, "message": "Unrelated null dereference"},
    ]
    kept, suppressed = fb.apply_feedback(findings, rules, threshold=2)

    assert len(suppressed) == 2
    assert {f["line"] for f in suppressed} == {1, 2}
    assert {f["line"] for f in kept} == {3, 4, 5}

    by_line = {f["line"]: f for f in kept}
    assert "previously disputed" in (by_line[3].get("resolution_note") or "")
    assert "previously disputed" in (by_line[4].get("resolution_note") or "")
    assert by_line[5].get("resolution_note") is None


def test_feedback_end_to_end_harvest_persist_prompt_and_suppress(db_factory, monkeypatch):
    monkeypatch.setattr(orch, "SessionLocal", db_factory)
    monkeypatch.setattr(orch, "load_repo_config", lambda payload: RepoConfig(agents=("code_quality",)))
    monkeypatch.setattr(orch, "fetch_related_files", lambda payload, files: [])
    monkeypatch.setattr(orch, "TOOLS", {"ruff": lambda d: "No Ruff issues found."})
    monkeypatch.setattr(orch, "fetch_pr_files", lambda payload: [_file("a.py")])

    # Push 1: produces inline comment containing meta_marker
    llm1 = _FakeLLM({
        "a.py": [{"file": "a.py", "line": 1, "severity": "medium", "category": "quality",
                  "message": "Prefer explicit return type annotation", "confidence": 0.9}],
    })
    monkeypatch.setattr(orch, "_get_llm", lambda: llm1)
    res1 = orch.run_pr_review(_pr_payload("opened", sha="sha1111111"))
    assert len(res1["inline_comments"]) == 1
    body1 = res1["inline_comments"][0]["body"]
    assert "<!-- pr-agent:meta=" in body1

    # Simulate reviewer downvoting that bot comment twice on GitHub
    bot_comment = types.SimpleNamespace(
        id=9001,
        body=body1,
        raw_data={"user": {"type": "Bot"}, "reactions": {"-1": 2, "+1": 0}},
    )
    monkeypatch.setattr(
        orch,
        "fetch_review_feedback",
        lambda payload: fb.extract_feedback([bot_comment], pr_number=12),
    )

    # Push 2 (new PR #13 in same repo): harvests feedback, injects into prompt, suppresses matching finding
    llm2 = _FakeLLM({
        "a.py": [
            {"file": "a.py", "line": 1, "severity": "medium", "category": "quality",
             "message": "Prefer explicit return type annotation", "confidence": 0.9},
            {"file": "a.py", "line": 1, "severity": "high", "category": "security",
             "message": "Hardcoded SQL query string", "confidence": 0.9},
        ],
    })
    monkeypatch.setattr(orch, "_get_llm", lambda: llm2)
    res2 = orch.run_pr_review(_pr_payload("synchronize", sha="sha2222222", pr_number=13))

    # Feedback persisted in DB (and idempotent on re-save)
    db = db_factory()
    stored = load_feedback(db, "org/repo")
    assert len(stored) == 1 and stored[0]["downvotes"] == 2
    assert save_feedback(db, "org/repo", stored) == 0  # idempotent upsert
    db.close()

    # Prompt received untrusted repo_feedback block
    assert any("untrusted_repo_feedback_" in p and "Prefer explicit return type annotation" in p for p in llm2.prompts)

    # Quality finding suppressed; security finding kept
    assert res2["suppressed_count"] == 1
    assert len(res2["final_findings"]) == 1
    assert res2["final_findings"][0]["category"] == "security"
    assert "Suppressed 1 finding(s)" in res2["final_summary"]

    # Opt-out via .pragent.yml (`learn_from_feedback: false`) keeps the quality finding and omits prompt block
    llm3 = _FakeLLM({
        "a.py": [{"file": "a.py", "line": 1, "severity": "medium", "category": "quality",
                  "message": "Prefer explicit return type annotation", "confidence": 0.9}],
    })
    monkeypatch.setattr(orch, "_get_llm", lambda: llm3)
    monkeypatch.setattr(orch, "load_repo_config", lambda payload: RepoConfig(agents=("code_quality",), learn_from_feedback=False))
    res3 = orch.run_pr_review(_pr_payload("synchronize", sha="sha3333333", pr_number=14))
    assert res3["suppressed_count"] == 0
    assert len(res3["final_findings"]) == 1
    assert all("untrusted_repo_feedback_" not in p for p in llm3.prompts)


# --------------------------------------------------------------------------- alembic migration 0008
def test_alembic_0008_upgrade_and_downgrade():
    import importlib.util
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE pr_reviews (id INTEGER PRIMARY KEY, repo_name VARCHAR(255) NOT NULL, "
            "pr_number INTEGER NOT NULL, action VARCHAR(50) NOT NULL, summary_report TEXT NOT NULL)"
        )

    spec = importlib.util.spec_from_file_location("mig_0008", "alembic/versions/0008_incremental_and_feedback.py")
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()
            mig.upgrade()  # idempotent
        insp = inspect(conn)
        assert "reviewed_files" in {c["name"] for c in insp.get_columns("pr_reviews")}
        assert "finding_feedback" in set(insp.get_table_names())

        with Operations.context(ctx):
            mig.downgrade()
        insp = inspect(conn)
        assert "finding_feedback" not in set(insp.get_table_names())
        assert "reviewed_files" not in {c["name"] for c in insp.get_columns("pr_reviews")}
