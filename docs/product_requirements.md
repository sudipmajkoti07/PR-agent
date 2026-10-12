# Product Requirements Document (PRD)

## Project Title
PR Review Multi-Agent System

## Project Summary
An intelligent multi-agent framework that automates code review on GitHub pull requests. It splits review responsibility across three specialized agents — Code Quality, Bug/Logic, and Security — coordinated by a LangGraph orchestrator. The system fetches the PR diff via a GitHub webhook, dispatches it to the agents in parallel, merges findings, and posts a final review back to the pull request.

## Problem Statement
Manual code review is time-consuming. Single-prompt AI reviewers tend to produce shallow, generic feedback because one prompt must simultaneously reason about style, logic, and security. Important issues get missed. By decomposing the review into specialized agents, this project aims to deliver thorough, consistent, and prioritized automated reviews.

## Target End-Users
* **Repository Maintainers:** To reduce manual review burden and ensure quality gates.
* **Contributors:** To receive fast, actionable feedback on their code before human review.

## Key Features (MVP Requirements)
1. **GitHub App Integration:** The system must act as a GitHub App that can be installed on repositories.
2. **Webhook Listener:** Must automatically trigger on `pull_request` (`opened` and `synchronize`) events.
3. **Parallel Agents:** Must execute three distinct analysis streams (Quality, Bugs, Security) simultaneously to reduce overall turnaround time.
4. **Summary Report:** Must consolidate the findings of all agents into a single, clean markdown comment posted to the PR.
5. **Security & Authentication:** Must verify webhook signatures and authenticate securely using GitHub App Private Keys (JWT).
6. **Data Persistence:** Must persist pull request metadata and agent review history to a PostgreSQL database.

## Future Enhancements
* Grounding LLM judgments with deterministic static-analysis tools (Ruff, Semgrep).
* Posting inline comments directly on specific lines of code.
* Building a web UI dashboard for reviewing historical PR audits.
