# Application Flow

End-to-end flow of the PR Agent, from a developer opening a Pull Request to the AI posting its review.

## High-Level Pipeline

```
GitHub webhook ─→ POST /webhook ─→ verify HMAC ─→ enqueue job (PostgreSQL)
                                                         │
                                                    worker loop
                                                    (claim job)
                                                         │
                               ┌─────────────────────────┼─────────────────────────┐
                               │                     fetch_code                     │
                               │        (diff + full content + related files)       │
                               │                         │                         │
                               │                  static_analysis                   │
                               │        (Ruff, ESLint, Semgrep, dep_audit)          │
                               │          ╱          ╱         ╲           ╲        │
                               │ code_quality   bug_logic   security  dependency_audit
                               │    (LLM)         (LLM)       (LLM)       (LLM)     │
                               │          ╲          ╲         ╱           ╱        │
                               │                  orchestrator                      │
                               │      (validate → dedupe → LLM reconcile →         │
                               │       severity rules → anchor to diff)            │
                               └─────────────────────────┼─────────────────────────┘
                                                         │
                                          post review to GitHub
                                  (inline comments + summary + check run)
                                                         │
                                             save to PostgreSQL
                                                         │
                                             mark job done / retry
```

## Detailed Steps

### 1. Webhook Receipt (`app/main.py`)

- **GitHub** sends an HTTP POST on `pull_request` events: `opened`, `synchronize`, `reopened`, `ready_for_review`, or `closed` with `merged: true`.
- **FastAPI** enforces strict HMAC verification and payload validation:
  - If `GITHUB_WEBHOOK_SECRET` is not configured, requests are rejected with **HTTP 503** ("Webhook secret not configured") so the server never accepts unsigned traffic.
  - Verifies the `X-Hub-Signature-256` HMAC against the raw payload. Requests with invalid signatures are rejected with **HTTP 403**.
  - Parses JSON directly from the verified raw body (`json.loads`); malformed JSON is rejected with **HTTP 400** ("Invalid JSON payload").
- Skips draft PRs when `SKIP_DRAFT_PRS=true` (default), returning `{"status": "ignored", "reason": "draft"}`; reviews trigger automatically when converted via `ready_for_review`. Already-merged PRs are never skipped as drafts.
- Deduplicates webhook deliveries by `X-GitHub-Delivery` UUID via `review_jobs.delivery_id` (unique index with savepoint race recovery) or a bounded in-memory `OrderedDict` (max 1024) in no-DB mode, returning `{"status": "duplicate", ...}` without superseding or creating duplicate jobs.
- Ignores other events/actions (including PRs closed without merging).
- If a database is configured, the payload is enqueued into the `review_jobs` table and the endpoint returns `accepted` immediately.
- If no database is available, the review runs in-process as a `BackgroundTask` (fallback mode).
- Separate liveness/health endpoints are exposed at `GET`/`HEAD /` (lightweight `{"status": "ok"}` / empty `200`, no DB query, for Render and uptime monitors) and `GET /health` (verifies database connectivity).

### 2. Job Queue (`app/job_queue.py`)

- Jobs are stored in the `review_jobs` PostgreSQL table (with unique `delivery_id` for webhook deduplication).
- When a new `opened`, `synchronize`, `reopened`, or `ready_for_review` event arrives (`COALESCE_ACTIONS`), any older **queued** (not yet running) pre-merge jobs for the same PR are **superseded** — preventing stale reviews from running. Post-merge (`merged`) jobs are excluded so they never supersede or get superseded by pre-merge jobs.
- Workers claim eligible jobs (`run_after IS NULL OR run_after <= now`) atomically with `FOR UPDATE SKIP LOCKED`, allowing safe horizontal scaling.
- Failed attempts are re-queued with exponential backoff (`JOB_RETRY_BACKOFF_SECONDS * 2^(attempts-1)`, default 15s, capped at 300s) via `run_after` to prevent retry storms during transient API outages.
- While a job runs, the worker **heartbeats** it (refreshes `locked_at` every `JOB_TIMEOUT_SECONDS / 3`, clamped to 5–60s), so a long review is never mistaken for a crashed one and run twice.
- Jobs left `running` by a crashed worker (no heartbeat for `JOB_TIMEOUT_SECONDS`, default 900s) are automatically re-queued, up to `JOB_MAX_ATTEMPTS` (default 3) attempts.
- Job statuses: `queued` → `running` → `done` / `failed` / `superseded`.
- When a job reaches a final status, its webhook payload is cleared (`{}`); only the job row is kept for the dashboard.
- Finished jobs older than `JOB_RETENTION_DAYS` (default 30) are deleted by `purge_old_jobs`, and cached `pr_files`/`static_analysis_results` older than `SNAPSHOT_RETENTION_DAYS` (default 30) are deleted by `purge_old_snapshots`.

### 3. Worker (`app/worker.py`)

- The worker can run **inline** inside the web service (`INLINE_WORKER=true`, the default) or as a **separate process** (`python -m app.worker`).
- Main loop: purge old jobs & snapshots (at most once an hour) → recover stale jobs → claim next job → run review (with a background heartbeat thread) → mark done/failed.
- Any exception from the review, including `ReviewIncompleteError`, marks the attempt failed; the job is re-queued until `JOB_MAX_ATTEMPTS` is reached.
- On `SIGTERM`/`SIGINT`: finishes the current job, then exits gracefully.

### 4. Review Service (`app/review_service.py`)

- Normalizes `closed` + `merged: true` events to `action = "merged"`.
- Wraps the review run and GitHub posting inside `github_review_session()` so `repo` and `pr` objects are reused across API calls during the review (while `get_head_sha` invalidates the cached `pr` to fetch the live head commit).
- Before and after running the LangGraph workflow, two idempotency checks are performed:
  1. **Already reviewed:** if this exact commit SHA already has a posted review in the database (`has_posted_review`), skip it (handles webhook redelivery and `reopened` without new commits). Post-merge reviews (`action == "merged"`) are tracked separately from normal pre-merge reviews (`merged=True`), so merging a PR still triggers its post-merge review even when the head commit was already reviewed before merging.
  2. **Stale head:** after an open PR review completes, if the PR's current head on GitHub has moved on (a new push arrived during the review), the result is discarded and not posted.

### 5. LangGraph Workflow (`app/agents/orchestrator.py`)

Before executing the graph, repository-level configuration is loaded:
- **Per-repository config** (`app/repo_config.py`): Attempts to fetch `.pragent.yml` (or `.pragent.yaml`) from the PR's **base** branch via GitHub API (`fetch_repo_config_text`). Reading from the base branch prevents a PR from weakening its own review rules.
  - Supports: `agents` (subset of server-enabled agents), `min_severity` (hide findings below this level), `fail_on` (Check Run failure threshold: severity or `none`, default `high`), `exclude` (glob patterns of files not to review), and `skip_on_conflict` (skip full AI review when GitHub reports merge conflicts on the PR).
  - Malformed files or missing configs fall back to server defaults without failing the review.
  - Unknown agent names are ignored with a warning; if `agents` contains no known agent, the default agents run instead of an empty review.
- Dynamic graph compilation caches a compiled LangGraph workflow matching the active agent subset.

The graph has four sequential stages with a parallel fan-out/fan-in in the middle:

#### 5a. `fetch_code`
- If `skip_on_conflict: true` is configured in `.pragent.yml`, checks PR mergeability first (`has_merge_conflict`, refreshing `"unknown"` / `null` webhook states via `check_pr_mergeable`), and short-circuits before cache lookup or file fetching with `skipped_on_conflict: true` when an unmerged PR has merge conflicts (`mergeable: false` or `mergeable_state` in `{"dirty", "conflicting"}`) — resulting in `0` LLM calls.
- Checks PostgreSQL (`get_pr_code`) for cached changed files (including persisted `redacted_lines` JSON) and surrounding context files (`status='context'`) on the same `(repo_name, pr_number, commit_sha)`. On a worker retry for the same commit, cached files and their exact `redacted_lines` are reused without re-fetching from GitHub or scanning for literal `[REDACTED]` text.
- Otherwise fetches changed files concurrently (`_read_many`, 6 workers, order-preserving; diff patch + full content at head commit, up to `MAX_FILES = 100` files and `MAX_FILE_BYTES = 200_000` bytes per file) via PyGithub and syncs `mergeable` / `mergeable_state` from the GitHub PR object onto `pull_request` (`_sync_pr_mergeability`). Re-checks `skip_on_conflict` in case GitHub just revealed a conflict. Already-merged PRs (`merged: true`) never trigger `has_merge_conflict`.
- If fetching fails (e.g. missing `GITHUB_APP_ID`/private key, no installation ID in the payload, GitHub API error), the node raises `ReviewIncompleteError` so the job is retried instead of posting an empty review.
- Applies repository `exclude` glob patterns from `.pragent.yml` (e.g., `["docs/**", "*.md"]`), filtering out matching files and recording informational notes for the summary.
- Skips lock files, binaries, minified assets, and `.pem`/`.key` files.
- **Coverage bounds & partial review tracking**:
  - If the PR modifies more than 100 files (`MAX_FILES`), only the first 100 files are fetched, and a coverage warning is recorded.
  - Files whose formatted block exceeds 40K characters (`CHUNK_CHARS`) are truncated to the first 40K characters and flagged in coverage warnings.
  - Chunks exceeding the 8-chunk limit (`MAX_CHUNKS`) are skipped and flagged in coverage warnings.
- **Redacts secrets** (`app/security.py`):
  - Before replacing literal secrets (API keys including Google `AIza`/`AQ.`, passwords, private keys, database URLs) with `[REDACTED]`, `redacted_secret_lines` records the 1-based line numbers of changed diff lines that contained hardcoded secrets (`redacted_lines`).
  - Both `patch` and `content` are then redacted in-place before any database persistence, static analysis, or LLM use.
- Loads **imported/related files** and **repository dependency manifests** (`composer.json`, `requirements.txt`, `pyproject.toml`, `Pipfile`, `package.json`, `go.mod`, `Cargo.toml`) as context (Python `import`, JS/TS `require`/`import`, and PHP `require`/`include`/`use` resolution via `app/agents/context.py`), up to `MAX_RELATED_FILES = 10` files (formatted LLM context capped at `MAX_RELATED_CHARS = 15_000` chars).
- Stores both changed PR files and related context files (`status='context'`) in PostgreSQL (`pr_files`).
- Splits the code into **chunks** (max 40K chars each, max 8 chunks per agent).

#### 5b. `static_analysis`
- Short-circuits with empty results if `skipped_on_conflict` is true.
- Checks PostgreSQL (`get_static_results`) first; if all static tools already succeeded for the current `(repo_name, pr_number, commit_sha)` on an earlier attempt, reuses the cached outputs without re-running subprocesses.
- Runs **Ruff** (Python, `--output-format=concise --no-cache --extend-select=B,PLE --ignore=I001` for bugbear + pylint error checks without import-order nitpicks), **ESLint 9** (JSX enabled, ignores generated `eslint.config.mjs`, dynamically imports `@typescript-eslint/parser` for `.ts/.tsx` with an ignore fallback when absent and skips TS-only PRs cleanly), **Semgrep** (`--config=p/default --metrics=off`), and **`dep_audit`** (`app/agents/dep_audit.py`: parses `composer.json`, `requirements.txt`, `pyproject.toml`, `Pipfile`, `package.json`, `go.mod`, and `Cargo.toml`, checks `.php/.py/.js/.ts/.go/.rs` imports and library API misuse rules against the offline catalog, PHP `CVE-2024-4577`, and—when `DEP_AUDIT_ONLINE=true`—live OSV.dev advisories plus deduplicated, parallelized, 1-hour TTL-cached Packagist/PyPI/npm metadata) in parallel on a temporary copy of the files (skipping any path that escapes the scan root), normalizing file paths to forward slashes (`/`).
- Stages repository-level manifest files fetched from GitHub under `.repo_manifests/` so `dep_audit` can map vulnerable or abandoned repo dependencies directly onto the changed source lines that import or call them.
- Synthesizes `<file>:<line>: [ERROR] hardcoded-secret` entries (for changed lines in `redacted_lines`) and `<file>:<line>: [ERROR] git-conflict-marker` entries (from `scan_conflict_markers`) into Semgrep results, ensuring pre-redacted secrets and committed merge conflict markers remain grounded by static analysis.
- Each tool runs in its own thread; a crash in one tool never stops the others.
- Results are stored idempotently in PostgreSQL (replacing any prior rows for the same PR and commit SHA) and passed to the agents.

#### 5c. Parallel Agents (fan-out)
- Configured agents (subset of `code_quality`, `bug_logic`, `security`, `dependency_audit`) run in parallel.
- Each agent receives its relevant static tool output + code chunks via separate `("system", ...)` instructions and `("human", ...)` data wrapped in per-call nonce-tagged `<untrusted_*_{nonce}>` delimiters (escaping matching closing tags) to resist prompt injection, returning structured findings via Gemini native JSON schema structured output (`AgentFindings` schema). On multi-chunk PRs, `_filter_static_for_files` and `_filter_related_for_files` restrict static alerts, `dep_audit` doc notes, and imported `related_context` blocks to the files in each chunk (manifests kept for `dependency_audit`). `bug_logic` also receives a 5-point defect checklist.
- Each chunk runs in a thread pool (max 4 concurrent per agent) with `contextvars.copy_context().run` so `UsageTracker` accumulates LLM call counts and input/output token usage in a thread- and context-isolated bucket (`contextvars` + `threading.local()`) per review, falling back from standardized `AIMessage.usage_metadata` to raw Gemini `response_metadata.usage_metadata` / `llm_output` (summing `candidates_token_count` + `thoughts_token_count` into `output_tokens`).
- The `bug_logic`, `security`, and `dependency_audit` agents additionally receive surrounding file context (imported files and repository dependency manifests) to detect broken callers, cross-file contract violations, security sanitizers/helpers, vulnerable libraries, and API calls that violate official library documentation.
- A failing chunk or agent is reported under "Review notes" — other agents continue. If **every** enabled agent fails and no findings were produced, `run_pr_review` raises `ReviewIncompleteError` instead of returning a misleading clean review.
- Each finding includes: `file`, `line`, `severity`, `category`, `message`, `suggestion`, optional `suggested_code` (exact single-line replacement for GitHub committable suggestions), `tool_ref`, `confidence`.

#### 5d. `orchestrator` (fan-in)
0. **Deterministic conflict-marker scan** (`findings.py:scan_conflict_markers`): scans changed files/patches for accidentally committed Git conflict markers (`<<<<<<<` / `>>>>>>>`), emitting guaranteed `critical` findings (`confidence: 1.0`, `tool_ref: "git-conflict-marker"`) that are preserved across LLM reconciliation.
1. **Strict tool-ref verification** (`findings.py:verify_tool_refs`): parses actual `(file, line, rule_id)` tool output lines, requires a non-generic rule ID (rejecting bare tool names, severity/noise tokens, message prose, and cross-file matches), validates same file within ±5 lines, and verifies `git-conflict-marker` only against deterministic `conflict_locations` or matching static output lines.
2. **Validation** (`findings.py:validate_findings`): normalizes file paths (`\` → `/`, strips leading `./`) and drops hallucinated findings — file not in the PR, line not in a diff hunk, low confidence without tool evidence.
3. **Deterministic de-duplication** (`orchestrator.py:_dedupe`): same file + same line (same category) or within ±3 lines with similar wording (`SequenceMatcher > 0.55`) → merge into one; the best finding (by `rank_key`: tool evidence > category priority > severity > confidence) survives. Preserves `suggested_code`; unresolved ties without tool evidence are flagged as `needs human review`.
4. **LLM reconciliation** (`orchestrator.py:_llm_reconcile`): the top 60 findings (`MAX_RECONCILE_FINDINGS`) are sent inside nonce-tagged `untrusted_agent_findings` delimiters (`system`/`human` roles) using Gemini native JSON schema structured output (`ReconciledReview`, `method="json_schema"`) to merge duplicates, resolve conflicts, assign final severity, and write an overall summary (any findings beyond 60 are preserved, and if the LLM drops everything when `critical`/`high` findings existed, the deterministic merge is kept). Original evidence (`tool_ref`, `suggested_code`, max `confidence`, all contributing `agents` across matching candidates within the deduplication window, and unresolved `needs_human_review` flags) is preserved across reconciliation, and per-agent feedback strings include every merged finding where that agent contributed.
5. **Severity rules** (`findings.py:apply_severity_rules`): enforces tool-rule base severity (Semgrep / `dep_audit` `ERROR` $\ge$ `high`, Ruff style rules = `low`), agreement boost (2+ agents → +0.1 confidence, +1 severity level), and severity capping (low confidence without tool evidence → capped at `medium`).
6. **Per-repo minimum severity filtering**: drops any findings below `min_severity` set in `.pragent.yml` (default `info`), adding an informational note to the summary.
7. **Anchor to diff lines** (`diff_utils.py:snap_line`): each finding is snapped to the nearest valid diff line (±3 lines tolerance) for inline commenting, capped at `MAX_INLINE_COMMENTS` (default 15 distinct `(file, snapped_line)` locations, highest priority first; findings sharing a snapped location are grouped into one inline comment, and overflow remains in the summary table).

### 6. GitHub Posting (`app/github_integration.py`)

- Authenticates as the GitHub App (App ID + private key → installation token, cached in-memory until 60s before expiry with configurable `GITHUB_TIMEOUT_SECONDS`, default 30s).
- **Inline comments**: groups findings by (file, line), renders optional `suggested_code` as GitHub ```` ```suggestion ```` blocks (4-backtick fence if nested backticks appear), and posts as one PR review using `create_review`. Each comment carries a hidden fingerprint (`<!-- pr-agent:fp=... -->`) based on the file, source line text, and occurrence index (`#1`, `#2`, … for repeated identical lines) so comments are never duplicated and identical lines do not collide. If a batch review fails with HTTP `422`, comments are retried individually so valid comments are still posted (non-`422` errors short-circuit to summary only).
- **Summary comment**: creates or **edits in place** a single comment per PR and summary key (`<!-- pr-agent:summary:review -->` for normal PR reviews, or `<!-- pr-agent:summary:merged -->` for post-merge reviews so pre-merge summaries are preserved) containing:
  - A `> ⚠️ **Merge conflict detected**` banner when the PR has merge conflicts with its base branch (`has_merge_conflict`).
  - A `> 🚨 **Unresolved conflict markers**` banner when committed `<<<<<<<` / `>>>>>>>` conflict markers were found (`scan_conflict_markers`).
  - A `⏭️ **Review skipped (skip_on_conflict: true)**` notice when full AI review was skipped due to merge conflicts.
  - An eye-catching `> ⚠️ **Partial review**` callout whenever files or chunks were truncated or omitted due to size limits.
  - A findings table broken down by severity.
  - Review notes (including static analysis tool issues, excluded files / applied `.pragent.yml` options, and agent errors).
- **Check Run** (`post_check_run`): for non-merged PRs when `ENABLE_CHECK_RUNS=true` (default), creates a `PR Agent Review` Check Run with up to 50 annotations (`failure` if any finding is at or above `.pragent.yml` `fail_on`, default `high`; `neutral` if skipped on conflict; `success` otherwise). HTTP `403` (missing `Checks: write`) is logged and skipped without failing the review.
- If inline posting fails, the summary is still posted.

### 7. Persistence (`app/db_service.py`)

- Review results (including feedback for all four agents: `code_quality_feedback`, `bug_logic_feedback`, `security_feedback`, `dependency_audit_feedback`), telemetry (`elapsed_seconds`, `llm_calls`, `input_tokens`, `output_tokens`), findings (including `confidence`, `needs_human_review`, and comma-joined contributing `agent` names), PR metadata (deduplicated via `uq_pull_requests_repo_pr` and race-safe nested savepoints), changed files + surrounding context files (`status='context'`), and static analysis output are saved to PostgreSQL.
- Viewable at `/dashboard` (review history with `Telemetry` column and `repo`/`status`/`limit` filters — `?limit=` 1–500, default 50 — plus a **Job Queue Status** table showing the 10 most recent jobs filtered by `repo`), `/dashboard/review/{id}` (review telemetry header, findings ordered by severity and confidence with inline code snippets from `pr_files`, expandable **Stored PR & Context Files** viewer, and posted summary), and `/reviews` (JSON API with `?limit=` 1–200, default 20, `?repo=`, `?status=`).
- All of these require `DASHBOARD_TOKEN` (`app/auth.py`), sent as a `Bearer` token or as the Basic-auth password; missing/wrong token → 401, `DASHBOARD_TOKEN` unset → 503.

## Error & Edge-Case Handling

| Scenario | Behaviour |
|----------|-----------|
| Webhook secret not configured | Rejected immediately with HTTP 503; error logged |
| Invalid webhook HMAC signature | Rejected immediately with HTTP 403 |
| Malformed webhook JSON payload | Rejected immediately with HTTP 400 |
| Duplicate `X-GitHub-Delivery` UUID | Deduplicated via `review_jobs.delivery_id` (or in-memory LRU set); returns `{"status": "duplicate"}` |
| Draft PR (`draft: true` + `SKIP_DRAFT_PRS=true`) | Ignored (`{"status": "ignored", "reason": "draft"}`); reviewed on `ready_for_review` |
| PR closed without merge (`merged: false`) | Ignored (`{"status": "ignored"}`); no job enqueued |
| PR merged (`closed` + `merged: true`) | Enqueued as `action="merged"`, reviewed even if commit was reviewed pre-merge, posted under `<!-- pr-agent:summary:merged -->` |
| PR has merge conflict (`mergeable: false` / `dirty`) | Refreshes `"unknown"` state from GitHub; adds `⚠️ Merge conflict detected` banner to summary |
| PR has merge conflict + `skip_on_conflict: true` | Short-circuits before static analysis and LLM calls (`0` LLM calls); posts `⏭️ Review skipped` notice |
| Committed conflict markers (`<<<<<<<` / `>>>>>>>`) | Emits deterministic `critical` finding (`confidence: 1.0`, `tool_ref: "git-conflict-marker"`), inline comment, and `🚨 Unresolved conflict markers` banner |
| Invalid/missing `.pragent.yml` | Logged as warning; review continues using server defaults |
| An agent chunk fails | Error logged; other chunks and agents continue; noted in "Review notes" |
| Every agent fails / PR files can't be fetched | `ReviewIncompleteError`; nothing is posted and the job is retried (up to `JOB_MAX_ATTEMPTS`) |
| `.pragent.yml` lists no known agents | Warning noted; default agents run |
| Dashboard / `/reviews` without valid token | HTTP 401 (HTTP 503 if `DASHBOARD_TOKEN` is unset) |
| A static tool crashes | Caught; other tools run; noted in "Review notes" |
| LLM reconciliation fails | Falls back to the deterministic de-duplication result |
| Database not configured | Reviews still run and are posted to GitHub (nothing is persisted) |
| PR too large / file too large | Capped at 100 files, 40K chars/file, 8 chunks/agent; partial review banner explicitly lists all skipped and truncated files in the summary comment |
| Worker crash during a job | Heartbeat stops; job re-queued after `JOB_TIMEOUT_SECONDS`; up to `JOB_MAX_ATTEMPTS` attempts |
| Long-running review | Heartbeat keeps the job claimed, so it is not re-queued and run twice |
| Newer push arrives mid-review | Stale result discarded; queued jobs for the old commit are superseded |
| Batch inline comment HTTP `422` | Retries comments individually; skips only invalid lines and still posts summary |
| Check Run HTTP `403` (no `Checks: write`) | Logged and skipped; review summary and inline comments are unaffected |
