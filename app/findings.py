"""Deterministic validation and ranking rules for agent findings (no LLM involved).

Implements docs/proposal_addendum.md sections 3.2-3.5:
  * validate_findings  - drop hallucinated findings (file/line not in the diff) and low-confidence
                         findings that have no static-tool evidence; snap lines onto the diff.
  * rank_key           - which of two conflicting/duplicate findings survives a merge:
                         tool evidence wins, then category priority security > bug > quality,
                         then severity, then confidence.
  * apply_severity_rules - a finding reported by 2+ agents is raised one level and gains confidence;
                         low confidence caps severity at medium (unless backed by a static tool).

Tunables (environment): MIN_CONFIDENCE (default 0.5), VALIDATE_DIFF_LINES (default true).
"""
import os
import re
from collections import Counter
from typing import Dict, List, Optional, Tuple

from app.diff_utils import snap_line, valid_right_lines
from app.schemas import SEVERITY_ORDER

DEFAULT_CONFIDENCE = 0.7      # used when an agent did not report a usable confidence
AGREEMENT_BOOST = 0.1         # confidence gained when 2+ agents report the same issue
CAP_BELOW_CONFIDENCE = 0.6    # below this, severity is capped (no tool evidence)
SEVERITY_ASCENDING = ["info", "low", "medium", "high", "critical"]
CATEGORY_PRIORITY = {"security": 0, "bug": 1, "quality": 2}


def min_confidence() -> float:
    try:
        return float(os.getenv("MIN_CONFIDENCE", "0.5"))
    except ValueError:
        return 0.5


def validation_enabled() -> bool:
    return os.getenv("VALIDATE_DIFF_LINES", "true").lower() in ("1", "true", "yes")


def norm_category(raw: Optional[str]) -> str:
    """Maps the agents' free-text category onto quality | bug | security."""
    c = (raw or "").lower()
    if any(k in c for k in ("secur", "vuln", "inject", "secret", "xss", "auth", "cve", "dep")):
        return "security"
    if any(k in c for k in ("bug", "logic", "error", "edge", "race", "crash", "correct", "null")):
        return "bug"
    return "quality"


def confidence_of(f: dict) -> float:
    try:
        return max(0.0, min(1.0, float(f.get("confidence"))))
    except (TypeError, ValueError):
        return DEFAULT_CONFIDENCE


def has_tool_evidence(f: dict) -> bool:
    return bool((f.get("tool_ref") or "").strip())


def rank_key(f: dict) -> tuple:
    """Lower sorts first = wins a conflict: tool evidence, category priority, severity, confidence."""
    return (
        0 if has_tool_evidence(f) else 1,
        CATEGORY_PRIORITY.get(norm_category(f.get("category")), 9),
        SEVERITY_ORDER.get(f.get("severity"), 9),
        -confidence_of(f),
        f.get("file", ""),
        f.get("line") or 0,
    )


def _note(f: dict, text: str) -> None:
    prev = f.get("resolution_note")
    f["resolution_note"] = f"{prev}; {text}" if prev else text


_CONFLICT_START_RE = re.compile(r"^<{7}(?:\s.*)?$")
_CONFLICT_END_RE = re.compile(r"^>{7}(?:\s.*)?$")
_PATCH_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def has_merge_conflict(pr_data: Optional[dict]) -> bool:
    """True when GitHub reports the PR cannot be cleanly merged due to conflicts."""
    if not pr_data or pr_data.get("merged") is True:
        return False
    if pr_data.get("mergeable") is False:
        return True
    state = str(pr_data.get("mergeable_state") or "").strip().lower()
    return state in ("dirty", "conflicting")


def scan_conflict_markers(files: List[dict]) -> List[dict]:
    """Deterministically scans PR files for accidentally committed Git conflict markers."""
    findings: List[dict] = []
    for f in files or ():
        fname = f.get("filename")
        if not fname or f.get("status") == "removed":
            continue
        content = f.get("content")
        patch = f.get("patch")
        marker_lines: List[int] = []
        if content:
            in_conflict = False
            for idx, raw_line in enumerate(content.splitlines(), start=1):
                if _CONFLICT_START_RE.match(raw_line):
                    marker_lines.append(idx)
                    in_conflict = True
                elif _CONFLICT_END_RE.match(raw_line):
                    if in_conflict:
                        in_conflict = False
                    else:
                        marker_lines.append(idx)
            if patch and marker_lines:
                valid = valid_right_lines(patch)
                if valid:
                    snapped_lines: List[int] = []
                    for ln in marker_lines:
                        s = snap_line(ln, valid)
                        if s is not None and s not in snapped_lines:
                            snapped_lines.append(s)
                    marker_lines = snapped_lines
        elif patch:
            in_conflict = False
            cur_line: Optional[int] = None
            for raw_line in patch.splitlines():
                m = _PATCH_HUNK_RE.match(raw_line)
                if m:
                    cur_line = int(m.group(1))
                    continue
                if cur_line is None:
                    continue
                if raw_line.startswith("+") and not raw_line.startswith("+++"):
                    added = raw_line[1:]
                    if _CONFLICT_START_RE.match(added):
                        marker_lines.append(cur_line)
                        in_conflict = True
                    elif _CONFLICT_END_RE.match(added):
                        if in_conflict:
                            in_conflict = False
                        else:
                            marker_lines.append(cur_line)
                    cur_line += 1
                elif raw_line.startswith(" "):
                    cur_line += 1
        for ln in marker_lines:
            findings.append({
                "file": fname,
                "line": ln,
                "severity": "critical",
                "category": "bug",
                "agent": "bug_logic",
                "agents": ["bug_logic"],
                "message": "Unresolved Git merge conflict marker (`<<<<<<<` / `>>>>>>>`) committed in file.",
                "suggestion": "Resolve the merge conflict and remove all `<<<<<<<`, `=======`, and `>>>>>>>` markers before merging.",
                "confidence": 1.0,
                "tool_ref": "git-conflict-marker",
            })
    return findings


def verify_tool_refs(findings: List[dict], static_results: Optional[Dict[str, str]]) -> List[dict]:
    """Clears a `tool_ref` the static tools did not actually produce.

    A tool_ref only counts as evidence if the named tool's real output mentions the finding's file and
    (when the reference carries a rule id) that rule id. Otherwise an LLM could invent a reference to
    pass as "grounded" and bypass the confidence filter.
    """
    out = []
    for original in findings:
        f = dict(original)
        ref = (f.get("tool_ref") or "").strip()
        if ref:
            if ref == "git-conflict-marker":
                out.append(f)
                continue
            verified = False
            fname = (f.get("file") or "").replace("\\", "/").removeprefix("./")
            for tool, output in (static_results or {}).items():
                if tool.lower() not in ref.lower():
                    continue
                text = (output or "").replace("\\", "/")
                if fname and fname in text:
                    tokens = [t for t in re.split(r"[\s:,/\[\]()]+", ref) if t and t.lower() != tool.lower()]
                    tokens += [t.rsplit(".", 1)[-1] for t in tokens if "." in t]  # LLMs shorten semgrep ids
                    verified = not tokens or any(t in text for t in tokens)
                if verified:
                    break
            if not verified:
                f["tool_ref"] = None
        out.append(f)
    return out


def validate_findings(findings: List[dict], changed: Dict[str, dict], enabled: bool = True) -> Tuple[List[dict], Dict[str, int]]:
    """Filters hallucinated / speculative findings. Returns (kept findings, drop counts by reason).

    A finding is dropped when its file is not part of the PR ("not_in_pr"), when its line is not inside
    a changed diff hunk even after snapping +-3 lines ("off_diff"), or when its confidence is below
    MIN_CONFIDENCE and no static tool backs it ("low_confidence"). Kept findings get a normalised
    `confidence` and their line snapped onto a real diff line. Files without a patch (too large for
    GitHub to return one) cannot be line-checked and are kept.
    """
    kept: List[dict] = []
    dropped: Counter = Counter()
    threshold = min_confidence()
    valid_cache: Dict[str, set] = {}
    for original in findings:
        f = dict(original)
        f["confidence"] = confidence_of(f)
        raw_file = f.get("file")
        if raw_file and raw_file not in changed:
            norm_file = raw_file.replace("\\", "/")
            if norm_file.startswith("./"):
                norm_file = norm_file[2:]
            if norm_file in changed:
                f["file"] = norm_file
        if enabled:
            info = changed.get(f.get("file"))
            if info is None:
                dropped["not_in_pr"] += 1
                continue
            if info.get("patch"):
                valid = valid_cache.setdefault(f["file"], valid_right_lines(info["patch"]))
                snapped = snap_line(f.get("line"), valid)
                if snapped is None:
                    dropped["off_diff"] += 1
                    continue
                f["line"] = snapped
            if f["confidence"] < threshold and not has_tool_evidence(f):
                dropped["low_confidence"] += 1
                continue
        kept.append(f)
    return kept, dict(dropped)


_RUFF_STYLE_RE = re.compile(r"\b(?:E|W|I|N|D|Q|COM|UP)\d+\b")


def _is_semgrep_error(f: dict, semgrep_out: Optional[str]) -> bool:
    ref = (f.get("tool_ref") or "").lower()
    if "semgrep" not in ref:
        return False
    if "[error]" in ref:
        return True
    if semgrep_out:
        fname = (f.get("file") or "").replace("\\", "/")
        tokens = [t for t in re.split(r"[\s:,/\[\]]+", ref) if t and t != "semgrep"]
        tokens += [t.rsplit(".", 1)[-1] for t in tokens if "." in t]
        for ln in semgrep_out.replace("\\", "/").splitlines():
            if fname and fname in ln and "[ERROR]" in ln:
                ln_low = ln.lower()
                if not tokens or any(t in ln_low for t in tokens):
                    return True
        return False
    return norm_category(f.get("category")) == "security"


def _is_dep_audit_error(f: dict, dep_out: Optional[str]) -> bool:
    ref = (f.get("tool_ref") or "").lower()
    if "dep_audit" not in ref:
        return False
    if "[error]" in ref or "cve-" in ref or "ghsa-" in ref:
        return True
    if dep_out:
        fname = (f.get("file") or "").replace("\\", "/")
        tokens = [t for t in re.split(r"[\s:,/\[\]]+", ref) if t and t != "dep_audit"]
        for ln in dep_out.replace("\\", "/").splitlines():
            if fname and fname in ln and "[ERROR]" in ln:
                ln_low = ln.lower()
                if not tokens or any(t in ln_low for t in tokens):
                    return True
        return False
    return False


def apply_severity_rules(
    findings: List[dict], static_results: Optional[Dict[str, str]] = None,
) -> List[dict]:
    """Final, deterministic adjustments after de-duplication and LLM reconciliation (applied once)."""
    out = []
    semgrep_out = (static_results or {}).get("semgrep")
    dep_out = (static_results or {}).get("dep_audit")
    for original in findings:
        f = dict(original)
        conf = confidence_of(f)
        sev = f.get("severity") if f.get("severity") in SEVERITY_ASCENDING else "medium"
        agents = sorted({a for a in (f.get("agents") or [f.get("agent")]) if a})
        ref = (f.get("tool_ref") or "").strip()

        # Tool-rule base severity (proposal 3.5): Semgrep/dep_audit ERROR >= high; Ruff style rule = low.
        if ref and "ruff" in ref.lower() and _RUFF_STYLE_RE.search(ref):
            if SEVERITY_ASCENDING.index(sev) > SEVERITY_ASCENDING.index("low"):
                sev = "low"
                _note(f, f"base severity low: Ruff style rule ({ref})")
        elif _is_semgrep_error(f, semgrep_out):
            if SEVERITY_ASCENDING.index(sev) < SEVERITY_ASCENDING.index("high"):
                sev = "high"
                _note(f, "base severity high: Semgrep ERROR rule")
        elif _is_dep_audit_error(f, dep_out):
            if SEVERITY_ASCENDING.index(sev) < SEVERITY_ASCENDING.index("high"):
                sev = "high"
                _note(f, "base severity high: dep_audit ERROR rule")

        if len(agents) >= 2 and not f.get("boosted"):
            conf = min(1.0, conf + AGREEMENT_BOOST)
            idx = SEVERITY_ASCENDING.index(sev)
            if idx < len(SEVERITY_ASCENDING) - 1:
                sev = SEVERITY_ASCENDING[idx + 1]
                _note(f, f"severity raised one level: reported by {', '.join(agents)}")
            f["boosted"] = True

        if conf < CAP_BELOW_CONFIDENCE and not has_tool_evidence(f) \
                and SEVERITY_ASCENDING.index(sev) > SEVERITY_ASCENDING.index("medium"):
            sev = "medium"
            _note(f, f"severity capped at medium: low confidence ({conf:.2f})")

        f["severity"], f["confidence"] = sev, round(conf, 2)
        if agents:
            f["agents"] = agents
        out.append(f)
    return out
