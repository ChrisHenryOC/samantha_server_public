"""Reads a unified diff (``gh pr diff``) into, per new-file path, the hunk
ranges and the added line numbers. ``review/validate.py`` uses it to check
that a finding's ``file:line`` points at code the PR actually touched.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


@dataclass
class DiffCoverage:
    """New-file line ranges each hunk covers (context and added lines,
    inclusive), and the new-file line numbers of ``+`` lines."""

    hunks: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
    added: dict[str, set[int]] = field(default_factory=dict)


def parse_diff(diff: str) -> DiffCoverage:
    coverage = DiffCoverage()
    file: str | None = None
    line = 0
    hunk_start = 0
    hunk_end = 0

    def close_hunk() -> None:
        if file and hunk_end >= hunk_start and hunk_start > 0:
            coverage.hunks.setdefault(file, []).append((hunk_start, hunk_end))

    for raw in diff.split("\n"):
        if raw.startswith("+++ "):
            close_hunk()
            path = raw[4:].strip()
            file = None if path == "/dev/null" else re.sub(r"^b/", "", path)
            hunk_start = 0
            hunk_end = 0
            continue
        if raw.startswith("--- ") or raw.startswith("diff --git "):
            continue
        hunk = _HUNK_RE.match(raw)
        if hunk:
            close_hunk()
            line = int(hunk.group(1))
            count = 1 if hunk.group(2) is None else int(hunk.group(2))
            hunk_start = line
            hunk_end = line - 1 if count == 0 else line + count - 1
            continue
        if not file or hunk_start == 0:
            continue
        if raw.startswith("+"):
            coverage.added.setdefault(file, set()).add(line)
            line += 1
        elif raw.startswith("-") or raw.startswith("\\"):
            # A removed line, or "\ No newline at end of file": no new-file
            # line is consumed.
            continue
        else:
            line += 1
    close_hunk()

    return coverage


def in_hunk(coverage: DiffCoverage, file: str, line: int) -> bool:
    return any(start <= line <= end for start, end in coverage.hunks.get(file, []))


def is_added(coverage: DiffCoverage, file: str, line: int) -> bool:
    return line in coverage.added.get(file, set())
