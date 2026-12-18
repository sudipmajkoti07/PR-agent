# PR Agent

A multi-agent framework that automates code review on GitHub pull requests using LangGraph, FastAPI and Google Gemini.

## Overview

PR Agent is a **GitHub App** that listens to `pull_request` webhooks (`opened`, `synchronize`, `reopened`, `ready_for_review`, and `closed` when the PR was **merged**; draft PRs are skipped by default) and `issue_comment` webhooks (`/pragent resolve`, `/pragent conflicts`), fetches the changed code concurrently (plus repository dependency manifests and imported files), runs static & dependency analysis (Ruff, ESLint, Semgrep, `dep_audit`), and dispatches four specialized LLM agents in parallel:

| Agent | Focus | Static Tools |
|-------|-------|-------------|
| `code_quality` | Maintainability, complexity, resource management, duplication, dead code, naming (skips trivial formatting/import-order nitpicks) | Ruff, ESLint |
| `bug_logic` | Bugs, logic errors, off-by-one, null/None dereference, unclosed resources, unhandled exceptions/rejections, race conditions/thread-safety, type/division bugs, broken callers/contracts against related files (guided by a 5-point defect checklist) | Ruff, ESLint, Semgrep |
| `security` | Vulnerabilities, injection, hard-coded secrets, unsafe deserialization, authn/authz, cross-file security controls/sanitizers in related files | Semgrep |
| `dependency_audit` | Third-party library & runtime vulnerabilities (Packagist/PHP, PyPI/Python, npm/JS/TS, Go, crates.io/Rust), abandoned/deprecated packages, unpinned dependencies, and library API calls that violate official library documentation | `dep_audit`, Semgrep |

An orchestrator node then de-duplicates findings, resolves conflicts, assigns final severity (`critical` > `high` > `medium` > `low` > `info`), analyzes 3-way merge conflicts with optional AI resolution suggestions, and posts **inline comments** (with committable GitHub ```` ```suggestion ```` blocks when safe single-line fixes exist), a **summary comment** edited in place on every push, and a **GitHub Check Run** gating on configurable severity (`fail_on`, default `high`). Everything is stored in PostgreSQL and manageable from a built-in dashboard with conflict resolution and guarded PR merging.

## Architecture

```
GitHub webhook (pull_request, issue_comment) ─→ POST /webhook ─┐
Dashboard resolve action (/dashboard/review/{id}/resolve) ─────┴─→ job queue (PostgreSQL)
                                                                            │
                                                                       worker loop
                                                                            │
        ┌───────────────────────────────────────────────────────────────────┴──────────────┐
        │                                                                                  │
   resolve_conflicts                                                              PR review actions
   (3-way diff3 + markers →                                                                │
    AI resolution → syntax/safety checks →           ┌─────────────────────────────────────┴─────────────────────────────────────┐
    Git Data API commit / helper PR →                │                                 fetch_code                                │
    save conflict_resolutions)                       │  (PyGithub: diff + content + related files + incremental + feedback +     │
                                                     │   3-way conflict candidates)                                              │
                                                     │                                     │                                     │
                                                     │                              static_analysis                              │
                                                     │                    (Ruff, ESLint, Semgrep, dep_audit)                     │
                                                     │                 ╱          ╱               ╲           ╲                  │
                                                     │       code_quality    bug_logic         security   dependency_audit       │
                                                     │          (LLM)          (LLM)             (LLM)         (LLM)             │
                                                     │                 ╲          ╲               ╱           ╱                  │
                                                     │                                orchestrator                               │
                                                     │     (dedupe → LLM reconcile → severity rules → feedback → conflicts)      │
                                                     └─────────────────────────────────────┬─────────────────────────────────────┘
                                                                                           │
                                                                             post review (inline + summary + check run)
                                                                                           │
                                                                                  save to PostgreSQL
                                                                                           │
                                                               /dashboard & /reviews (history, conflicts, guarded PR merge)
```

## Features

- **HMAC webhook verification** — verifies `X-Hub-Signature-256` on every request.
- **Background processing** — reviews run in a background worker; the webhook responds within GitHub's 10-second limit.
- **Durable job queue** — the `review_jobs` table survives restarts; failed jobs are retried (`JOB_MAX_ATTEMPTS`) with exponential backoff (`JOB_RETRY_BACKOFF_SECONDS`, default 15s, tracked via `run_after`); the worker heartbeats running jobs, so only jobs whose worker stopped heartbeating for `JOB_TIMEOUT_SECONDS` are re-queued (long reviews are never run twice).
- **Job & snapshot cleanup** — webhook payloads are cleared from finished jobs (`done` / `failed` / `superseded`), and the worker purges finished jobs older than `JOB_RETENTION_DAYS` (default 30) plus cached `pr_files` and `static_analysis_results` older than `SNAPSHOT_RETENTION_DAYS` (default 30) once an hour.
- **No false "clean" reviews** — if the PR files can't be fetched (e.g. GitHub App misconfigured) or every agent fails, the review raises `ReviewIncompleteError` and the job is retried instead of posting an empty "no issues found" review.
- **Graceful shutdown** — on `SIGTERM`/`SIGINT` the worker finishes its current job, then exits.
- **Secret redaction & pre-scan grounding** — likely secrets in code (API keys including Google `AIza`/`AQ.`, passwords, private keys, database URLs) are redacted before storage or LLM use (`app/security.py:redact_secrets`), while exact changed lines redacted (`redacted_lines`) are persisted as JSON on `pr_files` and synthesized into Semgrep `[ERROR] hardcoded-secret` findings (so retries never misflag literal `[REDACTED]` text).
- **Prompt injection defense** — specialist and reconciler LLM calls split instructions and data across `system`/`human` messages and wrap PR diffs, surrounding files, tool output, and finding text in per-call nonce-tagged `<untrusted_*_{nonce}>` delimiters (escaping matching closing tags).
- **Large-PR handling & per-chunk context filtering** — code is split into chunks (40K chars/chunk, max 8 per agent); on multi-chunk PRs, `static_results`, `dep_audit` doc notes, and imported `related_context` blocks are filtered to only the files in each chunk (repo manifests kept for `dependency_audit`). Lock files, binaries, minified assets, and `.pem`/`.key` files are skipped; PRs are capped at 100 files and 200 KB fetch size per file (files over 40K chars are truncated per chunk).
- **Concurrent GitHub & registry fetches** — `fetch_pr_files` and `fetch_related_files` read file blobs concurrently (up to 6 workers, order-preserving) while `github_review_session()` reuses `repo`/`pr` objects across a review (`get_head_sha` still fetches the live head SHA). `dep_audit` registry lookups are deduplicated, prioritized, fetched concurrently (6 workers), and TTL-cached in memory (1 hour, max 512 entries).
- **Diff-hunk validation & confidence scoring** (`app/findings.py`):
  - Drops hallucinated findings (files or line numbers outside the changed diff hunks, after normalizing `\` and `./` file paths).
  - Strictly verifies cited `tool_ref` claims against parsed `(file, line, rule_id)` static tool lines within ±5 lines (rejecting generic noise tokens, bare tool names, message prose, cross-file hits, and spoofed `git-conflict-marker` refs not backed by `scan_conflict_markers` or static output).
  - Filters out low-confidence findings (`MIN_CONFIDENCE`, default 0.5) unless backed by static analysis.
  - Conflict resolution: tool evidence wins, followed by category priority (`security` > `bug` > `quality`). Unresolved ties without tool evidence are flagged as `needs human review`.
  - Near-duplicate merging: merges findings on the same line (same category) or within ±3 lines with similar wording, preserving all contributing `agents`, highest `confidence`, `tool_ref`, and `suggested_code` across both deterministic deduplication and LLM reconciliation.
  - Tool-rule base severity: Semgrep and `dep_audit` `ERROR` rules default to at least `high`; Ruff style rules (`E/W/I/N/D/Q/COM/UP`) default to `low`.
  - Agreement boost: findings flagged by 2+ specialist agents gain confidence (+0.1) and are raised one severity level.
  - Severity capping: speculative findings without tool evidence are capped at `medium`.
  - Inline comment cap & partial `422` fallback: caps inline review comments at `MAX_INLINE_COMMENTS` (default 15 distinct file/line locations, highest severity first; overflow stays in the summary table). If a batch `create_review` fails with HTTP `422`, comments are retried individually so one bad line does not drop valid comments.
  - Committable suggestion blocks: findings with an exact single-line `suggested_code` render as GitHub ```` ```suggestion ```` blocks (using a 4-backtick fence when nested triple backticks appear).
- **GitHub Check Runs** — when `ENABLE_CHECK_RUNS=true` (default), posts a `PR Agent Review` Check Run on open PR commits gating on `fail_on` (default `high` → `failure` on `critical`/`high`, `neutral` when skipped on conflict, up to 50 annotations). Gracefully skips on HTTP `403` if `Checks: write` is not granted.
- **Draft-PR skipping** — skips draft PRs by default (`SKIP_DRAFT_PRS=true`) and automatically reviews them once marked ready (`ready_for_review`).
- **Pluggable agents** — agents are declared in `app/agents/registry.py`; add an `AgentSpec` (including optional `checklist` items) to add an agent, or set `ENABLED_AGENTS` to run a subset. Agent prompts explicitly suppress trivial nitpicks (e.g., import ordering or purely stylistic preferences) to keep feedback high-signal.
- **Static analysis & library documentation grounding** (`app/agents/tools.py`, `app/agents/dep_audit.py`) — runs **Ruff** (`--extend-select=B,PLE --ignore=I001` for Python, including flake8-bugbear and pylint error rules), **ESLint 9** (JSX enabled; dynamically loads `@typescript-eslint/parser` for `.ts/.tsx` with an ignore fallback when absent, skipping TS-only PRs cleanly without Espree parse errors), **Semgrep** (`--config=p/default --metrics=off`, override with `SEMGREP_CONFIG`), and **`dep_audit`** (parses `composer.json`, `requirements.txt`, `pyproject.toml`, `Pipfile`, `package.json`, `go.mod`, and `Cargo.toml`, with `.php/.py/.js/.ts/.go/.rs` import anchoring against OSV.dev advisories and Packagist/PyPI/npm metadata when `DEP_AUDIT_ONLINE=true`, plus the built-in offline catalog, PHP `CVE-2024-4577`, and unsafe library API usage rules) in parallel with normalized `/` file paths across platforms.
- **Fault-tolerant** — a failing agent or static tool never fails the whole review; problems are listed under "Review notes".
- **Per-repository config** — an optional `.pragent.yml` (or `.pragent.yaml`) in the repo root (read from the PR's *base* branch, so a PR can't weaken its own review):
  ```yaml
  agents: [code_quality, security]   # subset of server-enabled agents (default: all)
  min_severity: low                  # hide findings below this level (default: info)
  fail_on: high                      # Check Run failure threshold: critical|high|medium|low|info|none (default: high)
  skip_on_conflict: true             # skip full AI review when PR has merge conflicts (default: false)
  conflict_resolution: suggest       # suggest | detect | off — 3-way conflict analysis & AI suggestions (default: suggest)
  resolve_target: helper             # helper (branch + PR) | pr (direct push) for `/pragent resolve` (default: helper)
  incremental: true                  # on synchronize pushes, re-review only changed files (default: true)
  learn_from_feedback: true          # suppress patterns rejected via 👎 / false-positive replies (default: true)
  exclude: ["docs/**", "*.md"]       # glob patterns of files not to review
  ```
  `agents` and `exclude` accept either a YAML list or a single string. Unknown agent names are ignored with a warning; if `agents` lists no known agent at all, the default agents run (so a typo can't silently turn off the review).
- **Merge conflict detection, analysis & AI resolution** (`app/conflict_resolver.py`, `app/github_integration.py`) —
  - **Reliable mergeability polling** (`check_pr_mergeable`): retries with cache eviction when GitHub initially returns `mergeable: null` / `mergeable_state: "unknown"` (`MERGEABLE_POLL_ATTEMPTS`, `MERGEABLE_POLL_DELAY_SECONDS`) and adds a `⚠️ Merge conflict detected` banner on conflicting open PRs.
  - **3-way diff3 conflict detection & committed marker scanner** (`three_way_merge`, `extract_committed_conflicts`, `fetch_conflict_context`, `scan_conflict_markers`): compares merge-base, PR head, and base tip to report exact conflicting files and line hunks (cleanly merging non-overlapping/identical edits) and emits `critical` findings for committed `<<<<<<<` / `>>>>>>>` markers.
  - **AI conflict resolution suggestions** (`resolve_file_conflicts`): generates structured hunk resolutions with secret-redaction guards, leftover-marker checks, and Python/JSON syntax validation inside the PR review summary (`conflict_resolution: suggest | detect | off`).
  - **On-demand `/pragent resolve` command** (`issue_comment` webhook): maintainers can comment `/pragent resolve` (helper branch + PR or direct commit via `--direct`, `--branch`, `--dry-run`, or `/pragent conflicts`) to create a lossless 2-parent merge commit via GitHub's Git Data API (requires `Contents: write` and `Pull requests: write` GitHub App permissions).
  - **Optional skip on conflict** (`skip_on_conflict: true` in `.pragent.yml`): skips LLM review (`0` LLM calls) while still reporting conflicting files/hunks. Already-merged PRs (`merged: true`) are never flagged or skipped.
- **Partial-review warning** — if a PR is too large (more than 100 files, oversized files, or more than 8 LLM chunks), the summary comment lists exactly which files were not (fully) reviewed.
- **Strict webhook auth & validation** — every request must carry a valid `X-Hub-Signature-256`; if `GITHUB_WEBHOOK_SECRET` is unset, all requests are rejected (503); invalid signatures return 403 and malformed JSON payloads return 400.
- **Idempotent on every push** (`synchronize`):
  - **Webhook delivery deduplication**: `X-GitHub-Delivery` UUIDs are stored on `review_jobs.delivery_id` (unique index with savepoint race recovery, plus a bounded in-memory set when running without a DB); duplicate deliveries return `{"status": "duplicate"}`.
  - The summary is **one comment per PR, edited in place** (hidden HTML marker), showing the reviewed commit.
  - Inline comments are fingerprinted by file + source line text + occurrence index (`#1`, `#2`, … for repeated identical lines like `return None`), so already-commented issues are **not re-posted** and identical lines do not collide.
  - A commit that already has a posted review is skipped (webhook redelivery, `reopened` without new commits).
  - Queued jobs for the same PR (`opened`, `synchronize`, `reopened`, `ready_for_review`) are **superseded** by a newer push (post-merge `merged` jobs are never coalesced), and a review that finishes after the PR head moved on is not posted.
- **Post-merge reviews** — a merged PR (`closed` + `merged: true`, normalized to `action="merged"`) is tracked separately from pre-merge reviews (`has_posted_review(..., merged=True)`), receives a full review with a `**Post-merge review**` prefix, and posts its own summary comment (`<!-- pr-agent:summary:merged -->`) without overwriting the pre-merge review summary.
- **Review telemetry & persistence** — thread- and context-safe `UsageTracker` (`contextvars` + `threading.local()`) records per-review `elapsed_seconds`, `llm_calls`, `input_tokens`, and `output_tokens` (including Gemini `response_metadata.usage_metadata` fallback and thinking tokens) on `pr_reviews` (along with per-agent feedback for all four agents including `dependency_audit_feedback`, incremental `reviewed_files`, and redacted `has_merge_conflict` / `conflict_analysis` state). `pull_requests` enforces a `(repo_name, pr_number)` uniqueness constraint with savepoint-based race recovery and stores `installation_id` for dashboard actions. `review_findings` stores per-finding `confidence`, `needs_human_review`, and multi-agent attribution; `finding_feedback` stores harvested reviewer reactions/replies; `conflict_resolutions` records comment and dashboard conflict-resolution runs; and `pr_files` persists both changed PR files and surrounding context files (`status='context'`, imported files + repo manifests), allowing `fetch_code_node` / `static_analysis_node` to reuse cached `pr_files` and `static_analysis_results` from PostgreSQL on job retries for the same commit.
- **Dashboard auth** — `/dashboard*` and `/reviews` require `DASHBOARD_TOKEN` (as a `Bearer` token or the Basic-auth password); if it is unset they return 503. Mutating dashboard endpoints (`/resolve`, `/merge`) additionally enforce same-origin `Origin` header validation.
- **Built-in dashboard** (`app/dashboard.py`, `app/dashboard_ui.py`) — clean, minimalist HTML UI with light/dark theme toggle (`t`) and keyboard shortcuts (`/` search, `?` help, `Esc`):
  - `/dashboard`: KPI summary strip (Reviews, Total Findings, Merge Conflicts, Avg Latency / tokens / failed jobs), view tabs (`All`, `Conflicts`, `Failed`), repository search and filter popover (`repo`, `status`, `conflicts`, `limit` 1–500, default 50), review history aggregated via SQL `COUNT ... GROUP BY` with clickable rows and latency/token telemetry, and a live **Job Queue** table (10 most recent jobs, filtered by `repo`, with `All`/`Active`/`Failed`/`Done` filter tabs and expandable copyable error details).
  - `/dashboard/review/{id}`: readiness/findings/files/telemetry summary strip, section jump navigation, **Merge Conflicts** panel (side-by-side PR vs Base hunks, copyable AI suggested resolutions, **Analyze conflicts (dry-run)** / **Resolve via Helper PR** actions via `POST /dashboard/review/{id}/resolve`, and **Resolution History**), interactive **Findings** list (ordered by severity & confidence with severity tabs, `Human review` filter, live search, inline source code snippets from `pr_files`, and arbitration notes), **Stored PR & Context Files** diff/source viewer, collapsible **Agent & Static Analysis Diagnostics** tabs (per-agent feedback and raw static tool output), rendered & raw Markdown **Summary comment** viewer, and a guarded **Merge PR** modal (`POST /dashboard/review/{id}/merge`, supporting `merge`/`squash`/`rebase`, optional commit title/message, blocking-finding & failed-Check-Run acknowledgment, head-SHA pinning, and live conflict/draft/closed/active-resolve-job guards). External PR links are strictly validated as `https://` (`rel="noopener noreferrer" target="_blank"`), and Markdown/diff rendering is XSS-safe.
- **Structured logging** — stdout event stream (`LOG_LEVEL`, `LOG_FORMAT=text|json`).
- **Incremental review on each push** — on `synchronize` pushes, compares the previous posted review's commit against the new head via GitHub's compare API, re-runs static analysis and LLM agents only on files changed (or not fully covered) since the last review, and carries earlier findings on unchanged files into the summary and Check Run (automatically falls back to a full review on force-pushes/rebases; toggle with `INCREMENTAL_REVIEW` or `.pragent.yml` `incremental`).
- **Reviewer feedback learning** (`app/feedback.py`) — embeds a hidden metadata marker in inline comments, harvests 👍/👎 reactions and human thread replies (`false positive`, `not an issue`, `/pragent ignore`, etc.) into `finding_feedback`, suppresses patterns reaching net negative score `FEEDBACK_SUPPRESS_THRESHOLD` (default `2`), and hints agents to avoid rejected patterns while never suppressing `critical` or `security` findings (flagged as disputed instead; toggle with `FEEDBACK_LEARNING` or `.pragent.yml` `learn_from_feedback`).
- **Database migrations** — schema changes run as a one-off admin process with Alembic (`alembic upgrade head`, migrations `0001`–`0009`), never at app startup.
- **Evaluation harness** — benchmarks the multi-agent system against a single-prompt baseline and optional ablations (`multi_agent_no_grounding`, `multi_agent_no_validation`) on **20 labelled PRs (88 labels)** across Python, JavaScript, TypeScript, and PHP with cross-file `related_context` (recall, human-judged precision, duplication, line accuracy, latency, cost, peer inter-annotator agreement, and error analysis): see [`eval/README.md`](eval/README.md).

## Project Structure

```
app/
  main.py                FastAPI app: /, /webhook (pull_request & issue_comment), /health, /reviews, lifespan (inline worker)
  auth.py                DASHBOARD_TOKEN check for /dashboard* and /reviews (Bearer or Basic password)
  dashboard.py           HTML dashboard routes: /dashboard, /dashboard/review/{id}, /resolve, /merge
  dashboard_ui.py        Minimalist UI primitives, CSS design system (light/dark), client scripts, XSS-safe Markdown & diff renderers
  review_service.py      Runs reviews and `/pragent resolve` / dashboard conflict-resolution jobs → GitHub → DB
  worker.py              Worker process: `python -m app.worker` (job heartbeat + hourly purge)
  job_queue.py           Database-backed job queue (enqueue / claim / heartbeat / retry / recover / supersede / purge)
  agents/
    orchestrator.py      LangGraph workflow (fetch → static analysis → agents → orchestrator) + UsageTracker
    registry.py          AgentSpec definitions + ENABLED_AGENTS
    tools.py             Ruff / ESLint (JS & TS) / Semgrep / dep_audit runners (normalized cross-platform paths)
    dep_audit.py         Library documentation, OSV/CVE vulnerability, and PHP/Python/JS/Go/Rust auditor
    context.py           Resolves imported files (Python/JS/PHP) and repo dependency manifests for context
  github_integration.py  PyGithub: cached tokens, mergeable polling, 3-way conflict context, Git Data merge commits, PR merging, check runs
  conflict_resolver.py   Pure-Python 3-way diff3 merge, committed marker parser, AI conflict resolution, `/pragent resolve` parser
  diff_utils.py          Diff hunk parsing, line mapping, snap-to-diff for inline comments
  findings.py            Path normalization, conflict marker scanner, validation, strict tool-ref verification, severity rules
  feedback.py            Reviewer feedback harvesting (👍/👎, replies), rule aggregation, and non-security suppression
  security.py            Regex-based secret redaction + changed-line secret detection (redacted_secret_lines)
  schemas.py             Pydantic models (Finding incl. suggested_code, AgentFindings, ReconciledReview, FileConflictResolution)
  models.py              SQLAlchemy tables (PullRequest, PRReview, ConflictResolution, ReviewFinding, FindingFeedback, PRFile, StaticAnalysisResult, ReviewJob)
  repo_config.py         Per-repo config parser (.pragent.yml: agents, min_severity, fail_on, exclude, conflict & incremental/feedback options)
  db_service.py          Database read/write helpers (SQL GROUP BY counts, snapshot pruning, reviews, findings, feedback, conflicts, jobs, files)
  database.py            Engine / session setup
  logging_config.py      Stdout logging setup (text / JSON format)
alembic/                 Database migrations (0001_baseline .. 0009_dashboard_conflicts)
Procfile                 release (migrate) / web / worker process types
docs/                    Flow, requirements, tech stack, proposal
eval/                    Evaluation harness (see eval/README.md)
  baseline.py            Single-prompt baseline reviewer
  dataset.py             Dataset loader for eval (ground truth, peer labels, PR snapshots)
  fetch_pr.py            Fetches real PRs into the dataset
  make_sample.py         Creates synthetic smoke-test PRs
  run_eval.py            Main eval runner (run / validate / report)
  judging.py             Blind relevance judging sheet export & human-judged precision
  metrics.py             Precision, recall, duplication, line accuracy, latency, cost, peer agreement
  dataset/               Ground-truth labels, peer labels, and PR snapshots (with related_context)
tests/                   Offline unit tests (`pytest tests/`, isolated via tests/conftest.py)
```

## Setup Instructions

### 1. GitHub App Creation

1. Go to your GitHub **Developer Settings → GitHub Apps** and create a new GitHub App.
2. **Permissions:** Grant **Read & write** for `Pull requests`, **Read & write** for `Contents` (**Read** alone suffices for review-only mode; **Read & write** is required for `/pragent resolve`, dashboard Helper PR creation, and dashboard **Merge PR**), and (optional, for check-run gating) **Read & write** for `Checks`.
3. **Events:** Subscribe to `Pull request` and `Issue comments` (required for `/pragent resolve` and `/pragent conflicts` PR commands).
4. Generate a **Private Key**, download it (e.g., `mypragent.YYYY-MM-DD.private-key.pem`), and save it to the root of this project (it is git-ignored; never commit it).

### 2. Environment Variables

Copy `.env.example` to `.env` and fill in the values:

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `GITHUB_WEBHOOK_SECRET` | Yes | — | Webhook HMAC secret set in the GitHub App |
| `GITHUB_APP_ID` | Yes | — | GitHub App ID |
| `GITHUB_PRIVATE_KEY_PATH` | Yes* | `github_app_key.pem` | Path to the `.pem` private key file |
| `GITHUB_PRIVATE_KEY` | Yes* | — | Private key contents (alternative to the path; use for deployment) |
| `DATABASE_URL` | Yes | — | PostgreSQL connection string |
| `GEMINI_API_KEY` | Yes | — | Google Gemini API key (`GOOGLE_API_KEY` also accepted) |
| `GEMINI_MODEL` | No | `gemini-4-hydrogen` | Gemini model name for all LLM calls (Gemini 3/4 use default temperature; `1.x`/`2.x` use `0`) |
| `GOOGLE_GENAI_USE_VERTEXAI` | No | `false` | Set `true` to route via Vertex AI Express Mode (AI Studio `AQ.` auth keys use the Gemini Developer API by default) |
| `DASHBOARD_TOKEN` | Yes† | — | Token for `/dashboard*` and `/reviews` (Bearer token or Basic-auth password, any username) |
| `ENABLED_AGENTS` | No | all four | Comma-separated subset, e.g. `code_quality,security,dependency_audit` |
| `LOG_LEVEL` | No | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `LOG_FORMAT` | No | `text` | `text` or `json` |
| `INLINE_WORKER` | No | `true` | Worker runs inside the web service; set `false` to run separately |
| `JOB_MAX_ATTEMPTS` | No | `3` | Max retries before a job is marked failed |
| `JOB_RETRY_BACKOFF_SECONDS` | No | `15` | Base exponential backoff in seconds before retrying a failed job (capped at 300s) |
| `JOB_TIMEOUT_SECONDS` | No | `900` | Running jobs with no heartbeat for this long are re-queued |
| `JOB_RETENTION_DAYS` | No | `30` | Finished jobs older than this are deleted |
| `SNAPSHOT_RETENTION_DAYS` | No | `30` | Cached `pr_files` & `static_analysis_results` older than this are deleted |
| `WORKER_POLL_SECONDS` | No | `2` | Worker poll interval |
| `GITHUB_TIMEOUT_SECONDS` | No | `30` | HTTP timeout in seconds for GitHub API requests |
| `MIN_CONFIDENCE` | No | `0.5` | Drop findings below this confidence (unless backed by static analysis) |
| `VALIDATE_DIFF_LINES` | No | `true` | Drop findings on lines outside the diff hunks |
| `MAX_INLINE_COMMENTS` | No | `15` | Cap inline comments per review (overflow stays in the summary table) |
| `SEMGREP_CONFIG` | No | `p/default` | Semgrep ruleset (`auto` is not allowed because metrics are off) |
| `DEP_AUDIT_ONLINE` | No | `true` | Query live OSV.dev & Packagist/PyPI/npm registry docs during `dep_audit` (`false` = offline catalog only) |
| `SKIP_DRAFT_PRS` | No | `true` | Skip draft PRs until marked `ready_for_review` |
| `ENABLE_CHECK_RUNS` | No | `true` | Post GitHub Check Runs gating on `fail_on` (needs `Checks: write`; gracefully skipped on 403) |
| `INCREMENTAL_REVIEW` | No | `true` | Re-review only files changed since the last posted review on `synchronize` pushes |
| `FEEDBACK_LEARNING` | No | `true` | Learn per-repo suppressions from reviewer reactions/replies on bot inline comments |
| `FEEDBACK_SUPPRESS_THRESHOLD` | No | `2` | Net negative feedback score required to suppress a non-security/non-critical finding pattern |
| `MERGEABLE_POLL_ATTEMPTS` | No | `4` | Retries when GitHub returns `mergeable: null` / `mergeable_state: "unknown"` |
| `MERGEABLE_POLL_DELAY_SECONDS` | No | `1.5` | Delay in seconds between mergeability poll retries |
| `CONFLICT_AUTO_RESOLVE_MIN_CONFIDENCE` | No | `0.65` | Below this hunk confidence, `/pragent resolve` opens a helper PR instead of pushing directly |

*One of `GITHUB_PRIVATE_KEY_PATH` or `GITHUB_PRIVATE_KEY` is required.

†Without it the dashboard and `/reviews` return 503 (closed by default); webhooks still work.

### 3. Running Locally

```bash
# 1. Create and activate a virtual environment
python -m venv venv
source venv/bin/activate        # or venv\Scripts\activate on Windows

# 2. Install dependencies
pip install -r requirements.txt
# ESLint additionally needs Node/npx; it is skipped if unavailable.

# 3. Apply database migrations (one-off admin process)
alembic upgrade head

# 4. Start the server (includes the inline worker by default)
uvicorn app.main:app --reload
```

The review worker runs inside the web service by default (`INLINE_WORKER=true`), so no second process is needed.

To **scale out**, set `INLINE_WORKER=false` on the web service and run the worker separately:

```bash
python -m app.worker
```

#### Exposing Locally with ngrok

```bash
ngrok http 8000
# Then set your GitHub App's Webhook URL to https://<id>.ngrok-free.app/webhook
```

### 4. Deployment

**Single-service** (e.g. Render):
```bash
alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT
```
Point Render health checks or external uptime monitors at `GET`/`HEAD /` for a lightweight liveness probe with no database query (use `GET /health` to also verify PostgreSQL connectivity).

**Heroku-style** (uses the `Procfile`):
- `release`: runs `alembic upgrade head` (migrations)
- `web`: starts the FastAPI server
- `worker`: optional separate worker process

### 5. Testing

```bash
# Install dev dependencies
pip install -r requirements-dev.txt

# Run all tests (offline, no API key needed)
pytest tests/

# Run a specific test file
pytest tests/test_findings.py -v
```

### 6. Trying It Out

1. Install the GitHub App on a test repository.
2. Open (or push to) a Pull Request.
3. The server receives the webhook, analyzes the code, and posts the review automatically.

## Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/webhook` | GitHub webhook receiver for `pull_request` and `issue_comment` events (HMAC-verified; 503 if secret unset, 403 on bad signature, 400 on invalid JSON) |
| `GET`, `HEAD` | `/` | Lightweight liveness check for Render and uptime monitors (no DB query; returns `{"status": "ok"}` on `GET`, empty 200 on `HEAD`) |
| `GET` | `/health` | Health check + database connectivity status |
| `GET` | `/reviews` | Recent reviews with telemetry & conflict status (JSON; supports `?limit=` 1–200, default 20, `?repo=`, `?status=`, `?conflicts_only=`). Requires `DASHBOARD_TOKEN` |
| `GET` | `/dashboard` | Review history (KPI strip, telemetry, filters) & job queue status (HTML; supports `?repo=`, `?status=`, `?conflicts=1`, `?limit=` 1–500, default 50). Requires `DASHBOARD_TOKEN` |
| `GET` | `/dashboard/review/{id}` | Single review detail: readiness strip, telemetry, merge conflicts & resolution history, interactive findings, stored PR/context files, agent/static diagnostics, merge controls, and posted summary. Requires `DASHBOARD_TOKEN` |
| `POST` | `/dashboard/review/{id}/resolve` | Queue conflict analysis (`mode=dry_run`) or helper-PR resolution (`mode=helper`). Same-origin + `DASHBOARD_TOKEN` required |
| `POST` | `/dashboard/review/{id}/merge` | Merge an open PR on GitHub (`merge_method`: `merge` \| `squash` \| `rebase`; optional `commit_title`, `commit_message`, `allow_with_findings`). Pins reviewed head SHA and checks live conflict/draft/closed/active-resolve-job/Check Run state. Same-origin + `DASHBOARD_TOKEN` and GitHub App `Pull requests: write` + `Contents: write` required |

Authenticated endpoints return 401 on a missing/wrong token and 503 if `DASHBOARD_TOKEN` is unset. Example: `curl -H "Authorization: Bearer $DASHBOARD_TOKEN" http://localhost:8000/reviews`; in a browser, enter any username and the token as the password.

## Documentation

See the [`docs/`](docs/) folder for detailed documentation:

| Document | Contents |
|----------|----------|
| [`flow.md`](docs/flow.md) | End-to-end pipeline: webhook → agents → posting |
| [`product_requirements.md`](docs/product_requirements.md) | PRD: problem statement, features, future enhancements |
| [`tech_stack.md`](docs/tech_stack.md) | All technologies, tools, and infrastructure |
| [`proposal_addendum.md`](docs/proposal_addendum.md) | Timeline, evaluation design, conflict resolution and severity rubric |

## Evaluation

Benchmark the multi-agent system against a single-prompt baseline on a labelled PR set (recall, precision, duplication, line accuracy, latency, cost): see [`eval/README.md`](eval/README.md).

## License

This project is proprietary.