from fastapi import FastAPI, Request, HTTPException
import hmac
import hashlib
import os
from dotenv import load_dotenv
from app.agents.orchestrator import run_pr_review
from app.github_integration import post_pr_comment

load_dotenv()

app = FastAPI(title="PR Review Agent")

GITHUB_WEBHOOK_SECRET = os.getenv("GITHUB_WEBHOOK_SECRET")

def verify_signature(payload_body: bytes, signature_header: str) -> bool:
    if not signature_header or not GITHUB_WEBHOOK_SECRET:
        return False
    hash_object = hmac.new(GITHUB_WEBHOOK_SECRET.encode('utf-8'), msg=payload_body, digestmod=hashlib.sha256)
    expected_signature = "sha256=" + hash_object.hexdigest()
    return hmac.compare_digest(expected_signature, signature_header)

@app.post("/webhook")
async def github_webhook(request: Request):
    signature = request.headers.get("X-Hub-Signature-256")
    body = await request.body()
    
    # Verify the request came from GitHub
    if GITHUB_WEBHOOK_SECRET and not verify_signature(body, signature):
        raise HTTPException(status_code=403, detail="Invalid signature")

    payload = await request.json()
    event_type = request.headers.get("X-GitHub-Event")

    if event_type == "pull_request":
        action = payload.get("action")
        if action in ["opened", "synchronize"]:
            pr_data = payload.get("pull_request", {})
            pr_title = pr_data.get("title")
            
            print(f"Received PR {action}: {pr_title}")
            
            # Run the review process (LangGraph)
            summary_report = run_pr_review(pr_data)
            print(f"Generated Report:\n{summary_report}")
            
            # Post the summary_report back to GitHub
            post_pr_comment(payload, summary_report)
            
            return {"status": "success", "message": "PR review posted"}

    return {"status": "ignored"}
