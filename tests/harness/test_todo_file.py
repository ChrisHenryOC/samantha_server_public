"""Shape tests for ``docs/todo.md``, the work queue.

Ported from ``chenry_research``'s ``tests/todo/todoFile.test.ts``.

**What this file can and cannot check.** Everything here is offline and
structural: the table parses, no issue is listed twice, statuses are from
the known set, nothing depends on an issue the file does not track, and
nothing sits above its own dependency. Row order *is* the implementation
order, so an order contradicting the dependency graph is the one thing
this file must not be able to express.

It deliberately does **not** ask GitHub whether those issues are still
open. A unit test that shelled out to ``gh`` would need auth, would be
flaky, and would fail for reasons unrelated to the queue. The staleness
half, a row for a closed issue or an open issue with no row, is checked
by ``.claude/scripts/todo/reconcile.py`` at merge time instead, where it
already holds ``gh issue list --state open`` and therefore both sides for
free. That split is the point: this test catches a malformed file
wherever the suite runs, and the reconcile catches a stale one at the
moment staleness actually matters.
"""

from __future__ import annotations

import re
from pathlib import Path

from todo.parse import EMPTY_CELL, VALID_STATUSES, TodoRow, parse_queue, queue_section

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TODO = _REPO_ROOT / "docs" / "todo.md"

#: An issue reference in either the repo's `GH-N` form or the bare `#N` form
#: GitHub renders. Neither belongs in the `blocked` column.
_ISSUE_REF_RE = re.compile(r"(?:GH-|#)\d+")

_AFTER_QUEUE_RE = re.compile(r"\n## Queue\n.*?(\n## .*)", re.DOTALL)


def _markdown() -> str:
    return _TODO.read_text(encoding="utf-8")


def _rows() -> list[TodoRow]:
    return parse_queue(_markdown())


def test_holds_only_the_table_with_no_section_after_the_queue() -> None:
    """A `## ` heading after the queue fails the commit.

    The queue is a working file, not a record: prose that accumulates after
    the table is read on every merge and never shrinks.
    """
    after_queue = _AFTER_QUEUE_RE.search(_markdown())

    assert after_queue is None, (
        f"docs/todo.md has a section after the queue:{after_queue.group(1) if after_queue else ''}"
    )


def test_parses_every_data_row_of_a_table_that_is_actually_there() -> None:
    """Guards against a parser bug that silently matched nothing.

    Without this, every assertion below would pass vacuously. Asserting the
    header and separator are present catches that, while still permitting a
    queue with no data rows: an empty queue is what `CLAUDE.md` calls done,
    so a `len(rows) > 0` guard would forbid the file's own terminal state.
    """
    lines = [
        line for line in queue_section(_markdown()).split("\n") if line.strip().startswith("|")
    ]

    assert any(re.match(r"^\|\s*issue\s*\|", line.strip(), re.IGNORECASE) for line in lines)
    assert any(re.match(r"^\|\s*-+", line.strip()) for line in lines)
    assert len(_rows()) == len(lines) - 2


def test_lists_no_issue_twice() -> None:
    issues = [row.issue for row in _rows()]

    assert issues == list(dict.fromkeys(issues))


def test_uses_only_known_statuses() -> None:
    for row in _rows():
        assert row.status in VALID_STATUSES, f"GH-{row.issue} has status {row.status!r}"


def test_never_depends_on_an_issue_it_does_not_track() -> None:
    """A dependency the file does not list is either closed, in which case it
    is not a blocker and should not be listed, or untracked, which is the
    burial the queue exists to prevent."""
    rows = _rows()
    tracked = {row.issue for row in rows}

    for row in rows:
        for dependency in row.depends_on:
            assert dependency in tracked, (
                f"GH-{row.issue} depends on GH-{dependency}, which this file does not list"
            )


def test_orders_every_issue_after_the_open_dependencies_it_declares() -> None:
    rows = _rows()
    position_of = {row.issue: index for index, row in enumerate(rows)}

    for index, row in enumerate(rows):
        for dependency in row.depends_on:
            dependency_position = position_of[dependency]
            assert dependency_position < index, (
                f"GH-{row.issue} is at row {index + 1} but depends on GH-{dependency} at row "
                f"{dependency_position + 1}; the suggestion would pick it before its blocker"
            )


def test_never_encodes_an_ordering_constraint_in_the_blocked_column() -> None:
    """Row order already expresses "do this after GH-N", and a `blocked` cell
    is never cleared automatically, so an issue reference here outlives the
    issue it names and strands the row for good. Dependencies belong in the
    issue body; ordering belongs in the row order."""
    for row in _rows():
        assert not _ISSUE_REF_RE.search(row.blocked), (
            f"GH-{row.issue}'s blocked reason references an issue"
        )


def test_gives_every_blocked_row_a_reason_not_just_a_flag() -> None:
    """A blank-cell guard, not a quality bar. Its real job is catching a
    reconciliation that writes an empty cell instead of the sentinel, which
    would read as "blocked, reason unknown" and strand the row forever."""
    for row in _rows():
        if row.blocked == EMPTY_CELL:
            continue
        assert len(row.blocked) > 3, f"GH-{row.issue} is blocked with an empty reason"
