"""The one argument parser for the chain commands (``/issue``, ``/review-pr``,
``/fix-review``, ``/merge-pr``). Each of those files used to carry the same
paragraph -- tokenize on whitespace, compare by exact equality, never
substring, ``auto auto`` is idempotent -- and asked the model to apply it.

    .claude/scripts/run chain.args <raw $ARGUMENTS>

Prints JSON: ``{"autoChain": bool, "number": int|null, "rest": [...]}``.
``rest`` is every token that was not the flag, in order -- the PR or issue
number and any aspect keywords -- so a command never pastes the raw string
into ``gh``. ``number`` is the first token in ``rest`` that is a full match
on one or more digits, parsed as an ``int``, or ``null`` if none matches.
"""

from __future__ import annotations

import json
import re
import sys
from typing import TypedDict

_NUMBER_RE = re.compile(r"^\d+$")


class ChainArgs(TypedDict):
    autoChain: bool
    number: int | None
    rest: list[str]


def parse_chain_args(tokens: list[str]) -> ChainArgs:
    rest: list[str] = []
    auto_chain = False
    for token in tokens:
        if token == "auto":
            auto_chain = True
        else:
            rest.append(token)
    number = next((int(token) for token in rest if _NUMBER_RE.match(token)), None)
    return {"autoChain": auto_chain, "number": number, "rest": rest}


def tokenize(argv: list[str]) -> list[str]:
    """``$ARGUMENTS`` arrives as one string in some shells and as argv in
    others; accept both."""
    return [token for arg in argv for token in arg.split()]


def main(argv: list[str] | None = None) -> None:
    if argv is None:
        argv = sys.argv[1:]
    print(json.dumps(parse_chain_args(tokenize(argv))))


if __name__ == "__main__":
    main()
