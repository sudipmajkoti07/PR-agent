"""Evaluation CLI: baseline vs. multi-agent on a labelled PR set.

    python -m eval.run_eval validate
    python -m eval.run_eval run    --systems baseline,multi_agent --runs 3 [--prs id1,id2] [--out DIR | --resume DIR]
    python -m eval.run_eval report --run-dir eval/results/<timestamp>

`run` stores every raw result in <DIR>/results.json (resumable), writes the blind judging sheet, then calls
`report`. After filling `verdict` in judging_sheet.csv, run `report` again to add human-judged precision.
"""
import argparse
import json
import statistics
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from dotenv import load_dotenv

load_dotenv()

from eval import dataset, judging, metrics  # noqa: E402

RESULTS_ROOT = Path(__file__).parent / "results"
SYSTEMS = ("baseline", "multi_agent", "multi_agent_no_grounding", "multi_agent_no_validation")
FINDING_KEYS = (
    "file", "line", "severity", "category", "message", "suggestion",
    "tool_ref", "agent", "confidence", "agents", "resolution_note",
)
TARGETS = {  # from the proposal's success criteria
    "precision": 0.80, "duplication": 0.05, "line_accuracy": 0.90, "latency_median_s": 180,
}


# --------------------------------------------------------------------------- running
def _model_name() -> str:
    from app.agents.orchestrator import get_model_name
    return get_model_name()


def run_system(system: str, pr: dict) -> dict:
    if system == "baseline":
        from eval.baseline import run_baseline
        res = run_baseline(pr["files"])
        res["failed"] = bool(res["errors"])
        return res
    from app.agents.orchestrator import run_review_offline
    from app.agents.registry import enabled_agents
    grounding = system != "multi_agent_no_grounding"
    validate = False if system == "multi_agent_no_validation" else True
    res = run_review_offline(
        pr["files"], pr.get("related_context", ""), grounding=grounding, validate=validate,
    )
    errors = res.get("agent_errors", [])
    return {
        "findings": [{k: f.get(k) for k in FINDING_KEYS} for f in res.get("final_findings", [])],
        "elapsed_seconds": res["elapsed_seconds"],
        "usage": res["usage"],
        "errors": errors,
        # a review where every agent crashed and produced no findings is a failed run
        "failed": bool(errors) and not res.get("final_findings") and len(errors) >= len(enabled_agents()),
    }


def _save(out_dir: Path, records: List[dict]) -> None:
    (out_dir / "results.json").write_text(json.dumps(records, indent=1), encoding="utf-8")


def cmd_run(args) -> None:
    systems = [s.strip() for s in args.systems.split(",") if s.strip()]
    for s in systems:
        if s not in SYSTEMS:
            raise SystemExit(f"Unknown system '{s}'. Choose from: {', '.join(SYSTEMS)}")
    problems = dataset.validate()
    if problems:
        raise SystemExit("Dataset problems (run `validate`):\n  " + "\n  ".join(problems))
    prs = dataset.load_prs([p for p in args.prs.split(",") if p] if args.prs else None)

    out_dir = Path(args.resume or args.out or RESULTS_ROOT / datetime.now().strftime("%Y%m%d-%H%M%S"))
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / "results.json"
    records: List[dict] = json.loads(results_path.read_text(encoding="utf-8")) if results_path.exists() else []
    done = {(r["pr_id"], r["system"], r["run"]) for r in records if not r.get("failed")}
    records = [r for r in records if (r["pr_id"], r["system"], r["run"]) in done]  # retry failed ones

    total = len(prs) * len(systems) * args.runs
    n = 0
    for pr in prs:
        for system in systems:
            for run in range(1, args.runs + 1):
                n += 1
                if (pr["id"], system, run) in done:
                    continue
                print(f"[{n}/{total}] {pr['id']} | {system} | run {run} ...", flush=True)
                try:
                    res = run_system(system, pr)
                except Exception as e:  # keep going; the failure is recorded
                    res = {"findings": [], "elapsed_seconds": 0.0, "usage": {}, "failed": True,
                           "errors": [f"{type(e).__name__}: {str(e)[:200]}"]}
                res.update({"pr_id": pr["id"], "system": system, "run": run, "model": _model_name()})
                records.append(res)
                _save(out_dir, records)
                print(f"      {len(res['findings'])} findings, {res['elapsed_seconds']}s"
                      + (f"  FAILED: {res['errors']}" if res["failed"] else ""), flush=True)

    sheet = judging.export_sheet(records, args.judge_run, out_dir)
    if sheet:
        print(f"Blind judging sheet written: {sheet}\n  Fill the 'verdict' column (relevant|not_relevant|nitpick), then run `report`.")
    (out_dir / "meta.json").write_text(json.dumps(
        {"model": _model_name(), "systems": systems, "runs": args.runs, "judge_run": args.judge_run,
         "created": datetime.now().isoformat(timespec="seconds")}, indent=1), encoding="utf-8")
    write_report(out_dir, args.judge_run)


# --------------------------------------------------------------------------- reporting
def _changed_lines(pr: dict) -> int:
    return sum(1 for f in pr["files"] for ln in (f.get("patch") or "").splitlines()
               if ln[:1] in "+-" and not ln.startswith(("+++", "---")))


def _pct(v: Optional[float]) -> str:
    return "n/a" if v is None else f"{v * 100:.1f}%"


def _num(v: Optional[float], fmt: str = "{:.1f}") -> str:
    return "n/a" if v is None else fmt.format(v)


def _usd(v: Optional[float]) -> str:
    return "n/a" if v is None else f"${v:.4f}"


def build_summary(out_dir: Path, judge_run: int) -> dict:
    records = json.loads((out_dir / "results.json").read_text(encoding="utf-8"))
    prs = {p["id"]: p for p in dataset.load_prs()}
    truth = dataset.load_ground_truth()
    systems = [s for s in SYSTEMS if any(r["system"] == s for r in records)]

    evaluated = []
    for rec in records:
        pr = prs.get(rec["pr_id"])
        if pr:
            ev = metrics.evaluate_run(rec, pr, truth.get(rec["pr_id"], []))
            ev["changed_lines"] = _changed_lines(pr)
            evaluated.append(ev)

    summary: Dict[str, dict] = {}
    for s in systems:
        runs = [e for e in evaluated if e["system"] == s]
        agg = metrics.aggregate(runs)
        small = [e["latency"] for e in runs if not e["failed"] and e["changed_lines"] < 500]
        agg["latency_median_small_prs_s"] = statistics.median(small) if small else None
        summary[s] = agg

    verdicts = judging.load_verdicts(out_dir)
    if verdicts:
        for s, jp in judging.judged_precision(records, verdicts, judge_run).items():
            summary.setdefault(s, {}).update(jp)
    peer = dataset.load_peer_ground_truth()
    return {
        "systems": systems, "summary": summary, "per_pr": metrics.per_pr_table(evaluated),
        "truth_total": sum(len(v) for v in truth.values()), "judged": bool(verdicts),
        "peer_agreement": metrics.peer_agreement(truth, peer),
        "error_analysis": metrics.error_analysis(records, truth, verdicts, judge_run),
    }


def write_report(out_dir: Path, judge_run: int = 1) -> None:
    data = build_summary(out_dir, judge_run)
    systems, summ = data["systems"], data["summary"]
    (out_dir / "summary.json").write_text(json.dumps(data, indent=1), encoding="utf-8")

    def row(label: str, key: str, fmt) -> str:
        return f"| {label} | " + " | ".join(fmt(summ[s].get(key)) for s in systems) + " |"

    lines = [f"# Evaluation report - {out_dir.name}", "",
             f"Ground-truth issues: {data['truth_total']} · systems: {', '.join(systems)}", "",
             "## Headline metrics", "", "| Metric | " + " | ".join(systems) + " |",
             "|---|" + "---|" * len(systems),
             "| Reviews run (failed) | " + " | ".join(f"{summ[s]['runs']} ({summ[s]['failed_runs']})" for s in systems) + " |",
             row("Recall (all categories)", "recall", _pct),
             row("Precision - automatic (lower bound)", "precision_auto", _pct)]
    if data["judged"]:
        lines += [row("**Precision - human judged**", "precision_judged", _pct),
                  "| relevant / not relevant / nitpick | " + " | ".join(
                      f"{summ[s].get('relevant', 0)} / {summ[s].get('not_relevant', 0)} / {summ[s].get('nitpick', 0)}"
                      for s in systems) + " |"]
    else:
        lines.append("| Precision - human judged | " + " | ".join("not judged yet" for _ in systems) + " |")
    lines += [row("Duplication rate", "duplication_rate", _pct),
              row("Line accuracy (exact diff line)", "line_accuracy_exact", _pct),
              row("Line accuracy (within +-3 lines)", "line_accuracy_snappable", _pct),
              row("Findings per review", "findings_per_review", _num),
              "", "## Category coverage (recall)", "", "| Category | " + " | ".join(systems) + " |",
              "|---|" + "---|" * len(systems)]
    lines += [row(c, f"recall_{c}", _pct) for c in metrics.CATEGORIES]
    lines += ["", "## Latency and cost", "", "| Metric | " + " | ".join(systems) + " |", "|---|" + "---|" * len(systems),
              row("Latency mean (s)", "latency_mean_s", _num),
              row("Latency median (s)", "latency_median_s", _num),
              row("Latency median, PRs < 500 changed lines (s)", "latency_median_small_prs_s", _num),
              row("Latency max (s)", "latency_max_s", _num),
              row("LLM calls per review", "llm_calls_mean", _num),
              row("Input tokens per review", "tokens_in_mean", lambda v: _num(v, "{:,.0f}")),
              row("Output tokens per review", "tokens_out_mean", lambda v: _num(v, "{:,.0f}")),
              row("Cost per review, mean (est. USD)", "cost_mean_usd", _usd),
              row("Cost per review, max (est. USD)", "cost_max_usd", _usd),
              "", "## Per-PR recall (mean over runs)", "", "| PR | GT issues | " + " | ".join(systems) + " |",
              "|---|---|" + "---|" * len(systems)]
    for pr_id, by_sys in sorted(data["per_pr"].items()):
        truth_n = next(iter(by_sys.values()))["truth_n"]
        cells = [f"{_pct(by_sys[s]['recall'])} ({by_sys[s]['findings']:.1f} findings)" if s in by_sys else "-" for s in systems]
        lines.append(f"| {pr_id} | {truth_n} | " + " | ".join(cells) + " |")

    ms = summ.get("multi_agent")
    if ms:
        prec = ms.get("precision_judged")
        checks = [
            ("Precision >= 80% (human judged)", None if prec is None else prec >= TARGETS["precision"], _pct(prec)),
            ("Duplication < 5%", None if ms["duplication_rate"] is None else ms["duplication_rate"] < TARGETS["duplication"], _pct(ms["duplication_rate"])),
            ("Line accuracy >= 90%", None if ms["line_accuracy_snappable"] is None else ms["line_accuracy_snappable"] >= TARGETS["line_accuracy"], _pct(ms["line_accuracy_snappable"])),
            ("Median latency <= 3 min (PRs < 500 lines)", None if ms.get("latency_median_small_prs_s") is None else ms["latency_median_small_prs_s"] <= TARGETS["latency_median_s"], _num(ms.get("latency_median_small_prs_s")) + " s"),
        ]
        if "baseline" in summ and ms["recall"] is not None and summ["baseline"]["recall"] is not None:
            checks.append(("Recall higher than baseline", ms["recall"] > summ["baseline"]["recall"],
                           f"{_pct(ms['recall'])} vs {_pct(summ['baseline']['recall'])}"))
        lines += ["", "## Proposal success criteria (multi_agent)", "", "| Criterion | Result | Value |", "|---|---|---|"]
        for name, ok, val in checks:
            lines.append(f"| {name} | {'n/a' if ok is None else ('PASS' if ok else 'FAIL')} | {val} |")

    pa = data.get("peer_agreement")
    if pa:
        lines += [
            "", "## Inter-annotator agreement (peer re-labelling)", "",
            f"- Re-labelled PRs: **{pa['prs_relabeled']}** ({pa['primary_issues']} primary issues vs {pa['peer_issues']} peer issues, {pa['matched_issues']} matched within +-3 lines)",
            f"- Location agreement (F1): **{_pct(pa['location_agreement'])}**",
            f"- Category agreement on matched issues: **{_pct(pa['category_agreement'])}**",
        ]

    ea = data.get("error_analysis") or {}
    if ea:
        lines += ["", "## Error analysis (false positives & misses)", ""]
        for s in systems:
            info = ea.get(s) or {}
            misses = info.get("misses") or []
            fps = info.get("false_positives") or []
            miss_str = ", ".join(f"`{m['pr_id']}:{m['file']}:{m['line']}` ({m['category']})" for m in misses[:8]) or "none"
            fp_str = ", ".join(f"`{f['pr_id']}:{f['file']}:{f['line']}` ({f['message'][:60]})" for f in fps[:8]) or "none"
            lines += [
                f"### `{s}`",
                f"- **Missed ground-truth issues ({len(misses)} across all runs):** {miss_str}",
                f"- **Judged false positives ({len(fps)} in run {judge_run}):** {fp_str}",
                "",
            ]

    lines += ["", "> Automatic precision treats every finding that does not match a labelled issue as wrong, so it is a "
              "lower bound; the human-judged figure from the blind sheet is the one to report. Line accuracy 'exact' "
              "needs the finding on a changed line; '+-3' is what the posting layer can still anchor.", ""]
    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    _write_chart(out_dir, systems, summ)
    print(f"Report written: {out_dir / 'report.md'}")


def _write_chart(out_dir: Path, systems: List[str], summ: Dict[str, dict]) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("(matplotlib not installed - skipping charts; `pip install matplotlib` to enable)")
        return
    keys = [("recall", "Recall"), ("precision_judged" if any("precision_judged" in summ[s] for s in systems) else "precision_auto", "Precision"),
            ("duplication_rate", "Duplication"), ("line_accuracy_snappable", "Line acc.")] + \
           [(f"recall_{c}", f"Recall: {c}") for c in metrics.CATEGORIES]
    fig, ax = plt.subplots(figsize=(11, 4.5))
    width = 0.8 / max(len(systems), 1)
    for i, s in enumerate(systems):
        vals = [(summ[s].get(k) or 0) * 100 for k, _ in keys]
        ax.bar([x + i * width for x in range(len(keys))], vals, width, label=s)
    ax.set_xticks([x + width * (len(systems) - 1) / 2 for x in range(len(keys))])
    ax.set_xticklabels([label for _, label in keys], rotation=20, ha="right")
    ax.set_ylabel("%")
    ax.set_ylim(0, 100)
    ax.legend()
    ax.set_title("Baseline vs multi-agent")
    fig.tight_layout()
    fig.savefig(out_dir / "comparison.png", dpi=140)
    plt.close(fig)


# --------------------------------------------------------------------------- entry
def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="python -m eval.run_eval", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate", help="check the dataset and ground truth for consistency")
    r = sub.add_parser("run", help="run systems on the PR set and write a report")
    r.add_argument("--systems", default="baseline,multi_agent", help=f"comma list of: {', '.join(SYSTEMS)}")
    r.add_argument("--runs", type=int, default=3, help="repetitions per PR and system (default 3)")
    r.add_argument("--prs", help="comma list of PR ids (default: all)")
    r.add_argument("--out", help="output directory (default eval/results/<timestamp>)")
    r.add_argument("--resume", help="continue an earlier output directory (skips finished runs)")
    r.add_argument("--judge-run", type=int, default=1, help="which run's findings go on the blind sheet (default 1)")
    rp = sub.add_parser("report", help="(re)build report.md / summary.json from a results directory")
    rp.add_argument("--run-dir", required=True)
    rp.add_argument("--judge-run", type=int, default=1)
    args = p.parse_args(argv)

    if args.cmd == "validate":
        problems = dataset.validate()
        print("\n".join(problems) if problems else "Dataset OK.")
        sys.exit(1 if problems else 0)
    elif args.cmd == "run":
        cmd_run(args)
    else:
        write_report(Path(args.run_dir), args.judge_run)


if __name__ == "__main__":
    main()
