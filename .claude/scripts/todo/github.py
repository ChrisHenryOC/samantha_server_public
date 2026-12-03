"""The ``gh`` calls the queue scripts make, each returning a value the
caller can classify rather than raising -- a truncated or failed list must
be *seen* as unusable, not read as "everything absent is closed".
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol, TypedDict, TypeGuard


class OpenIssue(TypedDict):
    number: int
    title: str
    body: str


class ClosingIssueRef(TypedDict):
    number: int


class OpenPr(TypedDict):
    number: int
    closingIssuesReferences: list[ClosingIssueRef]


@dataclass
class UsableList[T]:
    items: list[T]


@dataclass
class UnusableList:
    reason: str


#: A list is USABLE only if the call exited zero, parsed as JSON, and
#: returned fewer items than its ``--limit`` -- exactly ``--limit`` items may
#: be truncated, and absence from a truncated list is not evidence of closure.
type ListResult[T] = UsableList[T] | UnusableList

IssueState = Literal["open", "closed", "not-found", "transport"]

PrSearch = Literal["some", "none", "transport"]


class IssueView(TypedDict):
    state: str
    title: str


class Confirmers(Protocol):
    """The confirmation calls ``reconcile`` makes one row at a time. Injected
    in tests."""

    def issue_state(self, issue: int) -> IssueState: ...

    def open_prs_for(self, issue: int) -> PrSearch: ...


@dataclass
class _GhOk:
    stdout: str


@dataclass
class _GhError:
    error: str


_GhResult = _GhOk | _GhError


def _gh(args: list[str]) -> _GhResult:
    try:
        result = subprocess.run(["gh", *args], check=True, capture_output=True, text=True)
        return _GhOk(stdout=result.stdout)
    except subprocess.CalledProcessError as exc:
        return _GhError(error=f"Command failed: gh {' '.join(args)}\n{exc.stderr}")
    except OSError as exc:
        # A missing `gh` binary raises `FileNotFoundError` (an `OSError`),
        # not `CalledProcessError` -- there was no process to exit
        # non-zero. Uncaught, this crashed `reconcile.main` / `next.main`
        # with a traceback instead of the classified degraded report every
        # other failure in this module produces. `OSError` has no
        # `.stderr`, so the message is the exception text itself.
        return _GhError(error=f"Command failed: gh {' '.join(args)}\n{exc}")


def is_open_issue(value: object) -> TypeGuard[OpenIssue]:
    return (
        isinstance(value, dict)
        and isinstance(value.get("number"), int)
        and isinstance(value.get("title"), str)
        and isinstance(value.get("body"), str)
    )


def is_open_pr(value: object) -> TypeGuard[OpenPr]:
    if not isinstance(value, dict) or not isinstance(value.get("number"), int):
        return False
    refs = value.get("closingIssuesReferences")
    if not isinstance(refs, list):
        return False
    return all(isinstance(ref, dict) and isinstance(ref.get("number"), int) for ref in refs)


def classify_list[T](
    result: _GhResult, limit: int, what: str, is_item: Callable[[object], TypeGuard[T]]
) -> ListResult[T]:
    """``is_item`` is checked per element: a ``gh`` field rename would
    otherwise reach ``depends_on_from(issue.body)`` as missing and raise
    mid-reconciliation instead of reading as an unusable list."""
    if isinstance(result, _GhError):
        return UnusableList(reason=f"{what} failed: {result.error.split(chr(10))[0]}")
    try:
        parsed: object = json.loads(result.stdout)
    except json.JSONDecodeError:
        return UnusableList(reason=f"{what} returned output that is not JSON")
    if not isinstance(parsed, list):
        return UnusableList(reason=f"{what} returned JSON that is not an array")
    if len(parsed) >= limit:
        return UnusableList(
            reason=f"{what} returned {len(parsed)} items at --limit {limit}; "
            "the list may be truncated"
        )
    items: list[T] = []
    for index, item in enumerate(parsed):
        if not is_item(item):
            return UnusableList(reason=f"{what} item {index} is missing an expected field")
        items.append(item)
    return UsableList(items=items)


LIST_LIMIT = 200


def list_open_issues() -> ListResult[OpenIssue]:
    return classify_list(
        _gh(
            [
                "issue",
                "list",
                "--state",
                "open",
                "--json",
                "number,title,body",
                "--limit",
                str(LIST_LIMIT),
            ]
        ),
        LIST_LIMIT,
        "gh issue list",
        is_open_issue,
    )


def list_open_prs() -> ListResult[OpenPr]:
    return classify_list(
        _gh(
            [
                "pr",
                "list",
                "--state",
                "open",
                "--json",
                "number,closingIssuesReferences",
                "--limit",
                str(LIST_LIMIT),
            ]
        ),
        LIST_LIMIT,
        "gh pr list",
        is_open_pr,
    )


def issue_state(issue: int) -> IssueState:
    result = _gh(["issue", "view", str(issue), "--json", "state", "-q", ".state"])
    if isinstance(result, _GhError):
        return (
            "not-found"
            if re.search(r"Could not resolve|not found|404", result.error, re.IGNORECASE)
            else "transport"
        )
    state = result.stdout.strip()
    if state == "OPEN":
        return "open"
    # `closed` is the only answer that deletes a row, and a deletion also
    # strikes the id from every surviving `depends on`. An answer this
    # function cannot read is therefore classified the way every other call
    # here classifies one, as unusable, rather than read as a confirmed
    # closure: the source's `=== "OPEN" ? open : closed` turned an empty or
    # unexpected stdout on a zero-exit call into row loss.
    return "closed" if state == "CLOSED" else "transport"


def open_prs_for(issue: int) -> PrSearch:
    """The second look before rule 3 demotes a row out of ``In review``.

    ``--search`` is free text, so it also returns any open PR that merely
    mentions the number. This answer is only ever consulted to demote, so a
    false ``some`` pins the row at ``In review`` for good: ``next.py`` then
    skips it on every run and the demotion path is the only thing that could
    clear it. The search narrows the fetch; ``closingIssuesReferences``, the
    same field the open-PR list rule 3 uses, decides.

    A malformed item makes the whole list unusable, not evidence of
    absence -- the same policy ``classify_list`` documents. This answer is
    only ever consulted to demote, so reading a schema change as ``none``
    would demote a row genuinely still in review.
    """
    result = _gh(
        [
            "pr",
            "list",
            "--state",
            "open",
            "--search",
            str(issue),
            "--json",
            "number,closingIssuesReferences",
        ]
    )
    if isinstance(result, _GhError):
        return "transport"
    try:
        parsed: object = json.loads(result.stdout)
    except json.JSONDecodeError:
        return "transport"
    if not isinstance(parsed, list):
        return "transport"
    prs: list[OpenPr] = []
    for item in parsed:
        if not is_open_pr(item):
            return "transport"
        prs.append(item)
    return "some" if any(_closes(pr, issue) for pr in prs) else "none"


def _closes(pr: OpenPr, issue: int) -> bool:
    return any(ref["number"] == issue for ref in pr["closingIssuesReferences"])


def issue_view(issue: int) -> IssueView | None:
    result = _gh(["issue", "view", str(issue), "--json", "state,title"])
    if isinstance(result, _GhError):
        return None
    try:
        parsed: object = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    if (
        isinstance(parsed, dict)
        and isinstance(parsed.get("state"), str)
        and isinstance(parsed.get("title"), str)
    ):
        return {"state": parsed["state"], "title": parsed["title"]}
    return None


class _LiveConfirmers:
    def issue_state(self, issue: int) -> IssueState:
        return issue_state(issue)

    def open_prs_for(self, issue: int) -> PrSearch:
        return open_prs_for(issue)


LIVE_CONFIRMERS: Confirmers = _LiveConfirmers()
