# Evaluation harness

Benchmarks the **multi-agent** reviewer against a **single-prompt baseline** on a fixed, hand-labelled PR set
(Week 7 of the plan, see [`docs/proposal_addendum.md`](../docs/proposal_addendum.md) section 2).

| System | What it is |
|--------|------------|
| `baseline` | One LLM call, full diff, general review prompt, no tools ([`baseline.py`](baseline.py)) |
| `multi_agent` | The production LangGraph pipeline (static analysis, 4 agents, orchestrator) replayed offline |
| `multi_agent_no_grounding` | Optional ablation: same pipeline, but agents get no Ruff/ESLint/Semgrep/`dep_audit` output |
| `multi_agent_no_validation` | Optional ablation: same pipeline with diff-line and confidence validation disabled (`validate=False`) |

All systems use the same model (`GEMINI_MODEL`, default `gemini-4-hydrogen`; default temperature on Gemini 3/4, `temperature=0` on legacy `1.x`/`2.x`), native JSON schema structured output (`method="json_schema"`), `Finding` schema, and secret redaction (with prompts instructing the reviewer that `[REDACTED]` in changed lines represents a redacted hardcoded secret, and `multi_agent` synthesizing `[ERROR] hardcoded-secret` Semgrep alerts for redacted changed lines).

## Workflow

```bash
pip install -r requirements-dev.txt

# 1. Build the dataset (20 PRs: 10 Python + 10 JS, 20-500 changed lines each)
#    Optional: set GITHUB_TOKEN for higher GitHub API rate limits or private repos
python -m eval.fetch_pr owner/repo#123 --id flask_1234 --language python --kind bugfix [--related]
#    ...then label issues BEFORE running any system: add rows to eval/dataset/ground_truth.csv
#    pr_id,file,line,category,severity      (category: quality|bug|security; line = NEW-file line in the diff)
python -m eval.run_eval validate            # checks every labelled line really is a changed line

# 2. Run (3 repetitions per PR; supports --prs, --out, --resume DIR, --judge-run N)
python -m eval.run_eval run --systems baseline,multi_agent,multi_agent_no_grounding --runs 3

# 3. Blind relevance judging: fill the `verdict` column of <results>/judging_sheet.csv
#    (relevant | not_relevant | nitpick). Systems are hidden and findings are shuffled.
python -m eval.run_eval report --run-dir eval/results/<timestamp>
```

The included dataset (`eval/dataset/`) currently holds **20 validated PR snapshots (88 ground-truth labels)** across Python (8), JavaScript (6), TypeScript (3), and PHP (3) — comprising 5 `real_*` (`"synthetic": false`) and 15 synthetic PRs (`"synthetic": true`: 2 `sample_*` and 13 `case_*`), with category counts: 40 `security`, 37 `bug`, 11 `quality`.

`python -m eval.make_sample` creates the two smoke-test PRs (`sample_*`). Remove them with `python -m eval.make_sample --remove` before a real-only run.
PR snapshots in `eval/dataset/prs/*.json` can also include `related_context` (imported/surrounding files and repository dependency manifests) so the `bug_logic`, `security`, and `dependency_audit` agents receive the same cross-file context offline as in production.

## Latest Benchmark Results ([`eval/results/20261022-185035/report.md`](results/20261022-185035/report.md))

> Note: These baseline numbers are from the earlier **7-PR (35-label)** run prior to expanding the dataset to 20 PRs (88 labels), upgrading `bug_logic` recall, and migrating from OpenAI (`gpt-4o-mini`) to Google Gemini (`gemini-4-hydrogen`). Re-run `python -m eval.run_eval run` to measure the expanded set with the current model.

35 ground-truth issues across 7 PRs (3 repetitions per PR = 21 runs per system):

| Metric | `baseline` | `multi_agent` | `multi_agent_no_grounding` |
|--------|------------|---------------|----------------------------|
| **Recall (all categories)** | 47.6% | **70.5%** | 66.7% |
| Recall (`quality` / `bug` / `security`) | 50.0% / 50.0% / 45.6% | **83.3% / 56.7% / 73.7%** | 66.7% / 56.7% / 71.9% |
| **Precision (human judged)** | 90.0% | **96.8%** | 96.3% |
| Duplication rate | 1.4% | **4.0%** | 2.2% |
| Line accuracy (exact / within ±3 lines) | 100.0% / 100.0% | **100.0% / 100.0%** | 100.0% / 100.0% |
| Median latency (PRs < 500 lines) | 4.6 s | **28.0 s** | 24.8 s |
| Mean cost per review (est. USD) | \$0.0002 | **\$0.0018** | \$0.0017 |
| Proposal success criteria | — | **5 / 5 PASS** | — |
| Inter-annotator peer agreement (5 PRs) | Location F1: **98.1%**, Category agreement: **80.8%** | | |

## Output (`eval/results/<timestamp>/`)

| File | Content |
|------|---------|
| `results.json` | Every raw run: findings, latency, tokens, errors |
| `judging_sheet.csv` / `judging_key.json` | Blind sheet to fill in / private key mapping items to systems |
| `report.md`, `summary.json`, `comparison.png` | Metrics tables, success-criteria check, chart |

## Metrics

| Metric | Definition |
|--------|-----------|
| Recall (and per category) | Labelled issues matched by a finding on the same file within +-3 lines |
| Precision (automatic) | Findings matching a labelled issue / findings. **Lower bound**: unlabelled-but-valid findings count as wrong |
| Precision (human judged) | relevant / (relevant + not relevant) from the blind sheet; nitpicks reported separately. **Use this one** |
| Duplication rate | Findings that near-duplicate an earlier finding of the same review / findings |
| Line accuracy | Finding on a real changed line (exact), and within +-3 lines (what inline posting can still anchor) |
| Latency | Seconds per review, mean/median/max, and median for PRs < 500 changed lines |
| Cost | Input/output tokens and estimated USD per review (built-in rates for Gemini models — `gemini-4-carbon`, `gemini-4-neon`, `gemini-4-hydrogen`, `gemini-3.8-flash`, `gemini-3.6-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-*`, `gemini-2.5-*`, where output tokens/rates include thinking tokens — plus legacy OpenAI models for historical runs, in [`metrics.py`](metrics.py); override with `EVAL_PRICE_IN` / `EVAL_PRICE_OUT` per 1M tokens) |
| Inter-annotator agreement | Location (F1 within +-3 lines) and category agreement between `ground_truth.csv` and `peer_ground_truth.csv` on re-labelled PRs |
| Error analysis | Per-system breakdown of missed ground-truth issues (false negatives) and judged `not_relevant` findings (false positives) |

## Caveats to state in the report

- The baseline sees only the raw diff, as proposed, so it must infer line numbers from hunk headers while the
  multi-agent system gets numbered full files. That difference is part of the comparison, but mention it.
- Duplication uses similar criteria to the orchestrator's own de-duplication; the human-judged sheet is the
  independent check.
- Failed runs (baseline error, or every agent crashed) are excluded from metrics and reported as `failed`.
- Only run 1 (`--judge-run`) is put on the judging sheet to keep labelling effort manageable.
- Ruff/Semgrep/ESLint behaviour depends on the machine (Semgrep downloads its `SEMGREP_CONFIG` ruleset, default `p/default`, so it needs network access).

Tests for the metrics: `pytest tests/` (offline, no API key needed).
