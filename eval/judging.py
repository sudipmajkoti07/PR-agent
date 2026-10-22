"""Blind relevance judging (proposal addendum, "Relevance judging").

`export_sheet` writes judging_sheet.csv with every finding of one chosen run per PR, from ALL systems,
shuffled and with no system name, plus a private judging_key.json mapping each item back to its source.
The labeller fills the `verdict` column with: relevant | not_relevant | nitpick.
`judged_precision` then computes human-judged precision per system. Nitpicks are excluded from precision
and reported separately.
"""
import csv
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional

SHEET = "judging_sheet.csv"
KEY = "judging_key.json"
VERDICTS = {"relevant": "relevant", "not_relevant": "not_relevant", "not relevant": "not_relevant",
            "irrelevant": "not_relevant", "nitpick": "nitpick"}


def _norm(msg: str) -> str:
    return " ".join((msg or "").lower().split())


def export_sheet(records: List[dict], judge_run: int, out_dir: Path, seed: int = 7) -> Optional[Path]:
    """Writes the blind sheet unless one already exists (never clobber filled-in verdicts)."""
    sheet_path = out_dir / SHEET
    if sheet_path.exists():
        return None
    items: Dict[tuple, dict] = {}
    for rec in records:
        if rec.get("failed") or rec["run"] != judge_run:
            continue
        for idx, f in enumerate(rec.get("findings") or []):
            key = (rec["pr_id"], f.get("file"), f.get("line"), _norm(f.get("message")))
            item = items.setdefault(key, {"finding": f, "pr_id": rec["pr_id"], "refs": []})
            item["refs"].append([rec["system"], rec["pr_id"], rec["run"], idx])
    ordered = list(items.values())
    random.Random(seed).shuffle(ordered)
    ordered.sort(key=lambda it: it["pr_id"])  # stable: grouped by PR, shuffled within
    key_map = {}
    with sheet_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["item_id", "pr_id", "file", "line", "severity", "category", "message", "suggestion", "verdict"])
        for n, it in enumerate(ordered, 1):
            f, item_id = it["finding"], f"C{n:03d}"
            key_map[item_id] = it["refs"]
            w.writerow([item_id, it["pr_id"], f.get("file"), f.get("line"), f.get("severity"),
                        f.get("category"), f.get("message"), f.get("suggestion") or "", ""])
    (out_dir / KEY).write_text(json.dumps(key_map, indent=1), encoding="utf-8")
    return sheet_path


def load_verdicts(out_dir: Path) -> Optional[Dict[tuple, str]]:
    """{(system, pr_id, run, finding_idx): verdict} for judged items; None if nothing is judged yet."""
    sheet_path, key_path = out_dir / SHEET, out_dir / KEY
    if not (sheet_path.exists() and key_path.exists()):
        return None
    key_map = json.loads(key_path.read_text(encoding="utf-8"))
    out: Dict[tuple, str] = {}
    with sheet_path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            verdict = VERDICTS.get((row.get("verdict") or "").strip().lower())
            if verdict:
                for system, pr_id, run, idx in key_map.get(row["item_id"], []):
                    out[(system, pr_id, run, idx)] = verdict
    return out or None


def judged_precision(records: List[dict], verdicts: Dict[tuple, str], judge_run: int) -> Dict[str, dict]:
    per_system: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for rec in records:
        if rec.get("failed") or rec["run"] != judge_run:
            continue
        s = per_system[rec["system"]]
        for idx, _ in enumerate(rec.get("findings") or []):
            v = verdicts.get((rec["system"], rec["pr_id"], rec["run"], idx))
            s[v or "unjudged"] += 1
    out = {}
    for system, c in per_system.items():
        denom = c["relevant"] + c["not_relevant"]
        out[system] = {
            "relevant": c["relevant"], "not_relevant": c["not_relevant"],
            "nitpick": c["nitpick"], "unjudged": c["unjudged"],
            "precision_judged": c["relevant"] / denom if denom else None,
        }
    return out
