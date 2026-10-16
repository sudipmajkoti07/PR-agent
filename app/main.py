import os
import hmac
import hashlib
import sys
from contextlib import asynccontextmanager
from typing import List, Optional

from fastapi import FastAPI, Request, HTTPException, Depends, BackgroundTasks
from sqlalchemy.orm import Session
from dotenv import load_dotenv

from app.database import init_db, get_db, SessionLocal
from app.db_service import save_pr_review, get_recent_reviews, get_reviews_for_pr, save_findings
from app.agents.orchestrator import run_pr_review
from app.github_integration import post_pr_review
from app.dashboard import router as dashboard_router

load_dotenv()

# Windows consoles default to cp1252 and would crash when printing emoji from the review report.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize database tables on startup
    init_db()
    print("Database initialized.")
    yield

app = FastAPI(title="PR Agent", lifespan=lifespan)
app.include_router(dashboard_router)

GITHUB_WEBHOOK_SECRET = os.getenv("GITHUB_WEBHOOK_SECRET")

def verify_signature(payload_body: bytes, signature_header: str) -> bool:
    if not signature_header or not GITHUB_WEBHOOK_SECRET:
        return False
    hash_object = hmac.new(GITHUB_WEBHOOK_SECRET.encode('utf-8'), msg=payload_body, digestmod=hashlib.sha256)
    expected_signature = "sha256=" + hash_object.hexdigest()
    return hmac.compare_digest(expected_signature, signature_header)

def process_pr_review_background(payload: dict):
    """Processes PR review in the background so the webhook responds within GitHub's 10s timeout."""
    pr_data = payload.get("pull_request", {})
    action = payload.get("action")
    if action == "closed" and pr_data.get("merged"):
        action = "merged"
    pr_title = pr_data.get("title")
    pr_number = pr_data.get("number")
    repo_name = payload.get("repository", {}).get("full_name")
    pr_author = pr_data.get("user", {}).get("login")
    pr_url = pr_data.get("html_url")
    commit_sha = pr_data.get("head", {}).get("sha")

    print(f"Background processing started for PR {action}: #{pr_number} - {pr_title} on {repo_name}")

    try:
        # Run the review process (LangGraph)
        review_result = run_pr_review(payload)

        summary_report = review_result.get("final_summary", "Review failed to generate.")
        if action == "merged":
            summary_report = "**Post-merge review** (this PR has been merged)\n\n" + summary_report
        code_quality = review_result.get("code_quality_feedback")
        bug_logic = review_result.get("bug_logic_feedback")
        security = review_result.get("security_feedback")
        final_findings = review_result.get("final_findings", [])
        inline_comments = review_result.get("inline_comments", [])

        print(f"Generated Report for PR #{pr_number}:\n{summary_report}")

        # Post inline comments + summary review back to GitHub
        review_status = "posted"
        posted_inline = False
        try:
            posted_inline = post_pr_review(payload, summary_report, inline_comments)
        except Exception as e:
            print(f"Error posting PR review: {e}")
            review_status = "failed_to_post"

        # Save review, findings and PR metadata into PostgreSQL
        if SessionLocal:
            db = SessionLocal()
            try:
                review = save_pr_review(
                    db=db,
                    repo_name=repo_name,
                    pr_number=pr_number,
                    action=action,
                    title=pr_title,
                    author=pr_author,
                    pr_url=pr_url,
                    commit_sha=commit_sha,
                    code_quality_feedback=code_quality,
                    bug_logic_feedback=bug_logic,
                    security_feedback=security,
                    summary_report=summary_report,
                    status=review_status
                )
                save_findings(db, review.id, final_findings, posted_inline)
                print(f"Saved review and {len(final_findings)} findings to database for PR #{pr_number}.")
            except Exception as db_err:
                db.rollback()
                print(f"Database error saving review: {db_err}")
            finally:
                db.close()
    except Exception as exc:
        print(f"Error processing background PR review for #{pr_number}: {exc}")

@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    """Health check endpoint that also verifies database connectivity."""
    db_connected = False
    if db:
        try:
            from sqlalchemy import text
            db.execute(text("SELECT 1"))
            db_connected = True
        except Exception as e:
            print(f"Database health check failed: {e}")
    return {"status": "ok", "database_connected": db_connected}

@app.get("/reviews")
def list_reviews(limit: int = 20, db: Session = Depends(get_db)):
    """Endpoint to inspect recent reviews stored in the database."""
    if not db:
        raise HTTPException(status_code=503, detail="Database session unavailable")
    reviews = get_recent_reviews(db, limit=limit)
    return [
        {
            "id": r.id,
            "repo_name": r.repo_name,
            "pr_number": r.pr_number,
            "action": r.action,
            "commit_sha": r.commit_sha,
            "status": r.status,
            "summary_report": r.summary_report,
            "created_at": r.created_at.isoformat() if r.created_at else None
        }
        for r in reviews
    ]

@app.post("/webhook")
async def github_webhook(request: Request, background_tasks: BackgroundTasks):
    signature = request.headers.get("X-Hub-Signature-256")
    body = await request.body()
    
    # Verify the request came from GitHub
    if GITHUB_WEBHOOK_SECRET and not verify_signature(body, signature):
        raise HTTPException(status_code=403, detail="Invalid signature")

    payload = await request.json()
    event_type = request.headers.get("X-GitHub-Event")

    if event_type == "pull_request":
        action = payload.get("action")
        is_merged = action == "closed" and payload.get("pull_request", {}).get("merged") is True
        if action in ["opened", "synchronize", "reopened"] or is_merged:
            if is_merged:
                action = "merged"
            pr_data = payload.get("pull_request", {})
            pr_number = pr_data.get("number")
            repo_name = payload.get("repository", {}).get("full_name")
            print(f"Received PR {action}: #{pr_number} on {repo_name}. Queuing review in background.")

            background_tasks.add_task(process_pr_review_background, payload)
            return {
                "status": "accepted",
                "message": f"PR review queued for background processing",
                "pr_number": pr_number,
                "action": action
            }

    return {"status": "ignored"}

