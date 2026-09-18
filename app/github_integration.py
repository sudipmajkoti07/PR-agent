import os
from github import GithubIntegration, Github

def post_pr_comment(payload: dict, comment_body: str):
    app_id = os.getenv("GITHUB_APP_ID")
    key_path = os.getenv("GITHUB_PRIVATE_KEY_PATH", "github_app_key.pem")
    
    if not app_id or not os.path.exists(key_path):
        print("Error: Missing App ID or Private Key file.")
        return

    with open(key_path, "r") as f:
        private_key = f.read()
        
    # Authenticate as GitHub App
    integration = GithubIntegration(app_id, private_key)
    
    # Get Installation ID from webhook payload
    installation_id = payload.get("installation", {}).get("id")
    if not installation_id:
        print("Error: No installation ID in payload.")
        return
        
    # Authenticate as the specific installation for this repo
    access_token = integration.get_access_token(installation_id).token
    g = Github(access_token)
    
    # Get the repo and the PR
    repo_name = payload["repository"]["full_name"]
    pr_number = payload["pull_request"]["number"]
    
    repo = g.get_repo(repo_name)
    pr = repo.get_pull(pr_number)
    
    # Post the comment
    pr.create_issue_comment(comment_body)
    print(f"Successfully posted comment to PR #{pr_number} on {repo_name}!")
