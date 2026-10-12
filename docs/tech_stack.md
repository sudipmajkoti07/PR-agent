# Tech Stack

This document outlines the technology stack used for the PR Review Multi-Agent System.

## Core Language & Frameworks
* **Language:** Python 3.x
* **Web Framework:** FastAPI (For receiving webhooks and providing API endpoints)
* **Server:** Uvicorn (ASGI server for FastAPI)

## AI & Agent Orchestration
* **Framework:** LangGraph (For defining parallel agent workflows and state management)
* **LLM Provider:** LangChain Core / OpenAI / Anthropic (For generating intelligent review feedback)

## Integrations & APIs
* **Platform API:** PyGithub (For authenticating as a GitHub App, fetching diffs, and posting comments)
* **Webhook Tunneling:** localtunnel / ngrok (For exposing the local FastAPI server to the public internet during development)

## Database & Persistence
* **Database:** PostgreSQL (Hosted on Render)
* **ORM:** SQLAlchemy (with `psycopg2-binary` driver)

## Security & Static Analysis (Planned)
* **Code Quality Tooling:** Ruff (Python), ESLint (JavaScript)
* **Security Tooling:** Semgrep

## Development & Environment
* **Environment Management:** `python-dotenv`
* **Authentication:** PyJWT / cryptography (For GitHub App JWT generation)
