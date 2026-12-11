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
from github import GithubIntegration, Github, GithubException

from app.agents.context import resolve_related, resolve_repo_manifests

logger = logging.getLogger(__name__)

MAX_FILES = 100
MAX_FILE_BYTES = 200_000
MAX_RELATED_FILES = 10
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


