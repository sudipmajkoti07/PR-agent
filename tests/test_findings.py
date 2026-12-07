"""Unit tests for app.findings (diff validation, confidence filtering, severity & conflict rules)."""
import pytest

from app.findings import (
    apply_severity_rules,
    confidence_of,
    has_tool_evidence,
    norm_category,
    rank_key,
    validate_findings,
    verify_tool_refs,
)

PATCH = "@@ -0,0 +1,10 @@\n" + "\n".join("+line" for _ in range(10))
CHANGED_FILES = {
    "src/app.py": {"filename": "src/app.py", "status": "modified", "patch": PATCH},
    "README.md": {"filename": "README.md", "status": "modified", "patch": None},  # no patch available
}


def test_confidence_of_and_norm_category():
    assert confidence_of({"confidence": 0.85}) == 0.85
    assert confidence_of({"confidence": "0.9"}) == 0.9
    assert confidence_of({"confidence": "invalid"}) == 0.7  # default fallback
    assert confidence_of({}) == 0.7

    assert norm_category("sql_injection") == "security"
    assert norm_category("security_auth") == "security"
    assert norm_category("logic_error") == "bug"
    assert norm_category("code_style") == "quality"


def test_validate_findings_drops_non_pr_files():
    findings = [{"file": "other/file.py", "line": 2, "confidence": 0.9}]
    kept, dropped = validate_findings(findings, CHANGED_FILES)
    assert len(kept) == 0
    assert dropped.get("not_in_pr") == 1


def test_validate_findings_drops_off_diff_lines_and_snaps():
    findings = [
        {"file": "src/app.py", "line": 5, "confidence": 0.8},        # exact line inside diff 1..10
        {"file": "src/app.py", "line": 12, "confidence": 0.8},       # within tolerance 3 of line 10 -> snapped to 10
        {"file": "src/app.py", "line": 50, "confidence": 0.8},       # far off diff -> dropped
        {"file": "README.md", "line": 20, "confidence": 0.8},        # file with no patch -> kept
    ]
    kept, dropped = validate_findings(findings, CHANGED_FILES)
    assert len(kept) == 3
    assert dropped.get("off_diff") == 1
    assert kept[0]["line"] == 5
    assert kept[1]["line"] == 10  # snapped
    assert kept[2]["file"] == "README.md"


def test_validate_findings_filters_low_confidence_without_tool_evidence():
    findings = [
        {"file": "src/app.py", "line": 2, "confidence": 0.3},                         # no tool_ref -> dropped
        {"file": "src/app.py", "line": 3, "confidence": 0.3, "tool_ref": "ruff F401"},  # tool_ref present -> kept
        {"file": "src/app.py", "line": 4, "confidence": 0.7},                         # >= min_confidence (0.5) -> kept
    ]
    kept, dropped = validate_findings(findings, CHANGED_FILES)
    assert len(kept) == 2
    assert dropped.get("low_confidence") == 1
    assert kept[0]["line"] == 3
    assert kept[1]["line"] == 4


def test_verify_tool_refs_clears_hallucinated_evidence():
    static_results = {
        "ruff": "src/app.py:3:1: F401 `os` imported but unused",
        "semgrep": "src/app.py:7: [ERROR] python.lang.security.audit.eval-detected.eval-detected - eval found",
    }
    findings = [
        {"file": "src/app.py", "line": 3, "tool_ref": "ruff F401"},                  # valid
        {"file": "src/app.py", "line": 7, "tool_ref": "semgrep eval-detected"},      # valid (shortened id)
        {"file": "src/app.py", "line": 9, "tool_ref": "ruff E999"},                  # fake rule -> cleared
        {"file": "src/app.py", "line": 2, "tool_ref": "eslint no-eval"},              # eslint not in static_results -> cleared
    ]
    verified = verify_tool_refs(findings, static_results)
    assert verified[0]["tool_ref"] == "ruff F401"
    assert verified[1]["tool_ref"] == "semgrep eval-detected"
    assert verified[2]["tool_ref"] is None
    assert verified[3]["tool_ref"] is None


def test_apply_severity_rules_boosts_agreement():
    f = {
        "file": "src/app.py", "line": 5, "severity": "medium",
        "confidence": 0.7, "agents": ["code_quality", "bug_logic"],
    }
    res = apply_severity_rules([f])[0]
    assert res["severity"] == "high"  # medium -> high
    assert res["confidence"] == 0.8   # 0.7 + 0.1 boost
    assert "severity raised one level" in res.get("resolution_note", "")


def test_apply_severity_rules_caps_low_confidence_without_tool():
    f_high = {"file": "src/app.py", "line": 2, "severity": "high", "confidence": 0.45}
    res_high = apply_severity_rules([f_high])[0]
    assert res_high["severity"] == "medium"  # capped at medium
    assert "severity capped at medium" in res_high.get("resolution_note", "")

    # With tool evidence, severity should not be capped even if confidence is low
    f_tool = {"file": "src/app.py", "line": 2, "severity": "high", "confidence": 0.45, "tool_ref": "semgrep rule"}
    res_tool = apply_severity_rules([f_tool])[0]
    assert res_tool["severity"] == "high"


def test_rank_key_priorities():
    tool_backed = {"category": "quality", "severity": "low", "tool_ref": "ruff F401", "confidence": 0.5}
    security_no_tool = {"category": "security", "severity": "critical", "confidence": 0.9}
    bug_high = {"category": "bug", "severity": "high", "confidence": 0.8}
    quality_high = {"category": "quality", "severity": "high", "confidence": 0.8}

    # Tool evidence wins over anything without tool evidence
    assert rank_key(tool_backed) < rank_key(security_no_tool)

    # Among non-tool: category priority security > bug > quality
    assert rank_key(security_no_tool) < rank_key(bug_high)
    assert rank_key(bug_high) < rank_key(quality_high)


def test_apply_severity_rules_enforces_tool_base_severity():
    semgrep_finding = {
        "file": "src/app.py", "line": 7, "severity": "medium", "category": "security",
        "confidence": 0.9, "tool_ref": "semgrep [ERROR] sql-injection",
    }
    ruff_style = {
        "file": "src/app.py", "line": 3, "severity": "high", "category": "quality",
        "confidence": 0.9, "tool_ref": "ruff E501",
    }
    res = apply_severity_rules([semgrep_finding, ruff_style])
    assert res[0]["severity"] == "high"
    assert "Semgrep ERROR" in res[0].get("resolution_note", "")
    assert res[1]["severity"] == "low"
    assert "Ruff style rule" in res[1].get("resolution_note", "")


def test_validate_findings_normalizes_backslash_and_relative_paths():
    findings = [
        {"file": "src\\app.py", "line": 3, "confidence": 0.8},
        {"file": "./src/app.py", "line": 4, "confidence": 0.8},
    ]
    kept, dropped = validate_findings(findings, CHANGED_FILES)
    assert len(kept) == 2
    assert dropped == {}
    assert kept[0]["file"] == "src/app.py"
    assert kept[1]["file"] == "src/app.py"


def test_verify_tool_refs_handles_brackets_and_windows_paths():
    static_results = {
        "ruff": "src/app.py:3:1: F401 unused import",
        "semgrep": "src/app.py:7: [ERROR] python.lang.security.audit.eval-detected - eval found",
    }
    findings = [
        {"file": "src\\app.py", "line": 3, "tool_ref": "ruff (F401)"},
        {"file": "./src/app.py", "line": 7, "tool_ref": "semgrep [ERROR] eval-detected"},
    ]
    verified = verify_tool_refs(findings, static_results)
    assert verified[0]["tool_ref"] == "ruff (F401)"
    assert verified[1]["tool_ref"] == "semgrep [ERROR] eval-detected"


def test_verify_tool_refs_rejects_spoofed_generic_cross_file_and_conflict_refs():
    static_results = {
        "ruff": "src/app.py:3:1: F401 unused import\nsrc/other.py:3:1: E501 line too long",
        "semgrep": "src/app.py:7: [ERROR] python.lang.security.audit.eval-detected - eval found",
    }
    findings = [
        {"file": "src/app.py", "line": 7, "tool_ref": "semgrep [ERROR] fake-rule"},   # generic ERROR must not match
        {"file": "src/app.py", "line": 3, "tool_ref": "ruff"},                        # bare tool name rejected
        {"file": "src/app.py", "line": 3, "tool_ref": "ruff unused"},                 # message prose, not rule id
        {"file": "src/app.py", "line": 3, "tool_ref": "ruff E501"},                   # rule belongs to src/other.py
        {"file": "src/app.py", "line": 50, "tool_ref": "ruff F401"},                  # wrong line (far from line 3)
        {"file": "src/app.py", "line": 2, "tool_ref": "git-conflict-marker"},         # spoofed conflict marker
    ]
    verified = verify_tool_refs(findings, static_results)
    assert [f["tool_ref"] for f in verified] == [None] * len(findings)

    # Real conflict marker verified only at actual conflict location
    real_and_fake = [
        {"file": "src/app.py", "line": 2, "tool_ref": "git-conflict-marker"},
        {"file": "src/app.py", "line": 40, "tool_ref": "git-conflict-marker"},
    ]
    checked = verify_tool_refs(real_and_fake, {}, conflict_locations={("src/app.py", 2)})
    assert checked[0]["tool_ref"] == "git-conflict-marker"
    assert checked[1]["tool_ref"] is None


