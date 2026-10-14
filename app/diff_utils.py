import re
from typing import Optional, Set

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def valid_right_lines(patch: Optional[str]) -> Set[int]:
    """Returns line numbers (new file side) that appear in the diff and can take inline comments."""
    lines: Set[int] = set()
    if not patch:
        return lines
    new_line = 0
    for raw in patch.splitlines():
        m = _HUNK.match(raw)
        if m:
            new_line = int(m.group(1))
            continue
        if raw.startswith("-"):
            continue
        if raw.startswith("\\"):  # "\ No newline at end of file"
            continue
        lines.add(new_line)
        new_line += 1
    return lines


def snap_line(line: Optional[int], valid: Set[int], tolerance: int = 3) -> Optional[int]:
    """Moves a line to the nearest commentable diff line (within tolerance), else None."""
    if line is None or not valid:
        return None
    if line in valid:
        return line
    nearest = min(valid, key=lambda v: abs(v - line))
    return nearest if abs(nearest - line) <= tolerance else None
