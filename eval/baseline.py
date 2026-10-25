"""Single-prompt baseline: ONE LLM call, the full PR diff, a general review prompt, no tools.

This mirrors a simple AI-reviewer integration and is the comparison point for the multi-agent
system. It uses the same model, temperature and output schema (Finding) as the multi-agent run, and
the same secret redaction, so the only difference is the architecture.

Note: the baseline sees only the raw unified diff (as proposed), so it must derive new-file line
numbers from the hunk headers itself. That is a real property of the baseline and is reflected in
the line-accuracy metric.
"""
import time
from typing import List

from app.agents.orchestrator import USAGE, _get_llm
from app.schemas import AgentFindings
from app.security import redact_secrets

MAX_DIFF_CHARS = 120_000

PROMPT = (
    "You are a senior engineer reviewing a GitHub pull request.\n"
    "Review the diff below and report real, actionable problems in the changed code: bugs, "
    "security vulnerabilities, and code quality issues.\n\n"
    "Rules:\n"
    "- `file` must be the exact path shown in the diff.\n"
    "- `line` must be a line number in the NEW version of the file, derived from the @@ hunk headers.\n"
    "- `[REDACTED]` in the diff indicates a literal hardcoded secret or credential that was redacted "
    "before scanning; report hardcoded secrets in changed lines as security vulnerabilities.\n"
    "- Assign a severity: critical, high, medium, low or info.\n"
    "- Return an empty list if the code is fine.\n\n"
    "## Pull request diff\n{diff}"
)


def _full_diff(files: List[dict]) -> str:
    parts = []
    for f in files:
        patch = redact_secrets(f.get("patch"))
        if not patch:
            continue
        parts.append(f"diff --git a/{f['filename']} b/{f['filename']}\n--- {f['filename']} ({f.get('status')})\n{patch}")
    return "\n\n".join(parts)[:MAX_DIFF_CHARS]


def run_baseline(files: List[dict]) -> dict:
    """Returns {"findings": [...], "elapsed_seconds", "usage", "errors"} like the multi-agent runner."""
    started = time.time()
    USAGE.reset()
    findings, errors = [], []
    diff = _full_diff(files)
    if diff:
        try:
            llm = _get_llm().with_structured_output(AgentFindings, method="function_calling")
            result: AgentFindings = llm.invoke(PROMPT.format(diff=diff))
            for f in result.findings:
                d = f.model_dump()
                d["agent"] = "baseline"
                d["category"] = d.get("category") or "general"
                findings.append(d)
        except Exception as e:
            errors.append(f"baseline: {type(e).__name__}: {str(e)[:150]}")
    return {
        "findings": findings,
        "elapsed_seconds": round(time.time() - started, 2),
        "usage": USAGE.snapshot(),
        "errors": errors,
    }
