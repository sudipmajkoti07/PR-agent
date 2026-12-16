"""Evaluation metrics (pure functions, no LLM calls).

Metric definitions follow docs/proposal_addendum.md section 2:
  * Recall            ground-truth issues matched by >=1 finding (same file, line within tolerance)
  * Precision (auto)  findings that match a ground-truth issue / findings. A strict LOWER BOUND, because a
                      valid issue nobody labelled counts as a miss. Human-judged precision (blind
                      relevance sheet) is computed separately in eval/judging.py.
  * Duplication rate  findings that near-duplicate an earlier finding in the same review / findings
  * Line accuracy     findings whose (file, line) is a real changed line of the diff (exact), and
                      "snappable" = within tolerance of one (what the posting layer can still anchor)
  * Category coverage per-category recall (quality / bug / security)
  * Latency / cost    seconds per review, tokens and estimated USD per review
"""
import os
import statistics
from collections import defaultdict
from difflib import SequenceMatcher
from typing import Dict, List, Optional

from app.diff_utils import snap_line, valid_right_lines
from app.findings import norm_category

LINE_TOLERANCE = 3          # +-lines for matching a finding to a ground-truth issue / snapping
DUP_LINE_WINDOW = 3         # findings this close in the same file may be duplicates...
DUP_SIMILARITY = 0.5        # ...if their messages are at least this similar
CATEGORIES = ("quality", "bug", "security")

# USD per 1M tokens (input, output). Override with EVAL_PRICE_IN / EVAL_PRICE_OUT.
PRICES = {
    # Google Gemini (output rate includes thinking tokens)
    "gemini-4-carbon": (4.00, 20.00),
    "gemini-4-neon": (3.00, 15.00),
    "gemini-4-hydrogen": (1.50, 7.50),
    "gemini-3.8-flash": (0.75, 3.75),      # intro rate through 2026-12-31 ($1.50 / $7.50 after)
    "gemini-3.6-flash": (0.75, 3.75),      # intro rate through 2026-12-31 ($1.50 / $7.50 after)
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3.1-pro": (2.00, 12.00),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    # Historical OpenAI (kept for re-reporting prior eval runs)
    "gpt-6.2-sol": (2.00, 10.00),
    "gpt-6.1-terra": (1.00, 5.00),
    "gpt-6-luna": (0.10, 0.50),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
}


def cost_usd(model: Optional[str], input_tokens: int, output_tokens: int) -> float:
    if os.getenv("EVAL_PRICE_IN") and os.getenv("EVAL_PRICE_OUT"):
        p_in, p_out = float(os.environ["EVAL_PRICE_IN"]), float(os.environ["EVAL_PRICE_OUT"])
    else:
        key = next((k for k in sorted(PRICES, key=len, reverse=True) if model and model.startswith(k)), None)
        if not key:
            return 0.0
        p_in, p_out = PRICES[key]
    return (input_tokens * p_in + output_tokens * p_out) / 1_000_000


# --------------------------------------------------------------------------- per-run primitives
def match_ground_truth(findings: List[dict], truth: List[dict], tol: int = LINE_TOLERANCE) -> List[tuple]:
    """Greedy one-to-one matching. Returns [(truth_index, finding_index)]."""
    pairs, used = [], set()
    for ti, t in enumerate(truth):
        best = None
        for fi, f in enumerate(findings):
            if fi in used or f.get("file") != t["file"] or f.get("line") is None:
                continue
            d = abs(f["line"] - t["line"])
            if d <= tol and (best is None or d < best[0]):
                best = (d, fi)
        if best:
            used.add(best[1])
            pairs.append((ti, best[1]))
    return pairs


def count_duplicates(findings: List[dict]) -> int:
    """A finding is a duplicate if an earlier one is in the same file and either sits on the same line
    with the same category, or is nearby and worded similarly. Different issues sharing a line
    (e.g. a bug and a style nit) are NOT duplicates."""
    dups = 0
    for i, f in enumerate(findings):
        for k in findings[:i]:
            if k.get("file") != f.get("file"):
                continue
            kl, fl = k.get("line"), f.get("line")
            same_line = kl is not None and kl == fl
            near = kl is not None and fl is not None and abs(kl - fl) <= DUP_LINE_WINDOW
            sim = SequenceMatcher(None, (k.get("message") or "").lower(), (f.get("message") or "").lower()).ratio()
            same_cat = norm_category(k.get("category")) == norm_category(f.get("category"))
            if (same_line and same_cat) or (near and sim >= DUP_SIMILARITY):
                dups += 1
                break
    return dups


def line_accuracy(findings: List[dict], files: List[dict]) -> Dict[str, int]:
    valid = {f["filename"]: valid_right_lines(f.get("patch")) for f in files}
    exact = snappable = 0
    for f in findings:
        lines = valid.get(f.get("file"))
        ln = f.get("line")
        if lines and ln is not None:
            exact += ln in lines
            snappable += snap_line(ln, lines, LINE_TOLERANCE) is not None
    return {"exact": exact, "snappable": snappable}


def evaluate_run(record: dict, pr: dict, truth: List[dict]) -> dict:
    """Raw counts for one (system, PR, run) record."""
    findings = record.get("findings") or []
    pairs = match_ground_truth(findings, truth)
    cat_truth, cat_hit, cat_findings = defaultdict(int), defaultdict(int), defaultdict(int)
    for t in truth:
        cat_truth[t["category"]] += 1
    for ti, _ in pairs:
        cat_hit[truth[ti]["category"]] += 1
    for f in findings:
        cat_findings[norm_category(f.get("category"))] += 1
    la = line_accuracy(findings, pr["files"])
    usage = record.get("usage") or {}
    in_tok, out_tok = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
    return {
        "pr_id": record["pr_id"], "system": record["system"], "run": record["run"],
        "failed": bool(record.get("failed")),
        "n_findings": len(findings),
        "tp_findings": len(pairs),
        "truth_n": len(truth), "truth_hit": len(pairs),
        "cat_truth": dict(cat_truth), "cat_hit": dict(cat_hit), "cat_findings": dict(cat_findings),
        "duplicates": count_duplicates(findings),
        "line_exact": la["exact"], "line_snappable": la["snappable"],
        "latency": record.get("elapsed_seconds", 0.0),
        "input_tokens": in_tok, "output_tokens": out_tok,
        "llm_calls": usage.get("llm_calls", 0),
        "cost": cost_usd(record.get("model"), in_tok, out_tok),
        "n_errors": len(record.get("errors") or []),
    }


# --------------------------------------------------------------------------- aggregation
def _ratio(num: float, den: float) -> Optional[float]:
    return num / den if den else None


def aggregate(runs: List[dict]) -> dict:
    """Pools evaluated runs of ONE system (micro-average over all PR runs)."""
    ok = [r for r in runs if not r["failed"]]
    n_findings = sum(r["n_findings"] for r in ok)
    out = {
        "runs": len(runs), "failed_runs": len(runs) - len(ok),
        "runs_with_agent_errors": sum(1 for r in ok if r["n_errors"]),
        "findings_total": n_findings,
        "findings_per_review": _ratio(n_findings, len(ok)),
        "recall": _ratio(sum(r["truth_hit"] for r in ok), sum(r["truth_n"] for r in ok)),
        "precision_auto": _ratio(sum(r["tp_findings"] for r in ok), n_findings),
        "duplication_rate": _ratio(sum(r["duplicates"] for r in ok), n_findings),
        "line_accuracy_exact": _ratio(sum(r["line_exact"] for r in ok), n_findings),
        "line_accuracy_snappable": _ratio(sum(r["line_snappable"] for r in ok), n_findings),
    }
    for cat in CATEGORIES:
        out[f"recall_{cat}"] = _ratio(sum(r["cat_hit"].get(cat, 0) for r in ok), sum(r["cat_truth"].get(cat, 0) for r in ok))
        out[f"findings_{cat}"] = sum(r["cat_findings"].get(cat, 0) for r in ok)
    lat = [r["latency"] for r in ok]
    costs = [r["cost"] for r in ok]
    out.update({
        "latency_mean_s": statistics.mean(lat) if lat else None,
        "latency_median_s": statistics.median(lat) if lat else None,
        "latency_max_s": max(lat) if lat else None,
        "tokens_in_mean": statistics.mean(r["input_tokens"] for r in ok) if ok else None,
        "tokens_out_mean": statistics.mean(r["output_tokens"] for r in ok) if ok else None,
        "llm_calls_mean": statistics.mean(r["llm_calls"] for r in ok) if ok else None,
        "cost_mean_usd": statistics.mean(costs) if costs else None,
        "cost_max_usd": max(costs) if costs else None,
    })
    return out


def per_pr_table(runs: List[dict]) -> Dict[str, Dict[str, dict]]:
    """{pr_id: {system: {recall, findings}}} averaged over runs (macro, for the comparison table)."""
    grouped: Dict[tuple, List[dict]] = defaultdict(list)
    for r in runs:
        if not r["failed"]:
            grouped[(r["pr_id"], r["system"])].append(r)
    table: Dict[str, Dict[str, dict]] = defaultdict(dict)
    for (pr_id, system), rs in grouped.items():
        truth_n = rs[0]["truth_n"]
        table[pr_id][system] = {
            "recall": statistics.mean(r["truth_hit"] for r in rs) / truth_n if truth_n else None,
            "findings": statistics.mean(r["n_findings"] for r in rs),
            "truth_n": truth_n,
        }
    return table


def peer_agreement(
    truth: Dict[str, List[dict]], peer: Dict[str, List[dict]], tol: int = LINE_TOLERANCE,
) -> Optional[dict]:
    """Computes inter-annotator agreement across PRs re-labelled by a peer (proposal section 2)."""
    if not peer:
        return None
    pr_ids = sorted(set(peer) & set(truth))
    if not pr_ids:
        return None
    n_primary = n_peer = n_matched = n_cat_agree = 0
    for pid in pr_ids:
        t_items, p_items = truth[pid], peer[pid]
        n_primary += len(t_items)
        n_peer += len(p_items)
        pairs = match_ground_truth(p_items, t_items, tol=tol)
        n_matched += len(pairs)
        for ti, pi in pairs:
            if norm_category(t_items[ti].get("category")) == norm_category(p_items[pi].get("category")):
                n_cat_agree += 1
    denom = n_primary + n_peer
    return {
        "prs_relabeled": len(pr_ids),
        "primary_issues": n_primary,
        "peer_issues": n_peer,
        "matched_issues": n_matched,
        "location_agreement": (2 * n_matched / denom) if denom else None,
        "category_agreement": (n_cat_agree / n_matched) if n_matched else None,
    }


def error_analysis(
    records: List[dict],
    truth: Dict[str, List[dict]],
    verdicts: Optional[Dict[tuple, str]] = None,
    judge_run: int = 1,
) -> dict:
    """Summarizes false negatives (missed ground-truth issues) and judged false positives per system."""
    systems = sorted({r["system"] for r in records})
    out: Dict[str, dict] = {}
    for s in systems:
        s_recs = [r for r in records if r["system"] == s and not r.get("failed")]
        by_pr: Dict[str, List[dict]] = defaultdict(list)
        for r in s_recs:
            by_pr[r["pr_id"]].append(r)

        misses = []
        for pr_id, gt_list in sorted(truth.items()):
            pr_runs = by_pr.get(pr_id, [])
            if not pr_runs:
                continue
            for ti, gt in enumerate(gt_list):
                hits = sum(
                    1 for r in pr_runs
                    if any(m_ti == ti for m_ti, _ in match_ground_truth(r.get("findings") or [], gt_list))
                )
                if hits == 0:
                    misses.append({
                        "pr_id": pr_id, "file": gt["file"], "line": gt["line"],
                        "category": gt["category"], "severity": gt.get("severity", ""),
                    })

        fps = []
        if verdicts:
            for r in s_recs:
                if r.get("run") != judge_run:
                    continue
                for idx, f in enumerate(r.get("findings") or []):
                    if verdicts.get((s, r["pr_id"], r["run"], idx)) == "not_relevant":
                        fps.append({
                            "pr_id": r["pr_id"], "file": f.get("file"), "line": f.get("line"),
                            "category": norm_category(f.get("category")), "message": f.get("message", ""),
                        })
        out[s] = {"misses": misses, "false_positives": fps}
    return out
