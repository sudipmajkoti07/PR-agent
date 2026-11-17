# PR Agent

A multi-agent framework that automates code review on GitHub pull requests using LangGraph, FastAPI and OpenAI.

## Overview

PR Agent is a **GitHub App** that listens to `pull_request` webhooks (`opened`, `synchronize`, `reopened`, and `closed` when the PR was **merged**), fetches the changed code (plus repository dependency manifests and imported files), runs static & dependency analysis (Ruff, ESLint, Semgrep, `dep_audit`), and dispatches four specialized LLM agents in parallel:

| Agent | Focus | Static Tools |
|-------|-------|-------------|
| `code_quality` | Maintainability, complexity, resource management, duplication, dead code, naming (skips trivial formatting/import-order nitpicks) | Ruff, ESLint |
| `bug_logic` | Bugs, logic errors, off-by-one, null/None dereference, unclosed resources, unhandled exceptions/rejections, race conditions/thread-safety, type/division bugs, broken callers/contracts against related files | Ruff, ESLint, Semgrep |
| `security` | Vulnerabilities, injection, hard-coded secrets, unsafe deserialization, authn/authz, cross-file security controls/sanitizers in related files | Semgrep |
| `dependency_audit` | Third-party library & runtime vulnerabilities (Composer/Packagist PHP, PyPI Python, npm JS/TS), abandoned/deprecated packages, unpinned dependencies, and library API calls that violate official library documentation | `dep_audit`, Semgrep |

An orchestrator node then de-duplicates findings, resolves conflicts, assigns final severity (`critical` > `high` > `medium` > `low` > `info`), and posts **inline comments** on changed lines (one PR review) plus a **summary comment** with a findings table that is edited in place on every push. Everything is stored in PostgreSQL and viewable in a built-in dashboard.

## Architecture

```
GitHub webhook ─→ /webhook ─→ job queue (PostgreSQL)
                                   │
                               worker loop
                                   │
   ┌───────────────────────────────┼───────────────────────────────┐
   │                           fetch_code                          │
   │              (PyGithub: diff + full content + related files)  │
   │                               │                               │
   │                        static_analysis                        │
   │              (Ruff, ESLint, Semgrep, dep_audit)               │
   │            ╱          ╱               ╲           ╲           │
   │  code_quality    bug_logic         security   dependency_audit│
   │     (LLM)          (LLM)             (LLM)         (LLM)      │
   │            ╲          ╲               ╱           ╱           │
   │                        orchestrator                           │
   │          (dedupe → LLM reconcile → severity rules)            │
   └───────────────────────────────┼───────────────────────────────┘
                                   │
                     post review (inline + summary)
                                   │
                          save to PostgreSQL
```

## Features

- **HMAC webhook verification** — verifies `X-Hub-Signature-256` on every request.
- **Background processing** — reviews run in a background worker; the webhook responds within GitHub's 10-second limit.
- **Durable job queue** — the `review_jobs` table survives restarts; failed jobs are retried (`JOB_MAX_ATTEMPTS`) with exponential backoff (`JOB_RETRY_BACKOFF_SECONDS`, default 15s, tracked via `run_after`); the worker heartbeats running jobs, so only jobs whose worker stopped heartbeating for `JOB_TIMEOUT_SECONDS` are re-queued (long reviews are never run twice).
- **Job cleanup** — webhook payloads are cleared from finished jobs (`done` / `failed` / `superseded`), and the worker purges finished jobs older than `JOB_RETENTION_DAYS` (default 30) once an hour.
- **No false "clean" reviews** — if the PR files can't be fetched (e.g. GitHub App misconfigured) or every agent fails, the review raises `ReviewIncompleteError` and the job is retried instead of posting an empty "no issues found" review.
- **Graceful shutdown** — on `SIGTERM`/`SIGINT` the worker finishes its current job, then exits.
- **Secret redaction & pre-scan grounding** — likely secrets in code are redacted before storage or LLM use (`app/security.py:redact_secrets`), while changed lines containing redacted literals are tracked (`redacted_secret_lines`) and synthesized into Semgrep `[ERROR] hardcoded-secret` findings so pre-redaction never hides hardcoded credentials from static analysis or security agents.
- **Large-PR handling** — code is split into chunks (40K chars/chunk, max 8 per agent); lock files, binaries, minified assets, and `.pem`/`.key` files are skipped; PRs are capped at 100 files and 200 KB fetch size per file (files over 40K chars are truncated per chunk).
- **Diff-hunk validation & confidence scoring** (`app/findings.py`):
  - Drops hallucinated findings (files or line numbers outside the changed diff hunks, after normalizing `\` and `./` file paths).
  - Verifies cited `tool_ref` claims against real static analysis output (handling bracketed/shortened rule IDs) to block fake tool evidence.
  - Filters out low-confidence findings (`MIN_CONFIDENCE`, default 0.5) unless backed by static analysis.
  - Conflict resolution: tool evidence wins, followed by category priority (`security` > `bug` > `quality`). Unresolved ties without tool evidence are flagged as `needs human review`.
  - Near-duplicate merging: merges findings on the same line (same category) or within ±3 lines with similar wording, preserving all contributing `agents`, highest `confidence`, and `tool_ref` across both deterministic deduplication and LLM reconciliation.
  - Tool-rule base severity: Semgrep and `dep_audit` `ERROR` rules default to at least `high`; Ruff style rules (`E/W/I/N/D/Q/COM/UP`) default to `low`.
  - Agreement boost: findings flagged by 2+ specialist agents gain confidence (+0.1) and are raised one severity level.
  - Severity capping: speculative findings without tool evidence are capped at `medium`.
  - Inline comment cap: caps inline review comments at `MAX_INLINE_COMMENTS` (default 15 distinct file/line locations, highest severity first; multiple findings on the same snapped line are grouped together, and overflow stays in the summary table).
- **Pluggable agents** — agents are declared in `app/agents/registry.py`; add an `AgentSpec` to add an agent, or set `ENABLED_AGENTS` to run a subset. Agent prompts explicitly suppress trivial nitpicks (e.g., import ordering or purely stylistic preferences) to keep feedback high-signal.
- **Static analysis & library documentation grounding** (`app/agents/tools.py`, `app/agents/dep_audit.py`) — runs **Ruff** (`--ignore=I001` for Python), **ESLint 9** (for `.js/.jsx/.mjs/.cjs/.ts/.tsx` via local `eslint` binary or `npx --yes eslint@9`), **Semgrep** (`--config=p/default --metrics=off`, override with `SEMGREP_CONFIG`), and **`dep_audit`** (audits `composer.json`, `requirements.txt`, `pyproject.toml`, `Pipfile`, `package.json`, and changed `.php/.py/.js/.ts` files against OSV.dev advisories and Packagist/PyPI/npm package documentation & abandonment metadata when `DEP_AUDIT_ONLINE=true`, plus the built-in offline catalog, PHP `CVE-2024-4577`, and unsafe library API usage rules) in parallel with normalized `/` file paths across platforms.
- **Fault-tolerant** — a failing agent or static tool never fails the whole review; problems are listed under "Review notes".
- **Per-repository config** — an optional `.pragent.yml` (or `.pragent.yaml`) in the repo root (read from the PR's *base* branch, so a PR can't weaken its own review):
  ```yaml
  agents: [code_quality, security]   # subset of server-enabled agents (default: all)
  min_severity: low                  # hide findings below this level (default: info)
  skip_on_conflict: true             # skip full AI review when PR has merge conflicts (default: false)
  exclude: ["docs/**", "*.md"]       # glob patterns of files not to review
  ```
  `agents` and `exclude` accept either a YAML list or a single string. Unknown agent names are ignored with a warning; if `agents` lists no known agent at all, the default agents run (so a typo can't silently turn off the review).
- **Merge conflict detection & handling** —
  - **Unresolved conflict marker scanner** (`app/findings.py:scan_conflict_markers`): deterministically detects committed Git conflict markers (`<<<<<<<` / `>>>>>>>`), emits a guaranteed `critical` finding (`confidence: 1.0`, `tool_ref: "git-conflict-marker"`), grounds Semgrep static analysis output, and adds a `🚨 Unresolved conflict markers` banner to the summary.
  - **PR mergeability warning banner** (`app/findings.py:has_merge_conflict`, `app/github_integration.py:_sync_pr_mergeability`, `app/github_integration.py:check_pr_mergeable`): refreshes `mergeable` and `mergeable_state` from GitHub (including when webhook payloads initially report `"mergeable": null, "mergeable_state": "unknown"`) and adds a prominent `⚠️ Merge conflict detected` banner at the top of the review summary when an unmerged PR conflicts with its base branch.
  - **Optional skip on conflict** (`skip_on_conflict: true` in `.pragent.yml`): short-circuits static analysis and LLM agent calls when an open PR has merge conflicts (`0` LLM calls) and posts a `⏭️ Review skipped` notice until conflicts are resolved. Already-merged PRs (`merged: true`) are never flagged or skipped as conflicted.
- **Partial-review warning** — if a PR is too large (more than 100 files, oversized files, or more than 8 LLM chunks), the summary comment lists exactly which files were not (fully) reviewed.
- **Strict webhook auth & validation** — every request must carry a valid `X-Hub-Signature-256`; if `GITHUB_WEBHOOK_SECRET` is unset, all requests are rejected (503); invalid signatures return 403 and malformed JSON payloads return 400.
- **Idempotent on every push** (`synchronize`):
  - The summary is **one comment per PR, edited in place** (hidden HTML marker), showing the reviewed commit.
  - Inline comments are fingerprinted by file + the text of the flagged source line, so an issue already commented is **not re-posted**, even if its line number moved or the LLM re-worded it.
  - A commit that already has a posted review is skipped (webhook redelivery, `reopened` without new commits).
  - Queued jobs for the same PR (`opened`, `synchronize`, `reopened`) are **superseded** by a newer push (post-merge `merged` jobs are never coalesced), and a review that finishes after the PR head moved on is not posted.
- **Post-merge reviews** — a merged PR (`closed` + `merged: true`, normalized to `action="merged"`) is tracked separately from pre-merge reviews (`has_posted_review(..., merged=True)`), receives a full review with a `**Post-merge review**` prefix, and posts its own summary comment (`<!-- pr-agent:summary:merged -->`) without overwriting the pre-merge review summary.
- **Review telemetry & persistence** — thread- and context-safe `UsageTracker` (`contextvars` + `threading.local()`) records per-review `elapsed_seconds`, `llm_calls`, `input_tokens`, and `output_tokens` on `pr_reviews` (along with per-agent feedback for all four agents including `dependency_audit_feedback`), while `review_findings` stores per-finding `confidence`, `needs_human_review`, and multi-agent attribution. `pull_requests` enforces a `(repo_name, pr_number)` uniqueness constraint with savepoint-based race recovery. `pr_files` persists both changed PR files and surrounding context files (`status='context'`, imported files + repo manifests), and `fetch_code_node` / `static_analysis_node` reuse cached `pr_files` and `static_analysis_results` from PostgreSQL on job retries for the same commit.
- **Dashboard auth** — `/dashboard*` and `/reviews` require `DASHBOARD_TOKEN` (as a `Bearer` token or the Basic-auth password); if it is unset they return 503.
- **Built-in dashboard** — `/dashboard` displays review history (with latency/token telemetry and `repo`/`status`/`limit` filters, default 50, range 1–500) along with a live **Job Queue Status** table (10 most recent jobs, filtered by `repo`) showing background jobs, attempt counts, and errors; `/dashboard/review/{id}` shows review telemetry, findings ordered by severity and confidence (with confidence scores, `⚠️ needs human review` badges, and inline source code snippets from `pr_files`), stored PR & context files, and the posted summary.
- **Structured logging** — stdout event stream (`LOG_LEVEL`, `LOG_FORMAT=text|json`).
- **Database migrations** — schema changes run as a one-off admin process with Alembic (`alembic upgrade head`, migrations `0001`–`0005`), never at app startup.
- **Evaluation harness** — benchmarks the multi-agent system against a single-prompt baseline and a no-grounding ablation on labelled PRs with cross-file `related_context` (recall, human-judged precision, duplication, line accuracy, latency, cost, peer inter-annotator agreement, and error analysis): see [`eval/README.md`](eval/README.md).

## Project Structure

```
app/
  main.py                FastAPI app: /webhook, /health, /reviews, lifespan (inline worker)
  auth.py                DASHBOARD_TOKEN check for /dashboard* and /reviews (Bearer or Basic password)
  dashboard.py           HTML dashboard: /dashboard (telemetry, filters + job queue), /dashboard/review/{id}
  review_service.py      Runs one review: agents → post to GitHub → store review, findings & telemetry
  worker.py              Worker process: `python -m app.worker` (job heartbeat + hourly purge)
  job_queue.py           Database-backed job queue (enqueue / claim / heartbeat / retry / recover / supersede / purge)
  agents/
    orchestrator.py      LangGraph workflow (fetch → static analysis → agents → orchestrator) + UsageTracker
    registry.py          AgentSpec definitions + ENABLED_AGENTS
    tools.py             Ruff / ESLint (JS & TS) / Semgrep / dep_audit runners (normalized cross-platform paths)
    dep_audit.py         Library documentation, OSV/CVE vulnerability, and PHP/Python/JS API misuse auditor
    context.py           Resolves imported files (Python/JS/PHP) and repo dependency manifests for context
  github_integration.py  PyGithub: cached installation tokens, fetch files, repo config, post review/comments, idempotent upsert
  diff_utils.py          Diff hunk parsing, line mapping, snap-to-diff for inline comments
  findings.py            Path normalization, conflict marker scanner, validation, tool-ref verification, confidence & severity rules
  security.py            Regex-based secret redaction + changed-line secret detection (redacted_secret_lines)
  schemas.py             Pydantic models (Finding, AgentFindings, ReconciledReview)
  models.py              SQLAlchemy tables (PullRequest, PRReview, ReviewFinding, PRFile, StaticAnalysisResult, ReviewJob)
  repo_config.py         Per-repo config parser (.pragent.yml: agents, min_severity, exclude, skip_on_conflict)
  db_service.py          Database read/write helpers (reviews, telemetry, findings, jobs, files, static results)
  database.py            Engine / session setup
  logging_config.py      Stdout logging setup (text / JSON format)
alembic/                 Database migrations (0001_baseline .. 0005_job_backoff_and_pr_unique)
Procfile                 release (migrate) / web / worker process types
docs/                    Flow, requirements, tech stack, proposal
eval/                    Evaluation harness (see eval/README.md)
  baseline.py            Single-prompt baseline reviewer
  dataset.py             Dataset loader for eval (ground truth, peer labels, PR snapshots)
  fetch_pr.py            Fetches real PRs into the dataset
  make_sample.py         Creates synthetic smoke-test PRs
  run_eval.py            Main eval runner (run / validate / report)
  judging.py             LLM-assisted judging helpers
  metrics.py             Precision, recall, duplication, line accuracy, latency, cost, peer agreement
  dataset/               Ground-truth labels, peer labels, and PR snapshots (with related_context)
tests/                   Offline unit tests (`pytest tests/`, isolated via tests/conftest.py)
```

## Setup Instructions

### 1. GitHub App Creation

1. Go to your GitHub **Developer Settings → GitHub Apps** and create a new GitHub App.
2. **Permissions:** Grant **Read & write** for `Pull requests` and **Read** for `Contents`.
3. **Events:** Subscribe to `Pull request`.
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
| `OPENAI_API_KEY` | Yes | — | OpenAI API key |
| `OPENAI_MODEL` | No | `gpt-4o-mini` | Model name for all LLM calls |
| `DASHBOARD_TOKEN` | Yes† | — | Token for `/dashboard*` and `/reviews` (Bearer token or Basic-auth password, any username) |
| `ENABLED_AGENTS` | No | all four | Comma-separated subset, e.g. `code_quality,security,dependency_audit` |
| `LOG_LEVEL` | No | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `LOG_FORMAT` | No | `text` | `text` or `json` |
| `INLINE_WORKER` | No | `true` | Worker runs inside the web service; set `false` to run separately |
| `JOB_MAX_ATTEMPTS` | No | `3` | Max retries before a job is marked failed |
| `JOB_RETRY_BACKOFF_SECONDS` | No | `15` | Base exponential backoff in seconds before retrying a failed job (capped at 300s) |
| `JOB_TIMEOUT_SECONDS` | No | `900` | Running jobs with no heartbeat for this long are re-queued |
| `JOB_RETENTION_DAYS` | No | `30` | Finished jobs older than this are deleted |
| `WORKER_POLL_SECONDS` | No | `2` | Worker poll interval |
| `GITHUB_TIMEOUT_SECONDS` | No | `30` | HTTP timeout in seconds for GitHub API requests |
| `MIN_CONFIDENCE` | No | `0.5` | Drop findings below this confidence (unless backed by static analysis) |
| `VALIDATE_DIFF_LINES` | No | `true` | Drop findings on lines outside the diff hunks |
| `MAX_INLINE_COMMENTS` | No | `15` | Cap inline comments per review (overflow stays in the summary table) |
| `SEMGREP_CONFIG` | No | `p/default` | Semgrep ruleset (`auto` is not allowed because metrics are off) |
| `DEP_AUDIT_ONLINE` | No | `true` | Query live OSV.dev & Packagist/PyPI/npm registry docs during `dep_audit` (`false` = offline catalog only) |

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
| `POST` | `/webhook` | GitHub webhook receiver (HMAC-verified; 503 if secret unset, 403 on bad signature, 400 on invalid JSON) |
| `GET` | `/health` | Health check + database connectivity status |
| `GET` | `/reviews` | Recent reviews with telemetry (JSON; supports `?limit=` 1–200, default 20, `?repo=`, `?status=`). Requires `DASHBOARD_TOKEN` |
| `GET` | `/dashboard` | Review history (with telemetry) & job queue status (HTML; supports `?repo=`, `?status=`, `?limit=` 1–500, default 50). Requires `DASHBOARD_TOKEN` |
| `GET` | `/dashboard/review/{id}` | Single review detail: telemetry, findings (ordered by severity & confidence), and posted summary. Requires `DASHBOARD_TOKEN` |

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