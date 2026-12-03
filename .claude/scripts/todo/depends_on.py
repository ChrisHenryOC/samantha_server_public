"""Reads ``Depends on`` from an issue body the way ``/merge-pr`` specifies it
in prose: take each dependency line and scan it for every issue reference,
ignoring the surrounding text. The filed format is
``**Depends on:** GH-<n> (M1-5), GH-<m> (M1-6)`` -- bold markers, a colon, a
parenthetical tag after each number -- so a rule that split on whitespace and
required a token to equal ``GH-<digits>`` matched nothing and silently
stranded every dependent issue. Scan, don't split.

A dependency line is one that *starts* with ``Depends on`` (after an
optional list marker and bold markers), case-sensitive. The first cut
matched any line containing the words, and on the source project's live
queue that flagged bodies whose prose merely said "criterion 2 now depends
on that port" or "declared as `Depends on`" -- sentences, not declarations.

A dependency line that names a prerequisite in prose with no number at all
(``Depends on: M1 complete``) cannot be checked; ``prose_only`` reports it so
the caller can warn rather than silently disqualify.

**Divergence:** this repo writes ``GH-<n>`` in issue bodies, but older
bodies use ``#<n>``. The per-number scan matches both ``GH-<digits>`` and
``#<digits>``; everything else is faithful to the source.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_DEPENDENCY_LINE_RE = re.compile(r"^\s*(?:[-*]\s+)?\**Depends on\b")
_ISSUE_REF_RE = re.compile(r"(?:#|GH-)(\d+)")


@dataclass
class DependsOn:
    numbers: list[int] = field(default_factory=list)
    prose_only: list[str] = field(default_factory=list)


def depends_on_from(body: str) -> DependsOn:
    numbers: dict[int, None] = {}
    prose_only: list[str] = []

    for line in body.split("\n"):
        if not _DEPENDENCY_LINE_RE.match(line):
            continue
        found = [int(match.group(1)) for match in _ISSUE_REF_RE.finditer(line)]
        if not found:
            prose_only.append(line.strip())
            continue
        for number in found:
            numbers[number] = None

    return DependsOn(numbers=list(numbers), prose_only=prose_only)
