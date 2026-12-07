import json
import os
import shutil
import subprocess
import sys

from app.agents.dep_audit import run_dep_audit

TIMEOUT = 180
# Semgrep refuses `--config=auto` when metrics are off, so an explicit registry ruleset is required.
SEMGREP_CONFIG = os.getenv("SEMGREP_CONFIG", "p/default")

_ESLINT_RULES = """{
      "no-unused-vars": "warn", "eqeqeq": "warn", "no-eval": "error",
      "no-implied-eval": "error", "no-var": "warn", "prefer-const": "warn",
      "no-redeclare": "error", "no-unreachable": "error", "no-dupe-keys": "error",
      "no-empty": "warn", "no-self-assign": "error", "no-cond-assign": "error",
      "no-fallthrough": "warn", "no-shadow-restricted-names": "error",
      "no-throw-literal": "warn", "no-useless-catch": "warn", "no-prototype-builtins": "warn"
    }"""

ESLINT_CONFIG = f"""const rules = {_ESLINT_RULES};
const configs = [
  {{ ignores: ["eslint.config.mjs"] }},
  {{
    files: ["**/*.js", "**/*.jsx", "**/*.mjs", "**/*.cjs"],
    languageOptions: {{
      ecmaVersion: "latest",
      sourceType: "module",
      parserOptions: {{ ecmaFeatures: {{ jsx: true }} }}
    }},
    rules
  }}
];
try {{
  const tsMod = await import("@typescript-eslint/parser");
  const tsParser = tsMod.parseForESLint ? tsMod : tsMod.default;
  configs.push({{
    files: ["**/*.ts", "**/*.tsx"],
    languageOptions: {{
      parser: tsParser,
      ecmaVersion: "latest",
      sourceType: "module",
      parserOptions: {{ ecmaFeatures: {{ jsx: true }} }}
    }},
    rules
  }});
}} catch {{
  // Without @typescript-eslint/parser, Espree fails on TypeScript syntax.
  configs.push({{ ignores: ["**/*.ts", "**/*.tsx"] }});
}}
export default configs;
"""

JS_ONLY_EXTENSIONS = (".js", ".jsx", ".mjs", ".cjs")
TS_EXTENSIONS = (".ts", ".tsx")
JS_EXTENSIONS = JS_ONLY_EXTENSIONS + TS_EXTENSIONS


def _has_ts_eslint_parser(directory_path: str) -> bool:
    """True when Node can import `@typescript-eslint/parser` from the scan environment."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        return False
    try:
        res = subprocess.run(
            [node, "--input-type=module", "-e", "await import('@typescript-eslint/parser')"],
            cwd=directory_path, capture_output=True, text=True, check=False, timeout=10,
        )
        return res.returncode == 0
    except Exception:
        return False


def _run(cmd: list, cwd: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    return subprocess.run(
        cmd, cwd=cwd, capture_output=True, text=True, check=False,
        timeout=TIMEOUT, env=env, encoding="utf-8", errors="replace",
    )


def has_files(directory_path: str, extensions: tuple) -> bool:
    for root, _, names in os.walk(directory_path):
        if any(n.endswith(extensions) for n in names):
            return True
    return False


def run_ruff(directory_path: str) -> str:
    """Runs Ruff linter (Python) on the given directory and returns the output."""
    try:
        if not has_files(directory_path, (".py",)):
            return "No Python files to check."
        result = _run(
            [
                sys.executable, "-m", "ruff", "check",
                "--output-format=concise", "--no-cache",
                "--extend-select=B,PLE", "--ignore=I001", ".",
            ],
            directory_path,
        )
        out = (result.stdout or "").strip().replace("\\", "/")
        if not out and result.returncode not in (0, 1):
            return f"Error running ruff: {(result.stderr or '').strip()[:500]}"
        return out if out else "No Ruff issues found."
    except Exception as e:
        return f"Error running ruff: {str(e)}"


def run_eslint(directory_path: str) -> str:
    """Runs ESLint (JavaScript, plus TypeScript when @typescript-eslint/parser is installed)."""
    try:
        has_js = has_files(directory_path, JS_ONLY_EXTENSIONS)
        has_ts = has_files(directory_path, TS_EXTENSIONS)
        if not has_js and not has_ts:
            return "No JavaScript files to check."
        eslint_bin = shutil.which("eslint") or shutil.which("eslint.cmd")
        npx = shutil.which("npx") or shutil.which("npx.cmd")
        if not eslint_bin and not npx:
            return "ESLint not available (Node/npx not installed) - skipped."
        if has_ts and not has_js and not _has_ts_eslint_parser(directory_path):
            return "ESLint TypeScript parser not available (@typescript-eslint/parser not installed) - skipped."
        with open(os.path.join(directory_path, "eslint.config.mjs"), "w", encoding="utf-8") as f:
            f.write(ESLINT_CONFIG)
        cmd = (
            [eslint_bin, "--no-warn-ignored", "-f", "json", "."]
            if eslint_bin
            else [npx, "--yes", "eslint@9", "--no-warn-ignored", "-f", "json", "."]
        )
        result = _run(cmd, directory_path)
        try:
            data = json.loads(result.stdout or "[]")
        except json.JSONDecodeError:
            return f"ESLint failed: {(result.stderr or result.stdout or '').strip()[:500]}"
        lines = []
        for entry in data:
            rel = os.path.relpath(entry["filePath"], directory_path).replace("\\", "/")
            for m in entry.get("messages", []):
                lines.append(f"{rel}:{m.get('line')}:{m.get('column')}: {m.get('ruleId')} {m.get('message')}")
        return "\n".join(lines) if lines else "No ESLint issues found."
    except Exception as e:
        return f"Error running eslint: {str(e)}"


def run_semgrep(directory_path: str) -> str:
    """Runs Semgrep on the given directory and returns concise output."""
    try:
        exe = shutil.which("semgrep")
        if not exe:
            return "Semgrep not available in this environment (skipped)."
        result = _run(
            [exe, "scan", f"--config={SEMGREP_CONFIG}", "--metrics=off", "--json", "--quiet", "."], directory_path,
        )
        try:
            data = json.loads(result.stdout or "{}")
        except json.JSONDecodeError:
            return f"Semgrep failed: {(result.stderr or result.stdout or '').strip()[:500]}"
        if result.returncode not in (0, 1) and not data.get("results"):
            detail = (result.stderr or "").strip() or str((data.get("errors") or ["no output"])[0])
            return f"Semgrep failed (exit {result.returncode}): {detail[:500]}"
        lines = []
        for r in data.get("results", []):
            extra = r.get("extra", {})
            path = (r.get("path") or "").replace("\\", "/")
            lines.append(
                f"{path}:{r.get('start', {}).get('line')}: "
                f"[{extra.get('severity')}] {r.get('check_id')} - {extra.get('message', '').strip()[:300]}"
            )
        if lines:
            return "\n".join(lines)
        if data.get("errors") and not data.get("results"):
            return f"Semgrep finished with errors: {str(data['errors'][0])[:300]}"
        return "No Semgrep issues found."
    except Exception as e:
        return f"Error running semgrep: {str(e)}"


TOOLS = {"ruff": run_ruff, "eslint": run_eslint, "semgrep": run_semgrep, "dep_audit": run_dep_audit}
