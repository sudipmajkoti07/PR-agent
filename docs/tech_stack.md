# Tech Stack

Technology stack used for the PR Review Multi-Agent System.

## Core Language & Frameworks
* **Language:** Python 3.x
* **Web Framework:** FastAPI (webhook receiver, JSON API, HTML dashboard)
* **Server:** Uvicorn (ASGI)
* **Validation/Schemas:** Pydantic

## AI & Agent Orchestration
* **Framework:** LangGraph (parallel fan-out/fan-in agent workflow and shared state)
* **LLM Provider:** OpenAI via `langchain-openai` (`ChatOpenAI`, model set by `OPENAI_MODEL`, default `gpt-4o-mini`, temperature 0, structured output via function calling)

## Integrations & APIs
* **Platform API:** PyGithub (GitHub App auth, fetching files/tree, posting reviews and comments)
* **Webhook Tunneling:** ngrok (exposes local server during development)

## Static Analysis
* **Python linting:** Ruff
* **JavaScript linting:** ESLint 9 (via `npx`, built-in ruleset; skipped if Node is unavailable)
* **Security scanning:** Semgrep (`--config=auto`)

## Database & Persistence
* **Database:** PostgreSQL (Render-compatible, SSL auto-enabled for render.com URLs)
* **ORM:** SQLAlchemy with `psycopg2-binary` / `psycopg[binary]` drivers
* **Tables:** `pull_requests`, `pr_reviews`, `review_findings`, `pr_files`, `static_analysis_results`

## Security & Environment
* **Environment Management:** `python-dotenv`
* **Webhook verification:** HMAC SHA-256 (`X-Hub-Signature-256`)
* **GitHub App auth:** `cryptography` / PyGithub (JWT from App ID + private key)
* **Secret redaction:** regex-based (`app/security.py`)
