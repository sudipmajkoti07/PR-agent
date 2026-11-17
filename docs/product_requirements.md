# Product Requirements Document (PRD)

## Project Title
PR Review Multi-Agent System

## Project Summary
An intelligent multi-agent framework that automates code review on GitHub pull requests. Review responsibility is split across four specialized agents (Code Quality, Bug/Logic, Security, and Library/Dependency Audit), each grounded by static analysis and dependency auditing tools (Ruff, ESLint, Semgrep, `dep_audit`) and coordinated by a LangGraph orchestrator. The system fetches the PR code and repository dependency manifests via a GitHub webhook, runs the agents in parallel, merges and ranks findings, and posts inline comments plus a summary review on the pull request.

## Problem Statement
Manual code review is time-consuming. Single-prompt AI reviewers tend to produce shallow, generic feedback because one prompt must simultaneously reason about style, logic, and security. By decomposing the review into specialized, tool-grounded agents, this project delivers thorough, consistent, and prioritized automated reviews.

## Target End-Users
* **Repository Maintainers:** Reduce manual review burden and ensure quality gates.
* **Contributors:** Receive fast, actionable feedback on their code before human review.

## Implemented Features

### Core System
1. **GitHub App Integration** — Installable GitHub App authenticated with App ID + private key (installation token via PyGithub, cached in-memory with configurable `GITHUB_TIMEOUT_SECONDS`).
2. **Webhook Listener & Strict Auth** — Triggers on `pull_request` events: `opened`, `synchronize`, `reopened`, and `closed` when merged; strict HMAC `X-Hub-Signature-256` verification (rejects with 503 if `GITHUB_WEBHOOK_SECRET` is unconfigured, 403 on invalid signature, 400 on malformed JSON payload); processing runs in background.
3. **Post-Merge Reviews** — A merged PR (`closed` + `merged: true`) receives a full post-merge review stored with action `merged`, tracked separately from pre-merge reviews (`has_posted_review(..., merged=True)`), prefixed with `**Post-merge review**`, and posted under its own `<!-- pr-agent:summary:merged -->` marker so the pre-merge review summary is preserved.

### Code Analysis
4. **Code Fetching & Exclusions** — Changed files (diff + full content at head commit), skipping lock files, binaries, minified assets, and `.pem`/`.key` files. Honors repository `exclude` glob patterns from `.pragent.yml` (or `.pragent.yaml`). PRs capped at 100 files and 200 KB fetch size per file (chunks truncated at 40K chars).
5. **Related File & Repo Manifest Context** — Imported files (Python `import`, JS/TS `require`/`import`, PHP `require`/`include`/`use`) and repository dependency manifests (`composer.json`, `requirements.txt`, `pyproject.toml`, `Pipfile`, `package.json`, `go.mod`, `Cargo.toml`) resolved from the repo tree (up to `MAX_RELATED_FILES = 10`, formatted LLM context capped at 15K chars), persisted in `pr_files` (`status='context'`), and loaded as surrounding context for the `bug_logic`, `security`, and `dependency_audit` agents.
6. **Static Analysis & Library Documentation Grounding** — Ruff (Python, `--ignore=I001`), ESLint 9 (JavaScript/TypeScript `.js/.jsx/.mjs/.cjs/.ts/.tsx`, built-in ruleset, via local `eslint` binary or `npx`), Semgrep (`--config=p/default --metrics=off`), and `dep_audit` (parsing `composer.json`, `requirements.txt`, `pyproject.toml`, `Pipfile`, `package.json` and scanning `.php/.py/.js/.ts` files against the built-in offline vulnerability/abandonment catalog, PHP `CVE-2024-4577`, official library API usage rules, and—when `DEP_AUDIT_ONLINE=true`—live OSV.dev advisories and Packagist/PyPI/npm registry metadata) run in parallel with normalized `/` paths. Results are fed to agents; findings can cite the rule via `tool_ref`.
7. **Secret Redaction & Pre-Scan Grounding** — Regex-based detection and redaction of API keys, passwords, private keys, and database URLs before any storage or LLM use (`redact_secrets`), coupled with changed-line tracking (`redacted_secret_lines`) that synthesizes `[ERROR] hardcoded-secret` Semgrep alerts so pre-redaction never hides hardcoded credentials from static analysis or security agents.
8. **Per-Repository Configuration (`.pragent.yml`)** — Read from the PR's *base* branch so pull requests cannot weaken their own review rules. Supports choosing a subset of `agents`, a `min_severity` threshold, file `exclude` patterns, and `skip_on_conflict: true` (short-circuits full AI review with `0` LLM calls when GitHub reports merge conflicts on the PR). Safely falls back to defaults on parse errors; an `agents` list with no known agent names falls back to the default agents rather than running none.
9. **Merge Conflict Detection & Handling** —
   - **Unresolved Conflict Marker Scanner** (`scan_conflict_markers`): deterministically scans changed files and patches for committed Git conflict markers (`<<<<<<<` / `>>>>>>>`), emits a guaranteed `critical` finding (`confidence: 1.0`, `tool_ref: "git-conflict-marker"`), grounds Semgrep static analysis output, and displays a `🚨 Unresolved conflict markers` banner in the summary.
   - **PR Mergeability Warning Banner** (`has_merge_conflict`, `_sync_pr_mergeability`, `check_pr_mergeable`): refreshes `mergeable` and `mergeable_state` from GitHub (including when webhook payloads initially send `"mergeable": null, "mergeable_state": "unknown"`) and displays a prominent `⚠️ Merge conflict detected` banner at the top of the review summary when an unmerged PR conflicts with its base branch.
   - **Skip on Conflict (`skip_on_conflict: true`)**: optionally skips static analysis and LLM agent calls when an open PR has merge conflicts, posting a lightweight `⏭️ Review skipped` notice until conflicts are resolved. Already-merged PRs (`merged: true`) are never flagged or skipped as conflicted.

### Multi-Agent Review
10. **Parallel Specialist Agents** — `code_quality` (maintainability, complexity, resource management, duplication, dead code, naming), `bug_logic` (bugs, logic errors, off-by-one, null/None dereference, unclosed resources, unhandled exceptions/rejections, race conditions, type/division bugs, broken contracts against related files), `security` (vulnerabilities, injection, secrets, unsafe deserialization, authn/authz), and `dependency_audit` (third-party library & runtime vulnerabilities across PHP/Packagist, Python/PyPI, JS/npm, abandoned/deprecated packages, unpinned dependencies, and API calls violating official library documentation) run in parallel via LangGraph fan-out. Prompts explicitly suppress trivial formatting/import-order nitpicks and instruct agents to flag `[REDACTED]` literals on changed lines as hardcoded secret vulnerabilities. Each produces structured findings (file, line, severity, category, message, suggestion, tool_ref, confidence).
11. **Pluggable Agent Registry** — Agents declared in `app/agents/registry.py` via `AgentSpec`. Add a new agent by adding an `AgentSpec`, set `ENABLED_AGENTS` on the server, or restrict agents per repository via `.pragent.yml`.
12. **Large-PR Chunking & Partial-Review Warnings** — Code is split into chunks (max 40K chars each, max 8 per agent) to fit LLM context windows. When files or chunks exceed capacity (>100 files, >40K chars/file, or >8 chunks), the summary comment prominently flags a partial review notice listing all skipped or truncated files.
13. **Fault Tolerance** — A failing agent chunk or static tool never fails the whole review; errors are reported under "Review notes" in the summary. But a review that could not actually run (PR files could not be fetched, or every agent failed) raises `ReviewIncompleteError` and is retried, so an empty "no issues found" review is never posted.

### Orchestration & Findings
14. **Tool-Ref Verification** — `tool_ref` claims are verified against real static analysis output (supporting bracketed/parenthesized and shortened Semgrep rule IDs as well as normalized file paths); fake references are cleared to prevent LLMs from bypassing the confidence filter.
15. **Diff-Hunk Validation** — Findings on files or lines outside the changed diff hunks are dropped (anti-hallucination) after normalizing `\` and `./` file path prefixes.
16. **Confidence Scoring** — Findings below `MIN_CONFIDENCE` (default 0.5) without tool evidence are dropped.
17. **Deduplication & Conflict Flagging** — Deterministic merge of same file + same line (same category) or within ±3 lines with similar wording; then LLM reconciliation for conflict resolution and final severity assignment. Preserves multi-agent attribution, maximum confidence, and `tool_ref` across both deduplication and LLM reconciliation, includes merged findings in every contributing agent's feedback summary, and flags unresolved ties without tool evidence as `needs human review`.
18. **Severity Rules & Thresholds** — Tool-rule base severity (Semgrep / `dep_audit` `ERROR` $\ge$ `high`, Ruff style rules = `low`). Agreement boost: findings from 2+ agents gain +0.1 confidence and +1 severity level. Severity capping: low-confidence findings without tool evidence are capped at `medium`. Findings below the repository's `min_severity` setting are filtered out.

### GitHub Interaction
19. **Inline Comments + Summary** — Findings anchored to diff lines posted as one PR review (capped at `MAX_INLINE_COMMENTS`, default 15, with overflow in the summary). Summary table as a single comment edited in place on every push, highlighting partial-review warnings, counts, `needs human review` flags, and applied repo config notes. If inline posting fails, the summary is still posted.
20. **Idempotent Re-Review** — On `synchronize`:
    - Summary comment updated in place (hidden HTML marker).
    - Already-posted inline comments are not repeated (fingerprint based on file + source line text).
    - Duplicate webhook deliveries for the same commit are skipped.
    - Superseded/stale reviews (PR head moved on) are not posted.

### Infrastructure
21. **Durable Job Queue** — `review_jobs` table: webhook only enqueues; worker process runs reviews, retries failures (`JOB_MAX_ATTEMPTS`) with exponential backoff (`JOB_RETRY_BACKOFF_SECONDS`, tracked via `run_after`), heartbeats running jobs so long reviews aren't run twice, re-queues stale jobs whose worker stopped heartbeating (`JOB_TIMEOUT_SECONDS`), and supersedes older queued pre-merge jobs (`opened`, `synchronize`, `reopened`) when a new push arrives (keeping `merged` jobs independent). Webhook payloads are cleared from finished jobs, and finished jobs older than `JOB_RETENTION_DAYS` (default 30) are purged.
22. **Graceful Shutdown** — On `SIGTERM`/`SIGINT`, the worker finishes the current job then exits.
23. **Flexible Deployment** — Inline worker (single service) or separate web + worker processes. Procfile for Heroku-style platforms.
24. **Database Persistence, Caching & Telemetry** — PostgreSQL stores PRs (with `(repo_name, pr_number)` uniqueness constraint `uq_pull_requests_repo_pr` and savepoint-based race recovery), reviews (including per-agent feedback for all four agents and `elapsed_seconds`, `llm_calls`, `input_tokens`, `output_tokens` tracked via a thread- and `contextvars`-safe `UsageTracker`), findings (including `confidence`, `needs_human_review`, and multi-agent attribution), changed + context files (`pr_files`), and idempotent static analysis output (`static_analysis_results`). On job retries for the same commit, `fetch_code_node` and `static_analysis_node` reuse cached `pr_files` and `static_analysis_results` from PostgreSQL. Schema migrations via Alembic (`0001_baseline` through `0005_job_backoff_and_pr_unique`).
25. **Dashboard & API** — `/dashboard` lists review history (with latency/token telemetry and `repo`/`status`/`limit` filters, default 50, range 1–500) and displays a **Job Queue Status** table (10 most recent jobs, also filtered by `repo`) for monitoring background review jobs, attempts, and errors; `/dashboard/review/{id}` shows review telemetry, findings ordered by severity and confidence (with confidence scores, `⚠️ needs human review` badges, and inline source code snippets from `pr_files`), expandable stored PR & context files, and the posted summary. JSON endpoints: `/reviews` (supports `?limit=` 1–200, default 20, `?repo=`, `?status=`, and includes telemetry fields) and `/health`. The dashboard and `/reviews` are protected by `DASHBOARD_TOKEN` (Bearer token or Basic-auth password) and are closed (503) when it is unset; `/health` and `/webhook` stay public.
26. **Structured Logging** — Stdout event stream with `LOG_LEVEL` and `LOG_FORMAT=text|json`.

### Evaluation
27. **Evaluation Harness** — `eval/` benchmarks the multi-agent system against a single-prompt baseline and optional ablations (`multi_agent_no_grounding`, `multi_agent_no_validation`) on a fixed, hand-labelled PR set (with cross-file `related_context` snapshots). Measures recall, precision (automatic + human-judged), duplication, line accuracy, latency, cost, inter-annotator peer agreement (`peer_ground_truth.csv`), and false-positive/miss error analysis.

## Future Enhancements
* Resolving/minimizing outdated inline comments automatically (needs the GraphQL API); today GitHub marks them outdated when the code changes.
* Embedding-based semantic de-duplication (cosine similarity ≥ 0.85 for near-duplicate findings).
* Support for additional LLM providers (Anthropic, Google Gemini).
* Configurable rulesets for static analysis tools.
* PR-level caching to avoid re-running unchanged files.
