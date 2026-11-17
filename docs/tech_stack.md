# Tech Stack

Technology stack used by the PR Review Multi-Agent System.

## Core Language & Frameworks

| Technology | Purpose |
|-----------|---------|
| **Python 3.x** | Core language |
| **FastAPI** | Web framework: webhook receiver, JSON API, HTML dashboard |
| **Uvicorn** | ASGI server |
| **Pydantic** | Validation, schemas, and structured LLM output (function calling) |

## AI & Agent Orchestration

| Technology | Purpose |
|-----------|---------|
| **LangGraph** | Parallel fan-out/fan-in agent workflow and shared state graph |
| **LangChain Core** | Base abstractions (callbacks, structured output) |
| **langchain-openai** (`ChatOpenAI`) | LLM provider interface; model set by `OPENAI_MODEL` (default `gpt-4o-mini`), temperature 0, `max_retries=2`, `timeout=90`, structured output via function calling, with `UsageTracker` callback telemetry |

## Integrations & APIs

| Technology | Purpose |
|-----------|---------|
| **PyGithub** | GitHub App auth (JWT from App ID + private key, with in-memory installation token caching and configurable `GITHUB_TIMEOUT_SECONDS`), fetch files/tree, post reviews and comments |
| **ngrok** | Exposes local server to the internet during development |

## Static Analysis

| Tool | Languages | Notes |
|------|----------|-------|
| **Ruff** | Python | Fast Python linter, run via `python -m ruff check --output-format=concise --no-cache --ignore=I001` |
| **ESLint 9** | JavaScript / TypeScript | Checks `.js/.jsx/.mjs/.cjs/.ts/.tsx` via local `eslint` binary or `npx --yes eslint@9` with a built-in ruleset; skipped if Node/npx is unavailable |
| **Semgrep** | Python, JS, PHP, and more | `semgrep scan --config=p/default --metrics=off` (ruleset via `SEMGREP_CONFIG`) (needs network access); skipped if not installed |
| **`dep_audit`** | PHP (Composer), Python (PyPI), JS/TS (npm) | Built-in dependency & library documentation auditor (`app/agents/dep_audit.py`): checks `composer.json`, `requirements.txt`, `pyproject.toml`, `Pipfile`, `package.json`, and `.php/.py/.js/.ts` files against OSV.dev vulnerability advisories, Packagist/PyPI/npm registry documentation & abandonment metadata, PHP `CVE-2024-4577`, and library API usage rules |

## Database & Persistence

| Technology | Purpose |
|-----------|---------|
| **PostgreSQL** | Primary database (normalizes `postgres://` to `postgresql://`, `pool_pre_ping=True`, SSL auto-enabled for `render.com` URLs) |
| **SQLAlchemy** | ORM with `psycopg2-binary` / `psycopg[binary]` drivers |
| **Alembic** | Database schema migrations (`0001_baseline` through `0005_job_backoff_and_pr_unique`; run as a one-off admin process, never at app startup) |

### Database Tables

| Table | Contents |
|-------|----------|
| `pull_requests` | PR metadata (repo, number, title, author, URL; unique constraint `uq_pull_requests_repo_pr` on `(repo_name, pr_number)`) |
| `pr_reviews` | Review results & telemetry (feedback per agent including `dependency_audit_feedback`, summary, status, commit SHA, `elapsed_seconds`, `llm_calls`, `input_tokens`, `output_tokens`) |
| `review_findings` | Individual de-duplicated findings (file, line, severity, category, multi-agent `agent`, `confidence`, message, suggestion, `tool_ref`, `resolution_note`, `needs_human_review`, `posted_inline`) |
| `pr_files` | Changed file snapshots (diff patch + full content) and surrounding context files (`status='context'`: imported files & repo manifests) at commit; reused as a cache on job retries and displayed on the dashboard |
| `static_analysis_results` | Raw output from Ruff / ESLint / Semgrep / `dep_audit` per PR commit; reused as a cache on job retries |
| `review_jobs` | Durable job queue (payload — cleared once finished, status, attempts, `run_after` exponential retry backoff, heartbeat `locked_at`, timestamps; purged after `JOB_RETENTION_DAYS`) |

## Security & Environment

| Technology | Purpose |
|-----------|---------|
| **python-dotenv** | Environment variable management |
| **HMAC SHA-256** | Webhook verification (`X-Hub-Signature-256`) |
| **`DASHBOARD_TOKEN`** | Bearer / Basic-auth token for the dashboard and `/reviews`, compared in constant time (`hmac.compare_digest`) |
| **cryptography** | GitHub App JWT signing (App ID + private key) |
| **Regex-based secret redaction** | Detects and redacts API keys, passwords, private keys, and database URLs before storage or LLM use (`redact_secrets`), while tracking changed secret lines (`redacted_secret_lines`) for Semgrep `hardcoded-secret` synthesis |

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
| **Render** | Supported as a deployment target (PostgreSQL SSL auto-detection) |

## Key Python Dependencies

```
fastapi==0.115.6          uvicorn==0.34.0
langgraph==1.2.11         langchain-core==1.6.3         langchain-openai==1.6.2
pydantic==2.13.5          python-dotenv==1.0.1          httpx==0.28.1
ruff==0.16.8              semgrep==1.177.0
PyGithub==2.10.0          cryptography==50.0.1
sqlalchemy==2.0.36        psycopg2-binary==2.9.13       psycopg[binary]==3.3.6
alembic==1.20.0           PyYAML>=6.0
```
