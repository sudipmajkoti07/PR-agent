import hashlib
import logging
import os
import re
import threading
import time
from typing import Dict, List, Optional, Tuple
from github import GithubIntegration, Github, GithubException

from app.agents.context import resolve_related, resolve_repo_manifests

logger = logging.getLogger(__name__)

MAX_FILES = 100
MAX_FILE_BYTES = 200_000
MAX_RELATED_FILES = 10

SKIP_FILENAMES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock",
    "composer.lock", "Cargo.lock", "go.sum",
}
SKIP_SUFFIXES = (
    ".min.js", ".min.css", ".map", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".pdf",
    ".zip", ".gz", ".woff", ".woff2", ".ttf", ".eot", ".mp4", ".lock", ".pem", ".key",
)


GITHUB_TIMEOUT = int(os.getenv("GITHUB_TIMEOUT_SECONDS", "30"))
_TOKEN_CACHE: Dict[Tuple[str, str, int], Tuple[str, float]] = {}
_TOKEN_LOCK = threading.Lock()


def _should_skip(filename: str) -> bool:
    base = os.path.basename(filename)
    return base in SKIP_FILENAMES or filename.lower().endswith(SKIP_SUFFIXES)


def _get_github_client(payload: dict) -> Github:
    """Raises instead of returning None: a missing client must not look like an empty, reviewed PR."""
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
        raise RuntimeError("GitHub App not configured: missing GITHUB_APP_ID or private key")

    # Get Installation ID from webhook payload
    installation_id = payload.get("installation", {}).get("id")
    if not installation_id:
        raise RuntimeError("No installation ID in webhook payload")

    key_fp = hashlib.sha256(private_key.encode("utf-8")).hexdigest()[:16]
    cache_key = (str(app_id), key_fp, int(installation_id))
    now = time.time()
    with _TOKEN_LOCK:
        cached = _TOKEN_CACHE.get(cache_key)
        if cached and cached[1] > now + 60:
            return Github(cached[0], timeout=GITHUB_TIMEOUT)

    # Authenticate as GitHub App and mint/cache installation token
    integration = GithubIntegration(app_id, private_key)
    auth_token = integration.get_access_token(installation_id)
    expires_at = auth_token.expires_at.timestamp() if getattr(auth_token, "expires_at", None) else (now + 3000)
    with _TOKEN_LOCK:
        _TOKEN_CACHE[cache_key] = (auth_token.token, expires_at)
    return Github(auth_token.token, timeout=GITHUB_TIMEOUT)


def _get_repo_and_pr(payload: dict):
    g = _get_github_client(payload)
    repo = g.get_repo(payload["repository"]["full_name"])
    pr = repo.get_pull(payload["pull_request"]["number"])
    return repo, pr


def _read_text(repo, path: str, ref: Optional[str]) -> Optional[str]:
    try:
        blob = repo.get_contents(path, ref=ref)
        if not isinstance(blob, list) and blob.size <= MAX_FILE_BYTES:
            return blob.decoded_content.decode("utf-8")
    except Exception as e:
        logger.warning("Skipping content of %s: %s", path, e)
    return None


def _is_known_mergeable_state(state: Optional[str]) -> bool:
    return bool(state) and str(state).strip().lower() != "unknown"


def _sync_pr_mergeability(payload: dict, pr) -> dict:
    """Copies `mergeable` and `mergeable_state` from the GitHub PR object onto `payload['pull_request']`."""
    pr_dict = payload.setdefault("pull_request", {})
    if pr is not None:
        if pr_dict.get("mergeable") is None and getattr(pr, "mergeable", None) is not None:
            pr_dict["mergeable"] = pr.mergeable
        remote_state = getattr(pr, "mergeable_state", None)
        if not _is_known_mergeable_state(pr_dict.get("mergeable_state")) and _is_known_mergeable_state(remote_state):
            pr_dict["mergeable_state"] = remote_state
    return pr_dict


def check_pr_mergeable(payload: dict) -> dict:
    """Returns `payload['pull_request']` with `mergeable` / `mergeable_state` refreshed from GitHub if missing."""
    pr_dict = payload.setdefault("pull_request", {})
    if pr_dict.get("mergeable") is not None or _is_known_mergeable_state(pr_dict.get("mergeable_state")):
        return pr_dict
    try:
        _, pr = _get_repo_and_pr(payload)
        return _sync_pr_mergeability(payload, pr)
    except Exception as e:
        logger.warning("Could not check PR mergeability: %s", e)
        return pr_dict


def fetch_pr_files(payload: dict) -> List[dict]:
    """Fetches changed files of a PR (diff patch + full content at head commit)."""
    repo, pr = _get_repo_and_pr(payload)
    if not pr:
        return []
    _sync_pr_mergeability(payload, pr)
    head_sha = payload["pull_request"].get("head", {}).get("sha")

    files = []
    for f in pr.get_files()[:MAX_FILES]:
        if _should_skip(f.filename):
            continue
        content = None
        if f.status != "removed":
            content = _read_text(repo, f.filename, head_sha)
        files.append({
            "filename": f.filename,
            "status": f.status,
            "patch": f.patch,
            "content": content,
        })
    return files


def fetch_related_files(payload: dict, files: List[dict]) -> List[dict]:
    """Fetches repo files imported by the changed files (surrounding context, not in the PR)."""
    repo, _ = _get_repo_and_pr(payload)
    if not repo:
        return []
    head_sha = payload["pull_request"].get("head", {}).get("sha")
    try:
        tree = repo.get_git_tree(head_sha, recursive=True)
        tree_paths = {e.path for e in tree.tree if e.type == "blob"}
    except Exception as e:
        logger.warning("Could not read repo tree: %s", e)
        return []

    changed = {f["filename"] for f in files}
    related = []
    for p in resolve_repo_manifests(changed, tree_paths):
        if p not in changed and p not in related and not _should_skip(p):
            related.append(p)
    for f in files:
        if f.get("content"):
            for p in resolve_related(f["filename"], f["content"], tree_paths):
                if p not in changed and p not in related and not _should_skip(p):
                    related.append(p)
    result = []
    for p in related[:MAX_RELATED_FILES]:
        content = _read_text(repo, p, head_sha)
        if content:
            result.append({"filename": p, "content": content})
    return result


def fetch_repo_config_text(payload: dict) -> Optional[str]:
    """Raw `.pragent.yml` from the PR's BASE branch (None if absent).

    Reading from the base, not the head, means a pull request cannot weaken its own review by
    editing the config in the same PR.
    """
    from app.repo_config import CONFIG_FILENAMES

    repo, _ = _get_repo_and_pr(payload)
    if not repo:
        return None
    base = payload.get("pull_request", {}).get("base", {})
    ref = base.get("sha") or base.get("ref") or repo.default_branch
    for name in CONFIG_FILENAMES:
        try:
            blob = repo.get_contents(name, ref=ref)
        except GithubException as e:
            if e.status == 404:
                continue
            raise
        if not isinstance(blob, list) and blob.size <= MAX_FILE_BYTES:
            return blob.decoded_content.decode("utf-8")
    return None


def post_pr_comment(payload: dict, comment_body: str):
    repo, pr = _get_repo_and_pr(payload)
    if not pr:
        return
    pr.create_issue_comment(comment_body)
    logger.info("Posted comment to PR #%s on %s.", pr.number, repo.full_name)


def get_head_sha(payload: dict) -> Optional[str]:
    """Current head commit of the PR on GitHub (None if it cannot be determined)."""
    try:
        _, pr = _get_repo_and_pr(payload)
        return pr.head.sha if pr else None
    except Exception as e:
        logger.warning("Could not read current PR head: %s", e)
        return None


# --------------------------------------------------------------------------- idempotent posting
# Hidden HTML markers let us recognise our own comments on later pushes without storing state.
FINGERPRINT_RE = re.compile(r"<!-- pr-agent:fp=([0-9a-f]{12}) -->")


def _fp_marker(fingerprint: str) -> str:
    return f"<!-- pr-agent:fp={fingerprint} -->"


def _summary_marker(key: str) -> str:
    return f"<!-- pr-agent:summary:{key} -->"


def existing_fingerprints(pr) -> set:
    """Fingerprints of inline comments this app already posted on the PR."""
    seen = set()
    for c in pr.get_review_comments():
        seen.update(FINGERPRINT_RE.findall(c.body or ""))
    return seen


def upsert_summary(pr, summary: str, key: str, head_sha: Optional[str]) -> None:
    """Creates the summary comment, or edits the existing one in place (one per PR and key)."""
    marker = _summary_marker(key)
    footer = f"\n\n<sub>Reviewed commit `{head_sha[:7]}`</sub>" if head_sha else ""
    body = f"{summary.rstrip()}{footer}\n{marker}\n"
    for c in pr.get_issue_comments():
        if marker in (c.body or ""):
            c.edit(body)
            logger.info("Updated summary comment on PR #%s.", pr.number)
            return
    pr.create_issue_comment(body)
    logger.info("Posted summary comment on PR #%s.", pr.number)


def post_pr_review(payload: dict, summary: str, inline_comments: List[dict], summary_key: str = "review") -> bool:
    """Posts the review to the PR idempotently, so repeated pushes/deliveries do not pile up comments.

    - Inline comments: [{"path", "line", "body", "fingerprint"}]. A comment whose fingerprint is already
      on the PR (same file + same source line text) is skipped; only new ones go out as one PR review.
    - Summary: a single comment per PR (per `summary_key`) that is edited in place on every push.

    Returns True if all inline comments are on the PR (new or already there), False if there were none
    or inline posting failed (the summary comment is posted either way).
    """
    repo, pr = _get_repo_and_pr(payload)
    if not pr:
        return False
    head_sha = payload["pull_request"].get("head", {}).get("sha")

    inline_ok = False
    if inline_comments:
        try:
            seen = existing_fingerprints(pr)
            fresh = [c for c in inline_comments if not c.get("fingerprint") or c["fingerprint"] not in seen]
            if fresh:
                commit = repo.get_commit(head_sha)
                comments = [
                    {
                        "path": c["path"], "line": c["line"], "side": "RIGHT",
                        "body": c["body"] + (f"\n\n{_fp_marker(c['fingerprint'])}" if c.get("fingerprint") else ""),
                    }
                    for c in fresh
                ]
                try:
                    pr.create_review(
                        commit=commit, event="COMMENT", comments=comments,
                        body=f"🤖 PR Agent: {len(fresh)} new inline comment(s). The full review is in the summary comment.",
                    )
                    posted = len(comments)
                except GithubException as e:
                    if e.status != 422 or len(comments) == 1:
                        raise
                    logger.warning(
                        "Batch inline review failed with 422 on PR #%s (%s); retrying %d comment(s) individually.",
                        pr.number, e.data, len(comments),
                    )
                    posted = 0
                    for comment in comments:
                        try:
                            pr.create_review(
                                commit=commit, event="COMMENT", comments=[comment],
                                body="🤖 PR Agent: 1 new inline comment. The full review is in the summary comment.",
                            )
                            posted += 1
                        except GithubException as item_err:
                            logger.warning(
                                "Skipping inline comment on %s:%s (%s): %s",
                                comment["path"], comment["line"], item_err.status, item_err.data,
                            )
                logger.info(
                    "Inline comments on PR #%s: %d/%d new posted, %d already posted.",
                    pr.number, posted, len(fresh), len(inline_comments) - len(fresh),
                )
                inline_ok = posted > 0
            else:
                logger.info(
                    "Inline comments on PR #%s: 0 new, %d already posted.",
                    pr.number, len(inline_comments),
                )
                inline_ok = True
        except GithubException as e:
            logger.warning("Inline review failed (%s); posting summary only: %s", e.status, e.data)

    upsert_summary(pr, summary, summary_key, head_sha)
    return inline_ok

