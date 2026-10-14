import os
from typing import List
from github import GithubIntegration, Github

MAX_FILES = 50
MAX_FILE_BYTES = 200_000


def _get_github_client(payload: dict):
    app_id = os.getenv("GITHUB_APP_ID")
    key_path = os.getenv("GITHUB_PRIVATE_KEY_PATH", "github_app_key.pem")
    private_key = os.getenv("GITHUB_PRIVATE_KEY")

    if private_key:
        # Env vars often store newlines as literal "\n"; restore real newlines.
        private_key = private_key.strip().strip('"').replace("\\n", "\n")
    elif os.path.exists(key_path):
        with open(key_path, "r") as f:
            private_key = f.read().strip()

    if not app_id or not private_key:
        print("Error: Missing App ID or Private Key.")
        return None

    # Authenticate as GitHub App
    integration = GithubIntegration(app_id, private_key)

    # Get Installation ID from webhook payload
    installation_id = payload.get("installation", {}).get("id")
    if not installation_id:
        print("Error: No installation ID in payload.")
        return None

    # Authenticate as the specific installation for this repo
    access_token = integration.get_access_token(installation_id).token
    return Github(access_token)


def fetch_pr_files(payload: dict) -> List[dict]:
    """Fetches changed files of a PR (diff patch + full content at head commit)."""
    g = _get_github_client(payload)
    if not g:
        return []

    repo_name = payload["repository"]["full_name"]
    pr_number = payload["pull_request"]["number"]
    head_sha = payload["pull_request"].get("head", {}).get("sha")

    repo = g.get_repo(repo_name)
    pr = repo.get_pull(pr_number)

    files = []
    for f in pr.get_files()[:MAX_FILES]:
        content = None
        if f.status != "removed":
            try:
                blob = repo.get_contents(f.filename, ref=head_sha)
                if not isinstance(blob, list) and blob.size <= MAX_FILE_BYTES:
                    content = blob.decoded_content.decode("utf-8")
            except Exception as e:
                print(f"Skipping content of {f.filename}: {e}")
        files.append({
            "filename": f.filename,
            "status": f.status,
            "patch": f.patch,
            "content": content,
        })
    return files


def post_pr_comment(payload: dict, comment_body: str):
    g = _get_github_client(payload)
    if not g:
        return

    # Get the repo and the PR
    repo_name = payload["repository"]["full_name"]
    pr_number = payload["pull_request"]["number"]

    repo = g.get_repo(repo_name)
    pr = repo.get_pull(pr_number)

    # Post the comment
    pr.create_issue_comment(comment_body)
    print(f"Successfully posted comment to PR #{pr_number} on {repo_name}!")
