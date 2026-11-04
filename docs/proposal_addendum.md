# Proposal Addendum

> **Project Goal 7.** Provide a measurable, reproducible evaluation of multi-agent vs. single-prompt review.

---

## 1. Project Timeline (8 Weeks)

| Week | Focus | Deliverable / Milestone |
|------|-------|-------------------------|
| 1 | Setup: GitHub App, FastAPI skeleton, webhook + signature check, Postgres schema | Webhook receives PR events and verifies signatures |
| 2 | Diff fetching (PyGithub), file context, diff chunking, line-mapping utility | Diff and file list retrieved for 100% of test PRs |
| 3 | Code Quality Agent + Ruff/ESLint grounding | Structured findings JSON from agent |
| 4 | Bug/Logic Agent (with file context) + Security Agent (Semgrep) | All 3 agents return findings |
| 5 | Orchestrator: parallel dispatch, merge, dedupe, conflict resolution, severity | Consolidated review object |
| 6 | Post inline and summary comments, idempotency for `synchronize`, error handling, minimal dashboard | End-to-end working on a live test repo |
| 7 | Evaluation: run baseline and multi-agent on the PR set, label, compute metrics | Results tables and charts |
| 8 | Fixes, cloud deployment (Render / Procfile), docs, demo video, final report | Final repo, report, demo |

**Buffer:** Weeks 6 to 8 absorb slippage. If behind, cut the dashboard to a plain list view. Do not cut evaluation.

---

## 2. Evaluation Design

**Dataset**
- 20 PRs: 10 Python and 10 JavaScript.
- Sources: own repos plus public open-source PRs (permissive licenses).
- Size: 20–500 changed lines each.
- Mix: bug fixes, features, and refactors. Include at least 5 PRs with a known bug or security issue (for example a PR that was later reverted, or a CVE-fix commit with the fix removed).

**Ground truth**
- Sudip labels issues per PR in a CSV (`file, line, category, severity`).
- Sources: the original human review comments, plus known bug and CVE references.
- Labeling is done *before* running either system, to avoid bias.
- For a second opinion, 5 PRs are re-labeled by a peer or mentor. Report the agreement rate.

**Systems compared**
1. Baseline: one LLM call, full diff, general review prompt, no tools.
2. Multi-agent system, full pipeline.
3. Optional ablation: multi-agent without static-analysis grounding, to show the grounding value.

Same model and temperature for all runs. Run each PR 3 times and report the mean.

**Metrics**

| Metric | Definition | Target |
|--------|-----------|--------|
| Precision | Relevant findings / total findings posted | ≥ 80% |
| Recall | Ground-truth issues found / total ground-truth issues | Higher than baseline |
| Duplication rate | Duplicate or near-duplicate comments / total comments | < 5% |
| Line accuracy | Comments anchored to the correct file and line, checked by automated validation against the diff | ≥ 90% |
| Category coverage | Issues found in each of style, logic and security | Report per category |
| Latency | Webhook to posted review | Median ≤ 3 min for PRs under 500 lines |
| Cost | Tokens and USD per PR | Report mean and max |

**Relevance judging:** each posted comment is marked Relevant, Not relevant, or Nitpick by the labeler. Nitpicks are excluded from precision and reported separately. Judging is blind: baseline and multi-agent outputs are shuffled and unlabeled.

**Analysis:** per-PR comparison table, per-category recall, and a short error analysis of false positives and misses.

---

## 3. Conflict Resolution, Deduplication and Severity

### 3.1 Common finding schema
Every agent returns a list of `Finding` objects (Pydantic schema in `app/schemas.py`):
```json
{"file": "", "line": 0, "severity": "critical|high|medium|low|info",
 "category": "quality|bug|security", "message": "", "suggestion": "",
 "tool_ref": "ruff F401 | semgrep <rule-id> | dep_audit <rule-id> | null",
 "confidence": 0.0}
```
The system adds `agent`, `agents`, and `resolution_note` fields during merging.

### 3.2 Validation (before merging)
- Drop any finding whose line is not within a changed diff hunk. This removes hallucinated line numbers.
- Drop any finding below the confidence threshold (default 0.5) unless it has tool evidence.

### 3.3 Deduplication
1. **Exact:** same file, same or overlapping line range, same category. Merge into one finding and keep the highest confidence.
2. **Semantic:** same file within ±3 lines but different category or wording. Compare with embedding cosine similarity (≥ 0.85) or an LLM same-issue check. If similar, merge and list both sources.
3. A merged finding records all contributing agents. A finding found by 2 or more agents gets a confidence boost.

### 3.4 Conflict resolution
A conflict is two findings on the same line range that disagree, for example "this is fine" vs "this is a bug", or different fixes.

Rules, applied in order:
1. **Tool evidence wins.** A finding backed by Semgrep, `dep_audit`, Ruff or ESLint beats one without.
2. **Category priority:** security > bug > quality.
3. **Tie, or both without evidence:** an LLM judge call gets both findings plus the code and returns keep, merge, or drop with a one-line reason.
4. Conflicts and their resolution are logged in the database, and unresolved ones are flagged in the summary as "needs human review".

### 3.5 Severity rubric

| Level | Criteria | Examples |
|-------|----------|----------|
| **Critical** | Exploitable vulnerability or certain data loss or crash in the main path | SQL injection, hardcoded secret, auth bypass |
| **High** | Likely bug or security weakness with real impact | Unhandled None dereference, missing input validation, off-by-one |
| **Medium** | Possible bug, edge case, or significant maintainability problem | Missing error handling, race condition risk |
| **Low** | Style, readability, minor best-practice issues | Naming, long function, unused import |

**Assignment:** the base severity comes from the category and tool rule (a Semgrep or `dep_audit` ERROR is High or above, a Ruff style rule is Low). The orchestrator LLM may adjust by one level using context, and must give a reason. Confidence below 0.6 caps severity at Medium. Findings found by 2 or more agents are raised by one level, up to Critical.

### 3.6 Final review output
- Findings are sorted by severity, then confidence.
- Cap inline comments (default 15). Overflow goes into the summary.
- The summary shows counts per severity and the top issues, and notes any agent that failed.
- Each inline comment carries a severity label such as `[HIGH][security]`.
