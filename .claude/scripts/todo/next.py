"""Names the next issue to work on from ``docs/todo.md``'s row order -- the
``Next:`` line ``/merge-pr`` ends with. A suggestion only: nothing here
starts anything.

    .claude/scripts/run todo.next [--just-closed 257] [--unconfirmed 12,13] [--skipped "<reason>"]

``select_next()`` is pure. ``main`` reads the queue, fetches the open-issue
list, cross-checks the pick against GitHub, and prints a JSON result whose
``line`` field is the text to print.

**Divergence:** every human-facing string reads ``GH-N`` rather than
``#N`` -- this repo's convention everywhere else, including the literal
``Next: not selected -- ...`` line ``.claude/commands/merge-pr.md`` quotes
in that exact shape.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypedDict

from todo.args import issue_numbers
from todo.depends_on import depends_on_from
from todo.github import (
    IssueView,
    ListResult,
    OpenIssue,
    UnusableList,
    issue_view,
    list_open_issues,
)
from todo.parse import EMPTY_CELL, TodoRow, parse_queue


class Candidate(TypedDict):
    issue: int
    title: str


class SkippedRow(TypedDict):
    issue: int
    reason: str


@dataclass
class NextInput:
    rows: list[TodoRow]
    issues: ListResult[OpenIssue]
    just_closed: list[int]
    #: Rows whose deletion the reconciliation could not verify -- never suggested.
    unconfirmed: list[int]
    #: Non-empty means the reconciliation was degraded -- nothing is suggested.
    skipped: list[str]


@dataclass
class NextResult:
    selected: Candidate | None = None
    candidates: list[Candidate] = field(default_factory=list)
    skipped_rows: list[SkippedRow] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    #: Non-``None`` means ``selected`` is ``None`` and why.
    degraded: str | None = None
    line: str = ""


def select_next(source: NextInput) -> NextResult:
    """Every eligible row in order, not just the first: the caller
    cross-checks the pick against GitHub and needs the next one if the list
    was stale."""
    skipped_rows: list[SkippedRow] = []
    warnings: list[str] = []
    candidates: list[Candidate] = []

    if source.skipped:
        degraded = "; ".join(source.skipped)
        return NextResult(
            candidates=candidates,
            skipped_rows=skipped_rows,
            warnings=warnings,
            degraded=degraded,
            line=f"Next: not selected — reconciliation degraded ({degraded})",
        )
    if isinstance(source.issues, UnusableList):
        return NextResult(
            candidates=candidates,
            skipped_rows=skipped_rows,
            warnings=warnings,
            degraded=source.issues.reason,
            line=f"Next: not selected — {source.issues.reason}",
        )

    just_closed_set = set(source.just_closed)
    unconfirmed = set(source.unconfirmed)
    open_issues = {
        item["number"]: item
        for item in source.issues.items
        if item["number"] not in just_closed_set
    }

    for row in source.rows:
        if row.status != "Open":
            skipped_rows.append({"issue": row.issue, "reason": row.status})
            continue
        if row.issue in just_closed_set:
            skipped_rows.append({"issue": row.issue, "reason": "closed by the PR just merged"})
            continue
        if row.issue in unconfirmed:
            skipped_rows.append({"issue": row.issue, "reason": "deletion could not be confirmed"})
            continue
        if row.blocked != EMPTY_CELL:
            skipped_rows.append({"issue": row.issue, "reason": f"blocked: {row.blocked}"})
            continue
        open_issue = open_issues.get(row.issue)
        if open_issue is None:
            skipped_rows.append({"issue": row.issue, "reason": "not in the open-issue list"})
            continue
        depends = depends_on_from(open_issue["body"])
        # An unverifiable dependency disqualifies the row even when its
        # numeric blockers are all closed. `reconcile` only warns on the
        # same input, and the asymmetry is the point: reconcile maintains
        # the file, this decides whether to hand someone the issue. A row
        # whose readiness cannot be checked is not ready, and the warning
        # names the row and the line so the fix is to edit the body.
        if depends.prose_only:
            warnings.append(
                f"GH-{row.issue}: dependency stated in prose, not checkable: "
                f'"{depends.prose_only[0]}"'
            )
            skipped_rows.append({"issue": row.issue, "reason": "dependency stated in prose"})
            continue
        still_open = [n for n in depends.numbers if n in open_issues]
        if still_open:
            names = ", ".join(f"GH-{n}" for n in still_open)
            skipped_rows.append({"issue": row.issue, "reason": f"depends on {names}, still open"})
            continue
        candidates.append({"issue": row.issue, "title": row.title})

    selected = candidates[0] if candidates else None
    return NextResult(
        selected=selected,
        candidates=candidates,
        skipped_rows=skipped_rows,
        warnings=warnings,
        line=(
            f"Next: GH-{selected['issue']} ({selected['title']})"
            if selected is not None
            else "Next: none eligible"
        ),
    )


def cross_check(result: NextResult, view: Callable[[int], IssueView | None]) -> NextResult:
    """The list the pick came from can be stale for one row, so confirm the
    pick against GitHub. A candidate GitHub says is closed is passed over
    for the next; a candidate GitHub cannot be reached for stops the check
    with a ``not selected`` line -- skipping past it would reorder the
    queue on a network blip, and ``none eligible`` would misreport an
    outage as an empty queue."""
    if result.selected is None:
        return result
    out = NextResult(
        selected=result.selected,
        candidates=result.candidates,
        skipped_rows=result.skipped_rows,
        warnings=list(result.warnings),
        degraded=result.degraded,
        line=result.line,
    )
    for candidate in result.candidates:
        live = view(candidate["issue"])
        if live is None:
            out.selected = None
            out.degraded = f"GH-{candidate['issue']} could not be confirmed on GitHub"
            out.line = f"Next: not selected — {out.degraded}"
            return out
        if live["state"] == "OPEN":
            out.selected = {"issue": candidate["issue"], "title": live["title"]}
            out.line = f"Next: GH-{candidate['issue']} ({live['title']})"
            return out
        out.warnings.append(f"GH-{candidate['issue']} is {live['state']} on GitHub")
    out.selected = None
    out.line = "Next: none eligible"
    return out


@dataclass
class NextArgs:
    just_closed: list[int] = field(default_factory=list)
    unconfirmed: list[int] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def parse_args(argv: list[str]) -> NextArgs:
    out = NextArgs()
    i = 0
    while i < len(argv):
        arg = argv[i]
        value = argv[i + 1] if i + 1 < len(argv) else ""
        if arg == "--just-closed":
            out.just_closed = issue_numbers(value, "--just-closed")
            i += 1
        elif arg == "--unconfirmed":
            out.unconfirmed = issue_numbers(value, "--unconfirmed")
            i += 1
        elif arg == "--skipped":
            if value:
                out.skipped.append(value)
            i += 1
        else:
            raise ValueError(f"unknown argument: {arg}")
        i += 1
    return out


def result_to_json(result: NextResult) -> dict[str, object]:
    out: dict[str, object] = {}
    if result.selected is not None:
        out["selected"] = result.selected
    out["candidates"] = result.candidates
    out["skippedRows"] = result.skipped_rows
    out["warnings"] = result.warnings
    if result.degraded is not None:
        out["degraded"] = result.degraded
    out["line"] = result.line
    return out


def _read_todo() -> str:
    return Path("docs/todo.md").read_text()


def compute_next(
    just_closed: list[int],
    unconfirmed: list[int],
    skipped: list[str],
    *,
    read_todo: Callable[[], str],
    list_issues: Callable[[], ListResult[OpenIssue]],
    view: Callable[[int], IssueView | None],
) -> NextResult:
    """Everything ``main`` does short of argv and printing, so
    ``merge.postmerge`` can ask for the suggestion in-process."""
    return cross_check(
        select_next(
            NextInput(
                rows=parse_queue(read_todo()),
                issues=list_issues(),
                just_closed=just_closed,
                unconfirmed=unconfirmed,
                skipped=skipped,
            )
        ),
        view,
    )


def main(
    argv: list[str] | None = None,
    *,
    read_todo: Callable[[], str] = _read_todo,
    list_issues: Callable[[], ListResult[OpenIssue]] = list_open_issues,
    view: Callable[[int], IssueView | None] = issue_view,
) -> int:
    if argv is None:
        argv = sys.argv[1:]
    args = parse_args(argv)

    result = compute_next(
        args.just_closed,
        args.unconfirmed,
        args.skipped,
        read_todo=read_todo,
        list_issues=list_issues,
        view=view,
    )

    print(json.dumps(result_to_json(result), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
