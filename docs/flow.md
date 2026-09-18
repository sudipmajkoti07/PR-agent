# Application Flow

This document describes the end-to-end flow of the PR Review Agent, from the moment a developer opens a Pull Request to when the AI posts its review.

## Architecture Diagram (Text Representation)

1. **GitHub** (Pull Request Created/Updated) 
   --> Sends HTTP POST Webhook
2. **FastAPI Webhook Receiver** (`/webhook`)
   --> Validates HMAC Signature
   --> Parses Payload
3. **LangGraph Orchestrator** 
   --> Initializes State
   --> Fetches PR Diff (via PyGithub)
4. **Parallel Agent Execution**
   * **Agent 1:** Code Quality Agent (Runs Linter + LLM)
   * **Agent 2:** Bug/Logic Agent (Runs LLM on Logic)
   * **Agent 3:** Security Agent (Runs Semgrep + LLM)
5. **Merge & Deduplicate**
   --> Orchestrator node combines feedback, removes duplicates, formats markdown.
6. **GitHub Comment Poster** (`PyGithub`)
   --> Authenticates using App ID & Private Key `.pem`
   --> Posts the consolidated review summary directly to the GitHub PR thread.

## Step-by-Step Execution

1. **Trigger:** A developer pushes code and opens a Pull Request on a repository where the GitHub App is installed.
2. **Delivery:** GitHub fires a `pull_request` event payload to the configured webhook URL (e.g., `https://<tunnel>.loca.lt/webhook`).
3. **Verification:** The FastAPI app verifies the `X-Hub-Signature-256` header using the `.env` secret to ensure the request genuinely came from GitHub.
4. **Analysis:** The `run_pr_review` function is called, passing the PR data into the LangGraph state graph. 
5. **Reporting:** Once LangGraph finishes processing all parallel nodes, the final summary report is passed to the `post_pr_comment` function, which authenticates and posts the comment back to GitHub.
