# Application Flow

End-to-end flow of the PR Agent, from a developer opening a Pull Request to the AI posting its review.

## Pipeline

1. **GitHub** (PR `opened` / `synchronize` / `reopened`, or `closed` with `merged: true`) sends an HTTP POST webhook.
2. **FastAPI** (`/webhook`, `app/main.py`)
   - Verifies the `X-Hub-Signature-256` HMAC.
   - Ignores other events/actions (including PRs closed without merging); queues `process_pr_review_background` and returns `accepted` immediately.
   - A merged PR (`closed` + `merged: true`) is recorded with action `merged` and its review comment is prefixed with "Post-merge review".
3. **LangGraph workflow** (`app/agents/orchestrator.py`)
   - `fetch_code` - fetches changed files (diff + full content at head commit) via PyGithub, skips lock/binary/minified files, redacts secrets, stores files in PostgreSQL, loads imported "related files" as context, and splits code into chunks.
   - `static_analysis` - runs Ruff, ESLint and Semgrep in parallel on a temp copy of the files; results are stored in PostgreSQL.
   - **Parallel agents** (fan-out): `code_quality`, `bug_logic`, `security`. Each gets its static tool output + code chunks and returns structured findings (file, line, severity, category, message, suggestion, tool_ref).
   - `orchestrator` (fan-in) - de-duplicates findings (same file/line + similar wording or category), asks the LLM to resolve conflicts, assign final severity and write an overall summary, then anchors findings to valid diff lines.
4. **GitHub poster** (`app/github_integration.py`)
   - Authenticates as the GitHub App (App ID + private key -> installation token).
   - Posts only inline comments not already on the PR (matched by a hidden fingerprint of file + flagged line text) as one PR review, and creates or **edits in place** the single summary comment (hidden marker). If inline posting fails, the summary is still posted.
   - Before running, `review_service` skips a commit that already has a posted review; after running, it skips posting if the PR head moved on. The queue also supersedes older queued jobs of the same PR when a newer push arrives.
5. **Persistence** - review, findings and PR metadata are saved to PostgreSQL and shown in `/dashboard`.

```
GitHub webhook -> /webhook -> background task
   -> fetch_code -> static_analysis -> [code_quality | bug_logic | security] -> orchestrator
   -> post review (inline + summary) -> save to PostgreSQL
```

## Error Handling
- A failed agent chunk or static tool is reported under "Review notes" in the summary; other agents continue.
- If the reconcile LLM call fails, the deterministic de-duplication result is used.
- If the database is not configured, reviews are still posted (nothing is persisted).
- PRs larger than the limits (100 files, 200 KB per file, 8 chunks per agent) are truncated.
