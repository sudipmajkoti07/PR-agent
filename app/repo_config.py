"""Per-repository review configuration (`.pragent.yml` in the repository root).

Example:

    agents: [code_quality, security]   # subset of agents to run (default: all enabled on the server)
    min_severity: low                  # drop findings below this severity (default: info = keep all)
    skip_on_conflict: true             # skip full LLM review when PR has merge conflicts (default: false)
    conflict_resolution: suggest       # suggest | detect | off (default: suggest)
    resolve_target: helper             # helper (branch + PR) | pr (commit directly) for /pragent resolve
    incremental: true                  # on new pushes, re-review only files changed since the last review (default: true)
    learn_from_feedback: true          # suppress findings the team rejected with 👎 / "false positive" (default: true)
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
DEFAULT_FAIL_ON = "high"
VALID_FAIL_ON = set(SEVERITY_ORDER) | {"none"}
DEFAULT_CONFLICT_RESOLUTION = "suggest"
VALID_CONFLICT_RESOLUTIONS = {"suggest", "detect", "off"}
DEFAULT_RESOLVE_TARGET = "helper"
VALID_RESOLVE_TARGETS = {"helper", "pr"}


@dataclass(frozen=True)
class RepoConfig:
    agents: Optional[Tuple[str, ...]] = None      # None = every agent enabled on the server
    min_severity: str = DEFAULT_MIN_SEVERITY
    fail_on: str = DEFAULT_FAIL_ON                # Check Run failure threshold (severity or 'none')
    exclude: Tuple[str, ...] = ()
    skip_on_conflict: bool = False
    conflict_resolution: str = DEFAULT_CONFLICT_RESOLUTION
    resolve_target: str = DEFAULT_RESOLVE_TARGET
    incremental: bool = True
    learn_from_feedback: bool = True
    warnings: Tuple[str, ...] = field(default=(), compare=False)

    def to_dict(self) -> dict:
        return {
            "agents": list(self.agents) if self.agents is not None else None,
            "min_severity": self.min_severity,
            "fail_on": self.fail_on,
            "exclude": list(self.exclude),
            "skip_on_conflict": self.skip_on_conflict,
            "conflict_resolution": self.conflict_resolution,
            "resolve_target": self.resolve_target,
            "incremental": self.incremental,
            "learn_from_feedback": self.learn_from_feedback,
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "RepoConfig":
        if not d:
            return cls()
        agents = d.get("agents")
        raw_fail = str(d.get("fail_on") or DEFAULT_FAIL_ON).strip().lower()
        raw_cr = str(d.get("conflict_resolution") or DEFAULT_CONFLICT_RESOLUTION).strip().lower()
        raw_rt = str(d.get("resolve_target") or DEFAULT_RESOLVE_TARGET).strip().lower()
        return cls(
            agents=tuple(agents) if agents is not None else None,
            min_severity=d.get("min_severity") or DEFAULT_MIN_SEVERITY,
            fail_on=raw_fail if raw_fail in VALID_FAIL_ON else DEFAULT_FAIL_ON,
            exclude=tuple(d.get("exclude") or ()),
            skip_on_conflict=bool(d.get("skip_on_conflict", False)),
            conflict_resolution=raw_cr if raw_cr in VALID_CONFLICT_RESOLUTIONS else DEFAULT_CONFLICT_RESOLUTION,
            resolve_target=raw_rt if raw_rt in VALID_RESOLVE_TARGETS else DEFAULT_RESOLVE_TARGET,
            incremental=bool(d.get("incremental", True)),
            learn_from_feedback=bool(d.get("learn_from_feedback", True)),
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

    fail_on = DEFAULT_FAIL_ON
    if "fail_on" in data:
        fo = str(data["fail_on"]).strip().lower()
        if fo in VALID_FAIL_ON:
            fail_on = fo
        else:
            warnings.append(f"invalid fail_on '{fo}' in .pragent.yml ignored")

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

    conflict_resolution = DEFAULT_CONFLICT_RESOLUTION
    if "conflict_resolution" in data:
        cr = str(data["conflict_resolution"]).strip().lower()
        if cr in VALID_CONFLICT_RESOLUTIONS:
            conflict_resolution = cr
        else:
            warnings.append(f"invalid conflict_resolution '{cr}' in .pragent.yml ignored")

    resolve_target = DEFAULT_RESOLVE_TARGET
    if "resolve_target" in data:
        rt = str(data["resolve_target"]).strip().lower()
        if rt in VALID_RESOLVE_TARGETS:
            resolve_target = rt
        else:
            warnings.append(f"invalid resolve_target '{rt}' in .pragent.yml ignored")

    bool_opts = {"incremental": True, "learn_from_feedback": True}
    for key in list(bool_opts):
        if key in data:
            if isinstance(data[key], bool):
                bool_opts[key] = data[key]
            else:
                warnings.append(f"`{key}` in .pragent.yml must be a boolean; ignored")

    for w in warnings:
        logger.warning(w)
    return RepoConfig(
        agents=agents,
        min_severity=min_severity,
        fail_on=fail_on,
        exclude=exclude,
        skip_on_conflict=skip_on_conflict,
        conflict_resolution=conflict_resolution,
        resolve_target=resolve_target,
        incremental=bool_opts["incremental"],
        learn_from_feedback=bool_opts["learn_from_feedback"],
        warnings=tuple(warnings),
    )
