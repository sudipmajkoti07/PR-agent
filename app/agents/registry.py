import os
from dataclasses import dataclass
from typing import Tuple


@dataclass(frozen=True)
class AgentSpec:
    """Declarative definition of a review agent. Add a new AgentSpec to AGENTS to add an agent."""
    name: str
    role: str
    focus: str
    tools: Tuple[str, ...] = ()          # static tools whose output grounds this agent
    use_related_context: bool = False    # also receive surrounding (imported) files
    default_category: str = "general"


AGENTS = [
    AgentSpec(
        name="code_quality",
        role="senior code quality reviewer",
        focus="style, readability, maintainability, complexity, naming, duplication, dead code",
        tools=("ruff", "eslint"),
        default_category="quality",
    ),
    AgentSpec(
        name="bug_logic",
        role="senior bug and logic reviewer",
        focus="bugs, logic errors, edge cases, error handling, race conditions, broken callers/contracts",
        tools=("ruff", "eslint", "semgrep"),
        use_related_context=True,
        default_category="bug",
    ),
    AgentSpec(
        name="security",
        role="application security reviewer",
        focus="vulnerabilities, injection, hard-coded secrets, unsafe deserialization, authn/authz issues",
        tools=("semgrep",),
        default_category="security",
    ),
]


def enabled_agents():
    """Agents to run. Override with ENABLED_AGENTS=code_quality,security (comma separated)."""
    raw = os.getenv("ENABLED_AGENTS")
    if not raw:
        return list(AGENTS)
    wanted = {n.strip() for n in raw.split(",") if n.strip()}
    return [a for a in AGENTS if a.name in wanted]
