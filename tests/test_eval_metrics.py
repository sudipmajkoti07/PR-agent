"""Offline tests for the evaluation metrics and judging flow (no LLM / network). Run: pytest tests/"""
import json

from eval import judging, metrics
from eval.run_eval import write_report

PATCH = "@@ -0,0 +1,10 @@\n" + "\n".join("+x" for _ in range(10))
PR = {"id": "p1", "files": [{"filename": "a.py", "status": "added", "patch": PATCH, "content": "x"}]}
TRUTH = [
    {"file": "a.py", "line": 3, "category": "security", "severity": "high"},
    {"file": "a.py", "line": 9, "category": "bug", "severity": "high"},
]


def F(line, msg, cat="security", file="a.py"):
    return {"file": file, "line": line, "message": msg, "category": cat, "severity": "high"}


def test_norm_category():
    assert metrics.norm_category("SQL injection") == "security"
    assert metrics.norm_category("logic error") == "bug"
    assert metrics.norm_category("style") == "quality"
    assert metrics.norm_category(None) == "quality"


def test_match_is_one_to_one_and_respects_tolerance():
    findings = [F(4, "a"), F(5, "b"), F(30, "far")]
    pairs = metrics.match_ground_truth(findings, TRUTH)
    assert pairs == [(0, 0)]                      # line 9 truth: nothing within 3 lines except none; 5 is 4 away
    assert metrics.match_ground_truth([F(3, "x", file="b.py")], TRUTH) == []


def test_duplicates():
    fs = [F(3, "Possible SQL injection via string formatting"),
          F(4, "SQL injection through string formatting here"),
          F(8, "totally different message about naming", cat="quality")]
    assert metrics.count_duplicates(fs) == 1
    assert metrics.count_duplicates([F(5, "one thing"), F(5, "another thing")]) == 1  # same line, same category
    assert metrics.count_duplicates([F(5, "off-by-one in loop", cat="bug"), F(5, "use let instead of var", cat="style")]) == 0


def test_line_accuracy():
    la = metrics.line_accuracy([F(3, "ok"), F(12, "near end"), F(50, "off"), F(None, "no line")], PR["files"])
    assert la == {"exact": 1, "snappable": 2}


def test_evaluate_and_aggregate():
    rec = {"pr_id": "p1", "system": "s", "run": 1, "findings": [F(3, "sqli"), F(9, "bug", cat="bug"), F(1, "noise", cat="style")],
           "elapsed_seconds": 10.0, "usage": {"input_tokens": 1000, "output_tokens": 100, "llm_calls": 3},
           "model": "gpt-4o-mini", "errors": []}
    ev = metrics.evaluate_run(rec, PR, TRUTH)
    agg = metrics.aggregate([ev])
    assert agg["recall"] == 1.0
    assert agg["precision_auto"] == 2 / 3
    assert agg["recall_security"] == 1.0 and agg["recall_bug"] == 1.0 and agg["recall_quality"] is None
    assert abs(agg["cost_mean_usd"] - (1000 * 0.15 + 100 * 0.60) / 1e6) < 1e-12


def test_model_cost_usd_rates(monkeypatch):
    monkeypatch.delenv("EVAL_PRICE_IN", raising=False)
    monkeypatch.delenv("EVAL_PRICE_OUT", raising=False)
    assert abs(metrics.cost_usd("gpt-6.2-sol", 1_000_000, 1_000_000) - 12.00) < 1e-12
    assert abs(metrics.cost_usd("gpt-6.1-terra", 1_000_000, 1_000_000) - 6.00) < 1e-12
    assert abs(metrics.cost_usd("gpt-6-luna", 1_000_000, 1_000_000) - 0.60) < 1e-12
    assert abs(metrics.cost_usd("gpt-4.1", 1_000_000, 1_000_000) - 10.00) < 1e-12
    assert abs(metrics.cost_usd("gpt-4.1-mini", 1_000_000, 0) - 0.40) < 1e-12
    assert abs(metrics.cost_usd("gpt-4.1-nano", 1_000_000, 0) - 0.10) < 1e-12
    assert abs(metrics.cost_usd("gemini-4-hydrogen", 1_000_000, 1_000_000) - 9.00) < 1e-12
    assert abs(metrics.cost_usd("gemini-4-neon", 1_000_000, 1_000_000) - 18.00) < 1e-12
    assert abs(metrics.cost_usd("gemini-3.5-flash-lite", 1000, 200) - (1000 * 0.30 + 200 * 2.50) / 1e6) < 1e-12
    # Longer prefix wins over shorter prefix (`gemini-2.5-flash-lite` vs `gemini-2.5-flash`)
    assert abs(metrics.cost_usd("gemini-2.5-flash-lite", 1_000_000, 0) - 0.10) < 1e-12
    assert abs(metrics.cost_usd("gemini-3.1-pro-preview", 1_000_000, 0) - 2.00) < 1e-12


def test_failed_runs_are_excluded():
    good = metrics.evaluate_run({"pr_id": "p1", "system": "s", "run": 1, "findings": [F(3, "x")], "elapsed_seconds": 1}, PR, TRUTH)
    bad = metrics.evaluate_run({"pr_id": "p1", "system": "s", "run": 2, "findings": [], "failed": True}, PR, TRUTH)
    agg = metrics.aggregate([good, bad])
    assert agg["runs"] == 2 and agg["failed_runs"] == 1 and agg["recall"] == 0.5


def test_blind_sheet_hides_systems_and_scores_precision(tmp_path):
    recs = [
        {"pr_id": "p1", "system": "baseline", "run": 1, "findings": [F(3, "sqli here"), F(5, "bogus claim")]},
        {"pr_id": "p1", "system": "multi_agent", "run": 1, "findings": [F(3, "sqli here")]},
    ]
    sheet = judging.export_sheet(recs, 1, tmp_path)
    text = sheet.read_text(encoding="utf-8")
    assert "baseline" not in text and "multi_agent" not in text
    assert text.count("\n") == 3                  # header + 2 unique items (identical finding merged)
    assert judging.export_sheet(recs, 1, tmp_path) is None   # never clobbers an existing sheet
    assert judging.load_verdicts(tmp_path) is None            # nothing judged yet

    import csv
    rows = list(csv.DictReader(sheet.open(encoding="utf-8")))
    for r in rows:
        r["verdict"] = "relevant" if r["message"] == "sqli here" else "not_relevant"
    with sheet.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    jp = judging.judged_precision(recs, judging.load_verdicts(tmp_path), 1)
    assert jp["baseline"]["precision_judged"] == 0.5
    assert jp["multi_agent"]["precision_judged"] == 1.0


def test_report_end_to_end(tmp_path, monkeypatch):
    from eval import dataset
    monkeypatch.setattr(dataset, "load_prs", lambda ids=None: [PR])
    monkeypatch.setattr(dataset, "load_ground_truth", lambda: {"p1": TRUTH})
    recs = [{"pr_id": "p1", "system": s, "run": 1, "findings": fs, "elapsed_seconds": 5.0,
             "usage": {"input_tokens": 100, "output_tokens": 10, "llm_calls": 1}, "model": "gpt-4o-mini", "errors": []}
            for s, fs in (("baseline", [F(3, "sqli")]), ("multi_agent", [F(3, "sqli"), F(9, "bug", cat="bug")]))]
    (tmp_path / "results.json").write_text(json.dumps(recs), encoding="utf-8")
    write_report(tmp_path, 1)
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "baseline" in md and "multi_agent" in md and "Recall higher than baseline" in md
    assert json.loads((tmp_path / "summary.json").read_text())["summary"]["multi_agent"]["recall"] == 1.0


def test_peer_agreement_and_error_analysis():
    truth = {"p1": TRUTH}
    peer = {"p1": [
        {"file": "a.py", "line": 4, "category": "security", "severity": "high"},
        {"file": "a.py", "line": 9, "category": "bug", "severity": "medium"},
    ]}
    pa = metrics.peer_agreement(truth, peer)
    assert pa["prs_relabeled"] == 1
    assert pa["location_agreement"] == 1.0
    assert pa["category_agreement"] == 1.0

    recs = [{"pr_id": "p1", "system": "multi_agent", "run": 1, "findings": [F(3, "sqli"), F(5, "false alarm")]}]
    verdicts = {("multi_agent", "p1", 1, 0): "relevant", ("multi_agent", "p1", 1, 1): "not_relevant"}
    ea = metrics.error_analysis(recs, truth, verdicts, 1)
    assert len(ea["multi_agent"]["misses"]) == 1
    assert ea["multi_agent"]["misses"][0]["line"] == 9
    assert len(ea["multi_agent"]["false_positives"]) == 1
    assert ea["multi_agent"]["false_positives"][0]["line"] == 5
