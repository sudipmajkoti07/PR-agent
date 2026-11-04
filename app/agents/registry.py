import os
from dataclasses import dataclass
from typing import Iterable, Optional, Tuple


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
        focus="maintainability, complexity, resource management, duplication, dead code, naming; ignore trivial formatting or import-order nitpicks",
        tools=("ruff", "eslint"),
        default_category="quality",
    ),
    AgentSpec(
        name="bug_logic",
        role="senior bug and logic reviewer",
        focus="bugs, logic errors, off-by-one, null/None dereference, unclosed resources, unhandled exceptions/rejections, race conditions/thread-safety, type/division bugs, broken callers/contracts against related files",
        tools=("ruff", "eslint", "semgrep"),
        use_related_context=True,
        default_category="bug",
    ),
    AgentSpec(
        name="security",
        role="application security reviewer",
        focus="vulnerabilities, injection, hard-coded secrets, unsafe deserialization, authn/authz issues, cross-file security controls/sanitizers in related files",
        tools=("semgrep",),
        use_related_context=True,
        default_category="security",
    ),
    AgentSpec(
        name="dependency_audit",
        role="library documentation and dependency vulnerability reviewer",
        focus=(
            "third-party library and runtime vulnerabilities (Composer/Packagist PHP, PyPI Python, npm JS/TS), "
            "abandoned or deprecated packages, unpinned dependencies, and library API calls that violate "
            "official library documentation or security guidance"
        ),
        tools=("dep_audit", "semgrep"),
        use_related_context=True,
        default_category="security",
    ),
]


def enabled_agents(repo_agents: Optional[Iterable[str]] = None):
    """Agents to run. Override with ENABLED_AGENTS=code_quality,security (comma separated).

    `repo_agents` (from a repository's .pragent.yml) further restricts the server-wide set; it can
    never enable an agent the server has disabled. None = no repository restriction.
    """
    raw = os.getenv("ENABLED_AGENTS")
    agents = list(AGENTS)
    if raw:
        wanted = {n.strip() for n in raw.split(",") if n.strip()}
        agents = [a for a in agents if a.name in wanted]
    if repo_agents is not None:
        repo_set = set(repo_agents)
        agents = [a for a in agents if a.name in repo_set]
    return agents
