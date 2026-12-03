"""The little glob the review scripts need: ``**`` spans directories, ``*``
stays within one segment, everything else is literal. Enough to express every
path rule the review policy states in prose, without a dependency.

Named ``globs`` rather than ``glob`` so it cannot shadow the stdlib module.
"""

from __future__ import annotations

import re
from collections.abc import Sequence


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    source = ""
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            if pattern[index + 1 : index + 2] == "*":
                if pattern[index + 2 : index + 3] == "/":
                    # `**/` matches zero or more whole segments.
                    source += "(?:.*/)?"
                    index += 2
                else:
                    # A trailing `**` matches the rest.
                    source += ".*"
                    index += 1
            else:
                source += "[^/]*"
        else:
            source += re.escape(char)
        index += 1
    return re.compile(f"^{source}$")


def matches_any(path: str, patterns: Sequence[str]) -> str | None:
    """The first pattern that matches ``path``, or ``None``."""
    return next((pattern for pattern in patterns if glob_to_regex(pattern).match(path)), None)
