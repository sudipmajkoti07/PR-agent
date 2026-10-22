# Product Requirements Document (PRD)

## Project Title
PR Review Multi-Agent System

## Project Summary
An intelligent multi-agent framework that automates code review on GitHub pull requests. Review responsibility is split across three specialized agents (Code Quality, Bug/Logic, Security) grounded by static analysis tools (Ruff, ESLint, Semgrep) and coordinated by a LangGraph orchestrator. The system fetches the PR code via a GitHub webhook, runs the agents in parallel, merges and ranks findings, and posts inline comments plus a summary review on the pull request.

## Problem Statement
Manual code review is time-consuming. Single-prompt AI reviewers tend to produce shallow, generic feedback because one prompt must simultaneously reason about style, logic, and security. By decomposing the review into specialized, tool-grounded agents, this project delivers thorough, consistent, and prioritized automated reviews.

## Target End-Users
* **Repository Maintainers:** To reduce manual review burden and ensure quality gates.
* **Contributors:** To receive fast, actionable feedback on their code before human review.

## Implemented Features
1. **GitHub App Integration:** Installable GitHub App authenticated with App ID + private key (installation token).
2. **Webhook Listener:** Triggers on `pull_request` events `opened`, `synchronize` and `reopened`, and on `closed` when the PR was merged (a full post-merge review is run and stored with action `merged`); HMAC signature verified; processing runs in the background.
3. **Code Fetching:** Changed files (diff + full content), skipping lock/binary/minified files; related imported files (Python/JS) loaded as extra context for the bug/logic agent.
4. **Static Analysis Grounding:** Ruff (Python), ESLint (JavaScript) and Semgrep results are fed to the agents; findings can cite the rule (`tool_ref`).
5. **Parallel Agents:** `code_quality`, `bug_logic`, `security` run in parallel; configurable through `app/agents/registry.py` and `ENABLED_AGENTS`.
6. **Orchestrator:** Deduplicates findings, resolves conflicts via LLM, assigns severity (critical/high/medium/low/info) and an overall summary.
7. **Inline Comments + Summary:** Findings are anchored to diff lines and posted as one PR review; the summary table is a single comment edited in place; if inline posting fails the summary is still posted.
8. **Secret Redaction:** Likely secrets are redacted before storage or LLM use.
9. **Data Persistence:** PostgreSQL stores PRs, reviews, findings, changed files and static analysis output.
10. **Dashboard:** `/dashboard` lists review history; `/dashboard/review/{id}` shows findings and the posted summary. JSON endpoints: `/reviews`, `/health`.
11. **Idempotent re-review on `synchronize`:** summary comment updated in place, already-posted inline comments are not repeated (line-text fingerprint), duplicate deliveries of the same commit are skipped, and superseded/stale reviews are not posted.
12. **Evaluation harness:** `eval/` benchmarks the multi-agent system against a single-prompt baseline.

## Future Enhancements
* Resolving/minimizing outdated inline comments automatically (needs the GraphQL API); today GitHub marks them outdated when the code changes.
* Confidence scores and embedding-based semantic de-duplication.
* Docker deployment.
