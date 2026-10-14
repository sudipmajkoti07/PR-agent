import os
import tempfile
from typing import TypedDict, List
from langgraph.graph import StateGraph, START, END
from langchain_openai import ChatOpenAI

from app.database import SessionLocal
from app.db_service import save_pr_code, save_static_results
from app.github_integration import fetch_pr_files
from app.agents.tools import run_ruff, run_semgrep

MAX_CONTEXT_CHARS = 60_000


# Define the state for LangGraph
class AgentState(TypedDict):
    payload: dict
    pr_data: dict
    files: List[dict]
    code_context: str
    ruff_output: str
    semgrep_output: str
    code_quality_feedback: str
    bug_logic_feedback: str
    security_feedback: str
    final_summary: str


def _get_llm() -> ChatOpenAI:
    return ChatOpenAI(
        model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        api_key=os.getenv("OPENAI_API_KEY"),
        temperature=0,
    )


def _build_code_context(files: List[dict]) -> str:
    parts = []
    for f in files:
        parts.append(f"### File: {f['filename']} ({f.get('status')})")
        if f.get("patch"):
            parts.append(f"Diff:\n```diff\n{f['patch']}\n```")
        if f.get("content"):
            parts.append(f"Full content:\n```\n{f['content']}\n```")
    return "\n\n".join(parts)[:MAX_CONTEXT_CHARS]


def _ask_llm(role: str, focus: str, state: AgentState, static_output: str) -> str:
    prompt = (
        f"You are a {role} reviewing a GitHub pull request.\n"
        f"Focus: {focus}\n\n"
        "You are given the PR code (diffs and full files) and the results of static analysis tools. "
        "Validate the static findings (drop false positives) and add issues the tools missed. "
        "Reply with a concise markdown bullet list. Reference file names and lines. "
        "If nothing is wrong, say so in one line.\n\n"
        f"## Static analysis results\n{static_output}\n\n"
        f"## PR code\n{state.get('code_context') or '(no code available)'}"
    )
    try:
        return _get_llm().invoke(prompt).content
    except Exception as e:
        print(f"[Agent] LLM error ({role}): {e}")
        return f"- LLM analysis failed: {e}"


def fetch_code_node(state: AgentState):
    print("[Agent] Fetching PR code base...")
    payload = state["payload"]
    pr_data = payload.get("pull_request", {})
    repo_name = payload.get("repository", {}).get("full_name")
    pr_number = pr_data.get("number")
    commit_sha = pr_data.get("head", {}).get("sha")

    try:
        files = fetch_pr_files(payload)
    except Exception as e:
        print(f"[Agent] Error fetching PR files: {e}")
        files = []

    # Store code base info in PostgreSQL
    if SessionLocal and files:
        db = SessionLocal()
        try:
            save_pr_code(
                db, repo_name, pr_number, commit_sha, files,
                title=pr_data.get("title"),
                author=pr_data.get("user", {}).get("login"),
                pr_url=pr_data.get("html_url"),
            )
            print(f"[Agent] Stored {len(files)} files in database.")
        except Exception as e:
            db.rollback()
            print(f"[Agent] Database error storing code: {e}")
        finally:
            db.close()

    return {"pr_data": pr_data, "files": files, "code_context": _build_code_context(files)}


def static_analysis_node(state: AgentState):
    print("[Agent] Running static analysis (ruff, semgrep)...")
    files = state.get("files", [])
    with tempfile.TemporaryDirectory() as tmp:
        for f in files:
            if f.get("content") is None:
                continue
            path = os.path.join(tmp, f["filename"])
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(f["content"])
        ruff_out = run_ruff(tmp) if files else "No files to analyze."
        semgrep_out = run_semgrep(tmp) if files else "No files to analyze."

    # Store static tool results in PostgreSQL
    payload = state["payload"]
    pr_data = payload.get("pull_request", {})
    if SessionLocal:
        db = SessionLocal()
        try:
            save_static_results(
                db,
                payload.get("repository", {}).get("full_name"),
                pr_data.get("number"),
                pr_data.get("head", {}).get("sha"),
                {"ruff": ruff_out, "semgrep": semgrep_out},
            )
        except Exception as e:
            db.rollback()
            print(f"[Agent] Database error storing static results: {e}")
        finally:
            db.close()

    return {"ruff_output": ruff_out, "semgrep_output": semgrep_out}


def code_quality_node(state: AgentState):
    print("[Agent] Analyzing Code Quality...")
    return {"code_quality_feedback": _ask_llm(
        "senior code quality reviewer",
        "style, readability, maintainability, complexity, naming, duplication",
        state, f"Ruff:\n{state.get('ruff_output')}",
    )}


def bug_logic_node(state: AgentState):
    print("[Agent] Analyzing Bugs & Logic...")
    return {"bug_logic_feedback": _ask_llm(
        "senior bug and logic reviewer",
        "bugs, logic errors, edge cases, error handling, race conditions",
        state, f"Ruff:\n{state.get('ruff_output')}\n\nSemgrep:\n{state.get('semgrep_output')}",
    )}


def security_node(state: AgentState):
    print("[Agent] Analyzing Security...")
    return {"security_feedback": _ask_llm(
        "application security reviewer",
        "vulnerabilities, injection, secrets, unsafe deserialization, auth issues, insecure dependencies",
        state, f"Semgrep:\n{state.get('semgrep_output')}",
    )}


def merge_node(state: AgentState):
    print("[Agent] Merging Feedback...")
    summary = (
        "### PR Review Summary\n\n"
        f"**Quality:**\n{state.get('code_quality_feedback')}\n\n"
        f"**Bugs/Logic:**\n{state.get('bug_logic_feedback')}\n\n"
        f"**Security:**\n{state.get('security_feedback')}\n"
    )
    return {"final_summary": summary}


# Build the LangGraph
workflow = StateGraph(AgentState)

workflow.add_node("fetch_code", fetch_code_node)
workflow.add_node("static_analysis", static_analysis_node)
workflow.add_node("code_quality", code_quality_node)
workflow.add_node("bug_logic", bug_logic_node)
workflow.add_node("security", security_node)
workflow.add_node("merge", merge_node)

# Set up flow: fetch code -> static tools -> parallel LLM agents -> merge
workflow.add_edge(START, "fetch_code")
workflow.add_edge("fetch_code", "static_analysis")

# Parallel fan-out
workflow.add_edge("static_analysis", "code_quality")
workflow.add_edge("static_analysis", "bug_logic")
workflow.add_edge("static_analysis", "security")

# Fan-in
workflow.add_edge("code_quality", "merge")
workflow.add_edge("bug_logic", "merge")
workflow.add_edge("security", "merge")
workflow.add_edge("merge", END)

app_graph = workflow.compile()


def run_pr_review(payload: dict) -> dict:
    """Entry point to trigger the LangGraph workflow with the full webhook payload."""
    initial_state = {"payload": payload, "pr_data": payload.get("pull_request", {})}
    result = app_graph.invoke(initial_state)
    return result
