import shutil
import subprocess
import sys

TIMEOUT = 180


def _run(cmd: list, cwd: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, cwd=cwd, capture_output=True, text=True, check=False, timeout=TIMEOUT
    )


def run_ruff(directory_path: str) -> str:
    """Runs Ruff linter on the given directory and returns the output."""
    try:
        result = _run(
            [sys.executable, "-m", "ruff", "check", "--output-format=concise", "--no-cache", "."],
            directory_path,
        )
        out = (result.stdout or "").strip()
        if not out and result.returncode not in (0, 1):
            return f"Error running ruff: {(result.stderr or '').strip()}"
        return out if out else "No Ruff issues found."
    except Exception as e:
        return f"Error running ruff: {str(e)}"


def run_semgrep(directory_path: str) -> str:
    """Runs Semgrep on the given directory and returns the output."""
    try:
        exe = shutil.which("semgrep")
        if not exe:
            return "Semgrep not available in this environment (skipped)."
        result = _run([exe, "scan", "--config=auto", "--quiet", "."], directory_path)
        out = (result.stdout or "").strip()
        if not out and result.returncode not in (0, 1):
            return f"Semgrep failed: {(result.stderr or '').strip()[:500]}"
        return out if out else "No Semgrep issues found."
    except Exception as e:
        return f"Error running semgrep: {str(e)}"
