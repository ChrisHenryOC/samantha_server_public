"""Reconciles ``docs/todo.md`` against GitHub -- the rules ``/merge-pr`` Step 2
used to ask the model to apply by hand, as code with a report.

    .claude/scripts/run todo.reconcile --just-closed 257 [--dry-run]

``reconcile()`` is pure: rows in, rows and a report out, with the two
one-row-at-a-time confirmation calls injected. ``main`` wraps it with the
``gh`` calls, the dirty-file guard, and the file write.

Why the rules are what they are is argued in ``.claude/commands/merge-pr.md``
Step 2, which this file implements; the short version of each is inline.

**Divergences from ``chenry_research``'s ``reconcile.ts`` (all decided):**

1. No ``notesMentioning``, no rule 5. There is no ``docs/queue-notes.md`` in
   this repo and none is planned, so that function and field are not ported.
2. ``QUEUE_COMMIT_PATHS`` is one path, ``docs/todo.md``, not three.
3. Every human-facing string reads ``GH-N`` rather than ``#N`` -- this
   repo's convention everywhere else. The CLI flags stay numeric
   (``--just-closed 377``), since ``issue_numbers`` takes bare integers.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from todo.args import issue_numbers
from todo.depends_on import depends_on_from
from todo.github import (
    LIVE_CONFIRMERS,
    Confirmers,
    ListResult,
    OpenIssue,
    OpenPr,
    UnusableList,
    UsableList,
    list_open_issues,
    list_open_prs,
)
from todo.parse import EMPTY_CELL, TodoRow, format_row, parse_queue, replace_queue, title_cell


@dataclass
class ReconcileReport:
    deleted: list[int] = field(default_factory=list)
    status_changed: list[dict[str, object]] = field(default_factory=list)
    #: ``position`` is 1-based; ``placedAbove`` is the row that now follows
    #: it, if any.
    added: list[dict[str, object]] = field(default_factory=list)
    moved_blockers: list[dict[str, object]] = field(default_factory=list)
    #: Rows whose `depends on` rule 2 re-derived from the issue body. Without
    #: it a reconciliation can set `changed` with every other field empty,
    #: and `/merge-pr` Step 4, which reports from these fields, would commit
    #: a real diff while describing nothing.
    depends_on_changed: list[dict[str, object]] = field(default_factory=list)
    #: Non-empty means rules 2-4 did not run, and why.
    skipped: list[str] = field(default_factory=list)
    unconfirmed: list[dict[str, object]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    changed: bool = False


@dataclass
class ReconcileInput:
    rows: list[TodoRow]
    issues: ListResult[OpenIssue]
    prs: ListResult[OpenPr]
    #: Issues the PR being merged closes -- known from the PR, not inferred
    #: from a list.
    just_closed: list[int]
    confirm: Confirmers


def reconcile(source: ReconcileInput) -> tuple[list[TodoRow], ReconcileReport]:
    issues, prs, just_closed, confirm = (
        source.issues,
        source.prs,
        source.just_closed,
        source.confirm,
    )
    before = "\n".join(format_row(row) for row in source.rows)
    rows = [
        TodoRow(row.issue, row.status, row.title, list(row.depends_on), row.blocked)
        for row in source.rows
    ]
    report = ReconcileReport()
    just_closed_set = set(just_closed)

    if isinstance(issues, UnusableList):
        report.skipped.append(issues.reason)
    if isinstance(prs, UnusableList):
        report.skipped.append(prs.reason)
    degraded = len(report.skipped) > 0

    # Rule 1, the JUST_CLOSED branch: needs no list, so it runs even
    # degraded. Deleting a row and striking it from every surviving
    # `depends on` is one edit -- the shape test rejects a dependency on an
    # untracked issue, so a deletion without the strike would fail the very
    # commit that repairs it.
    to_delete = {row.issue for row in rows if row.issue in just_closed_set}

    if not degraded and isinstance(issues, UsableList):
        # The open list is complete, so absence means closed -- but confirm
        # each one, because deleting a live row destroys queue order, which
        # is the one thing GitHub does not hold.
        open_set = {item["number"] for item in issues.items}
        for row in rows:
            if row.issue in to_delete or row.issue in open_set:
                continue
            state = confirm.issue_state(row.issue)
            if state == "closed":
                to_delete.add(row.issue)
            elif state == "not-found":
                report.unconfirmed.append(
                    {"issue": row.issue, "reason": "not found — needs human resolution"}
                )
            elif state == "transport":
                report.unconfirmed.append(
                    {"issue": row.issue, "reason": "could not confirm — row kept"}
                )

    report.deleted = [row.issue for row in rows if row.issue in to_delete]
    rows = [
        TodoRow(
            row.issue,
            row.status,
            row.title,
            [d for d in row.depends_on if d not in to_delete],
            row.blocked,
        )
        for row in rows
        if row.issue not in to_delete
    ]

    if not degraded and isinstance(issues, UsableList) and isinstance(prs, UsableList):
        # On a pre-merge run the issues about to close are still open on
        # GitHub, and the PR being merged is still in the open-PR list.
        # Treat both as already gone: that is what the merge is about to
        # make true.
        open_issues = [item for item in issues.items if item["number"] not in just_closed_set]
        open_set = {item["number"] for item in open_issues}
        body_of = {item["number"]: item["body"] for item in open_issues}
        in_review: set[int] = set()
        for pr in prs.items:
            for ref in pr["closingIssuesReferences"]:
                if ref["number"] not in just_closed_set:
                    in_review.add(ref["number"])

        # Rule 2: re-derive every surviving row's `depends on` from its
        # body, keeping only still-open blockers.
        for row in rows:
            body = body_of.get(row.issue)
            if body is None:
                continue
            depends = depends_on_from(body)
            for line in depends.prose_only:
                report.warnings.append(
                    f'GH-{row.issue}: dependency stated in prose, not checkable: "{line}"'
                )
            rederived = [n for n in depends.numbers if n in open_set]
            if rederived != row.depends_on:
                report.depends_on_changed.append(
                    {"issue": row.issue, "from": list(row.depends_on), "to": list(rederived)}
                )
            row.depends_on = rederived

        # Rule 3: `In review` iff an open PR references the issue. Promoting
        # is cheap; demoting is what causes a second implementation of work
        # already in review, so the demotion gets a second look.
        for row in rows:
            if row.issue in in_review:
                if row.status != "In review":
                    report.status_changed.append(
                        {"issue": row.issue, "from": row.status, "to": "In review"}
                    )
                    row.status = "In review"
            elif row.status == "In review":
                search = confirm.open_prs_for(row.issue)
                if search == "none":
                    report.status_changed.append(
                        {"issue": row.issue, "from": row.status, "to": "Open"}
                    )
                    row.status = "Open"
                elif search == "transport":
                    report.unconfirmed.append(
                        {
                            "issue": row.issue,
                            "reason": "could not confirm whether a PR is still open — status kept",
                        }
                    )

        # Rule 4: an open issue with no row is added at the lowest position
        # in the table that sits below every open blocker it declares and
        # above every row that declares it -- just above its first
        # dependent, or last. Lowest displaces the fewest rows, which keeps
        # "don't jump the queue" as true as the constraints allow. When no
        # such position exists, the blocker moves up.
        tracked = {row.issue for row in rows}
        missing = sorted(
            (item for item in open_issues if item["number"] not in tracked),
            key=lambda item: item["number"],
        )

        # Not nested inside the loop below: it closes over `rows`, which the
        # loop body reassigns, so ruff (B023) would otherwise read it as a
        # stale-loop-variable capture. Defined once here, it always resolves
        # `rows` at call time, which is what every call site below relies on.
        def index_of(n: int) -> int:
            return next((i for i, row in enumerate(rows) if row.issue == n), -1)

        for missing_issue in missing:
            depends = depends_on_from(missing_issue["body"])
            for line in depends.prose_only:
                report.warnings.append(
                    f"GH-{missing_issue['number']}: dependency stated in prose, "
                    f'not checkable: "{line}"'
                )
            blockers = [n for n in depends.numbers if n in open_set]
            dependents = [
                row.issue
                for row in rows
                if missing_issue["number"] in depends_on_from(body_of.get(row.issue, "")).numbers
            ]

            lo = max([-1, *(index_of(n) for n in blockers if index_of(n) >= 0)]) + 1
            hi = min([len(rows), *(index_of(n) for n in dependents if index_of(n) >= 0)])

            if lo > hi:
                # Every blocker sitting at or below the first dependent
                # moves to just above it, in its existing relative order.
                stuck = [row for row in rows if row.issue in blockers and index_of(row.issue) >= hi]
                above = rows[hi] if hi < len(rows) else None
                stuck_set = {row.issue for row in stuck}
                rows = [row for row in rows if row.issue not in stuck_set]
                # `above` may itself be one of the blockers just removed
                # from `rows` -- that is what a dependency cycle looks like
                # here. Fall back to the end rather than raising; the order
                # repair below reports the cycle.
                insert_at = (
                    next(
                        (i for i, row in enumerate(rows) if row.issue == above.issue),
                        len(rows),
                    )
                    if above is not None
                    else len(rows)
                )
                rows[insert_at:insert_at] = stuck
                for row in stuck:
                    report.moved_blockers.append(
                        {"issue": row.issue, "aboveIssue": missing_issue["number"]}
                    )

            at = min([len(rows), *(index_of(n) for n in dependents if index_of(n) >= 0)])
            placed_above = rows[at].issue if at < len(rows) else None
            rows.insert(
                at,
                TodoRow(
                    issue=missing_issue["number"],
                    status="In review" if missing_issue["number"] in in_review else "Open",
                    title=title_cell(missing_issue["title"]),
                    depends_on=blockers,
                    blocked=EMPTY_CELL,
                ),
            )
            added_entry: dict[str, object] = {"issue": missing_issue["number"], "position": at + 1}
            if placed_above is not None:
                added_entry["placedAbove"] = placed_above
            report.added.append(added_entry)
            tracked.add(missing_issue["number"])

    if not degraded:
        rows = _repair_order(rows, report)

    report.changed = "\n".join(format_row(row) for row in rows) != before
    return rows, report


def _repair_order(rows: list[TodoRow], report: ReconcileReport) -> list[TodoRow]:
    """Move any blocker that sits below a row depending on it to just above
    that row, preserving the existing order everywhere else.

    Rule 4 already does this for a row it is inserting, but rule 2 re-derives
    `depends on` for rows that are *already* in the table, and a body that
    gains a `Depends on GH-N` line naming a row further down leaves the file
    violating `test_todo_file.py`'s ordering rule. That file is what the
    Step 2 commit stages, so the pre-commit hook would reject the merge
    mid-flight with nothing in the report to explain it.

    Stable topological order: among the rows whose blockers are all placed,
    always take the one that was highest to begin with, so a queue already
    in a legal order comes back untouched. Rows left when nothing is ready
    are a cycle, which has no legal order: they keep their filed order and
    the report says so.

    A cycle's rows also lose every `depends on` id that names another row
    still stuck in the cycle -- no ordering of a cycle can satisfy
    `test_todo_file.py`'s "every dependency appears above the row that
    declares it" rule, so the write this function feeds would fail the
    very pre-commit hook `/merge-pr` Step 2 relies on, with "commit or
    stash" as the documented remedy for a dirty file that this leaves no
    way to commit. Stripping those ids (and only those -- an id pointing
    at an already-placed row is a real, satisfiable dependency and stays)
    keeps the warning as the record of the cycle instead of a `depends on`
    cell the file can never satisfy.
    """
    tracked = {row.issue for row in rows}
    original = {row.issue: index for index, row in enumerate(rows)}
    remaining = list(rows)
    ordered: list[TodoRow] = []
    placed: set[int] = set()

    while remaining:
        ready = [
            row for row in remaining if all(n in placed or n not in tracked for n in row.depends_on)
        ]
        if not ready:
            cycle = sorted(row.issue for row in remaining)
            report.warnings.append(
                "dependency cycle among "
                + ", ".join(f"GH-{n}" for n in cycle)
                + "; order left as filed, needs human resolution"
            )
            stuck = set(cycle)
            for row in remaining:
                row.depends_on = [d for d in row.depends_on if d not in stuck]
            ordered.extend(remaining)
            break
        nxt = min(ready, key=lambda row: original[row.issue])
        ordered.append(nxt)
        placed.add(nxt.issue)
        remaining.remove(nxt)

    for index, row in enumerate(ordered):
        if index >= original[row.issue]:
            continue
        dependent = next(
            (later.issue for later in ordered[index + 1 :] if row.issue in later.depends_on),
            None,
        )
        if dependent is not None:
            report.moved_blockers.append({"issue": row.issue, "aboveIssue": dependent})

    return ordered


#: The file ``/merge-pr`` Step 2 commits after this script runs: the queue
#: it rewrites. The dirty guard covers it because the Step 2 commit stages
#: it -- an uncommitted draft would ride into ``docs: reconcile the queue
#: for GH-<N>``.
QUEUE_COMMIT_PATHS: tuple[str, ...] = ("docs/todo.md",)


def dirty_queue_files(porcelain: str) -> list[str]:
    """The queue-commit paths a ``git status --porcelain`` listing reports
    as changed."""
    paths = []
    for line in porcelain.split("\n"):
        path = line[3:].split(" -> ")[-1].strip()
        if path in QUEUE_COMMIT_PATHS:
            paths.append(path)
    return paths


@dataclass
class ReconcileArgs:
    just_closed: list[int] = field(default_factory=list)
    dry_run: bool = False


def parse_args(argv: list[str]) -> ReconcileArgs:
    out = ReconcileArgs()
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--dry-run":
            out.dry_run = True
        elif arg == "--just-closed":
            value = argv[i + 1] if i + 1 < len(argv) else ""
            out.just_closed = issue_numbers(value, "--just-closed")
            i += 1
        else:
            raise ValueError(f"unknown argument: {arg}")
        i += 1
    return out


def _report_to_json(report: ReconcileReport, *, dry_run: bool) -> dict[str, object]:
    return {
        "deleted": report.deleted,
        "statusChanged": report.status_changed,
        "added": report.added,
        "movedBlockers": report.moved_blockers,
        "dependsOnChanged": report.depends_on_changed,
        "skipped": report.skipped,
        "unconfirmed": report.unconfirmed,
        "warnings": report.warnings,
        "changed": report.changed,
        "dryRun": dry_run,
    }


def run_git(args: list[str]) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def _read_todo() -> str:
    return Path("docs/todo.md").read_text()


def _write_todo(content: str) -> None:
    Path("docs/todo.md").write_text(content)


def run_reconcile(
    just_closed: list[int],
    *,
    dry_run: bool,
    git: Callable[[list[str]], str],
    read_todo: Callable[[], str],
    write_todo: Callable[[str], None],
    list_issues: Callable[[], ListResult[OpenIssue]],
    list_prs: Callable[[], ListResult[OpenPr]],
    confirm: Confirmers,
) -> dict[str, object] | list[str]:
    """The dirty guard, the reconciliation, and the write -- everything
    ``main`` does short of argv and printing, so ``merge.premerge`` can run it
    in-process and read the report without re-parsing stdout.

    Returns the report as the JSON-ready dict, or, when the guard refuses, the
    queue paths that are dirty. The two are distinct types so a caller cannot
    mistake a refusal for a report.
    """
    dirty = dirty_queue_files(git(["status", "--porcelain", "--", *QUEUE_COMMIT_PATHS]))
    if dirty:
        return dirty

    markdown = read_todo()
    rows = parse_queue(markdown)
    next_rows, report = reconcile(
        ReconcileInput(
            rows=rows,
            issues=list_issues(),
            prs=list_prs(),
            just_closed=just_closed,
            confirm=confirm,
        )
    )

    if report.changed and not dry_run:
        write_todo(replace_queue(markdown, next_rows))

    return _report_to_json(report, dry_run=dry_run)


def main(
    argv: list[str] | None = None,
    *,
    git: Callable[[list[str]], str] = run_git,
    read_todo: Callable[[], str] = _read_todo,
    write_todo: Callable[[str], None] = _write_todo,
    list_issues: Callable[[], ListResult[OpenIssue]] = list_open_issues,
    list_prs: Callable[[], ListResult[OpenPr]] = list_open_prs,
    confirm: Confirmers = LIVE_CONFIRMERS,
) -> int:
    if argv is None:
        argv = sys.argv[1:]
    args = parse_args(argv)

    outcome = run_reconcile(
        args.just_closed,
        dry_run=args.dry_run,
        git=git,
        read_todo=read_todo,
        write_todo=write_todo,
        list_issues=list_issues,
        list_prs=list_prs,
        confirm=confirm,
    )
    if isinstance(outcome, list):
        print(
            f"{', '.join(outcome)} has uncommitted changes this run did not make -- "
            "commit or stash it, then re-run.",
            file=sys.stderr,
        )
        return 2

    print(json.dumps(outcome, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
