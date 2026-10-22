# PR Agent

A multi-agent framework that automates code review on GitHub pull requests using LangGraph, FastAPI and OpenAI.

## Overview
This project is a GitHub App. It listens to `pull_request` webhooks (`opened`, `synchronize`, `reopened`, and `closed` when the PR was **merged**), fetches the changed code, runs static analysis (Ruff, ESLint, Semgrep), and runs three specialized LLM agents in parallel:

| Agent | Focus | Static tools |
|-------|-------|--------------|
| `code_quality` | style, readability, maintainability, duplication | ruff, eslint |
| `bug_logic` | bugs, edge cases, error handling (also gets imported/related files as context) | ruff, eslint, semgrep |
| `security` | vulnerabilities, injection, hard-coded secrets, authn/authz | semgrep |

An orchestrator node then de-duplicates findings, resolves conflicts, assigns final severity (`critical` > `high` > `medium` > `low` > `info`), and posts **inline comments** on changed lines (one PR review) plus a **summary comment** with a findings table that is edited in place on every push. If inline posting fails, the summary is still posted. Everything is stored in PostgreSQL and viewable in a built-in dashboard.

## Features
- HMAC signature verification of webhooks; reviews run in a background task (responds within GitHub's 10s limit).
- Secret redaction (`app/security.py`) of code before it is stored or sent to the LLM.
- Large PRs are split into chunks (max 8 per agent); lock files, binaries and minified files are skipped.
- Findings are snapped to valid diff lines so inline comments can be posted.
- **Diff-hunk validation & confidence scoring (`app/findings.py`)**:
  - Drops hallucinated findings (files or line numbers outside the changed diff hunks);
  - Verifies cited `tool_ref` claims against real static analysis output to block fake tool evidence;
  - Filters out low-confidence findings (`MIN_CONFIDENCE`, default 0.5) unless backed by static analysis;
  - Conflict resolution: tool evidence wins, followed by category priority (`security` > `bug` > `quality`);
  - Agreement boost: findings flagged by 2+ specialist agents gain confidence (+0.1) and are raised one severity level;
  - Severity capping: speculative findings without tool evidence are capped at `medium`.
- Agents are declared in `app/agents/registry.py`; add an `AgentSpec` to add an agent, or set `ENABLED_AGENTS` to run a subset.
- A failing agent or static tool never fails the whole review; problems are listed under "Review notes".
- Durable job queue (`review_jobs` table): the webhook only enqueues; a separate worker runs reviews, retries failures (`JOB_MAX_ATTEMPTS`) and re-queues jobs left behind by a crashed worker, so a restart never loses a review.
- Graceful shutdown: on SIGTERM/SIGINT the worker finishes its current job, then exits.
- Idempotent on every push (`synchronize`):
  - the summary is **one comment per PR, edited in place** (hidden marker), showing the reviewed commit;
  - inline comments are fingerprinted by file + the text of the flagged line, so an issue already commented is **not re-posted**, even if its line number moved or the LLM re-worded it;
  - a commit that already has a posted review is skipped (webhook redelivery, `reopened` without new commits);
  - queued jobs for the same PR are **superseded** by a newer push, and a review that finishes after the PR head moved on is not posted.
  Limitation: if a new issue appears on a line that already carries a bot comment, it is in the summary but not added inline.
- Logs are a stdout event stream (`LOG_LEVEL`, `LOG_FORMAT=text|json`).
- Schema changes run as a one-off admin process with Alembic (`alembic upgrade head`), never at app startup.

## Project Structure
```
app/
  main.py               FastAPI app: /webhook, /health, /reviews
  dashboard.py          HTML dashboard: /dashboard, /dashboard/review/{id}
  agents/
    orchestrator.py     LangGraph workflow (fetch -> static analysis -> agents -> orchestrator)
    registry.py         AgentSpec definitions + ENABLED_AGENTS
    tools.py            Ruff / ESLint / Semgrep runners
    context.py          Resolves imported files for extra context
  github_integration.py PyGithub: fetch files, post review/comments
  diff_utils.py         Diff line mapping for inline comments
  security.py           Secret redaction
  schemas.py            Pydantic models (Finding, AgentFindings, ReconciledReview)
  models.py             SQLAlchemy tables
  db_service.py         Database read/write helpers
  database.py           Engine / session setup
  job_queue.py          Database-backed job queue (enqueue / claim / retry / recover)
  review_service.py     Runs one review: agents -> post to GitHub -> store
  worker.py             Worker process: `python -m app.worker`
  logging_config.py     Stdout logging setup
alembic/                Database migrations (admin process)
Procfile                release (migrate) / web / worker process types
docs/                   Flow, requirements, tech stack, proposal
eval/                   Evaluation harness: single-prompt baseline vs multi-agent (see eval/README.md)
tests/                  Offline tests (`pytest tests/`)
```

## Setup Instructions

### 1. GitHub App Creation
1. Go to your GitHub Developer Settings and create a new **GitHub App**.
2. **Permissions:** Grant **Read & write** for `Pull requests` and **Read** for `Contents`.
3. **Events:** Subscribe to `Pull request`.
4. Generate a **Private Key**, download it (e.g., `mypragent.YYYY-MM-DD.private-key.pem`), and save it to the root of this project (it is git-ignored; never commit it).

### 2. Environment Variables
Copy `.env.example` to `.env`:

```env
GITHUB_WEBHOOK_SECRET=your_webhook_secret_here
GITHUB_APP_ID=your_github_app_id
GITHUB_PRIVATE_KEY_PATH=mypragent.YYYY-MM-DD.private-key.pem
DATABASE_URL=postgresql://user:password@host/pr_agent
OPENAI_API_KEY=your_openai_api_key
OPENAI_MODEL=gpt-4o-mini
```

Optional:
- `GITHUB_PRIVATE_KEY` - the key contents (use instead of the path, e.g. for deployment).
- `ENABLED_AGENTS` - comma-separated subset, e.g. `code_quality,security`.

### 3. Running Locally
1. Install dependencies: `pip install -r requirements.txt` (ESLint additionally needs Node/`npx`; it is skipped if unavailable).
2. Apply database migrations (one-off admin process): `alembic upgrade head`
3. Start the server: `uvicorn app.main:app --reload` — the review worker runs inside this same service by default (`INLINE_WORKER=true`), so no second service is needed.
4. *(Optional, to scale out)* set `INLINE_WORKER=false` on the web service and run `python -m app.worker` as a separate process.
5. Expose it with ngrok: `ngrok http 8000`
6. Set your GitHub App's **Webhook URL** to `https://<id>.ngrok-free.app/webhook`.

On a single web service (e.g. Render), use the start command `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT`. On Heroku-style platforms the `Procfile` defines `release` (migrations), `web` and an optional `worker`.

### 4. Testing
1. Install the GitHub App on a test repository.
2. Open (or push to) a Pull Request.
3. The server receives the webhook, analyzes the code and posts the review automatically.

## Endpoints
| Method | Path | Description |
|--------|------|-------------|
| POST | `/webhook` | GitHub webhook receiver |
| GET | `/health` | Health + database connectivity |
| GET | `/reviews?limit=20` | Recent reviews (JSON) |
| GET | `/dashboard` | Review history (HTML) |
| GET | `/dashboard/review/{id}` | Findings and summary of a review |

## Documentation
See the `/docs` folder for detailed flow, requirements and tech stack.

## Evaluation
Benchmark the multi-agent system against a single-prompt baseline on a labelled PR set (recall, precision, duplication, line accuracy, latency, cost): see [`eval/README.md`](eval/README.md).