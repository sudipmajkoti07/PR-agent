from typing import TypedDict
from langgraph.graph import StateGraph, START, END

# Define the state for LangGraph
class AgentState(TypedDict):
    pr_data: dict
    diff_content: str
    code_quality_feedback: str
    bug_logic_feedback: str
    security_feedback: str
    final_summary: str

def fetch_diff_node(state: AgentState):
    print("[Agent] Fetching PR Diff...")
    # TODO: Fetch actual diff from GitHub using pr_data['url']
    return {"diff_content": "def example():\n    pass # Placeholder diff"}

def code_quality_node(state: AgentState):
    print("[Agent] Analyzing Code Quality...")
    # TODO: Run LLM + Ruff here
    return {"code_quality_feedback": "- No style or complexity issues detected."}

def bug_logic_node(state: AgentState):
    print("[Agent] Analyzing Bugs & Logic...")
    # TODO: Run LLM here
    return {"bug_logic_feedback": "- Logic appears sound."}

def security_node(state: AgentState):
    print("[Agent] Analyzing Security...")
    # TODO: Run LLM + Semgrep here
    return {"security_feedback": "- No obvious vulnerabilities found."}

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

workflow.add_node("fetch_diff", fetch_diff_node)
workflow.add_node("code_quality", code_quality_node)
workflow.add_node("bug_logic", bug_logic_node)
workflow.add_node("security", security_node)
workflow.add_node("merge", merge_node)

# Set up flow
workflow.add_edge(START, "fetch_diff")

# Parallel fan-out
workflow.add_edge("fetch_diff", "code_quality")
workflow.add_edge("fetch_diff", "bug_logic")
workflow.add_edge("fetch_diff", "security")

# Fan-in
workflow.add_edge("code_quality", "merge")
workflow.add_edge("bug_logic", "merge")
workflow.add_edge("security", "merge")
workflow.add_edge("merge", END)

app_graph = workflow.compile()

def run_pr_review(pr_data: dict) -> str:
    """Entry point to trigger the LangGraph workflow."""
    initial_state = {"pr_data": pr_data}
    result = app_graph.invoke(initial_state)
    return result.get("final_summary", "Review failed to generate.")
