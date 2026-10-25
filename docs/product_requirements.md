# Product Requirements Document (PRD)

## Project Title
PR Review Multi-Agent System

## Project Summary
An intelligent multi-agent framework that automates code review on GitHub pull requests. Review responsibility is split across three specialized agents (Code Quality, Bug/Logic, Security), each grounded by static analysis tools (Ruff, ESLint, Semgrep) and coordinated by a LangGraph orchestrator. The system fetches the PR code via a GitHub webhook, runs the agents in parallel, merges and ranks findings, and posts inline comments plus a summary review on the pull request.

## Problem Statement
Manual code review is time-consuming. Single-prompt AI reviewers tend to produce shallow, generic feedback because one prompt must simultaneously reason about style, logic, and security. By decomposing the review into specialized, tool-grounded agents, this project delivers thorough, consistent, and prioritized automated reviews.

## Target End-Users
* **Repository Maintainers:** Reduce manual review burden and ensure quality gates.
* **Contributors:** Receive fast, actionable feedback on their code before human review.

## Implemented Features

### Core System
1. **GitHub App Integration** — Installable GitHub App authenticated with App ID + private key (installation token via PyGithub).
2. **Webhook Listener & Strict Auth** — Triggers on `pull_request` events: `opened`, `synchronize`, `reopened`, and `closed` when merged; strict HMAC `X-Hub-Signature-256` verification (rejects with 503 if `GITHUB_WEBHOOK_SECRET` is unconfigured, 403 on invalid signature); processing runs in background.
3. **Post-Merge Reviews** — A merged PR (`closed` + `merged: true`) receives a full post-merge review, stored with action `merged` and prefixed in the summary.

### Code Analysis
4. **Code Fetching & Exclusions** — Changed files (diff + full content at head commit), skipping lock files, binaries, and minified files. Honors repository `exclude` glob patterns from `.pragent.yml`. PRs capped at 100 files, 200 KB per file.
5. **Related File Context** — Imported files (Python `import`, JS `require`/`import`) resolved from the repo tree and loaded as surrounding context for the bug/logic agent.
6. **Static Analysis Grounding** — Ruff (Python, `--ignore=I001`), ESLint 9 (JavaScript/TypeScript `.js/.jsx/.mjs/.cjs/.ts/.tsx`, built-in ruleset, via local `eslint` binary or `npx`), and Semgrep (`--config=auto --metrics=off`) run in parallel. Results are fed to agents; findings can cite the rule via `tool_ref`.
7. **Secret Redaction** — Regex-based detection and redaction of API keys, passwords, private keys, and database URLs before any storage or LLM use.
8. **Per-Repository Configuration (`.pragent.yml`)** — Read from the PR's *base* branch so pull requests cannot weaken their own review rules. Supports choosing a subset of `agents`, a `min_severity` threshold, and file `exclude` patterns. Safely falls back to defaults on parse errors.

### Multi-Agent Review
9. **Parallel Specialist Agents** — `code_quality` (maintainability, complexity, resource management, duplication, dead code, naming), `bug_logic` (bugs, logic errors, off-by-one, null/None dereference, unclosed resources, unhandled exceptions/rejections, race conditions, type/division bugs, broken contracts against related files), and `security` (vulnerabilities, injection, secrets, unsafe deserialization, authn/authz) run in parallel via LangGraph fan-out. Prompts explicitly suppress trivial formatting/import-order nitpicks. Each produces structured findings (file, line, severity, category, message, suggestion, tool_ref, confidence).
10. **Pluggable Agent Registry** — Agents declared in `app/agents/registry.py` via `AgentSpec`. Add a new agent by adding an `AgentSpec`, set `ENABLED_AGENTS` on the server, or restrict agents per repository via `.pragent.yml`.
11. **Large-PR Chunking & Partial-Review Warnings** — Code is split into chunks (max 40K chars each, max 8 per agent) to fit LLM context windows. When files or chunks exceed capacity (>100 files, >40K chars/file, or >8 chunks), the summary comment prominently flags a partial review notice listing all skipped or truncated files.
12. **Fault Tolerance** — A failing agent chunk or static tool never fails the whole review; errors are reported under "Review notes" in the summary.

### Orchestration & Findings
13. **Tool-Ref Verification** — `tool_ref` claims are verified against real static analysis output; fake references are cleared to prevent LLMs from bypassing the confidence filter.
14. **Diff-Hunk Validation** — Findings on files or lines outside the changed diff hunks are dropped (anti-hallucination).
15. **Confidence Scoring** — Findings below `MIN_CONFIDENCE` (default 0.5) without tool evidence are dropped.
16. **Deduplication & Conflict Flagging** — Deterministic merge of same file + same line (same category) or within ±3 lines with similar wording; then LLM reconciliation for conflict resolution and final severity assignment. Preserves multi-agent attribution across reconciliation and flags unresolved ties without tool evidence as `needs human review`.
17. **Severity Rules & Thresholds** — Tool-rule base severity (Semgrep `ERROR` $\ge$ `high`, Ruff style rules = `low`). Agreement boost: findings from 2+ agents gain +0.1 confidence and +1 severity level. Severity capping: low-confidence findings without tool evidence are capped at `medium`. Findings below the repository's `min_severity` setting are filtered out.

### GitHub Interaction
18. **Inline Comments + Summary** — Findings anchored to diff lines posted as one PR review (capped at `MAX_INLINE_COMMENTS`, default 15, with overflow in the summary). Summary table as a single comment edited in place on every push, highlighting partial-review warnings, counts, `needs human review` flags, and applied repo config notes. If inline posting fails, the summary is still posted.
19. **Idempotent Re-Review** — On `synchronize`:
    - Summary comment updated in place (hidden HTML marker).
    - Already-posted inline comments are not repeated (fingerprint based on file + source line text).
    - Duplicate webhook deliveries for the same commit are skipped.
    - Superseded/stale reviews (PR head moved on) are not posted.

### Infrastructure
20. **Durable Job Queue** — `review_jobs` table: webhook only enqueues; worker process runs reviews, retries failures (`JOB_MAX_ATTEMPTS`), re-queues stale jobs left by crashed workers (`JOB_TIMEOUT_SECONDS`), and supersedes older queued jobs when a new push arrives.
21. **Graceful Shutdown** — On `SIGTERM`/`SIGINT`, the worker finishes the current job then exits.
22. **Flexible Deployment** — Inline worker (single service) or separate web + worker processes. Procfile for Heroku-style platforms.
23. **Database Persistence** — PostgreSQL stores PRs, reviews, findings, changed files, and static analysis output. Schema migrations via Alembic.
24. **Dashboard** — `/dashboard` lists review history (filterable by `repo` and `status`) and displays a **Job Queue Status** table for monitoring background review jobs, attempts, and errors; `/dashboard/review/{id}` shows findings and the posted summary. JSON endpoints: `/reviews`, `/health`.
25. **Structured Logging** — Stdout event stream with `LOG_LEVEL` and `LOG_FORMAT=text|json`.

### Evaluation
26. **Evaluation Harness** — `eval/` benchmarks the multi-agent system against a single-prompt baseline and an optional no-grounding ablation on a fixed, hand-labelled PR set (with cross-file `related_context` snapshots). Measures recall, precision (automatic + human-judged), duplication, line accuracy, latency, cost, inter-annotator peer agreement (`peer_ground_truth.csv`), and false-positive/miss error analysis.

## Future Enhancements
* Resolving/minimizing outdated inline comments automatically (needs the GraphQL API); today GitHub marks them outdated when the code changes.
* Embedding-based semantic de-duplication (cosine similarity ≥ 0.85 for near-duplicate findings).
* Support for additional LLM providers (Anthropic, Google Gemini).
* Configurable rulesets for static analysis tools.
* PR-level caching to avoid re-running unchanged files.
