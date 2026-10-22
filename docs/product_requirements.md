# Product Requirements Document (PRD)

## Project Title
PR Review Multi-Agent System

## Project Summary
An intelligent multi-agent framework that automates code review on GitHub pull requests. Review responsibility is split across three specialized agents (Code Quality, Bug/Logic, Security), each grounded by static analysis tools (Ruff, ESLint, Semgrep) and coordinated by a LangGraph orchestrator. The system fetches the PR code via a GitHub webhook, runs the agents in parallel, merges and ranks findings, and posts inline comments plus a summary review on the pull request.

## Problem Statement
Manual code review is time-consuming. Single-prompt AI reviewers tend to produce shallow, generic feedback because one prompt must simultaneously reason about style, logic, and security. By decomposing the review into specialized, tool-grounded agents, this project delivers thorough, consistent, and prioritized automated reviews.

## Target End-Users
* **Repository Maintainers:** Reduce manual review burden and ensure quality gates.
* **Contributors:** Receive fast, actionable feedback on their code before human review.

## Implemented Features

### Core System
1. **GitHub App Integration** — Installable GitHub App authenticated with App ID + private key (installation token via PyGithub).
2. **Webhook Listener** — Triggers on `pull_request` events: `opened`, `synchronize`, `reopened`, and `closed` when merged; HMAC `X-Hub-Signature-256` verification; processing runs in background.
3. **Post-Merge Reviews** — A merged PR (`closed` + `merged: true`) receives a full post-merge review, stored with action `merged` and prefixed in the summary.

### Code Analysis
4. **Code Fetching** — Changed files (diff + full content at head commit), skipping lock files, binaries, and minified files. PRs capped at 100 files, 200 KB per file.
5. **Related File Context** — Imported files (Python `import`, JS `require`/`import`) resolved from the repo tree and loaded as surrounding context for the bug/logic agent.
6. **Static Analysis Grounding** — Ruff (Python), ESLint 9 (JavaScript, built-in ruleset, via `npx`), and Semgrep (`--config=auto`) run in parallel. Results are fed to agents; findings can cite the rule via `tool_ref`.
7. **Secret Redaction** — Regex-based detection and redaction of API keys, passwords, private keys, and database URLs before any storage or LLM use.

### Multi-Agent Review
8. **Parallel Specialist Agents** — `code_quality`, `bug_logic`, `security` run in parallel via LangGraph fan-out. Each produces structured findings (file, line, severity, category, message, suggestion, tool_ref, confidence).
9. **Pluggable Agent Registry** — Agents declared in `app/agents/registry.py` via `AgentSpec`. Add a new agent by adding an `AgentSpec`, or set `ENABLED_AGENTS` to run a subset.
10. **Large-PR Chunking** — Code is split into chunks (max 40K chars each, max 8 per agent) to fit LLM context windows.
11. **Fault Tolerance** — A failing agent chunk or static tool never fails the whole review; errors are reported under "Review notes" in the summary.

### Orchestration & Findings
12. **Tool-Ref Verification** — `tool_ref` claims are verified against real static analysis output; fake references are cleared to prevent LLMs from bypassing the confidence filter.
13. **Diff-Hunk Validation** — Findings on files or lines outside the changed diff hunks are dropped (anti-hallucination).
14. **Confidence Scoring** — Findings below `MIN_CONFIDENCE` (default 0.5) without tool evidence are dropped.
15. **Deduplication** — Deterministic merge of same file + line + same/similar category; then LLM reconciliation for conflict resolution and final severity assignment.
16. **Severity Rules** — Agreement boost: findings from 2+ agents gain +0.1 confidence and +1 severity level. Severity capping: low-confidence findings without tool evidence are capped at `medium`.

### GitHub Interaction
17. **Inline Comments + Summary** — Findings anchored to diff lines posted as one PR review. Summary table as a single comment edited in place on every push. If inline posting fails, the summary is still posted.
18. **Idempotent Re-Review** — On `synchronize`:
    - Summary comment updated in place (hidden HTML marker).
    - Already-posted inline comments are not repeated (fingerprint based on file + source line text).
    - Duplicate webhook deliveries for the same commit are skipped.
    - Superseded/stale reviews (PR head moved on) are not posted.

### Infrastructure
19. **Durable Job Queue** — `review_jobs` table: webhook only enqueues; worker process runs reviews, retries failures (`JOB_MAX_ATTEMPTS`), re-queues stale jobs left by crashed workers (`JOB_TIMEOUT_SECONDS`), and supersedes older queued jobs when a new push arrives.
20. **Graceful Shutdown** — On `SIGTERM`/`SIGINT`, the worker finishes the current job then exits.
21. **Flexible Deployment** — Inline worker (single service) or separate web + worker processes. Procfile for Heroku-style platforms.
22. **Database Persistence** — PostgreSQL stores PRs, reviews, findings, changed files, and static analysis output. Schema migrations via Alembic.
23. **Dashboard** — `/dashboard` lists review history; `/dashboard/review/{id}` shows findings and the posted summary. JSON endpoints: `/reviews`, `/health`.
24. **Structured Logging** — Stdout event stream with `LOG_LEVEL` and `LOG_FORMAT=text|json`.

### Evaluation
25. **Evaluation Harness** — `eval/` benchmarks the multi-agent system against a single-prompt baseline and an optional no-grounding ablation on a fixed, hand-labelled PR set. Measures recall, precision (automatic + human-judged), duplication, line accuracy, latency, and cost.

## Future Enhancements
* Resolving/minimizing outdated inline comments automatically (needs the GraphQL API); today GitHub marks them outdated when the code changes.
* Embedding-based semantic de-duplication (cosine similarity ≥ 0.85 for near-duplicate findings).
* Docker and `docker-compose` deployment for one-command setup.
* Support for additional LLM providers (Anthropic, Google Gemini).
* Configurable rulesets for static analysis tools.
* PR-level caching to avoid re-running unchanged files.
