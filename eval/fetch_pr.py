"""Download a real pull request into the evaluation dataset.

    python -m eval.fetch_pr owner/repo#123 --id flask_1234 --language python --kind bugfix [--related]

Uses the GitHub REST API via PyGithub. Public repos work without a token (low rate limit); set
GITHUB_TOKEN (any personal access token) for more headroom or private repos you have access to.
The PR is written to eval/dataset/prs/<id>.json in the same file shape the production pipeline uses.
Afterwards add its labelled issues to eval/dataset/ground_truth.csv and run `python -m eval.run_eval validate`.
"""
import argparse
import json
import os
import re

from dotenv import load_dotenv
from github import Auth, Github

load_dotenv()

from app.agents.context import resolve_related  # noqa: E402
from app.github_integration import MAX_FILE_BYTES, MAX_FILES, MAX_RELATED_FILES, _should_skip  # noqa: E402
from eval.dataset import PRS_DIR  # noqa: E402


def _read(repo, path, ref):
    try:
        blob = repo.get_contents(path, ref=ref)
        if not isinstance(blob, list) and blob.size <= MAX_FILE_BYTES:
            return blob.decoded_content.decode("utf-8")
    except Exception:
        pass
    return None


def fetch(spec: str, pr_id: str, language: str, kind: str, related: bool) -> dict:
    m = re.fullmatch(r"([\w.-]+/[\w.-]+)#(\d+)", spec)
    if not m:
        raise SystemExit("PR must look like owner/repo#123")
    token = os.getenv("GITHUB_TOKEN")
    gh = Github(auth=Auth.Token(token)) if token else Github()
    repo = gh.get_repo(m.group(1))
    pr = repo.get_pull(int(m.group(2)))
    head = pr.head.sha

    files = []
    for f in list(pr.get_files())[:MAX_FILES]:
        if _should_skip(f.filename):
            continue
        files.append({
            "filename": f.filename, "status": f.status, "patch": f.patch,
            "content": None if f.status == "removed" else _read(repo, f.filename, head),
        })

    related_context = ""
    if related:
        tree = {e.path for e in repo.get_git_tree(head, recursive=True).tree if e.type == "blob"}
        changed = {f["filename"] for f in files}
        paths = []
        for f in files:
            if f["content"]:
                for p in resolve_related(f["filename"], f["content"], tree):
                    if p not in changed and p not in paths and not _should_skip(p):
                        paths.append(p)
        blocks = []
        for p in paths[:MAX_RELATED_FILES]:
            content = _read(repo, p, head)
            if content:
                numbered = "\n".join(f"{i}: {ln}" for i, ln in enumerate(content.splitlines(), 1))
                blocks.append(f"### Related file: {p}\n```\n{numbered}\n```")
        related_context = "\n\n".join(blocks)

    return {
        "id": pr_id, "language": language, "kind": kind, "title": pr.title,
        "source": pr.html_url, "head_sha": head, "files": files, "related_context": related_context,
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("pr", help="owner/repo#number")
    p.add_argument("--id", required=True, help="dataset id, e.g. flask_1234")
    p.add_argument("--language", required=True, choices=["python", "javascript"])
    p.add_argument("--kind", default="feature", choices=["bugfix", "feature", "refactor", "security"])
    p.add_argument("--related", action="store_true", help="also store imported files as surrounding context")
    args = p.parse_args()
    data = fetch(args.pr, args.id, args.language, args.kind, args.related)
    PRS_DIR.mkdir(parents=True, exist_ok=True)
    out = PRS_DIR / f"{args.id}.json"
    out.write_text(json.dumps(data, indent=1), encoding="utf-8")
    changed = sum(1 for f in data["files"] for ln in (f["patch"] or "").splitlines() if ln[:1] in "+-" and not ln.startswith(("+++", "---")))
    print(f"Saved {out} ({len(data['files'])} files, {changed} changed lines). Now label its issues in ground_truth.csv.")


if __name__ == "__main__":
    main()
