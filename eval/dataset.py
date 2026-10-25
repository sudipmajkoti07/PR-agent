"""Loads the evaluation PR set and its hand-labelled ground truth.

Layout (all under eval/dataset/):
    prs/<pr_id>.json      {"id", "language", "title", "kind", "files": [{filename, status, patch, content}],
                           "related_context": ""}            (related_context optional)
    ground_truth.csv      pr_id,file,line,category,severity   (category: quality|bug|security)

Ground truth must be labelled BEFORE running either system (see docs/proposal_addendum.md).
"""
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional

from app.diff_utils import valid_right_lines

DATASET_DIR = Path(__file__).parent / "dataset"
PRS_DIR = DATASET_DIR / "prs"
GROUND_TRUTH_CSV = DATASET_DIR / "ground_truth.csv"
PEER_TRUTH_CSV = DATASET_DIR / "peer_ground_truth.csv"
CATEGORIES = ("quality", "bug", "security")


def load_prs(ids: Optional[List[str]] = None) -> List[dict]:
    prs = []
    for path in sorted(PRS_DIR.glob("*.json")):
        pr = json.loads(path.read_text(encoding="utf-8"))
        pr.setdefault("id", path.stem)
        if ids and pr["id"] not in ids:
            continue
        prs.append(pr)
    if ids:
        missing = set(ids) - {p["id"] for p in prs}
        if missing:
            raise SystemExit(f"Unknown PR id(s): {', '.join(sorted(missing))}")
    return prs


def _load_csv(path: Path) -> Dict[str, List[dict]]:
    truth: Dict[str, List[dict]] = defaultdict(list)
    if not path.exists():
        return truth
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if not (row.get("pr_id") or "").strip():
                continue
            truth[row["pr_id"].strip()].append({
                "file": row["file"].strip(),
                "line": int(row["line"]),
                "category": row["category"].strip().lower(),
                "severity": (row.get("severity") or "").strip().lower(),
            })
    return truth


def load_ground_truth() -> Dict[str, List[dict]]:
    return _load_csv(GROUND_TRUTH_CSV)


def load_peer_ground_truth() -> Dict[str, List[dict]]:
    return _load_csv(PEER_TRUTH_CSV)


def validate() -> List[str]:
    """Returns a list of problems in the dataset / ground truth (empty list = OK)."""
    problems: List[str] = []
    prs = {p["id"]: p for p in load_prs()}
    if not prs:
        problems.append(f"No PRs found in {PRS_DIR}")
    for pr_id, pr in prs.items():
        if not pr.get("files"):
            problems.append(f"{pr_id}: no files")
        for f in pr.get("files", []):
            if not {"filename", "status"} <= set(f):
                problems.append(f"{pr_id}: file entry missing filename/status")
    for pr_id, items in load_ground_truth().items():
        pr = prs.get(pr_id)
        if not pr:
            problems.append(f"ground truth refers to unknown PR '{pr_id}'")
            continue
        by_name = {f["filename"]: f for f in pr["files"]}
        for it in items:
            if it["category"] not in CATEGORIES:
                problems.append(f"{pr_id}: bad category '{it['category']}' (use {'|'.join(CATEGORIES)})")
            f = by_name.get(it["file"])
            if not f:
                problems.append(f"{pr_id}: ground-truth file '{it['file']}' is not in the PR")
            elif it["line"] not in valid_right_lines(f.get("patch")):
                problems.append(f"{pr_id}: {it['file']}:{it['line']} is not a line changed by the diff")
    return problems
