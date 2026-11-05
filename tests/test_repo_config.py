"""Tests for per-repository config (.pragent.yml) and partial-review (truncation) notices."""
from unittest.mock import MagicMock

import pytest

from app.agents import orchestrator as orch
from app.agents.registry import enabled_agents
from app.repo_config import RepoConfig, parse_config
from app.schemas import AgentFindings, Finding, ReconciledReview


# ---- parsing ----------------------------------------------------------------

def test_empty_config_is_default():
    cfg = parse_config(None)
    assert cfg.agents is None and cfg.min_severity == "info" and cfg.exclude == ()


def test_full_config_parsed():
    cfg = parse_config("agents: [security, code_quality]\nmin_severity: Medium\nexclude: ['docs/**', '*.md']\n")
    assert cfg.agents == ("security", "code_quality")
    assert cfg.min_severity == "medium"
    assert cfg.is_excluded("docs/a/b.py") and cfg.is_excluded("README.md")
    assert not cfg.is_excluded("src/app.py")
    assert cfg.keeps_severity("high") and cfg.keeps_severity("medium") and not cfg.keeps_severity("low")


def test_invalid_values_ignored_with_warnings():
    cfg = parse_config("agents: [security, nope]\nmin_severity: extreme\nexclude: 5\n")
    assert cfg.agents == ("security",)
    assert cfg.min_severity == "info"
    assert cfg.exclude == ()
    assert len(cfg.warnings) == 3


def test_only_unknown_agents_falls_back_to_defaults():
    cfg = parse_config("agents: [securty, bug-logic]\n")
    assert cfg.agents is None
    assert any("default agents" in w for w in cfg.warnings)
    assert parse_config("agents: []\n").agents == ()


def test_broken_yaml_falls_back_to_defaults():
    cfg = parse_config("agents: [unclosed\n")
    assert cfg.agents is None and cfg.warnings


def test_round_trip_dict():
    cfg = parse_config("agents: [bug_logic]\nmin_severity: high\nexclude: ['x/*']\n")
    assert RepoConfig.from_dict(cfg.to_dict()) == cfg


def test_repo_cannot_enable_agent_disabled_on_server(monkeypatch):
    monkeypatch.setenv("ENABLED_AGENTS", "code_quality")
    assert [a.name for a in enabled_agents(["code_quality", "security"])] == ["code_quality"]


# ---- graph per agent set -----------------------------------------------------

def test_graph_for_subset_only_has_those_agents():
    g = orch.graph_for(RepoConfig(agents=("security",)))
    nodes = set(g.get_graph().nodes)
    assert "security" in nodes
    assert "code_quality" not in nodes and "bug_logic" not in nodes


# ---- chunk truncation notices --------------------------------------------------

def _file(name, size):
    return {"filename": name, "status": "added", "patch": None, "content": "x" * size}


def test_small_pr_has_no_warnings():
    chunks, warnings = orch._build_chunks([_file("a.py", 100)])
    assert len(chunks) == 1 and warnings == []


def test_oversized_file_reported():
    _, warnings = orch._build_chunks([_file("big.py", orch.CHUNK_CHARS + 10)])
    assert any("big.py" in w for w in warnings)


def test_too_many_chunks_reports_skipped_files(monkeypatch):
    monkeypatch.setattr(orch, "MAX_CHUNKS", 2)
    files = [_file(f"f{i}.py", orch.CHUNK_CHARS - 500) for i in range(4)]
    chunks, warnings = orch._build_chunks(files)
    assert len(chunks) == 2
    assert any("2 of 4 files were not reviewed" in w and "f3.py" in w for w in warnings)


# ---- end to end (mocked LLM) ---------------------------------------------------

FILES = [
    {"filename": "src/app.py", "status": "added",
     "patch": "@@ -0,0 +1,10 @@\n" + "\n".join(f"+line {i}" for i in range(1, 11)),
     "content": "\n".join(f"line {i}" for i in range(1, 11))},
    {"filename": "docs/notes.py", "status": "added",
     "patch": "@@ -0,0 +1,1 @@\n+x = 1", "content": "x = 1"},
]


@pytest.fixture
def fake_llm(monkeypatch):
    monkeypatch.setattr(orch, "TOOLS", {"ruff": lambda d: "ok", "eslint": lambda d: "ok", "semgrep": lambda d: "ok"})
    findings = [
        Finding(file="src/app.py", line=3, severity="low", category="style", message="Name too short", confidence=0.9),
        Finding(file="src/app.py", line=5, severity="high", category="bug", message="Divide by zero", confidence=0.9),
    ]

    def fake_get_llm():
        mock = MagicMock()

        def structured(schema, **kw):
            inner = MagicMock()
            if schema == AgentFindings:
                inner.invoke.return_value = AgentFindings(findings=findings)
            else:
                inner.invoke.side_effect = RuntimeError("skip reconcile")
            return inner

        mock.with_structured_output.side_effect = structured
        return mock

    monkeypatch.setattr(orch, "_get_llm", fake_get_llm)


def test_offline_review_applies_repo_config(fake_llm):
    cfg = parse_config("agents: [bug_logic]\nmin_severity: medium\nexclude: ['docs/**']\n")
    res = orch.run_review_offline(FILES, repo_config=cfg)
    assert [f["filename"] for f in res["files"]] == ["src/app.py"]
    assert {f["severity"] for f in res["final_findings"]} == {"high"}
    assert {a for f in res["final_findings"] for a in f.get("agents", [])} == {"bug_logic"}
    assert "min_severity: medium" in res["final_summary"]
    assert "exclude" in res["final_summary"]


def test_partial_review_banner_in_summary(fake_llm, monkeypatch):
    monkeypatch.setattr(orch, "MAX_CHUNKS", 1)
    monkeypatch.setattr(orch, "CHUNK_CHARS", 300)
    res = orch.run_review_offline(FILES)
    assert "Partial review" in res["final_summary"]
    assert "docs/notes.py" in res["final_summary"]


# ---- merge conflict handling (features 1, 2, 3) ------------------------------

def test_conflict_marker_scanner_emits_critical_finding(fake_llm):
    conflicted_file = [{
        "filename": "src/app.py",
        "status": "modified",
        "patch": (
            "@@ -1,5 +1,9 @@\n"
            " line 1\n"
            "+<<<<<<< HEAD\n"
            "+x = 1\n"
            "+=======\n"
            "+x = 2\n"
            "+>>>>>>> main\n"
            " line 2\n"
        ),
        "content": (
            "line 1\n"
            "<<<<<<< HEAD\n"
            "x = 1\n"
            "=======\n"
            "x = 2\n"
            ">>>>>>> main\n"
            "line 2\n"
        ),
    }]
    res = orch.run_review_offline(conflicted_file)
    conflict_hits = [f for f in res["final_findings"] if f.get("tool_ref") == "git-conflict-marker"]
    assert len(conflict_hits) == 1
    assert conflict_hits[0]["severity"] == "critical"
    assert conflict_hits[0]["line"] == 2
    assert conflict_hits[0]["confidence"] == 1.0
    assert "Unresolved conflict markers" in res["final_summary"]


def test_merge_conflict_warning_banner_when_mergeable_false(fake_llm):
    res = orch.run_review_offline(
        FILES,
        pr_data={"mergeable": False, "mergeable_state": "dirty", "base": {"ref": "main"}},
    )
    assert "Merge conflict detected" in res["final_summary"]
    assert "`main`" in res["final_summary"]
    assert len(res["final_findings"]) >= 1


def test_skip_on_conflict_parsed_and_short_circuits_review(monkeypatch):
    cfg = parse_config("skip_on_conflict: true\n")
    assert cfg.skip_on_conflict is True
    assert RepoConfig.from_dict(cfg.to_dict()).skip_on_conflict is True

    bad_cfg = parse_config("skip_on_conflict: 'yes'\n")
    assert bad_cfg.skip_on_conflict is False
    assert any("skip_on_conflict" in w for w in bad_cfg.warnings)

    llm_called = {"n": 0}

    def fail_if_called():
        llm_called["n"] += 1
        raise AssertionError("LLM should not be called when skip_on_conflict short-circuits")

    monkeypatch.setattr(orch, "_get_llm", fail_if_called)
    res = orch.run_review_offline(
        FILES,
        repo_config=cfg,
        pr_data={"mergeable": False, "base": {"ref": "develop"}},
    )
    assert llm_called["n"] == 0
    assert res["final_findings"] == []
    assert "Merge conflict detected" in res["final_summary"]
    assert "Review skipped (`skip_on_conflict: true`)" in res["final_summary"]


def test_unknown_mergeable_state_refreshed_from_github(monkeypatch):
    import app.github_integration as gi
    from app.findings import has_merge_conflict

    fake_pr = MagicMock(mergeable=False, mergeable_state="dirty")
    monkeypatch.setattr(gi, "_get_repo_and_pr", lambda payload: (MagicMock(), fake_pr))

    payload = {
        "repository": {"full_name": "org/repo"},
        "pull_request": {"number": 10, "mergeable": None, "mergeable_state": "unknown"},
    }
    pr_dict = gi.check_pr_mergeable(payload)
    assert pr_dict["mergeable"] is False
    assert pr_dict["mergeable_state"] == "dirty"
    assert has_merge_conflict(pr_dict) is True


def test_merged_pr_never_flagged_as_merge_conflict(fake_llm):
    from app.findings import has_merge_conflict

    pr_data = {"merged": True, "mergeable": False, "mergeable_state": "dirty", "base": {"ref": "main"}}
    assert has_merge_conflict(pr_data) is False

    cfg = parse_config("skip_on_conflict: true\n")
    res = orch.run_review_offline(FILES, repo_config=cfg, pr_data=pr_data)
    assert "Merge conflict detected" not in res["final_summary"]
    assert "Review skipped" not in res["final_summary"]
    assert len(res["final_findings"]) >= 1

