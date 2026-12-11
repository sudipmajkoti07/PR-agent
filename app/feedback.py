"""Learning from reviewer feedback on PR Agent's inline comments.

Signals (harvested from the PR's review comments whenever the PR is reviewed again or merged):
- 👍 / 👎 reactions on an inline comment posted by this app;
- replies in the comment thread such as "false positive", "not an issue", "/pragent ignore".

Every inline comment carries a hidden, base64-encoded marker describing the finding(s) it contains,
so a reaction can be mapped back to the finding's category, tool rule and message without extra
state. Feedback is stored per repository (`finding_feedback` table) and aggregated into rules:

- a finding that matches a rule with a net negative score >= FEEDBACK_SUPPRESS_THRESHOLD is
  suppressed (listed only as a count in the summary notes);
- `critical` and `security` findings are never suppressed; they are kept with a "disputed" note;
- rejected findings are also shown to the agents (as untrusted data) so they avoid similar reports.
"""
import base64
import hashlib
import json
import logging
import os
import re
from difflib import SequenceMatcher
from typing import Dict, Iterable, List, Optional, Tuple

from app.findings import norm_category

logger = logging.getLogger(__name__)

META_RE = re.compile(r"<!-- pr-agent:meta=([A-Za-z0-9_\-=]+) -->")
MAX_META_MESSAGE = 240
MESSAGE_MATCH_RATIO = 0.72
MAX_PROMPT_RULES = 12

# Replies (from humans) in a bot comment thread that mark the finding as wrong / right.
NEGATIVE_REPLY_RE = re.compile(
    r"(false[\s-]?positive|not an? (?:issue|bug|problem)|not relevant|won'?t fix|wontfix|"
    r"/pragent\s+ignore|intended behaviou?r|by design|\U0001F44E)",
    re.IGNORECASE,
)
POSITIVE_REPLY_RE = re.compile(r"(good catch|nice catch|great catch|\U0001F44D)", re.IGNORECASE)


def learning_enabled() -> bool:
    return os.getenv("FEEDBACK_LEARNING", "true").lower() in ("1", "true", "yes")


def suppress_threshold() -> int:
    try:
        return max(1, int(os.getenv("FEEDBACK_SUPPRESS_THRESHOLD", "2")))
    except ValueError:
        return 2


# --------------------------------------------------------------------------- comment marker
def _norm_tool(ref: Optional[str]) -> str:
    return " ".join((ref or "").lower().split())


def _norm_msg(msg: Optional[str]) -> str:
    return " ".join((msg or "").lower().split())


def meta_marker(items: List[dict]) -> str:
    """Hidden marker embedded in an inline comment so feedback on it can be attributed later."""
    meta = [
        {
            "c": norm_category(f.get("category")),
            "t": (f.get("tool_ref") or "")[:200],
            "s": f.get("severity") or "info",
            "m": (f.get("message") or "")[:MAX_META_MESSAGE],
        }
        for f in items
    ]
    raw = json.dumps(meta, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return f"<!-- pr-agent:meta={base64.urlsafe_b64encode(raw).decode('ascii')} -->"


def decode_meta(body: Optional[str]) -> List[dict]:
    m = META_RE.search(body or "")
    if not m:
        return []
    try:
        data = json.loads(base64.urlsafe_b64decode(m.group(1).encode("ascii")).decode("utf-8"))
    except (ValueError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    out = []
    for d in data:
        if isinstance(d, dict) and d.get("m"):
            out.append({
                "category": str(d.get("c") or "quality")[:100],
                "tool_ref": str(d.get("t") or "")[:500] or None,
                "severity": str(d.get("s") or "info")[:20],
                "message": str(d.get("m"))[:MAX_META_MESSAGE],
            })
    return out


def rule_key(category: Optional[str], tool_ref: Optional[str], message: Optional[str]) -> str:
    """Exact grouping key: the tool rule when present, else category + normalized message."""
    tool = _norm_tool(tool_ref)
    if tool:
        return "tool:" + hashlib.sha1(tool.encode("utf-8")).hexdigest()[:16]
    basis = f"{norm_category(category)}|{_norm_msg(message)[:160]}"
    return "msg:" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------- harvesting
def _raw(c) -> dict:
    raw = getattr(c, "raw_data", None)
    return raw if isinstance(raw, dict) else {}


def _user_type(c) -> str:
    raw_user = _raw(c).get("user")
    if isinstance(raw_user, dict) and raw_user.get("type"):
        return str(raw_user["type"])
    user = getattr(c, "user", None)
    return str(getattr(user, "type", None) or "")


def _in_reply_to(c) -> Optional[int]:
    val = _raw(c).get("in_reply_to_id")
    if val is None:
        val = getattr(c, "in_reply_to_id", None)
    return int(val) if val is not None else None


def _reactions(c) -> dict:
    r = _raw(c).get("reactions")
    if isinstance(r, dict):
        return r
    r = getattr(c, "reactions", None)
    return r if isinstance(r, dict) else {}


def extract_feedback(comments: Iterable, pr_number: Optional[int] = None) -> List[dict]:
    """Turns a PR's review comments into feedback rows (one per finding inside a bot comment).

    Only comments written by a Bot account that carry our meta marker count, so a human cannot forge
    a "finding" to suppress. Human replies in the thread add a dismissal or a confirmation.
    """
    comments = list(comments)
    own: Dict[int, Tuple[object, List[dict]]] = {}
    for c in comments:
        meta = decode_meta(getattr(c, "body", ""))
        cid = getattr(c, "id", None)
        if meta and cid is not None and _user_type(c) == "Bot":
            own[int(cid)] = (c, meta)
    if not own:
        return []

    replies_neg: Dict[int, int] = {}
    replies_pos: Dict[int, int] = {}
    for c in comments:
        parent = _in_reply_to(c)
        if parent is None or parent not in own or _user_type(c) == "Bot":
            continue
        body = getattr(c, "body", "") or ""
        if NEGATIVE_REPLY_RE.search(body):
            replies_neg[parent] = replies_neg.get(parent, 0) + 1
        elif POSITIVE_REPLY_RE.search(body):
            replies_pos[parent] = replies_pos.get(parent, 0) + 1

    rows: List[dict] = []
    for cid, (c, meta) in own.items():
        reactions = _reactions(c)
        up = int(reactions.get("+1") or 0) + replies_pos.get(cid, 0)
        down = int(reactions.get("-1") or 0)
        dismissed = replies_neg.get(cid, 0) > 0
        if not (up or down or dismissed):
            continue
        for idx, m in enumerate(meta):
            rows.append({
                "comment_id": cid,
                "finding_index": idx,
                "pr_number": pr_number,
                "category": m["category"],
                "tool_ref": m["tool_ref"],
                "severity": m["severity"],
                "message": m["message"],
                "upvotes": up,
                "downvotes": down,
                "dismissed": dismissed,
            })
    return rows


# --------------------------------------------------------------------------- rules
def row_score(row: dict) -> int:
    """Net negative score of one feedback row (a dismissal reply weighs like one 👎)."""
    return int(row.get("downvotes") or 0) + (1 if row.get("dismissed") else 0) - int(row.get("upvotes") or 0)


def build_rules(rows: Iterable[dict]) -> List[dict]:
    """Aggregates feedback rows by `rule_key` (and merges near-identical non-tool messages)."""
    rules: Dict[str, dict] = {}
    msg_rules: List[dict] = []
    for r in rows:
        cat = norm_category(r.get("category"))
        tool = (r.get("tool_ref") or "").strip() or None
        msg = r.get("message") or ""
        key = rule_key(cat, tool, msg)
        rule = rules.get(key)
        if rule is None and not tool and msg:
            norm_m = _norm_msg(msg)
            for cand in msg_rules:
                if cand["category"] != cat:
                    continue
                sm = SequenceMatcher(None, cand["_norm_msg"], norm_m)
                if sm.real_quick_ratio() >= MESSAGE_MATCH_RATIO and sm.quick_ratio() >= MESSAGE_MATCH_RATIO and sm.ratio() >= MESSAGE_MATCH_RATIO:
                    rule = cand
                    break
        if rule is None:
            rule = {
                "key": key,
                "category": cat,
                "tool_ref": tool,
                "message": msg,
                "score": 0,
                "prs": set(),
                "_norm_msg": _norm_msg(msg),
            }
            rules[key] = rule
            if not tool:
                msg_rules.append(rule)
        rule["score"] += row_score(r)
        if r.get("pr_number") is not None:
            rule["prs"].add(r["pr_number"])
    out = []
    for rule in rules.values():
        out.append({
            "key": rule["key"],
            "category": rule["category"],
            "tool_ref": rule["tool_ref"],
            "message": rule["message"],
            "score": rule["score"],
            "prs": len(rule["prs"]),
        })
    return sorted(out, key=lambda r: (-r["score"], r["key"]))


def match_rule(finding: dict, rules: List[dict]) -> Optional[dict]:
    """The rule a finding falls under: same tool rule, or same category with similar wording."""
    tool = _norm_tool(finding.get("tool_ref"))
    cat = norm_category(finding.get("category"))
    msg = _norm_msg(finding.get("message"))
    best, best_ratio = None, 0.0
    for rule in rules:
        rtool = _norm_tool(rule.get("tool_ref"))
        if tool and rtool:
            if tool == rtool:
                return rule
            continue
        if rule.get("category") != cat or not msg:
            continue
        sm = SequenceMatcher(None, _norm_msg(rule.get("message")), msg)
        if sm.real_quick_ratio() < MESSAGE_MATCH_RATIO or sm.quick_ratio() < MESSAGE_MATCH_RATIO:
            continue
        ratio = sm.ratio()
        if ratio >= MESSAGE_MATCH_RATIO and ratio > best_ratio:
            best, best_ratio = rule, ratio
    return best


def _protected(f: dict) -> bool:
    return f.get("severity") == "critical" or norm_category(f.get("category")) == "security"


def apply_feedback(
    findings: List[dict], rules: List[dict], threshold: Optional[int] = None,
) -> Tuple[List[dict], List[dict]]:
    """Returns `(kept, suppressed)`.

    Findings matching a rule rejected at least `threshold` times are suppressed, except protected
    (critical / security) ones, which are kept with a "disputed" resolution note.
    """
    if not rules or not findings:
        return list(findings), []
    limit = suppress_threshold() if threshold is None else threshold
    kept, suppressed = [], []
    for f in findings:
        rule = match_rule(f, rules)
        if rule is None or rule["score"] < limit:
            kept.append(f)
            continue
        if _protected(f):
            note = f"previously disputed by reviewers ({rule['score']} 👎); kept because it is {f.get('severity')}/security"
            prev = f.get("resolution_note")
            f["resolution_note"] = f"{prev}; {note}" if prev else note
            kept.append(f)
        else:
            f["feedback_rule"] = rule["key"]
            suppressed.append(f)
    return kept, suppressed


def prompt_examples(rules: List[dict], limit: int = MAX_PROMPT_RULES) -> str:
    """Bullet list of findings this repository's reviewers rejected (for the agent prompts)."""
    lines = []
    for rule in rules:
        if rule["score"] <= 0:
            continue
        tool = f" [{rule['tool_ref']}]" if rule.get("tool_ref") else ""
        msg = " ".join((rule.get("message") or "").split())[:160]
        lines.append(f"- ({rule['category']}{tool}) {msg}")
        if len(lines) >= limit:
            break
    return "\n".join(lines)
