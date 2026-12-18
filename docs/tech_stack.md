# Tech Stack

Technology stack used by the PR Review Multi-Agent System.

## Core Language & Frameworks

| Technology | Purpose |
|-----------|---------|
| **Python 3.x** | Core language |
| **FastAPI** | Web framework: webhook receiver, JSON API, HTML dashboard (`app/dashboard.py` + `app/dashboard_ui.py` minimalist UI with light/dark theme and pure-Python XSS-safe GFM Markdown & unified diff renderers, no frontend build step) |
| **Uvicorn** | ASGI server |
| **Pydantic** | Validation, schemas, and structured LLM output (native JSON schema) |

## AI & Agent Orchestration

| Technology | Purpose |
|-----------|---------|
| **LangGraph** | Parallel fan-out/fan-in agent workflow and shared state graph |
| **LangChain Core** | Base abstractions (callbacks, structured output) |
| **langchain-google-genai** (`ChatGoogleGenerativeAI`) | LLM provider interface; model set by `GEMINI_MODEL` (default `gemini-4-hydrogen`; default temperature on Gemini 3/4, `temperature=0` on legacy `1.x`/`2.x`), key via `GEMINI_API_KEY` (`GOOGLE_API_KEY` fallback), opt-in Vertex AI Express Mode via `GOOGLE_GENAI_USE_VERTEXAI=true` (AI Studio `AQ.` keys use the Gemini Developer API by default), `max_retries=2`, `timeout=90`, structured output via native JSON schema (`method="json_schema"`), with `UsageTracker` callback telemetry (including `response_metadata.usage_metadata` fallback & thinking tokens) |

## Integrations & APIs

| Technology | Purpose |
|-----------|---------|
| **PyGithub** | GitHub App auth (JWT + in-memory installation token caching, `GITHUB_TIMEOUT_SECONDS`), per-review `repo`/`pr` session cache, parallel file reads, mergeability polling, compare API (incremental reviews & 3-way conflict context), review feedback harvesting, Git Data API 2-parent merge commits & helper PRs, guarded PR merging, inline/summary reviews, and Check Runs |
| **ngrok** | Exposes local server to the internet during development |

## Static Analysis

| Tool | Languages | Notes |
|------|----------|-------|
| **Ruff** | Python | Fast Python linter, run via `python -m ruff check --output-format=concise --no-cache --extend-select=B,PLE --ignore=I001` |
| **ESLint 9** | JavaScript / TypeScript | JSX enabled; ignores `eslint.config.mjs`; dynamically imports `@typescript-eslint/parser` for `.ts/.tsx` with ignore fallback (skips TS-only PRs when absent) |
| **Semgrep** | Python, JS, PHP, and more | `semgrep scan --config=p/default --metrics=off` (ruleset via `SEMGREP_CONFIG`) (needs network access); skipped if not installed |
| **`dep_audit`** | PHP, Python, JS/TS, Go, Rust | Built-in auditor (`app/agents/dep_audit.py`): parses `composer.json`, `requirements.txt`, `pyproject.toml`, `Pipfile`, `package.json`, `go.mod`, `Cargo.toml` with `.php/.py/.js/.ts/.go/.rs` import anchoring, OSV.dev advisories, parallel 1-hour TTL-cached Packagist/PyPI/npm metadata, PHP `CVE-2024-4577`, and API misuse rules |

## Database & Persistence

| Technology | Purpose |
|-----------|---------|
| **PostgreSQL** | Primary database (normalizes `postgres://` to `postgresql://`, `pool_pre_ping=True`, SSL auto-enabled for `render.com` URLs) |
| **SQLAlchemy** | ORM with `psycopg2-binary` driver |
| **Alembic** | Database schema migrations (`0001_baseline` through `0009_dashboard_conflicts`; run as a one-off admin process, never at app startup) |

### Database Tables

| Table | Contents |
|-------|----------|
| `pull_requests` | PR metadata (repo, number, title, author, URL, `installation_id` for dashboard actions; unique constraint `uq_pull_requests_repo_pr` on `(repo_name, pr_number)`) |
| `pr_reviews` | Review results & telemetry (feedback per agent including `dependency_audit_feedback`, summary, status, commit SHA, `elapsed_seconds`, `llm_calls`, `input_tokens`, `output_tokens`, incremental `reviewed_files` JSON, `has_merge_conflict`, and secret-redacted `conflict_analysis` JSON) |
| `conflict_resolutions` | Outcomes of `/pragent resolve` comment and dashboard conflict-resolution runs (`source`, `requested_by`, `mode`, `status`, `message`, `branch`, `commit_sha`, `resolution_pr_url`, secret-redacted `conflict_analysis` JSON) |
| `review_findings` | Individual de-duplicated findings (file, line, severity, category, multi-agent `agent`, `confidence`, message, suggestion, `tool_ref`, `resolution_note`, `needs_human_review`, `posted_inline`) |
| `finding_feedback` | Per-repository reviewer reactions (`upvotes`, `downvotes`) and human thread dismissals (`dismissed`) harvested from bot inline comments, keyed by unique `(comment_id, finding_index)` (`uq_finding_feedback_comment_idx`) |
| `pr_files` | Changed file snapshots (diff patch, full content, persisted `redacted_lines` JSON) and context files (`status='context'`); reused on retries, pruned after `SNAPSHOT_RETENTION_DAYS` |
| `static_analysis_results` | Raw output from Ruff / ESLint / Semgrep / `dep_audit` per PR commit; reused on retries, pruned after `SNAPSHOT_RETENTION_DAYS` |
| `review_jobs` | Durable job queue (`delivery_id` unique index for `X-GitHub-Delivery` dedupe, cleared payloads, status, attempts, `run_after` backoff, `locked_at` heartbeat; purged after `JOB_RETENTION_DAYS`) |

## Security & Environment

| Technology | Purpose |
|-----------|---------|
| **python-dotenv** | Environment variable management |
| **HMAC SHA-256** | Webhook verification (`X-Hub-Signature-256`) |
| **`DASHBOARD_TOKEN`** | Bearer / Basic-auth token for the dashboard and `/reviews`, compared in constant time (`hmac.compare_digest`) |
| **cryptography** | GitHub App JWT signing (App ID + private key) |
| **Regex-based secret redaction** | Redacts API keys (including Google `AIza`/`AQ.`), passwords, private keys, and DB URLs before storage/LLM use (`redact_secrets`), persists `pr_files.redacted_lines` for Semgrep `hardcoded-secret` synthesis, redacts conflict analyses before DB storage (`_redact_conflict_analysis`), and blocks auto-commit on conflicted hunks containing secrets |
| **Prompt injection, CSRF & XSS guards** | `system`/`human` role split with nonce-tagged `<untrusted_*_{nonce}>` blocks in review, reconciliation, feedback, and conflict-resolution LLM calls; strict `(file, line, rule_id)` `tool_ref` verification; write-access checks for `/pragent resolve`; same-origin `Origin` checks on dashboard mutating POST endpoints (`/resolve`, `/merge`); `https://`-only PR links, severity allowlisting, and XSS-safe Markdown/diff rendering in dashboard |

## Configuration & Parsing

| Technology | Purpose |
|-----------|---------|
| **PyYAML** | Safe parsing of repository `.pragent.yml` configuration |

## Testing & Evaluation

| Technology | Purpose |
|-----------|---------|
| **pytest** | Test runner for offline unit tests (`tests/`, isolated via `tests/conftest.py`) |
| **httpx** | HTTP client for `dep_audit` (OSV.dev & registry doc lookups) and FastAPI `TestClient` tests |
| **matplotlib** | Generates evaluation comparison charts (`eval/results/<run>/comparison.png`) |

## Deployment

| Technology | Purpose |
|-----------|---------|
| **Procfile** | Process types for Heroku-style platforms: `release` (migrations), `web` (server), `worker` (optional) |
| **Render** | Supported as a deployment target (PostgreSQL SSL auto-detection; lightweight `GET`/`HEAD /` liveness endpoint for Render and uptime monitors) |

## Key Python Dependencies

```
fastapi==0.115.6          uvicorn==0.34.0
langgraph==1.2.11         langchain-core==1.9.4         langchain-google-genai==4.6.0
pydantic==2.13.5          python-dotenv==1.0.1          httpx==0.28.1
ruff==0.16.8              semgrep==1.177.0
PyGithub==2.10.0          cryptography==50.0.1
sqlalchemy==2.0.36        psycopg2-binary==2.9.13
alembic==1.20.0           PyYAML>=6.0
```
