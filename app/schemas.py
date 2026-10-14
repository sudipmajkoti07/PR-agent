from typing import List, Optional, Literal
from pydantic import BaseModel, Field

Severity = Literal["critical", "high", "medium", "low", "info"]

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
SEVERITY_ICON = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🔵", "info": "⚪"}


class Finding(BaseModel):
    file: str = Field(description="Path of the file exactly as given in the PR code")
    line: Optional[int] = Field(
        default=None,
        description="Line number in the NEW version of the file (use the numbers shown in the code)",
    )
    severity: Severity = Field(description="critical, high, medium, low or info")
    category: str = Field(description="Short category, e.g. style, bug, logic, security")
    message: str = Field(description="Clear, actionable description of the issue")
    suggestion: Optional[str] = Field(default=None, description="How to fix it")
    tool_ref: Optional[str] = Field(
        default=None,
        description="Static analysis rule backing this finding, e.g. 'ruff F401' or 'semgrep <rule>'; null if none",
    )
    agent: Optional[str] = Field(default=None, description="Filled in by the system")
    resolution_note: Optional[str] = Field(
        default=None, description="Set only when conflicting/duplicate feedback was merged"
    )


class AgentFindings(BaseModel):
    findings: List[Finding] = Field(default_factory=list)


class ReconciledReview(BaseModel):
    findings: List[Finding] = Field(
        description="De-duplicated findings with conflicts resolved and final severity assigned"
    )
    overall_summary: str = Field(description="2-3 sentence overall assessment of the PR")
