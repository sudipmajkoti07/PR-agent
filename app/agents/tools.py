import subprocess

def run_ruff(directory_path: str) -> str:
    """Runs Ruff linter on the given directory and returns the output."""
    try:
        result = subprocess.run(
            ["ruff", "check", directory_path],
            capture_output=True, text=True, check=False
        )
        return result.stdout if result.stdout else "No Ruff issues found."
    except Exception as e:
        return f"Error running ruff: {str(e)}"

def run_semgrep(directory_path: str) -> str:
    """Runs Semgrep on the given directory and returns the output."""
    try:
        result = subprocess.run(
            ["semgrep", "scan", "--config=auto", directory_path],
            capture_output=True, text=True, check=False
        )
        return result.stdout if result.stdout else "No Semgrep issues found."
    except Exception as e:
        return f"Error running semgrep: {str(e)}"
