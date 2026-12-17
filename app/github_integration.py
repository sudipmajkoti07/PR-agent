from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import contextvars
import hashlib
import logging
import os
import re
import threading
import time
from typing import Dict, List, Optional, Tuple
from github import GithubIntegration, Github, GithubException, InputGitTreeElement

from app.agents.context import resolve_related, resolve_repo_manifests

logger = logging.getLogger(__name__)

MAX_FILES = 100
MAX_FILE_BYTES = 200_000
MAX_RELATED_FILES = 10
MAX_CONFLICT_FILES = 20
FETCH_WORKERS = 6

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
_REVIEW_CACHE: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar("_REVIEW_CACHE", default=None)


@contextmanager
def github_review_session():
    """Reuses GitHub `repo` and `pr` objects across API calls within a single review run."""
    if _REVIEW_CACHE.get() is not None:
        yield
        return
    token = _REVIEW_CACHE.set({})
    try:
        yield
    finally:
        _REVIEW_CACHE.reset(token)


def _should_skip(filename: str) -> bool:
    base = os.path.basename(filename)
    return base in SKIP_FILENAMES or filename.lower().endswith(SKIP_SUFFIXES)


def _app_credentials() -> Tuple[str, str]:
    """Returns (app_id, private_key) of the GitHub App or raises if not configured."""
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
    return app_id, private_key


def get_installation_id_for_repo(repo_name: str) -> Optional[int]:
    """Looks up this GitHub App's installation id for `owner/repo` (None if not installed / not configured).

    Used by dashboard actions on PRs whose webhook payload (and installation id) was not stored.
    """
    owner, _, repo = (repo_name or "").partition("/")
    if not owner or not repo:
        return None
    try:
        app_id, private_key = _app_credentials()
        installation = GithubIntegration(app_id, private_key, timeout=GITHUB_TIMEOUT).get_repo_installation(owner, repo)
        return int(installation.id)
    except Exception as e:
        logger.warning("Could not look up GitHub App installation for %s: %s", repo_name, e)
        return None


def _get_github_client(payload: dict) -> Github:
    """Raises instead of returning None: a missing client must not look like an empty, reviewed PR."""
    app_id, private_key = _app_credentials()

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
    repo_name = payload["repository"]["full_name"]
    pr_number = payload["pull_request"]["number"]
    inst_id = (payload.get("installation") or {}).get("id")
    cache = _REVIEW_CACHE.get()
    repo_key = ("repo", inst_id, repo_name)
    pr_key = ("pr", inst_id, repo_name, pr_number)
    if cache is not None and repo_key in cache and pr_key in cache:
        return cache[repo_key], cache[pr_key]
    repo = cache.get(repo_key) if cache is not None else None
    if repo is None:
        g = _get_github_client(payload)
        repo = g.get_repo(repo_name)
        if cache is not None:
            cache[repo_key] = repo
    pr = repo.get_pull(pr_number)
    if cache is not None:
        cache[pr_key] = pr
    return repo, pr


def _read_text(repo, path: str, ref: Optional[str]) -> Optional[str]:
    try:
        blob = repo.get_contents(path, ref=ref)
        if not isinstance(blob, list) and blob.size <= MAX_FILE_BYTES:
            return blob.decoded_content.decode("utf-8")
    except Exception as e:
        logger.warning("Skipping content of %s: %s", path, e)
    return None


def _read_many(repo, paths: List[str], ref: Optional[str]) -> Dict[str, Optional[str]]:
    """Fetches file contents concurrently (bounded pool), returning `{path: content_or_None}`."""
    if not paths:
        return {}
    if len(paths) == 1:
        return {paths[0]: _read_text(repo, paths[0], ref)}
    results: Dict[str, Optional[str]] = {}
    with ThreadPoolExecutor(max_workers=min(FETCH_WORKERS, len(paths))) as pool:
        futures = {pool.submit(_read_text, repo, p, ref): p for p in paths}
        for fut, path in futures.items():
            results[path] = fut.result()
    return results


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


def _evict_cached_pr(payload: dict) -> None:
    cache = _REVIEW_CACHE.get()
    if cache is not None:
        cache.pop(
            (
                "pr",
                (payload.get("installation") or {}).get("id"),
                (payload.get("repository") or {}).get("full_name"),
                (payload.get("pull_request") or {}).get("number"),
            ),
            None,
        )


def _mergeable_poll_attempts() -> int:
    try:
        return max(1, int(os.getenv("MERGEABLE_POLL_ATTEMPTS", "4")))
    except ValueError:
        return 4


def _mergeable_poll_delay() -> float:
    try:
        return max(0.0, float(os.getenv("MERGEABLE_POLL_DELAY_SECONDS", "1.5")))
    except ValueError:
        return 1.5


def check_pr_mergeable(
    payload: dict,
    max_attempts: Optional[int] = None,
    delay_seconds: Optional[float] = None,
) -> dict:
    """Returns `payload['pull_request']` with `mergeable` / `mergeable_state` polled until GitHub computes it.

    GitHub computes `mergeable` asynchronously right after a push (`mergeable: None`,
    `mergeable_state: 'unknown'`). Evicts the cached PR object between retries so PyGithub
    fetches fresh state. Stops immediately on known state, merged PRs, or API errors.
    """
    pr_dict = payload.setdefault("pull_request", {})
    if pr_dict.get("merged") is True:
        return pr_dict
    if pr_dict.get("mergeable") is not None or _is_known_mergeable_state(pr_dict.get("mergeable_state")):
        return pr_dict

    attempts = _mergeable_poll_attempts() if max_attempts is None else max(1, int(max_attempts))
    delay = _mergeable_poll_delay() if delay_seconds is None else max(0.0, float(delay_seconds))
    for attempt in range(attempts):
        if attempt > 0:
            if delay > 0:
                time.sleep(delay)
            _evict_cached_pr(payload)
        try:
            _, pr = _get_repo_and_pr(payload)
            _sync_pr_mergeability(payload, pr)
        except Exception as e:
            logger.warning("Could not check PR mergeability: %s", e)
            return pr_dict
        if pr_dict.get("mergeable") is not None or _is_known_mergeable_state(pr_dict.get("mergeable_state")):
            return pr_dict
    return pr_dict


def fetch_pr_files(payload: dict) -> List[dict]:
    """Fetches changed files of a PR (diff patch + full content at head commit)."""
    repo, pr = _get_repo_and_pr(payload)
    if not pr:
        return []
    _sync_pr_mergeability(payload, pr)
    pr_dict = payload.get("pull_request") or {}
    if (
        pr_dict.get("merged") is not True
        and pr_dict.get("mergeable") is None
        and not _is_known_mergeable_state(pr_dict.get("mergeable_state"))
    ):
        check_pr_mergeable(payload)
    head_sha = payload["pull_request"].get("head", {}).get("sha")

    kept = [f for f in pr.get_files()[:MAX_FILES] if not _should_skip(f.filename)]
    to_fetch = [f.filename for f in kept if f.status != "removed"]
    contents = _read_many(repo, to_fetch, head_sha)
    files = [
        {
            "filename": f.filename,
            "status": f.status,
            "patch": f.patch,
            "content": None if f.status == "removed" else contents.get(f.filename),
        }
        for f in kept
    ]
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
    targets = related[:MAX_RELATED_FILES]
    contents = _read_many(repo, targets, head_sha)
    return [
        {"filename": p, "content": contents[p]}
        for p in targets
        if contents.get(p)
    ]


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


MAX_COMPARE_FILES = 300  # GitHub's compare API lists at most 300 files


def fetch_changed_files_between(payload: dict, base_sha: str, head_sha: str) -> Optional[set]:
    """Files changed between two commits of the PR branch (for incremental reviews).

    Returns None whenever an incremental review would be unsafe, so the caller falls back to a
    full review: force-push / rebase (`base_sha` is no longer an ancestor of `head_sha`), an
    identical range, a truncated file list, or any API error.
    """
    if not base_sha or not head_sha or base_sha == head_sha:
        return None
    try:
        repo, _ = _get_repo_and_pr(payload)
        cmp = repo.compare(base_sha, head_sha)
        if (getattr(cmp, "status", "") or "").lower() != "ahead":
            logger.info("Compare %s...%s is %r; doing a full review.", base_sha[:7], head_sha[:7],
                        getattr(cmp, "status", None))
            return None
        names: set = set()
        count = 0
        for f in cmp.files:
            count += 1
            if count >= MAX_COMPARE_FILES:
                logger.info("Compare %s...%s lists too many files; doing a full review.", base_sha[:7], head_sha[:7])
                return None
            names.add(f.filename)
            prev = getattr(f, "previous_filename", None)
            if prev:
                names.add(prev)
        return names
    except Exception as e:
        logger.warning("Could not compare %s...%s; doing a full review: %s", base_sha[:7], head_sha[:7], e)
        return None


def fetch_review_feedback(payload: dict) -> List[dict]:
    """Feedback rows (reactions / replies) on this app's inline comments of the PR."""
    from app.feedback import extract_feedback

    _, pr = _get_repo_and_pr(payload)
    if not pr:
        return []
    return extract_feedback(pr.get_review_comments(), pr_number=payload["pull_request"]["number"])


def post_pr_comment(payload: dict, comment_body: str):
    repo, pr = _get_repo_and_pr(payload)
    if not pr:
        return
    pr.create_issue_comment(comment_body)
    logger.info("Posted comment to PR #%s on %s.", pr.number, repo.full_name)


def get_head_sha(payload: dict) -> Optional[str]:
    """Current head commit of the PR on GitHub (None if it cannot be determined)."""
    try:
        _evict_cached_pr(payload)
        _, pr = _get_repo_and_pr(payload)
        return pr.head.sha if pr else None
    except Exception as e:
        logger.warning("Could not read current PR head: %s", e)
        return None


# --------------------------------------------------------------------------- conflict resolution GitHub helpers
def fetch_pull_request_payload(payload: dict) -> dict:
    """Enriches a minimal payload (e.g. from `issue_comment`) with live PR metadata from GitHub."""
    _evict_cached_pr(payload)
    _, pr = _get_repo_and_pr(payload)
    if not pr:
        return payload.setdefault("pull_request", {})
    head = getattr(pr, "head", None)
    base = getattr(pr, "base", None)
    head_repo = getattr(head, "repo", None)
    base_repo = getattr(base, "repo", None)
    user = getattr(pr, "user", None)
    pr_dict = payload.setdefault("pull_request", {})
    pr_dict.update({
        "number": getattr(pr, "number", pr_dict.get("number")),
        "title": getattr(pr, "title", pr_dict.get("title")),
        "state": getattr(pr, "state", pr_dict.get("state")),
        "draft": getattr(pr, "draft", False) is True,
        "merged": bool(getattr(pr, "merged", False)),
        "html_url": getattr(pr, "html_url", pr_dict.get("html_url")),
        "mergeable": getattr(pr, "mergeable", None),
        "mergeable_state": getattr(pr, "mergeable_state", None),
        "user": {"login": getattr(user, "login", None)} if user else pr_dict.get("user") or {},
        "head": {
            "sha": getattr(head, "sha", None),
            "ref": getattr(head, "ref", None),
            "repo": {"full_name": getattr(head_repo, "full_name", None)} if head_repo else None,
        },
        "base": {
            "sha": getattr(base, "sha", None),
            "ref": getattr(base, "ref", None),
            "repo": {"full_name": getattr(base_repo, "full_name", None)} if base_repo else None,
        },
    })
    check_pr_mergeable(payload)
    return pr_dict


def check_commenter_write_access(
    payload: dict,
    username: Optional[str],
    author_association: Optional[str] = None,
) -> bool:
    """True if `username` has write/maintain/admin access on the repository."""
    if (author_association or "").upper() in ("OWNER", "MEMBER", "COLLABORATOR"):
        return True
    if not username:
        return False
    try:
        repo, _ = _get_repo_and_pr(payload)
        if not repo:
            return False
        perm = (repo.get_collaborator_permission(username) or "").lower()
        return perm in ("admin", "maintain", "write")
    except Exception as e:
        logger.warning("Could not verify collaborator permission for %s: %s", username, e)
        return False


def fetch_conflict_context(payload: dict, pr_files: Optional[List[dict]] = None) -> Optional[dict]:
    """Fetches 3-way conflict inputs (merge-base, PR head, base tip) for files touched on both sides.

    Also records `base_only_changes` so a 2-parent merge commit built via GitHub's Git Data API
    preserves every change made on the base branch since the merge-base.
    """
    repo, pr = _get_repo_and_pr(payload)
    if not repo or not pr:
        return None

    pr_dict = payload.get("pull_request") or {}
    head_info = pr_dict.get("head") or {}
    base_info = pr_dict.get("base") or {}
    head_sha = head_info.get("sha") or getattr(getattr(pr, "head", None), "sha", None)
    head_ref = head_info.get("ref") or getattr(getattr(pr, "head", None), "ref", None)
    base_ref = base_info.get("ref") or getattr(getattr(pr, "base", None), "ref", None) or getattr(repo, "default_branch", "main")
    base_sha = base_info.get("sha") or getattr(getattr(pr, "base", None), "sha", None)

    # Prefer the live tip of the base branch (webhook base.sha can lag behind new commits on base)
    try:
        branch_obj = repo.get_branch(base_ref)
        if getattr(getattr(branch_obj, "commit", None), "sha", None):
            base_sha = branch_obj.commit.sha
    except Exception as e:
        logger.warning("Could not fetch live tip of base branch %s; using PR base SHA: %s", base_ref, e)

    if not head_sha or not base_sha:
        return None

    repo_full = (payload.get("repository") or {}).get("full_name") or getattr(repo, "full_name", "")
    head_repo_full = (
        (head_info.get("repo") or {}).get("full_name")
        or getattr(getattr(getattr(pr, "head", None), "repo", None), "full_name", None)
        or repo_full
    )
    is_fork = bool(head_repo_full and repo_full and head_repo_full.lower() != repo_full.lower())

    try:
        cmp_base_head = repo.compare(base_sha, head_sha)
    except Exception as e:
        logger.warning("Could not compare %s...%s for conflict context: %s", base_sha[:7], head_sha[:7], e)
        return None

    mb_commit = getattr(cmp_base_head, "merge_base_commit", None)
    merge_base_sha = getattr(mb_commit, "sha", None)
    if not merge_base_sha or merge_base_sha == base_sha:
        # Base branch has not moved ahead of the PR's merge-base: no branch divergence conflict
        return {
            "base_ref": base_ref,
            "head_ref": head_ref,
            "base_sha": base_sha,
            "head_sha": head_sha,
            "merge_base_sha": merge_base_sha or base_sha,
            "is_fork": is_fork,
            "base_compare_truncated": False,
            "base_only_changes": [],
            "candidates": [],
        }

    # Files changed on base branch since merge-base
    base_files: Dict[str, dict] = {}
    base_truncated = False
    try:
        cmp_mb_base = repo.compare(merge_base_sha, base_sha)
        raw_base_files = list(getattr(cmp_mb_base, "files", None) or ())
        if len(raw_base_files) >= MAX_COMPARE_FILES:
            base_truncated = True
        for f in raw_base_files:
            base_files[f.filename] = {
                "filename": f.filename,
                "status": getattr(f, "status", "modified"),
                "previous_filename": getattr(f, "previous_filename", None),
            }
    except Exception as e:
        logger.warning("Could not compare merge-base %s...%s: %s", merge_base_sha[:7], base_sha[:7], e)
        return None

    # Files changed on PR head since merge-base (use `pr_files` as content cache, compare API for complete file list)
    head_files: Dict[str, dict] = {}
    cached_head_content: Dict[str, Optional[str]] = {
        pf["filename"]: pf["content"]
        for pf in (pr_files or ())
        if pf.get("filename") and pf.get("content") is not None
    }
    try:
        cmp_mb_head = repo.compare(merge_base_sha, head_sha)
        for f in (getattr(cmp_mb_head, "files", None) or ()):
            head_files[f.filename] = {
                "filename": f.filename,
                "status": getattr(f, "status", "modified"),
                "previous_filename": getattr(f, "previous_filename", None),
            }
    except Exception as e:
        if pr_files:
            for pf in pr_files:
                fn = pf.get("filename")
                if fn:
                    head_files[fn] = {"filename": fn, "status": pf.get("status", "modified")}
        else:
            logger.warning("Could not compare merge-base %s...%s: %s", merge_base_sha[:7], head_sha[:7], e)
            return None

    # Candidate conflicting files: touched on BOTH base and head
    head_touched = set(head_files.keys()) | {
        v["previous_filename"] for v in head_files.values() if v.get("previous_filename")
    }
    base_touched = set(base_files.keys()) | {
        v["previous_filename"] for v in base_files.values() if v.get("previous_filename")
    }
    all_overlap = head_touched & base_touched
    skipped_overlap = sorted(p for p in all_overlap if _should_skip(p))
    reviewable_overlap = sorted(p for p in all_overlap if not _should_skip(p))
    truncated_overlap = len(reviewable_overlap) > MAX_CONFLICT_FILES
    overlap = reviewable_overlap[:MAX_CONFLICT_FILES]

    base_only_changes = [
        info for fn, info in base_files.items()
        if fn not in all_overlap and info.get("previous_filename") not in all_overlap
    ]

    if not overlap:
        return {
            "base_ref": base_ref,
            "head_ref": head_ref,
            "base_sha": base_sha,
            "head_sha": head_sha,
            "merge_base_sha": merge_base_sha,
            "is_fork": is_fork,
            "base_compare_truncated": base_truncated,
            "skipped_overlap": skipped_overlap,
            "truncated_overlap": truncated_overlap,
            "base_only_changes": base_only_changes,
            "candidates": [],
        }

    # Fetch ancestor, missing head, and base blobs concurrently
    ancestor_paths = [p for p in overlap if (base_files.get(p, {}).get("status") != "added" or head_files.get(p, {}).get("status") != "added")]
    ours_paths = [p for p in overlap if p not in cached_head_content and head_files.get(p, {}).get("status") != "removed"]
    theirs_paths = [p for p in overlap if base_files.get(p, {}).get("status") != "removed"]

    ancestor_map = _read_many(repo, ancestor_paths, merge_base_sha)
    ours_map = dict(cached_head_content)
    ours_map.update(_read_many(repo, ours_paths, head_sha))
    theirs_map = _read_many(repo, theirs_paths, base_sha)

    candidates = [
        {
            "filename": p,
            "ancestor": ancestor_map.get(p),
            "ours": None if head_files.get(p, {}).get("status") == "removed" else ours_map.get(p),
            "theirs": None if base_files.get(p, {}).get("status") == "removed" else theirs_map.get(p),
        }
        for p in overlap
    ]
    return {
        "base_ref": base_ref,
        "head_ref": head_ref,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "merge_base_sha": merge_base_sha,
        "is_fork": is_fork,
        "base_compare_truncated": base_truncated,
        "skipped_overlap": skipped_overlap,
        "truncated_overlap": truncated_overlap,
        "base_only_changes": base_only_changes,
        "candidates": candidates,
    }


def _create_or_update_helper_pr(
    repo,
    helper_branch: str,
    head_ref: str,
    new_commit_sha: str,
    pr_number: int,
    base_ref: str,
    resolved_paths: List[str],
    fallback_reason: Optional[str] = None,
) -> dict:
    ref_name = f"heads/{helper_branch}"
    try:
        ref = repo.get_git_ref(ref_name)
        ref.edit(new_commit_sha, force=True)
    except GithubException as e:
        if e.status != 404:
            raise
        repo.create_git_ref(ref=f"refs/{ref_name}", sha=new_commit_sha)

    # Reuse an existing open resolution PR if one exists, else open a new one targeting `head_ref`
    repo_owner = repo.full_name.split("/", 1)[0] if "/" in getattr(repo, "full_name", "") else ""
    existing_url = None
    try:
        pulls = list(repo.get_pulls(state="open", head=f"{repo_owner}:{helper_branch}", base=head_ref))
        if pulls:
            existing_url = getattr(pulls[0], "html_url", None)
    except Exception:
        existing_url = None

    if not existing_url:
        file_list = "\n".join(f"- `{p}`" for p in resolved_paths)
        body = (
            f"Automated merge conflict resolution for PR #{pr_number} against `{base_ref}`.\n\n"
            f"### Resolved files\n{file_list}\n\n"
            f"Merge this PR into `{head_ref}` to update PR #{pr_number}."
        )
        new_pr = repo.create_pull(
            title=f"Resolve merge conflicts for PR #{pr_number} ({base_ref} -> {head_ref})",
            body=body,
            head=helper_branch,
            base=head_ref,
        )
        existing_url = getattr(new_pr, "html_url", None)

    result = {
        "status": "pr_created",
        "commit_sha": new_commit_sha,
        "branch": helper_branch,
        "resolution_pr_url": existing_url,
    }
    if fallback_reason:
        result["fallback_reason"] = fallback_reason
    return result


def commit_conflict_resolution(
    payload: dict,
    conflict_context: Optional[dict],
    resolved_files: Dict[str, str],
    clean_merged_files: Optional[Dict[str, Optional[str]]] = None,
    target: str = "helper",
    pr_number: Optional[int] = None,
    is_merge_commit: bool = True,
) -> dict:
    """Commits conflict resolutions via GitHub's Git Data API (2-parent merge commit or 1-parent fix).

    - `target='pr'`: updates `heads/{head_ref}` directly (with optimistic head SHA check).
      Automatically falls back to a helper branch PR on branch-protection errors.
    - `target='helper'`: creates/updates branch `pr-agent/resolve-pr-{pr_number}` and opens a PR
      targeting `head_ref`.
    """
    repo, pr = _get_repo_and_pr(payload)
    if not repo or not pr:
        return {"status": "error", "message": "Could not access repository on GitHub."}

    ctx = conflict_context or {}
    pr_dict = payload.get("pull_request") or {}
    pr_num = pr_number or pr_dict.get("number") or getattr(pr, "number", 0)
    head_sha = ctx.get("head_sha") or (pr_dict.get("head") or {}).get("sha")
    head_ref = ctx.get("head_ref") or (pr_dict.get("head") or {}).get("ref")
    base_sha = ctx.get("base_sha") or (pr_dict.get("base") or {}).get("sha")
    base_ref = ctx.get("base_ref") or (pr_dict.get("base") or {}).get("ref") or "main"
    is_fork = bool(ctx.get("is_fork"))

    if not head_sha or not head_ref:
        return {"status": "error", "message": "Missing PR head branch or commit SHA."}
    if is_merge_commit and ctx.get("base_compare_truncated"):
        return {
            "status": "blocked",
            "message": "Base branch has >= 300 changed files since merge-base; refusing to synthesize a partial merge commit.",
        }
    if is_merge_commit and ctx.get("skipped_overlap"):
        skipped_list = ", ".join(f"`{p}`" for p in ctx["skipped_overlap"][:5])
        return {
            "status": "blocked",
            "message": f"Conflicting binary/lockfile(s) also changed on both branches ({skipped_list}); manual merge is required.",
        }
    if is_merge_commit and ctx.get("truncated_overlap"):
        return {
            "status": "blocked",
            "message": f"More than {MAX_CONFLICT_FILES} overlapping files changed on both branches; manual merge is required.",
        }
    if is_fork:
        return {
            "status": "blocked",
            "message": "This PR originates from a fork repository; push access to fork branches is unavailable. Use the suggested resolutions below manually.",
        }

    head_commit = repo.get_git_commit(head_sha)
    tree_elements: List[InputGitTreeElement] = []
    written_paths = set()

    if is_merge_commit and base_sha:
        base_only = ctx.get("base_only_changes") or []
        base_tree_map: Dict[str, Tuple[str, str]] = {}
        if base_only:
            base_tree = repo.get_git_tree(base_sha, recursive=True)
            for entry in getattr(base_tree, "tree", None) or ():
                if getattr(entry, "type", None) == "blob":
                    base_tree_map[entry.path] = (entry.sha, getattr(entry, "mode", "100644") or "100644")
        for change in base_only:
            fn = change["filename"]
            status = change.get("status")
            prev = change.get("previous_filename")
            if status == "removed":
                tree_elements.append(InputGitTreeElement(path=fn, mode="100644", type="blob", sha=None))
                written_paths.add(fn)
            else:
                if status == "renamed" and prev and prev not in written_paths:
                    tree_elements.append(InputGitTreeElement(path=prev, mode="100644", type="blob", sha=None))
                    written_paths.add(prev)
                if fn in base_tree_map:
                    blob_sha, mode = base_tree_map[fn]
                    tree_elements.append(InputGitTreeElement(path=fn, mode=mode, type="blob", sha=blob_sha))
                    written_paths.add(fn)

        for fn, content in (clean_merged_files or {}).items():
            if content is None:
                tree_elements.append(InputGitTreeElement(path=fn, mode="100644", type="blob", sha=None))
            else:
                tree_elements.append(InputGitTreeElement(path=fn, mode="100644", type="blob", content=content))
            written_paths.add(fn)

    for fn, content in resolved_files.items():
        tree_elements.append(InputGitTreeElement(path=fn, mode="100644", type="blob", content=content))
        written_paths.add(fn)

    if not tree_elements:
        return {"status": "error", "message": "No file changes were generated to commit."}

    new_tree = repo.create_git_tree(tree_elements, base_tree=head_commit.tree)
    parents = [head_commit]
    if is_merge_commit and base_sha:
        base_commit = repo.get_git_commit(base_sha)
        parents.append(base_commit)
        commit_msg = f"Merge branch '{base_ref}' into {head_ref} (conflicts resolved by PR Agent)"
    else:
        commit_msg = f"Resolve committed merge conflict markers in PR #{pr_num} (PR Agent)"

    new_commit = repo.create_git_commit(message=commit_msg, tree=new_tree, parents=parents)
    helper_branch = f"pr-agent/resolve-pr-{pr_num}"
    resolved_paths = sorted(resolved_files.keys())

    if target == "pr":
        try:
            ref = repo.get_git_ref(f"heads/{head_ref}")
            current_sha = getattr(getattr(ref, "object", None), "sha", None)
            if current_sha and current_sha != head_sha:
                return {
                    "status": "error",
                    "message": f"Branch `{head_ref}` moved on ({head_sha[:7]} -> {current_sha[:7]}); please re-run `/pragent resolve`.",
                }
            ref.edit(new_commit.sha)
            return {"status": "committed", "commit_sha": new_commit.sha, "branch": head_ref}
        except GithubException as e:
            if e.status in (403, 422):
                logger.warning("Direct push to %s rejected (%s); falling back to helper PR.", head_ref, e.status)
                return _create_or_update_helper_pr(
                    repo, helper_branch, head_ref, new_commit.sha, pr_num, base_ref, resolved_paths,
                    fallback_reason=f"Direct push to `{head_ref}` was blocked (HTTP {e.status}); opened a helper resolution PR instead.",
                )
            raise

    return _create_or_update_helper_pr(
        repo, helper_branch, head_ref, new_commit.sha, pr_num, base_ref, resolved_paths,
    )


# --------------------------------------------------------------------------- pull request merging
VALID_MERGE_METHODS = ("merge", "squash", "rebase")


def merge_pull_request(
    payload: dict,
    merge_method: str = "merge",
    expected_head_sha: Optional[str] = None,
    commit_title: Optional[str] = None,
    commit_message: Optional[str] = None,
    allow_failed_check: bool = False,
) -> dict:
    """Safely merges an open pull request on GitHub via the installed GitHub App.

    Guards against:
      - Already-merged, closed, or draft pull requests.
      - Head SHA drift (`expected_head_sha` mismatch both pre-flight and pinned atomically on GitHub).
      - Live merge conflicts (`check_pr_mergeable` + `has_merge_conflict`).
      - Failing `PR Agent Review` Check Run on the head commit (unless `allow_failed_check=True`).
      - GitHub API rejections (403 permissions/branch protection, 405 not mergeable, 409 conflict, 422 invalid).
    """
    from app.findings import has_merge_conflict

    method = (merge_method or "merge").strip().lower()
    if method not in VALID_MERGE_METHODS:
        return {
            "status": "error",
            "code": "merge_invalid_422",
            "message": f"Unsupported merge method '{method}'.",
        }

    with github_review_session():
        try:
            pr_dict = fetch_pull_request_payload(payload)
            repo, pr = _get_repo_and_pr(payload)
        except GithubException as e:
            logger.warning("Could not load PR #%s for merge (HTTP %s): %s",
                           (payload.get("pull_request") or {}).get("number"), e.status, e.data)
            code = "merge_forbidden" if e.status == 403 else "merge_failed"
            gh_msg = e.data.get("message") if isinstance(e.data, dict) else str(e)
            return {"status": "error", "code": code, "http_status": e.status, "message": gh_msg or f"GitHub HTTP {e.status}"}
        except Exception as e:
            logger.exception("Error loading PR #%s for merge: %s",
                             (payload.get("pull_request") or {}).get("number"), e)
            return {"status": "error", "code": "merge_failed", "message": f"{type(e).__name__}: {str(e)[:200]}"}

        if not repo or not pr:
            return {"status": "error", "code": "merge_failed", "message": "Could not access repository or pull request on GitHub."}

        if pr_dict.get("merged") is True:
            return {"status": "already_merged", "code": "already_merged", "message": "Pull request is already merged."}

        if (pr_dict.get("state") or "").lower() != "open":
            return {"status": "closed", "code": "closed", "message": "Pull request is closed and cannot be merged."}

        if pr_dict.get("draft") is True:
            return {"status": "draft", "code": "draft", "message": "Pull request is a draft and cannot be merged."}

        live_head_sha = ((pr_dict.get("head") or {}).get("sha") or "").strip()
        clean_expected = (expected_head_sha or "").strip()
        if clean_expected and live_head_sha and live_head_sha != clean_expected:
            return {
                "status": "head_mismatch",
                "code": "head_mismatch",
                "live_sha": live_head_sha,
                "message": f"PR head moved on ({clean_expected[:7]} -> {live_head_sha[:7]}).",
            }

        if has_merge_conflict(pr_dict):
            base_ref = (pr_dict.get("base") or {}).get("ref") or "base"
            return {
                "status": "conflict",
                "code": "conflict",
                "message": f"Pull request has merge conflicts with `{base_ref}`.",
            }

        if not allow_failed_check and live_head_sha:
            try:
                commit_obj = repo.get_commit(live_head_sha)
                runs = list(commit_obj.get_check_runs(check_name="PR Agent Review", filter="latest"))
                if runs:
                    latest_run = max(runs, key=lambda r: getattr(r, "id", 0) or 0)
                    conclusion = str(getattr(latest_run, "conclusion", None) or "").strip().lower()
                    if conclusion in ("failure", "timed_out", "action_required"):
                        return {
                            "status": "check_failed",
                            "code": "check_failed",
                            "message": f"PR Agent Check Run concluded with '{conclusion}' on {live_head_sha[:7]}.",
                        }
            except Exception as e:
                logger.warning("Skipping live Check Run lookup before merge on %s@%s: %s",
                               getattr(repo, "full_name", ""), live_head_sha[:7], e)

        merge_kwargs: Dict[str, str] = {"merge_method": method}
        sha_to_pin = clean_expected or live_head_sha
        if sha_to_pin:
            merge_kwargs["sha"] = sha_to_pin
        if method != "rebase":
            if commit_title and commit_title.strip():
                merge_kwargs["commit_title"] = commit_title.strip()[:255]
            if commit_message and commit_message.strip():
                merge_kwargs["commit_message"] = commit_message.strip()[:4000]

        try:
            result = pr.merge(**merge_kwargs)
        except GithubException as e:
            logger.warning(
                "GitHub rejected merge of PR #%s on %s (HTTP %s): %s",
                getattr(pr, "number", pr_dict.get("number")),
                getattr(repo, "full_name", ""),
                e.status,
                e.data,
            )
            if e.status == 403:
                code = "merge_forbidden"
            elif e.status == 405:
                code = "merge_not_allowed"
            elif e.status == 409:
                code = "merge_conflict_409"
            elif e.status == 422:
                code = "merge_invalid_422"
            else:
                code = "merge_failed"
            gh_msg = e.data.get("message") if isinstance(e.data, dict) else str(e)
            return {"status": "error", "code": code, "http_status": e.status, "message": gh_msg or f"GitHub HTTP {e.status}"}
        except Exception as e:
            logger.exception("Unexpected error merging PR #%s: %s", pr_dict.get("number"), e)
            return {"status": "error", "code": "merge_failed", "message": f"{type(e).__name__}: {str(e)[:200]}"}

        if getattr(result, "merged", False) is True:
            merge_sha = getattr(result, "sha", None) or ""
            logger.info(
                "Merged PR #%s on %s via %s (merge_sha=%s).",
                getattr(pr, "number", pr_dict.get("number")),
                getattr(repo, "full_name", ""),
                method,
                merge_sha[:7],
            )
            return {
                "status": "merged",
                "merge_sha": merge_sha,
                "merge_method": method,
                "message": getattr(result, "message", None) or "Pull Request successfully merged",
            }
        return {
            "status": "error",
            "code": "merge_not_allowed",
            "message": getattr(result, "message", None) or "Pull request could not be merged.",
        }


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


_SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
_ANNOTATION_LEVEL = {
    "critical": "failure",
    "high": "failure",
    "medium": "warning",
    "low": "notice",
    "info": "notice",
}
MAX_CHECK_ANNOTATIONS = 50


def check_runs_enabled() -> bool:
    return os.getenv("ENABLE_CHECK_RUNS", "true").lower() in ("1", "true", "yes")


def check_run_conclusion(
    findings: List[dict],
    fail_on: str = "high",
    skipped: bool = False,
) -> Tuple[str, str]:
    """Returns `(conclusion, title)` for a GitHub Check Run based on blocking severity threshold."""
    if skipped:
        return "neutral", "Review skipped (merge conflict)"
    threshold_key = (fail_on or "high").strip().lower()
    if threshold_key != "none" and threshold_key in _SEV_ORDER:
        limit = _SEV_ORDER[threshold_key]
        blocking = [f for f in findings if _SEV_ORDER.get(f.get("severity") or "info", 9) <= limit]
        if blocking:
            return (
                "failure",
                f"{len(blocking)} blocking issue(s) at severity >= {threshold_key}",
            )
    if findings:
        return "success", f"Passed with {len(findings)} non-blocking finding(s)"
    return "success", "No issues found"


def post_check_run(
    payload: dict,
    findings: List[dict],
    summary: str,
    fail_on: str = "high",
    skipped: bool = False,
) -> Optional[str]:
    """Creates a GitHub Check Run gating on `fail_on` (default: critical/high).

    Returns the conclusion (`success` | `failure` | `neutral`), or `None` if disabled, missing a
    head SHA, or if the GitHub App lacks `Checks: write` permission (never fails the review).
    """
    if not check_runs_enabled():
        return None
    head_sha = (payload.get("pull_request") or {}).get("head", {}).get("sha")
    if not head_sha:
        return None
    conclusion, title = check_run_conclusion(findings, fail_on=fail_on, skipped=skipped)
    annotations = []
    for f in findings:
        line = f.get("inline_line") or f.get("line")
        path = f.get("file")
        if not path or not line:
            continue
        annotations.append({
            "path": path,
            "start_line": int(line),
            "end_line": int(line),
            "annotation_level": _ANNOTATION_LEVEL.get(f.get("severity") or "info", "notice"),
            "title": f"{(f.get('severity') or 'info').upper()} · {f.get('category') or 'general'}"[:255],
            "message": (f.get("message") or "")[:4000],
        })
        if len(annotations) >= MAX_CHECK_ANNOTATIONS:
            break
    try:
        repo, _ = _get_repo_and_pr(payload)
        if not repo:
            return None
        repo.create_check_run(
            name="PR Agent Review",
            head_sha=head_sha,
            status="completed",
            conclusion=conclusion,
            output={
                "title": title[:255],
                "summary": (summary or title)[:65000],
                "annotations": annotations,
            },
        )
        logger.info("Created Check Run on %s@%s: %s (%s).", repo.full_name, head_sha[:7], conclusion, title)
        return conclusion
    except GithubException as e:
        logger.warning("Check Run skipped (%s; ensure Checks: write permission is granted): %s", e.status, e.data)
        return None


