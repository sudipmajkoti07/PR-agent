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
2. **Webhook Listener, Draft Skipping & Strict Auth** — Triggers on `pull_request` events: `opened`, `synchronize`, `reopened`, `ready_for_review`, and `closed` when merged. Skips draft PRs by default (`SKIP_DRAFT_PRS=true`), deduplicates deliveries by `X-GitHub-Delivery` (`review_jobs.delivery_id` + in-memory fallback), and enforces strict HMAC `X-Hub-Signature-256` verification (503 if `GITHUB_WEBHOOK_SECRET` unset, 403 on bad signature, 400 on malformed JSON).
3. **Post-Merge Reviews** — A merged PR (`closed` + `merged: true`) receives a full post-merge review stored with action `merged`, tracked separately from pre-merge reviews (`has_posted_review(..., merged=True)`), prefixed with `**Post-merge review**`, and posted under its own `<!-- pr-agent:summary:merged -->` marker so the pre-merge review summary is preserved.

### Code Analysis
4. **Concurrent Code Fetching & Exclusions** — Changed and related files are fetched concurrently (`ThreadPoolExecutor`, 6 workers) while reusing `repo`/`pr` objects via `github_review_session()`. Skips lock files, binaries, minified assets, and `.pem`/`.key` files; honors `.pragent.yml` `exclude` globs. PRs capped at 100 files and 200 KB fetch size per file (chunks truncated at 40K chars).
5. **Related File & Repo Manifest Context** — Imported files (Python `import`, JS/TS `require`/`import`, PHP `require`/`include`/`use`) and repository dependency manifests (`composer.json`, `requirements.txt`, `pyproject.toml`, `Pipfile`, `package.json`, `go.mod`, `Cargo.toml`) resolved from the repo tree (up to `MAX_RELATED_FILES = 10`, formatted LLM context capped at 15K chars), persisted in `pr_files` (`status='context'`), and filtered per chunk on multi-chunk PRs.
6. **Static Analysis & Library Documentation Grounding** — Ruff (Python, `--extend-select=B,PLE --ignore=I001`), ESLint 9 (JSX enabled; dynamically loads `@typescript-eslint/parser` for `.ts/.tsx` with ignore fallback and skips TS-only PRs when absent), Semgrep (`--config=p/default --metrics=off`), and `dep_audit` (parsing `composer.json`, `requirements.txt`, `pyproject.toml`, `Pipfile`, `package.json`, `go.mod`, and `Cargo.toml`, with `.php/.py/.js/.ts/.go/.rs` import anchoring, offline vulnerability/abandonment catalog, PHP `CVE-2024-4577`, library API usage rules, and—when `DEP_AUDIT_ONLINE=true`—live OSV.dev advisories plus parallel, 1-hour TTL-cached Packagist/PyPI/npm metadata) run in parallel with normalized `/` paths.
7. **Secret Redaction & Pre-Scan Grounding** — Regex-based redaction of API keys (including Google `AIza`/`AQ.`), passwords, private keys, and database URLs before storage or LLM use (`redact_secrets`), persisting exact changed-line numbers (`pr_files.redacted_lines`, JSON) to synthesize `[ERROR] hardcoded-secret` Semgrep alerts without false positives on literal `[REDACTED]` text during retries.
8. **Per-Repository Configuration (`.pragent.yml`)** — Read from the PR's *base* branch so pull requests cannot weaken their own review rules. Supports `agents`, `min_severity`, `fail_on` (Check Run failure threshold, default `high`, or `none`), `exclude` patterns, `skip_on_conflict`, `conflict_resolution` (`suggest` | `detect` | `off`, default `suggest`), `resolve_target` (`helper` | `pr`, default `helper`), `incremental`, and `learn_from_feedback`. Safely falls back to defaults on parse errors; an `agents` list with no known agent names falls back to the default agents.
9. **Merge Conflict Detection, Analysis & AI Resolution** —
   - **Reliable Mergeability Polling** (`check_pr_mergeable`): retries with cache eviction when GitHub returns `mergeable: null` / `mergeable_state: "unknown"` right after a push (`MERGEABLE_POLL_ATTEMPTS`, `MERGEABLE_POLL_DELAY_SECONDS`), and displays a prominent `⚠️ Merge conflict detected` banner on unmerged conflicting PRs.
   - **3-Way Diff3 Conflict Detection & Committed Marker Scanner** (`three_way_merge`, `extract_committed_conflicts`, `fetch_conflict_context`, `scan_conflict_markers`): compares merge-base, PR head, and live base branch tip to pinpoint exact conflicting files and line hunks (cleanly merging non-overlapping/identical edits), and flags committed `<<<<<<<` / `>>>>>>>` conflict markers as `critical` findings.
   - **AI Conflict Resolution Suggestions** (`resolve_file_conflicts`): generates structured resolutions per hunk with secret redaction guards, leftover-marker verification, and Python/JSON syntax checks, rendered directly inside the PR review summary (`conflict_resolution: suggest | detect | off`).
   - **On-Demand `/pragent resolve` Command** (`issue_comment` webhook + `process_conflict_resolution` + `commit_conflict_resolution`): authorized maintainers can comment `/pragent resolve` (helper branch + PR or direct commit via `--direct`, `--branch`, `--dry-run`, or `/pragent conflicts`) to create a lossless 2-parent merge commit via GitHub's Git Data API (with safety blocks for secrets, syntax errors, forks, and binary/lockfile conflicts).
   - **Skip on Conflict (`skip_on_conflict: true`)**: optionally skips LLM review on conflicted open PRs (`0` LLM calls) while still reporting conflicting files/hunks. Already-merged PRs (`merged: true`) are never flagged or skipped as conflicted.

### Multi-Agent Review
10. **Parallel Specialist Agents & Prompt Framing** — `code_quality`, `bug_logic` (with a 5-point defect checklist), `security`, and `dependency_audit` (Packagist, PyPI, npm, Go, crates.io) run in parallel via LangGraph fan-out on Google Gemini (`GEMINI_MODEL`, default `gemini-4-hydrogen`; opt-in Vertex AI Express Mode via `GOOGLE_GENAI_USE_VERTEXAI=true`), using `system`/`human` message separation and per-call nonce-tagged `<untrusted_*_{nonce}>` delimiters against prompt injection. Each returns native JSON schema structured output (`method="json_schema"`) with `file`, `line`, `severity`, `category`, `message`, `suggestion`, optional `suggested_code`, `tool_ref`, and `confidence`.
11. **Pluggable Agent Registry** — Agents declared in `app/agents/registry.py` via `AgentSpec` (including optional `checklist`). Add a new agent by adding an `AgentSpec`, set `ENABLED_AGENTS` on the server, or restrict agents per repository via `.pragent.yml`.
12. **Large-PR Chunking, Per-Chunk Filtering & Partial-Review Warnings** — Code is split into chunks (max 40K chars each, max 8 per agent); multi-chunk PRs filter static alerts, `dep_audit` doc notes, and imported `related_context` per chunk. When files or chunks exceed capacity (>100 files, >40K chars/file, or >8 chunks), the summary comment prominently lists all skipped or truncated files.
13. **Fault Tolerance** — A failing agent chunk or static tool never fails the whole review; errors are reported under "Review notes" in the summary. But a review that could not actually run (PR files could not be fetched, or every agent failed) raises `ReviewIncompleteError` and is retried, so an empty "no issues found" review is never posted.

### Orchestration & Findings
14. **Strict Tool-Ref Verification** — `tool_ref` claims are verified against parsed `(file, line, rule_id)` static tool lines within ±5 lines (rejecting generic noise tokens, bare tool names, message prose, cross-file matches, and spoofed `git-conflict-marker` refs not backed by `scan_conflict_markers` or static output).
15. **Diff-Hunk Validation** — Findings on files or lines outside the changed diff hunks are dropped (anti-hallucination) after normalizing `\` and `./` file path prefixes.
16. **Confidence Scoring** — Findings below `MIN_CONFIDENCE` (default 0.5) without tool evidence are dropped.
17. **Deduplication & Conflict Flagging** — Deterministic merge of same file + same line (same category) or within ±3 lines with similar wording; then LLM reconciliation for conflict resolution and final severity assignment. Preserves multi-agent attribution, maximum confidence, and `tool_ref` across both deduplication and LLM reconciliation, includes merged findings in every contributing agent's feedback summary, and flags unresolved ties without tool evidence as `needs human review`.
18. **Severity Rules & Thresholds** — Tool-rule base severity (Semgrep / `dep_audit` `ERROR` $\ge$ `high`, Ruff style rules = `low`). Agreement boost: findings from 2+ agents gain +0.1 confidence and +1 severity level. Severity capping: low-confidence findings without tool evidence are capped at `medium`. Findings below the repository's `min_severity` setting are filtered out.

### GitHub Interaction
19. **Inline Comments, Committable Suggestions, Summary & Check Runs** — Findings anchored to diff lines posted as one PR review (capped at `MAX_INLINE_COMMENTS`, default 15; batch HTTP `422` falls back to per-comment retries), rendering exact single-line `suggested_code` as GitHub ```` ```suggestion ```` blocks. Summary table is edited in place on every push. Open PRs also receive a `PR Agent Review` Check Run (`ENABLE_CHECK_RUNS=true`, gating on `.pragent.yml` `fail_on`, default `high`, up to 50 annotations, skipping gracefully on `403`).
20. **Idempotent Re-Review** — On `synchronize`:
    - Duplicate `X-GitHub-Delivery` UUIDs are rejected before enqueueing (`{"status": "duplicate"}`).
    - Summary comment updated in place (hidden HTML marker).
    - Already-posted inline comments are not repeated (fingerprint based on file + source line text + occurrence index for repeated identical lines).
    - Already-reviewed commits are skipped; superseded/stale reviews (PR head moved on) are not posted.

### Infrastructure
21. **Durable Job Queue** — `review_jobs` table (with unique `delivery_id`): webhook only enqueues; worker runs reviews, retries failures (`JOB_MAX_ATTEMPTS`) with exponential backoff (`JOB_RETRY_BACKOFF_SECONDS`, via `run_after`), heartbeats running jobs, re-queues stale jobs (`JOB_TIMEOUT_SECONDS`), and supersedes older queued pre-merge jobs (`opened`, `synchronize`, `reopened`, `ready_for_review`). Payloads are cleared from finished jobs; finished jobs older than `JOB_RETENTION_DAYS` (30) and snapshots older than `SNAPSHOT_RETENTION_DAYS` (30) are purged hourly.
22. **Graceful Shutdown** — On `SIGTERM`/`SIGINT`, the worker finishes the current job then exits.
23. **Flexible Deployment & Liveness Probes** — Inline worker (single service) or separate web + worker processes, with a `Procfile` for Heroku-style platforms and PostgreSQL SSL auto-detection for Render. Exposes `GET`/`HEAD /` for lightweight liveness/uptime monitoring (no DB query) and `GET /health` for database connectivity checks.
24. **Database Persistence, Caching & Telemetry** — PostgreSQL stores PRs (`uq_pull_requests_repo_pr` with savepoint race recovery), reviews (4-agent feedback + latency/token telemetry via `UsageTracker`), findings (`COUNT ... GROUP BY` for dashboard pills), changed + context files (`pr_files`, incl. `redacted_lines` JSON), and static analysis output (`static_analysis_results`). Cached snapshots are reused on job retries and pruned after `SNAPSHOT_RETENTION_DAYS`. Migrations via Alembic (`0001_baseline` through `0007_review_job_delivery_id`).
25. **Dashboard & API** — `/reviews` exposes recent reviews with telemetry as JSON (`limit` 1–200, `repo`, `status`); `/dashboard` lists review history (with telemetry and `repo`/`status`/`limit` filters, 1–500) and a **Job Queue Status** table (10 most recent jobs); `/dashboard/review/{id}` validates external PR URLs as `https://` (`noopener noreferrer`), escapes/allowlists severity pills, and shows findings, inline snippets, stored files, and summary. Protected by `DASHBOARD_TOKEN` (503 when unset, 401 when missing/wrong).
26. **Structured Logging** — Stdout event stream with `LOG_LEVEL` and `LOG_FORMAT=text|json`.

### Evaluation
27. **Evaluation Harness** — `eval/` benchmarks the multi-agent system against a single-prompt baseline and optional ablations (`multi_agent_no_grounding`, `multi_agent_no_validation`) on **20 labelled PRs (88 labels)** across Python, JavaScript, TypeScript, and PHP (with cross-file `related_context` snapshots). Measures recall, precision (automatic + human-judged), duplication, line accuracy, latency, cost, inter-annotator peer agreement (`peer_ground_truth.csv`), and false-positive/miss error analysis.

## Future Enhancements
* Resolving/minimizing outdated inline comments automatically (needs the GraphQL API); today GitHub marks them outdated when the code changes.
* Embedding-based semantic de-duplication (cosine similarity ≥ 0.85 for near-duplicate findings).
* Support for additional LLM providers (OpenAI, Anthropic).
* Configurable rulesets for static analysis tools.
* PR-level caching to avoid re-running unchanged files.
