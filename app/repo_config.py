"""Per-repository review configuration (`.pragent.yml` in the repository root).

Example:

    agents: [code_quality, security]   # subset of agents to run (default: all enabled on the server)
    min_severity: low                  # drop findings below this severity (default: info = keep all)
    skip_on_conflict: true             # skip full LLM review when PR has merge conflicts (default: false)
    exclude:                           # glob patterns of files not to review
      - "docs/**"
      - "*.md"

The file is read from the PR's *base* branch, so a pull request cannot weaken its own review.
Invalid values are ignored with a warning; a broken file never blocks a review.
"""
import fnmatch
import logging
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import yaml

from app.agents.registry import AGENTS
from app.schemas import SEVERITY_ORDER

logger = logging.getLogger(__name__)

CONFIG_FILENAMES = (".pragent.yml", ".pragent.yaml")
DEFAULT_MIN_SEVERITY = "info"


@dataclass(frozen=True)
class RepoConfig:
    agents: Optional[Tuple[str, ...]] = None      # None = every agent enabled on the server
    min_severity: str = DEFAULT_MIN_SEVERITY
    exclude: Tuple[str, ...] = ()
    skip_on_conflict: bool = False
    warnings: Tuple[str, ...] = field(default=(), compare=False)

    def to_dict(self) -> dict:
        return {
            "agents": list(self.agents) if self.agents is not None else None,
            "min_severity": self.min_severity,
            "exclude": list(self.exclude),
            "skip_on_conflict": self.skip_on_conflict,
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "RepoConfig":
        if not d:
            return cls()
        agents = d.get("agents")
        return cls(
            agents=tuple(agents) if agents is not None else None,
            min_severity=d.get("min_severity") or DEFAULT_MIN_SEVERITY,
            exclude=tuple(d.get("exclude") or ()),
            skip_on_conflict=bool(d.get("skip_on_conflict", False)),
            warnings=tuple(d.get("warnings") or ()),
        )

    def is_excluded(self, path: str) -> bool:
        return any(fnmatch.fnmatch(path, pat) for pat in self.exclude)

    def keeps_severity(self, severity: str) -> bool:
        limit = SEVERITY_ORDER.get(self.min_severity, SEVERITY_ORDER[DEFAULT_MIN_SEVERITY])
        return SEVERITY_ORDER.get(severity, len(SEVERITY_ORDER)) <= limit


def parse_config(text: Optional[str]) -> RepoConfig:
    """Parses `.pragent.yml` content. Never raises: bad input falls back to defaults."""
    if not text or not text.strip():
        return RepoConfig()
    warnings: List[str] = []
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        msg = f".pragent.yml is not valid YAML; using defaults ({str(e).splitlines()[0][:120]})"
        logger.warning(msg)
        return RepoConfig(warnings=(msg,))
    if not isinstance(data, dict):
        msg = ".pragent.yml must be a mapping; using defaults"
        logger.warning(msg)
        return RepoConfig(warnings=(msg,))

    known = {a.name for a in AGENTS}
    agents = None
    if "agents" in data:
        raw = data["agents"]
        if isinstance(raw, str):
            raw = [raw]
        if isinstance(raw, list):
            names = [str(a).strip() for a in raw if str(a).strip()]
            unknown = [n for n in names if n not in known]
            if unknown:
                warnings.append(f"unknown agents in .pragent.yml ignored: {', '.join(unknown)}")
            agents = tuple(n for n in names if n in known)
            if names and not agents:
                # A typo must not silently turn the review into an empty "no issues found".
                warnings.append("no known agents in .pragent.yml `agents`; running the default agents")
                agents = None
        else:
            warnings.append("`agents` in .pragent.yml must be a list; ignored")

    min_severity = DEFAULT_MIN_SEVERITY
    if "min_severity" in data:
        sev = str(data["min_severity"]).strip().lower()
        if sev in SEVERITY_ORDER:
            min_severity = sev
        else:
            warnings.append(f"invalid min_severity '{sev}' in .pragent.yml ignored")

    exclude: Tuple[str, ...] = ()
    if "exclude" in data:
        raw = data["exclude"]
        if isinstance(raw, str):
            raw = [raw]
        if isinstance(raw, list):
            exclude = tuple(str(p).strip() for p in raw if str(p).strip())
        else:
            warnings.append("`exclude` in .pragent.yml must be a list; ignored")

    skip_on_conflict = False
    if "skip_on_conflict" in data:
        raw_soc = data["skip_on_conflict"]
        if isinstance(raw_soc, bool):
            skip_on_conflict = raw_soc
        else:
            warnings.append("`skip_on_conflict` in .pragent.yml must be a boolean; ignored")

    for w in warnings:
        logger.warning(w)
    return RepoConfig(
        agents=agents,
        min_severity=min_severity,
        exclude=exclude,
        skip_on_conflict=skip_on_conflict,
        warnings=tuple(warnings),
    )
