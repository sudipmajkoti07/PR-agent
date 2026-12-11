"""Unit tests for all 4 merge conflict handling features (offline, no network/LLM/DB):

1. Exact conflicting files & hunks (3-way diff3 merge + committed markers + GitHub context).
2. AI conflict resolution suggestions (structured output, redaction/syntax/marker safety, orchestrator).
3. `/pragent resolve` webhook command, authorization, 2-parent merge commit & helper PR creation.
4. Reliable `mergeable` polling with cache eviction on async GitHub `unknown` states.
"""
import hashlib
import hmac
import json
import os
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from github import GithubException

os.environ.setdefault("DATABASE_URL", "")
os.environ.setdefault("GITHUB_WEBHOOK_SECRET", "test-secret-123")
os.environ.setdefault("INLINE_WORKER", "false")

from app.agents import orchestrator as orch
import app.conflict_resolver as cr
import app.github_integration as gi
import app.review_service as rs
from app.repo_config import RepoConfig, parse_config
from app.schemas import AgentFindings, FileConflictResolution, Finding, HunkResolution


def _sign(body: bytes, secret: str = "test-secret-123") -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), msg=body, digestmod=hashlib.sha256).hexdigest()


# --------------------------------------------------------------------------- 1. 3-way merge & markers
class TestThreeWayMerge:
    def test_non_overlapping_edits_merge_cleanly(self):
        ancestor = "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n"
        ours = "a = 10\nb = 2\nc = 3\nd = 4\ne = 5\n"
        theirs = "a = 1\nb = 2\nc = 3\nd = 4\ne = 50\n"
        cf = cr.three_way_merge("app.py", ancestor, ours, theirs)
        assert not cf.is_conflicted
        assert cf.conflict_type == "clean"
        assert cf.clean_merged_content == "a = 10\nb = 2\nc = 3\nd = 4\ne = 50\n"

    def test_identical_edits_converge_without_conflict(self):
        ancestor = "x = 1\ny = 2\n"
        ours = "x = 99\ny = 2\n"
        theirs = "x = 99\ny = 2\n"
        cf = cr.three_way_merge("app.py", ancestor, ours, theirs)
        assert not cf.is_conflicted
        assert cf.clean_merged_content == "x = 99\ny = 2\n"

    def test_overlapping_edits_emit_exact_hunks_and_reconstruct(self):
        ancestor = "def calc(x):\n    rate = 1\n    mid = x\n    tax = 2\n    return mid * rate + tax\n"
        ours = "def calc(x):\n    rate = 1.5\n    mid = x\n    tax = 2.5\n    return mid * rate + tax\n"
        theirs = "def calc(x):\n    rate = 2.0\n    mid = x\n    tax = 3.0\n    return mid * rate + tax\n"
        cf = cr.three_way_merge("calc.py", ancestor, ours, theirs, ours_label="feat", theirs_label="main")
        assert cf.is_conflicted
        assert len(cf.hunks) == 2
        assert cf.hunks[0].ours_start_line == 2
        assert cf.hunks[0].ours_code == "    rate = 1.5"
        assert cf.hunks[0].theirs_code == "    rate = 2.0"
        assert cf.hunks[1].ours_start_line == 4
        assert cf.hunks[1].ours_code == "    tax = 2.5"
        assert cf.hunks[1].theirs_code == "    tax = 3.0"

        rebuilt = cr.apply_resolutions_to_file(cf, [
            {"hunk_index": 0, "resolved_code": "    rate = 2.0"},
            {"hunk_index": 1, "resolved_code": "    tax = 3.0"},
        ])
        assert rebuilt == theirs

    def test_add_add_and_modify_delete_conflicts(self):
        add_cf = cr.three_way_merge("new.py", None, "a = 1\n", "a = 2\n")
        assert add_cf.conflict_type == "add_add"
        assert len(add_cf.hunks) == 1

        md_cf = cr.three_way_merge("old.py", "x = 1\n", None, "x = 2\n")
        assert md_cf.conflict_type == "modify_delete"
        assert md_cf.needs_human_review is True
        assert md_cf.safe_to_commit is False

    def test_extract_committed_conflicts_two_way_and_diff3(self):
        content = (
            "top = 0\n"
            "<<<<<<< HEAD\n"
            "x = 1\n"
            "||||||| base\n"
            "x = 0\n"
            "=======\n"
            "x = 2\n"
            ">>>>>>> main\n"
            "bottom = 3\n"
        )
        cf = cr.extract_committed_conflicts("mod.py", content)
        assert cf is not None
        assert cf.conflict_type == "committed_marker"
        assert len(cf.hunks) == 1
        h = cf.hunks[0]
        assert h.ours_code == "x = 1"
        assert h.ancestor_code == "x = 0"
        assert h.theirs_code == "x = 2"
        rebuilt = cr.apply_resolutions_to_file(cf, [{"hunk_index": 0, "resolved_code": "x = 3"}])
        assert rebuilt == "top = 0\nx = 3\nbottom = 3\n"


# --------------------------------------------------------------------------- 2. AI resolution & safety
class TestAIConflictResolution:
    def _mock_llm(self, resolution: FileConflictResolution, captured_msgs=None):
        def factory():
            mock = MagicMock()

            def structured(schema, **kw):
                inner = MagicMock()

                def invoke(msgs):
                    if captured_msgs is not None:
                        captured_msgs.append(msgs)
                    return resolution

                inner.invoke.side_effect = invoke
                return inner

            mock.with_structured_output.side_effect = structured
            return mock

        return factory

    def test_resolves_hunk_validates_syntax_and_marks_safe(self):
        cf = cr.three_way_merge("calc.py", "def f():\n    return 1\n", "def f():\n    return 2\n", "def f():\n    return 3\n")
        res_obj = FileConflictResolution(
            resolutions=[HunkResolution(
                hunk_index=0,
                resolved_code="```python\n    return 2 + 3\n```",
                strategy="combine_both",
                explanation="Combined both return adjustments.",
                confidence=0.9,
                needs_human_review=False,
            )],
            file_summary="Combined return expressions cleanly.",
        )
        cr.resolve_file_conflicts(cf, self._mock_llm(res_obj), base_ref="main", head_ref="feat")
        assert cf.safe_to_commit is True
        assert cf.needs_human_review is False
        assert cf.syntax_error is None
        assert cf.resolved_content == "def f():\n    return 2 + 3\n"

    def test_blocks_auto_commit_on_syntax_error_markers_or_secrets(self):
        # Syntax error
        cf_syn = cr.three_way_merge("bad.py", "x = 1\n", "x = 2\n", "x = 3\n")
        bad_res = FileConflictResolution(
            resolutions=[HunkResolution(hunk_index=0, resolved_code="def broken(:", strategy="custom", explanation="oops", confidence=0.9)]
        )
        cr.resolve_file_conflicts(cf_syn, self._mock_llm(bad_res))
        assert cf_syn.syntax_error is not None
        assert cf_syn.safe_to_commit is False
        assert cf_syn.needs_human_review is True

        # Leftover conflict markers
        cf_mark = cr.three_way_merge("m.py", "x = 1\n", "x = 2\n", "x = 3\n")
        mark_res = FileConflictResolution(
            resolutions=[HunkResolution(hunk_index=0, resolved_code="<<<<<<< HEAD\nx = 2\n=======\nx = 3\n>>>>>>> main", strategy="custom", explanation="bad", confidence=0.9)]
        )
        cr.resolve_file_conflicts(cf_mark, self._mock_llm(mark_res))
        assert cf_mark.safe_to_commit is False
        assert cf_mark.resolution_error is not None

        # Redacted secret in hunk -> secret is redacted before LLM & auto-commit blocked
        captured = []
        cf_sec = cr.three_way_merge(
            "cfg.py",
            'API_KEY = "old"\n',
            'API_KEY = "sk-proj-supersecretkey123456789012345"\n',
            'API_KEY = "other"\n',
        )
        ok_res = FileConflictResolution(
            resolutions=[HunkResolution(hunk_index=0, resolved_code='API_KEY = "[REDACTED]"', strategy="keep_ours", explanation="kept", confidence=0.9)]
        )
        cr.resolve_file_conflicts(cf_sec, self._mock_llm(ok_res, captured_msgs=captured))
        assert cf_sec.has_redacted_secret is True
        assert cf_sec.safe_to_commit is False
        assert "supersecretkey" not in str(captured)

    def test_orchestrator_conflict_modes_and_skip_on_conflict_zero_llm(self, monkeypatch):
        monkeypatch.setattr(orch, "TOOLS", {"ruff": lambda d: "ok", "eslint": lambda d: "ok", "semgrep": lambda d: "ok"})
        files = [{
            "filename": "src/app.py",
            "status": "modified",
            "patch": "@@ -1,2 +1,2 @@\n def f():\n-    return 1\n+    return 2\n",
            "content": "def f():\n    return 2\n",
        }]
        conflict_inputs = [{
            "filename": "src/app.py",
            "ancestor": "def f():\n    return 1\n",
            "ours": "def f():\n    return 2\n",
            "theirs": "def f():\n    return 3\n",
        }]
        pr_data = {"mergeable": False, "mergeable_state": "dirty", "base": {"ref": "main"}, "head": {"ref": "feat"}}

        llm_schemas = []

        def fake_get_llm():
            mock = MagicMock()

            def structured(schema, **kw):
                inner = MagicMock()

                def invoke(msgs):
                    llm_schemas.append(schema)
                    if schema == AgentFindings:
                        return AgentFindings(findings=[])
                    if schema == FileConflictResolution:
                        return FileConflictResolution(
                            resolutions=[HunkResolution(
                                hunk_index=0,
                                resolved_code="    return 5",
                                strategy="combine_both",
                                explanation="Merged both updates.",
                                confidence=0.92,
                            )],
                            file_summary="Combined return values.",
                        )
                    raise RuntimeError("skip reconcile")

                inner.invoke.side_effect = invoke
                return inner

            mock.with_structured_output.side_effect = structured
            return mock

        monkeypatch.setattr(orch, "_get_llm", fake_get_llm)

        # Mode: suggest -> calls FileConflictResolution and includes AI suggestion + command tip
        res = orch.run_review_offline(
            files,
            repo_config=RepoConfig(agents=("code_quality",), conflict_resolution="suggest"),
            pr_data=pr_data,
            conflict_inputs=conflict_inputs,
        )
        assert FileConflictResolution in llm_schemas
        assert "Merge Conflict Analysis" in res["final_summary"]
        assert "return 5" in res["final_summary"]
        assert "/pragent resolve" in res["final_summary"]
        assert len(res["conflict_analysis"]) == 1

        # Mode: detect -> lists hunks without calling FileConflictResolution
        llm_schemas.clear()
        res_det = orch.run_review_offline(
            files,
            repo_config=RepoConfig(agents=("code_quality",), conflict_resolution="detect"),
            pr_data=pr_data,
            conflict_inputs=conflict_inputs,
        )
        assert FileConflictResolution not in llm_schemas
        assert "Merge Conflict Analysis" in res_det["final_summary"]
        assert "Detected only" in res_det["final_summary"]

        # Mode: skip_on_conflict=True -> 0 LLM calls, still lists conflicting file/hunks
        llm_schemas.clear()
        res_skip = orch.run_review_offline(
            files,
            repo_config=RepoConfig(agents=("code_quality",), skip_on_conflict=True, conflict_resolution="suggest"),
            pr_data=pr_data,
            conflict_inputs=conflict_inputs,
        )
        assert llm_schemas == []
        assert res_skip["skipped_on_conflict"] is True
        assert "Merge Conflict Analysis" in res_skip["final_summary"]


# --------------------------------------------------------------------------- 3. Command, Webhook, & Commit
class TestSlashCommandAndWebhook:
    def test_command_parser_modes_and_ignores_code_and_quotes(self):
        assert cr.parse_pragent_command("/pragent resolve") == {"name": "resolve", "mode": "default", "raw": "/pragent resolve"}
        assert cr.parse_pragent_command("Please run\n/pragent resolve --direct") == {"name": "resolve", "mode": "pr", "raw": "/pragent resolve --direct"}
        assert cr.parse_pragent_command("/pragent resolve --branch")["mode"] == "helper"
        assert cr.parse_pragent_command("/pragent resolve --dry-run")["mode"] == "dry_run"
        assert cr.parse_pragent_command("/pragent conflicts")["mode"] == "dry_run"
        assert cr.parse_pragent_command("> /pragent resolve") is None
        assert cr.parse_pragent_command("```\n/pragent resolve\n```") is None

    def test_issue_comment_webhook_routing_and_dedup(self, monkeypatch):
        monkeypatch.setenv("INLINE_WORKER", "false")
        monkeypatch.setattr("app.main.SessionLocal", None)
        monkeypatch.setattr("app.database.SessionLocal", None)
        monkeypatch.setattr("app.main.GITHUB_WEBHOOK_SECRET", "test-secret-123")
        import app.main as m
        m._SEEN_DELIVERIES.clear()

        bg = []
        monkeypatch.setattr("app.main.process_pr_review_background", lambda payload: bg.append(payload))
        client = TestClient(m.app)

        def post_signed(payload, event="issue_comment", delivery=None):
            body = json.dumps(payload).encode("utf-8")
            hdrs = {
                "Content-Type": "application/json",
                "X-GitHub-Event": event,
                "X-Hub-Signature-256": _sign(body),
            }
            if delivery:
                hdrs["X-GitHub-Delivery"] = delivery
            return client.post("/webhook", content=body, headers=hdrs)

        pr_comment = {
            "action": "created",
            "repository": {"full_name": "org/repo"},
            "installation": {"id": 99},
            "issue": {"number": 12, "title": "Fix", "pull_request": {"url": "https://api.github.com/..."}},
            "comment": {"id": 501, "body": "/pragent resolve --direct", "author_association": "OWNER", "user": {"login": "alice", "type": "User"}},
        }
        r1 = post_signed(pr_comment, delivery="cmd-deliv-1")
        assert r1.status_code == 200
        assert r1.json()["status"] == "accepted"
        assert r1.json()["action"] == "resolve_conflicts"
        assert r1.json()["mode"] == "pr"
        assert len(bg) == 1 and bg[0]["command"]["user"] == "alice"

        # Duplicate delivery ignored
        r_dup = post_signed(pr_comment, delivery="cmd-deliv-1")
        assert r_dup.json()["status"] == "duplicate"
        assert len(bg) == 1

        # Bot comment ignored
        bot_comment = json.loads(json.dumps(pr_comment))
        bot_comment["comment"]["user"]["type"] = "Bot"
        assert post_signed(bot_comment, delivery="cmd-deliv-2").json()["status"] == "ignored"

        # Plain issue (not a PR) ignored
        issue_only = json.loads(json.dumps(pr_comment))
        del issue_only["issue"]["pull_request"]
        assert post_signed(issue_only, delivery="cmd-deliv-3").json()["status"] == "ignored"
        m._SEEN_DELIVERIES.clear()


class TestConflictResolutionExecution:
    def _base_payload(self, mode="default", user="alice", assoc="OWNER"):
        return {
            "action": "resolve_conflicts",
            "repository": {"full_name": "org/repo"},
            "installation": {"id": 1},
            "pull_request": {"number": 7},
            "command": {"name": "resolve", "mode": mode, "raw": f"/pragent resolve", "user": user, "author_association": assoc},
        }

    def test_unauthorized_commenter_rejected_but_author_allowed_dry_run(self, monkeypatch):
        posted = []
        monkeypatch.setattr(rs, "post_pr_comment", lambda p, body: posted.append(body))
        monkeypatch.setattr(rs, "load_repo_config", lambda p: RepoConfig())
        monkeypatch.setattr(rs, "check_commenter_write_access", lambda p, u, a: False)
        monkeypatch.setattr(rs, "fetch_pull_request_payload", lambda p: {
            "number": 7, "state": "open", "merged": False, "user": {"login": "bob"},
            "base": {"ref": "main", "sha": "base111"}, "head": {"ref": "feat", "sha": "head111"},
        })

        # Non-writer cannot mutate
        out = rs.process_conflict_resolution(self._base_payload(mode="pr", user="bob", assoc="CONTRIBUTOR"))
        assert out["status"] == "unauthorized"
        assert "does not have write access" in posted[-1]

        # PR author CAN run --dry-run
        monkeypatch.setattr(rs, "fetch_pr_files", lambda p: [])
        monkeypatch.setattr(rs, "fetch_conflict_context", lambda p, pr_files=None: {"candidates": []})
        out_dry = rs.process_conflict_resolution(self._base_payload(mode="dry_run", user="bob", assoc="CONTRIBUTOR"))
        assert out_dry["status"] == "no_conflicts"

    def test_commit_creates_lossless_two_parent_merge_commit_and_helper_pr(self, monkeypatch):
        fake_repo = MagicMock()
        fake_repo.full_name = "org/repo"
        head_commit = SimpleNamespace(sha="head111", tree="head-tree-obj")
        base_commit = SimpleNamespace(sha="base222", tree="base-tree-obj")
        fake_repo.get_git_commit.side_effect = lambda sha: head_commit if sha == "head111" else base_commit
        fake_repo.get_git_tree.return_value = SimpleNamespace(tree=[
            SimpleNamespace(path="other_on_base.py", type="blob", sha="blob-other-999", mode="100644"),
            SimpleNamespace(path="renamed_new.py", type="blob", sha="blob-ren-888", mode="100755"),
        ])
        created_trees = []

        def fake_create_tree(elements, base_tree=None):
            created_trees.append((elements, base_tree))
            return "new-tree-obj"

        fake_repo.create_git_tree.side_effect = fake_create_tree
        fake_repo.create_git_commit.return_value = SimpleNamespace(sha="merge9999999")
        fake_repo.get_git_ref.side_effect = GithubException(404, {"message": "Not Found"}, None)
        fake_repo.get_pulls.return_value = []
        fake_repo.create_pull.return_value = SimpleNamespace(html_url="https://github.com/org/repo/pull/88")

        fake_pr = SimpleNamespace(number=7)
        monkeypatch.setattr(gi, "_get_repo_and_pr", lambda payload: (fake_repo, fake_pr))

        ctx = {
            "base_ref": "main",
            "head_ref": "feat",
            "base_sha": "base222",
            "head_sha": "head111",
            "merge_base_sha": "mb000",
            "is_fork": False,
            "base_compare_truncated": False,
            "skipped_overlap": [],
            "truncated_overlap": False,
            "base_only_changes": [
                {"filename": "other_on_base.py", "status": "modified", "previous_filename": None},
                {"filename": "deleted_on_base.py", "status": "removed", "previous_filename": None},
                {"filename": "renamed_new.py", "status": "renamed", "previous_filename": "renamed_old.py"},
            ],
        }
        res = gi.commit_conflict_resolution(
            {"repository": {"full_name": "org/repo"}, "pull_request": {"number": 7}},
            conflict_context=ctx,
            resolved_files={"shared.py": "x = 3\n"},
            clean_merged_files={"clean_both.py": "y = 4\n"},
            target="helper",
            pr_number=7,
            is_merge_commit=True,
        )
        assert res["status"] == "pr_created"
        assert res["commit_sha"] == "merge9999999"
        assert res["branch"] == "pr-agent/resolve-pr-7"
        assert res["resolution_pr_url"] == "https://github.com/org/repo/pull/88"

        # Verify 2-parent merge commit
        _, commit_kwargs = fake_repo.create_git_commit.call_args
        assert commit_kwargs["parents"] == [head_commit, base_commit]

        # Verify tree preserved base-only modification, deletion, rename, clean merge, and AI fix
        elements, base_tree = created_trees[0]
        assert base_tree == "head-tree-obj"
        by_path = {e._InputGitTreeElement__path: e for e in elements}
        assert set(by_path.keys()) == {
            "other_on_base.py", "deleted_on_base.py", "renamed_old.py", "renamed_new.py", "clean_both.py", "shared.py",
        }
        assert by_path["other_on_base.py"]._InputGitTreeElement__sha == "blob-other-999"
        assert by_path["deleted_on_base.py"]._InputGitTreeElement__sha is None
        assert by_path["renamed_old.py"]._InputGitTreeElement__sha is None
        assert by_path["renamed_new.py"]._InputGitTreeElement__mode == "100755"
        assert by_path["shared.py"]._InputGitTreeElement__content == "x = 3\n"

    def test_direct_push_checks_head_sha_and_falls_back_on_403(self, monkeypatch):
        fake_repo = MagicMock()
        fake_repo.full_name = "org/repo"
        fake_repo.get_git_commit.return_value = SimpleNamespace(sha="head111", tree="t")
        fake_repo.create_git_tree.return_value = "nt"
        fake_repo.create_git_commit.return_value = SimpleNamespace(sha="newsha123")
        fake_pr = SimpleNamespace(number=7)
        monkeypatch.setattr(gi, "_get_repo_and_pr", lambda payload: (fake_repo, fake_pr))

        # Optimistic concurrency guard: head moved on
        stale_ref = MagicMock(object=SimpleNamespace(sha="moved999"))
        fake_repo.get_git_ref.return_value = stale_ref
        ctx = {"base_ref": "main", "head_ref": "feat", "base_sha": "b1", "head_sha": "head111", "is_fork": False}
        out_stale = gi.commit_conflict_resolution(
            {"pull_request": {"number": 7}}, ctx, {"a.py": "x = 1\n"}, target="pr", pr_number=7, is_merge_commit=False,
        )
        assert out_stale["status"] == "error"
        assert "moved on" in out_stale["message"]

        # Branch protection 403 -> falls back to helper PR
        protected_ref = MagicMock(object=SimpleNamespace(sha="head111"))
        protected_ref.edit.side_effect = GithubException(403, {"message": "Protected branch"}, None)

        def get_ref(name):
            if name == "heads/feat":
                return protected_ref
            raise GithubException(404, {"message": "Not Found"}, None)

        fake_repo.get_git_ref.side_effect = get_ref
        fake_repo.get_pulls.return_value = []
        fake_repo.create_pull.return_value = SimpleNamespace(html_url="https://github.com/org/repo/pull/91")
        out_fb = gi.commit_conflict_resolution(
            {"pull_request": {"number": 7}}, ctx, {"a.py": "x = 1\n"}, target="pr", pr_number=7, is_merge_commit=False,
        )
        assert out_fb["status"] == "pr_created"
        assert "HTTP 403" in out_fb["fallback_reason"]

    def test_blocks_fork_and_skipped_lockfile_overlap(self, monkeypatch):
        monkeypatch.setattr(gi, "_get_repo_and_pr", lambda payload: (MagicMock(), SimpleNamespace(number=7)))
        fork_res = gi.commit_conflict_resolution(
            {"pull_request": {"number": 7}},
            {"base_ref": "main", "head_ref": "feat", "base_sha": "b", "head_sha": "h", "is_fork": True},
            {"a.py": "x = 1\n"},
            target="helper",
            pr_number=7,
        )
        assert fork_res["status"] == "blocked"
        assert "fork" in fork_res["message"].lower()

        lock_res = gi.commit_conflict_resolution(
            {"pull_request": {"number": 7}},
            {
                "base_ref": "main", "head_ref": "feat", "base_sha": "b", "head_sha": "h",
                "is_fork": False, "skipped_overlap": ["package-lock.json"],
            },
            {"a.py": "x = 1\n"},
            target="helper",
            pr_number=7,
            is_merge_commit=True,
        )
        assert lock_res["status"] == "blocked"
        assert "package-lock.json" in lock_res["message"]

    def test_fetch_conflict_context_separates_overlap_skipped_and_base_only(self, monkeypatch):
        fake_repo = MagicMock()
        fake_repo.full_name = "org/repo"
        fake_repo.default_branch = "main"
        fake_repo.get_branch.return_value = SimpleNamespace(commit=SimpleNamespace(sha="base_live"))

        def fake_compare(a, b):
            if (a, b) == ("base_live", "head_sha"):
                return SimpleNamespace(merge_base_commit=SimpleNamespace(sha="mb_sha"))
            if (a, b) == ("mb_sha", "base_live"):
                return SimpleNamespace(files=[
                    SimpleNamespace(filename="shared.py", status="modified", previous_filename=None),
                    SimpleNamespace(filename="package-lock.json", status="modified", previous_filename=None),
                    SimpleNamespace(filename="base_only.py", status="modified", previous_filename=None),
                ])
            if (a, b) == ("mb_sha", "head_sha"):
                return SimpleNamespace(files=[
                    SimpleNamespace(filename="shared.py", status="modified", previous_filename=None),
                    SimpleNamespace(filename="package-lock.json", status="modified", previous_filename=None),
                    SimpleNamespace(filename="head_only.py", status="added", previous_filename=None),
                ])
            raise AssertionError(f"Unexpected compare({a}, {b})")

        fake_repo.compare.side_effect = fake_compare
        blobs = {
            ("shared.py", "mb_sha"): "x = 1\n",
            ("shared.py", "head_sha"): "x = 2\n",
            ("shared.py", "base_live"): "x = 3\n",
        }
        monkeypatch.setattr(gi, "_read_many", lambda repo, paths, ref: {p: blobs.get((p, ref)) for p in paths})
        fake_pr = SimpleNamespace(
            number=7,
            head=SimpleNamespace(sha="head_sha", ref="feat", repo=SimpleNamespace(full_name="org/repo")),
            base=SimpleNamespace(sha="old_base", ref="main", repo=SimpleNamespace(full_name="org/repo")),
        )
        monkeypatch.setattr(gi, "_get_repo_and_pr", lambda payload: (fake_repo, fake_pr))

        ctx = gi.fetch_conflict_context({"repository": {"full_name": "org/repo"}, "pull_request": {"number": 7}})
        assert ctx["base_sha"] == "base_live"
        assert ctx["merge_base_sha"] == "mb_sha"
        assert ctx["skipped_overlap"] == ["package-lock.json"]
        assert [c["filename"] for c in ctx["base_only_changes"]] == ["base_only.py"]
        assert len(ctx["candidates"]) == 1
        assert ctx["candidates"][0] == {"filename": "shared.py", "ancestor": "x = 1\n", "ours": "x = 2\n", "theirs": "x = 3\n"}

    def test_low_confidence_direct_request_downgrades_to_helper_pr(self, monkeypatch):
        posted = []
        commit_calls = []
        monkeypatch.setattr(rs, "post_pr_comment", lambda p, body: posted.append(body))
        monkeypatch.setattr(rs, "load_repo_config", lambda p: RepoConfig(resolve_target="pr"))
        monkeypatch.setattr(rs, "check_commenter_write_access", lambda p, u, a: True)
        monkeypatch.setattr(rs, "fetch_pull_request_payload", lambda p: {
            "number": 7, "state": "open", "merged": False, "user": {"login": "alice"},
            "base": {"ref": "main", "sha": "b1"}, "head": {"ref": "feat", "sha": "h1"},
        })
        monkeypatch.setattr(rs, "fetch_pr_files", lambda p: [])
        monkeypatch.setattr(rs, "fetch_conflict_context", lambda p, pr_files=None: {
            "base_ref": "main", "head_ref": "feat", "base_sha": "b1", "head_sha": "h1",
            "is_fork": False, "base_only_changes": [],
            "candidates": [{"filename": "app.py", "ancestor": "x = 1\n", "ours": "x = 2\n", "theirs": "x = 3\n"}],
        })

        def fake_llm():
            m = MagicMock()
            inner = MagicMock()
            inner.invoke.return_value = FileConflictResolution(
                resolutions=[HunkResolution(
                    hunk_index=0, resolved_code="x = 2", strategy="keep_ours",
                    explanation="Ambiguous business rule.", confidence=0.45, needs_human_review=True,
                )],
            )
            m.with_structured_output.return_value = inner
            return m

        monkeypatch.setattr(rs, "_get_llm", fake_llm)

        def fake_commit(payload, **kw):
            commit_calls.append(kw)
            return {"status": "pr_created", "commit_sha": "abc1234", "branch": "pr-agent/resolve-pr-7", "resolution_pr_url": "https://github.com/org/repo/pull/99"}

        monkeypatch.setattr(rs, "commit_conflict_resolution", fake_commit)

        out = rs.process_conflict_resolution(self._base_payload(mode="pr", user="alice", assoc="OWNER"))
        assert out["status"] == "pr_created"
        assert commit_calls[0]["target"] == "helper"
        assert "low confidence" in out["fallback_reason"].lower()
        assert "resolution PR" in posted[-1]


# --------------------------------------------------------------------------- 4. Reliable mergeable polling & config
class TestMergeablePollingAndConfig:
    def test_polls_until_github_computes_mergeable_evicting_cache(self, monkeypatch):
        states = [
            MagicMock(mergeable=None, mergeable_state="unknown"),
            MagicMock(mergeable=None, mergeable_state="unknown"),
            MagicMock(mergeable=False, mergeable_state="dirty"),
        ]
        calls = {"n": 0}
        sleeps = []

        def fake_get_repo_and_pr(payload):
            idx = min(calls["n"], len(states) - 1)
            calls["n"] += 1
            return MagicMock(), states[idx]

        monkeypatch.setattr(gi, "_get_repo_and_pr", fake_get_repo_and_pr)
        monkeypatch.setattr(gi.time, "sleep", lambda s: sleeps.append(s))

        payload = {
            "repository": {"full_name": "org/repo"},
            "pull_request": {"number": 5, "mergeable": None, "mergeable_state": "unknown"},
        }
        with gi.github_review_session():
            pr_dict = gi.check_pr_mergeable(payload, max_attempts=4, delay_seconds=0.5)

        assert calls["n"] == 3
        assert sleeps == [0.5, 0.5]
        assert pr_dict["mergeable"] is False
        assert pr_dict["mergeable_state"] == "dirty"

    def test_polling_skips_merged_pr_and_fails_fast_on_error(self, monkeypatch):
        sleeps = []
        monkeypatch.setattr(gi.time, "sleep", lambda s: sleeps.append(s))

        merged_payload = {"pull_request": {"number": 1, "merged": True, "mergeable": None}}
        gi.check_pr_mergeable(merged_payload, max_attempts=4, delay_seconds=1.0)
        assert sleeps == []

        monkeypatch.setattr(gi, "_get_repo_and_pr", lambda p: (_ for _ in ()).throw(RuntimeError("no token")))
        err_payload = {"pull_request": {"number": 2, "mergeable": None, "mergeable_state": "unknown"}}
        gi.check_pr_mergeable(err_payload, max_attempts=4, delay_seconds=1.0)
        assert sleeps == []

    def test_repo_config_conflict_options_parse_and_round_trip(self):
        cfg = parse_config("conflict_resolution: detect\nresolve_target: pr\n")
        assert cfg.conflict_resolution == "detect"
        assert cfg.resolve_target == "pr"
        assert RepoConfig.from_dict(cfg.to_dict()) == cfg

        bad = parse_config("conflict_resolution: auto\nresolve_target: nowhere\n")
        assert bad.conflict_resolution == "suggest"
        assert bad.resolve_target == "helper"
        assert len(bad.warnings) == 2
