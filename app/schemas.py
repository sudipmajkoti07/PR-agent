from typing import Any, List, Optional, Literal
from pydantic import BaseModel, Field, field_validator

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
    suggested_code: Optional[str] = Field(
        default=None,
        description=(
            "Exact single-line replacement code for the flagged line (no markdown backticks or line numbers, "
            "preserving indentation); null unless the fix is a safe, exact replacement"
        ),
    )
    tool_ref: Optional[str] = Field(
        default=None,
        description="Static analysis rule backing this finding, e.g. 'ruff F401' or 'semgrep <rule>'; null if none",
    )
    agent: Optional[str] = Field(default=None, description="Filled in by the system")
    confidence: Optional[float] = Field(
        default=None,
        description=(
            "0.0-1.0: how sure you are this is a real, actionable issue in the changed code. "
            "Use below 0.5 if you are guessing; 0.8+ when backed by static analysis output or an obvious defect"
        ),
    )
    agents: Optional[List[str]] = Field(default=None, description="Filled in by the system")
    resolution_note: Optional[str] = Field(
        default=None, description="Set only when conflicting/duplicate feedback was merged"
    )

    @field_validator("confidence", mode="before")
    @classmethod
    def _tolerant_confidence(cls, v: Any) -> Optional[float]:
        """A malformed confidence must never fail a whole agent chunk; it falls back to the default."""
        try:
            return max(0.0, min(1.0, float(v)))
        except (TypeError, ValueError):
            return None


class AgentFindings(BaseModel):
    findings: List[Finding] = Field(default_factory=list)


class ReconciledReview(BaseModel):
    findings: List[Finding] = Field(
        description="De-duplicated findings with conflicts resolved and final severity assigned"
    )
    overall_summary: str = Field(description="2-3 sentence overall assessment of the PR")


ResolutionStrategy = Literal["keep_ours", "keep_theirs", "combine_both", "custom"]


class HunkResolution(BaseModel):
    hunk_index: int = Field(description="0-based index of the conflict hunk being resolved")
    resolved_code: str = Field(
        description=(
            "Exact replacement code for the conflicted hunk preserving indentation, "
            "with NO Git conflict markers (<<<<<<<, =======, >>>>>>>) and NO markdown code fences"
        )
    )
    strategy: ResolutionStrategy = Field(
        default="combine_both",
        description="keep_ours (PR head), keep_theirs (base branch), combine_both, or custom",
    )
    explanation: str = Field(description="Concise explanation of how both sides were reconciled")
    confidence: Optional[float] = Field(
        default=0.7,
        description="0.0-1.0: confidence that this resolution preserves both sides' intent safely",
    )
    needs_human_review: bool = Field(
        default=False,
        description="True when business logic intent is ambiguous or requires manual verification",
    )

    @field_validator("confidence", mode="before")
    @classmethod
    def _tolerant_confidence(cls, v: Any) -> Optional[float]:
        try:
            return max(0.0, min(1.0, float(v)))
        except (TypeError, ValueError):
            return 0.5


class FileConflictResolution(BaseModel):
    resolutions: List[HunkResolution] = Field(default_factory=list)
    file_summary: str = Field(default="", description="1-2 sentence summary of the conflict resolution for this file")
