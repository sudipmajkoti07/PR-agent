# PR Review Agent

A multi-agent framework that automates code review on GitHub pull requests using LangGraph and FastAPI.

## Overview
This project acts as a GitHub App. It listens to pull request webhooks and triggers specialized AI agents (Code Quality, Bug/Logic, and Security) to review the code. It then posts a consolidated markdown review comment on the PR.

## Setup Instructions

### 1. GitHub App Creation
1. Go to your GitHub Developer Settings and create a new **GitHub App**.
2. **Permissions:** Grant **Read & write** for `Pull requests`.
3. **Events:** Subscribe to `Pull request`.
4. Generate a **Private Key**, download it (e.g., `mypragent.YYYY-MM-DD.private-key.pem`), and save it to the root of this project.

### 2. Environment Variables
Create or update your `.env` file in the root directory:

```env
GITHUB_WEBHOOK_SECRET=your_secret_here
GITHUB_APP_ID=your_app_id
GITHUB_PRIVATE_KEY_PATH=mypragent.YYYY-MM-DD.private-key.pem
DATABASE_URL=postgresql://user:password@host/database_name
```

### 3. Running Locally
1. Install dependencies (if you haven't already): `pip install -r requirements.txt`
2. Start the local server: `uvicorn app.main:app --reload`
3. Expose your local server to the internet using a tool like ngrok: `ngrok http 8000`
4. Update your GitHub App's **Webhook URL** with your ngrok URL (e.g., `https://<id>.ngrok-free.app/webhook`).

### 4. Testing
1. Install the GitHub app on a test repository.
2. Push a new branch and open a Pull Request.
3. The server will receive the webhook, analyze the code, and post a review comment automatically!

## Documentation
See the `/docs` folder for detailed flow, architecture, and requirements.