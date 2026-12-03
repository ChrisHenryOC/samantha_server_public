"""The comma-separated issue-number list the queue CLIs take (``--just-closed
12,13``, ``--unconfirmed 7``), parsed once for both ``todo/reconcile.py`` and
``todo/next.py``.
"""

from __future__ import annotations

import re

_NUMBER_RE = re.compile(r"^\d+$")


def issue_numbers(value: str, flag: str) -> list[int]:
    numbers: list[int] = []
    for token in value.split(","):
        stripped = token.strip()
        if not stripped:
            continue
        if not _NUMBER_RE.match(stripped):
            raise ValueError(f'{flag}: "{stripped}" is not an issue number')
        numbers.append(int(stripped))
    return numbers
