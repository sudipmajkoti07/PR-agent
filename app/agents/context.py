"""Resolves files related to a changed file (its local imports) so agents get surrounding context."""
import ast
import posixpath
import re
from typing import Iterable, List, Set

_JS_IMPORT = re.compile(
    r"""(?:from\s+|require\(\s*|import\(\s*|import\s+)['"](\.{1,2}/[^'"]+|\.{1,2})['"]"""
)
_JS_EXTS = ["", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", "/index.js", "/index.ts"]

_PHP_INCLUDE = re.compile(
    r"""\b(?:require|require_once|include|include_once)\s*(?:\(\s*)?(?:__DIR__\s*\.\s*)?['"]([^'"]+\.php)['"]"""
)
_PHP_USE = re.compile(r"^\s*use\s+([A-Za-z_][A-Za-z0-9_]*(?:\\[A-Za-z_][A-Za-z0-9_]*)+)\s*;", re.MULTILINE)

MANIFEST_NAMES = (
    "composer.json",
    "requirements.txt",
    "pyproject.toml",
    "Pipfile",
    "package.json",
    "go.mod",
    "Cargo.toml",
)



def _python_candidates(filename: str, content: str) -> Iterable[tuple]:
    """Yields (relative_path, exact) candidates. exact=False means suffix-match in the repo."""
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return
    base_dir = posixpath.dirname(filename)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                p = alias.name.replace(".", "/")
                yield (p + ".py", False)
                yield (p + "/__init__.py", False)
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").replace(".", "/")
            names = [a.name for a in node.names]
            if node.level:
                d = base_dir
                for _ in range(node.level - 1):
                    d = posixpath.dirname(d)
                root = posixpath.join(d, mod) if mod else d
                exact = True
            else:
                root, exact = mod, False
            if root:
                yield (root + ".py", exact)
                yield (root + "/__init__.py", exact)
            for n in names:
                if root:
                    yield (f"{root}/{n}.py", exact)


def _js_candidates(filename: str, content: str) -> Iterable[tuple]:
    base_dir = posixpath.dirname(filename)
    for spec in _JS_IMPORT.findall(content):
        target = posixpath.normpath(posixpath.join(base_dir, spec))
        for ext in _JS_EXTS:
            yield (target + ext, True)


def _php_candidates(filename: str, content: str) -> Iterable[tuple]:
    base_dir = posixpath.dirname(filename)
    for inc in _PHP_INCLUDE.findall(content):
        inc = inc.lstrip("/")
        if base_dir:
            yield (posixpath.normpath(posixpath.join(base_dir, inc)), True)
        yield (posixpath.normpath(inc), False)
    for ns in _PHP_USE.findall(content):
        rel = ns.replace("\\", "/") + ".php"
        yield (rel, False)
        parts = ns.split("\\")
        if len(parts) > 1:
            yield ("/".join(parts[1:]) + ".php", False)


def resolve_related(filename: str, content: str, tree_paths: Set[str]) -> Set[str]:
    """Returns repo paths (from tree_paths) that the given file imports."""
    if not content:
        return set()
    if filename.endswith(".py"):
        cands = list(_python_candidates(filename, content))
    elif filename.endswith((".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx")):
        cands = list(_js_candidates(filename, content))
    elif filename.endswith(".php"):
        cands = list(_php_candidates(filename, content))
    else:
        return set()

    found: Set[str] = set()
    for path, exact in cands:
        if path in tree_paths:
            found.add(path)
        elif not exact:
            suffix = "/" + path
            for tp in tree_paths:
                if tp == path or tp.endswith(suffix):
                    found.add(tp)
                    break
    found.discard(filename)
    return found


def resolve_repo_manifests(filenames: Iterable[str], tree_paths: Set[str]) -> List[str]:
    """Finds dependency manifest files in `tree_paths` relevant to the changed files."""
    changed_set = set(filenames)
    manifests: List[str] = []
    # 1. Root-level manifests first
    for m in MANIFEST_NAMES:
        if m in tree_paths and m not in changed_set and m not in manifests:
            manifests.append(m)
    # 2. Ancestor-directory manifests of changed files (for monorepos)
    for fn in filenames:
        d = posixpath.dirname(fn)
        while d:
            for m in MANIFEST_NAMES:
                cand = f"{d}/{m}"
                if cand in tree_paths and cand not in changed_set and cand not in manifests:
                    manifests.append(cand)
            d = posixpath.dirname(d)
    return manifests
