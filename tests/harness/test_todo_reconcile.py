"""Unit tests for the queue reconciler.

Ports ``chenry_research``'s ``tests/todo/reconcile.test.ts`` for
``.claude/scripts/todo/reconcile.py``.

**Divergences, all decided (see the module docstring in ``todo/reconcile.py``):**
no ``notesMentioning`` / rule 5 (no ``docs/queue-notes.md`` in this repo);
``QUEUE_COMMIT_PATHS`` is one path, ``docs/todo.md``; and every human-facing
string reads ``GH-N`` rather than ``#N``. ``classifyList`` is not re-ported
here -- ``classify_list`` is already covered by ``test_todo_github.py``.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from todo.github import (
    Confirmers,
    IssueState,
    ListResult,
    OpenIssue,
    OpenPr,
    PrSearch,
    UnusableList,
    UsableList,
)
from todo.parse import TodoRow
from todo.reconcile import (
    QUEUE_COMMIT_PATHS,
    ReconcileInput,
    _read_todo,
    _write_todo,
    dirty_queue_files,
    main,
    parse_args,
    reconcile,
    run_git,
)


def row(issue: int, **extra: object) -> TodoRow:
    defaults: dict[str, object] = {
        "issue": issue,
        "status": "Open",
        "title": f"Issue {issue}",
        "depends_on": [],
        "blocked": "—",
    }
    defaults.update(extra)
    return TodoRow(**defaults)  # type: ignore[arg-type]


def issue(number: int, body: str = "") -> OpenIssue:
    return {"number": number, "title": f"Issue {number}", "body": body}


def usable(items: list[object]) -> ListResult[object]:
    return UsableList(items=items)


def unusable(reason: str) -> ListResult[object]:
    return UnusableList(reason=reason)


no_prs: ListResult[OpenPr] = UsableList(items=[])


@dataclass
class FakeConfirmers:
    """A ``Confirmers`` whose methods raise by default -- proves a rule that
    should not need GitHub does not call it."""

    issue_state_fn: Callable[[int], IssueState] | None = None
    open_prs_for_fn: Callable[[int], PrSearch] | None = None

    def issue_state(self, issue: int) -> IssueState:
        if self.issue_state_fn is None:
            raise AssertionError("issue_state should not be called")
        return self.issue_state_fn(issue)

    def open_prs_for(self, issue: int) -> PrSearch:
        if self.open_prs_for_fn is None:
            raise AssertionError("open_prs_for should not be called")
        return self.open_prs_for_fn(issue)


untouched: Confirmers = FakeConfirmers()


class TestReconcileRule1JustClosed:
    def test_deletes_the_closed_rows_and_strikes_them_from_every_surviving_depends_on(
        self,
    ) -> None:
        rows, report = reconcile(
            ReconcileInput(
                rows=[row(1), row(2, depends_on=[1]), row(3, depends_on=[1, 2])],
                issues=usable([issue(1), issue(2, "Depends on #1"), issue(3, "Depends on #1, #2")]),
                prs=no_prs,
                just_closed=[1],
                confirm=untouched,
            )
        )

        assert report.deleted == [1]
        assert [(r.issue, r.depends_on) for r in rows] == [(2, []), (3, [2])]
        assert report.changed is True

    def test_runs_even_when_both_lists_are_unusable_and_does_nothing_else(self) -> None:
        rows, report = reconcile(
            ReconcileInput(
                rows=[
                    row(1),
                    row(2, depends_on=[1], status="In review"),
                    row(9, depends_on=[2]),
                ],
                issues=unusable("gh issue list failed"),
                prs=unusable("gh pr list returned 200 items at --limit 200; may be truncated"),
                just_closed=[1],
                confirm=untouched,
            )
        )

        assert report.deleted == [1]
        assert len(report.skipped) == 2
        assert [r.issue for r in rows] == [2, 9]
        # Rule 3 did not run: the stale `In review` survives, which is why
        # the caller must not suggest.
        assert rows[0].status == "In review"
        assert report.added == []


class TestReconcileRule1RowsAbsentFromAUsableList:
    def test_confirms_before_deleting_and_deletes_only_on_a_confirmed_close(self) -> None:
        calls: list[int] = []

        def issue_state(n: int) -> IssueState:
            calls.append(n)
            return "closed" if n == 5 else "open"

        rows, report = reconcile(
            ReconcileInput(
                rows=[row(5), row(6), row(7)],
                issues=usable([issue(7)]),
                prs=no_prs,
                just_closed=[],
                confirm=FakeConfirmers(issue_state_fn=issue_state),
            )
        )

        assert len(calls) == 2
        assert report.deleted == [5]
        assert [r.issue for r in rows] == [6, 7]
        assert report.unconfirmed == []

    def test_keeps_the_row_and_records_it_when_confirmation_fails_or_404s(self) -> None:
        def issue_state(n: int) -> IssueState:
            return "transport" if n == 5 else "not-found"

        rows, report = reconcile(
            ReconcileInput(
                rows=[row(5), row(6)],
                issues=usable([]),
                prs=no_prs,
                just_closed=[],
                confirm=FakeConfirmers(issue_state_fn=issue_state),
            )
        )

        assert [r.issue for r in rows] == [5, 6]
        assert [u["issue"] for u in report.unconfirmed] == [5, 6]
        assert "not found" in str(report.unconfirmed[1]["reason"])
        assert report.changed is False


class TestReconcileRule2DependsOn:
    def test_re_derives_from_the_body_keeping_only_still_open_blockers(self) -> None:
        rows, _report = reconcile(
            ReconcileInput(
                rows=[row(1), row(2), row(3, depends_on=[9])],
                issues=usable(
                    [issue(1), issue(2), issue(3, "**Depends on:** #1 (x), #2 (y), #40 (closed)")]
                ),
                prs=no_prs,
                just_closed=[],
                confirm=untouched,
            )
        )

        assert rows[2].depends_on == [1, 2]

    def test_treats_the_issues_being_closed_by_this_merge_as_already_closed(self) -> None:
        rows, _report = reconcile(
            ReconcileInput(
                rows=[row(1), row(2, depends_on=[1])],
                issues=usable([issue(1), issue(2, "Depends on #1")]),
                prs=usable([{"number": 99, "closingIssuesReferences": [{"number": 1}]}]),
                just_closed=[1],
                confirm=untouched,
            )
        )

        assert rows == [row(2)]

    def test_warns_on_a_prose_only_dependency_rather_than_inventing_one(self) -> None:
        rows, report = reconcile(
            ReconcileInput(
                rows=[row(3)],
                issues=usable([issue(3, "Depends on: M1 complete")]),
                prs=no_prs,
                just_closed=[],
                confirm=untouched,
            )
        )

        assert rows[0].depends_on == []
        assert "GH-3" in report.warnings[0]
        assert "prose" in report.warnings[0]


class TestReconcileRule3Status:
    prs: ListResult[OpenPr] = usable([{"number": 50, "closingIssuesReferences": [{"number": 2}]}])

    def test_promotes_a_row_an_open_pr_references(self) -> None:
        rows, report = reconcile(
            ReconcileInput(
                rows=[row(1), row(2)],
                issues=usable([issue(1), issue(2)]),
                prs=self.prs,
                just_closed=[],
                confirm=untouched,
            )
        )

        assert rows[1].status == "In review"
        assert report.status_changed == [{"issue": 2, "from": "Open", "to": "In review"}]

    def test_demotes_only_after_a_second_look_finds_no_open_pr(self) -> None:
        def open_prs_for(n: int) -> PrSearch:
            return "none" if n == 1 else "some"

        rows, report = reconcile(
            ReconcileInput(
                rows=[row(1, status="In review"), row(3, status="In review")],
                issues=usable([issue(1), issue(3)]),
                prs=self.prs,
                just_closed=[],
                confirm=FakeConfirmers(open_prs_for_fn=open_prs_for),
            )
        )

        assert [r.status for r in rows] == ["Open", "In review"]
        assert report.status_changed == [{"issue": 1, "from": "In review", "to": "Open"}]

    def test_keeps_in_review_and_records_it_when_the_second_look_fails(self) -> None:
        rows, report = reconcile(
            ReconcileInput(
                rows=[row(1, status="In review")],
                issues=usable([issue(1)]),
                prs=no_prs,
                just_closed=[],
                confirm=FakeConfirmers(open_prs_for_fn=lambda _n: "transport"),
            )
        )

        assert rows[0].status == "In review"
        assert report.unconfirmed[0]["issue"] == 1


class TestReconcileRule4OpenIssuesWithNoRow:
    def test_appends_an_issue_nothing_depends_on_last(self) -> None:
        rows, report = reconcile(
            ReconcileInput(
                rows=[row(1), row(2)],
                issues=usable([issue(1), issue(2), issue(3)]),
                prs=no_prs,
                just_closed=[],
                confirm=untouched,
            )
        )

        assert [r.issue for r in rows] == [1, 2, 3]
        assert report.added == [{"issue": 3, "position": 3}]

    def test_places_a_new_row_just_above_its_first_dependent_the_lowest_legal_position(
        self,
    ) -> None:
        rows, report = reconcile(
            ReconcileInput(
                rows=[row(1), row(2), row(4, depends_on=[]), row(5)],
                issues=usable(
                    [
                        issue(1),
                        issue(2),
                        issue(3, "Depends on #1"),
                        issue(4, "Depends on #3"),
                        issue(5),
                    ]
                ),
                prs=no_prs,
                just_closed=[],
                confirm=untouched,
            )
        )

        assert [r.issue for r in rows] == [1, 2, 3, 4, 5]
        assert rows[2].issue == 3
        assert rows[2].depends_on == [1]
        assert rows[2].status == "Open"
        assert rows[2].blocked == "—"
        assert report.added == [{"issue": 3, "position": 3, "placedAbove": 4}]
        # Rule 2 gave #4 its dependency on the row rule 4 then inserted above it.
        assert rows[3].depends_on == [3]

    def test_moves_a_blocker_that_sits_below_a_dependent_when_no_position_is_legal(self) -> None:
        # #3 depends on #2, and #4 depends on #3 -- but #4 sits above #2.
        rows, report = reconcile(
            ReconcileInput(
                rows=[row(1), row(4), row(2)],
                issues=usable(
                    [issue(1), issue(2), issue(3, "Depends on #2"), issue(4, "Depends on #3")]
                ),
                prs=no_prs,
                just_closed=[],
                confirm=untouched,
            )
        )

        assert [r.issue for r in rows] == [1, 2, 3, 4]
        assert report.moved_blockers == [{"issue": 2, "aboveIssue": 3}]
        assert report.added == [{"issue": 3, "position": 3, "placedAbove": 4}]

    def test_marks_a_new_row_in_review_when_an_open_pr_already_references_it_and_sanitises_title(
        self,
    ) -> None:
        rows, _report = reconcile(
            ReconcileInput(
                rows=[],
                issues=usable([{"number": 8, "title": "a | b", "body": ""}]),
                prs=usable([{"number": 60, "closingIssuesReferences": [{"number": 8}]}]),
                just_closed=[],
                confirm=untouched,
            )
        )

        assert rows == [
            TodoRow(issue=8, status="In review", title="a / b", depends_on=[], blocked="—")
        ]

    def test_warns_on_a_prose_only_dependency_for_a_new_row_rather_than_inventing_one(
        self,
    ) -> None:
        rows, report = reconcile(
            ReconcileInput(
                rows=[],
                issues=usable([issue(3, "Depends on: M1 complete")]),
                prs=no_prs,
                just_closed=[],
                confirm=untouched,
            )
        )

        assert rows[0].depends_on == []
        assert "GH-3" in report.warnings[0]
        assert "prose" in report.warnings[0]

    def test_never_adds_the_issue_this_merge_closes(self) -> None:
        rows, _report = reconcile(
            ReconcileInput(
                rows=[],
                issues=usable([issue(1)]),
                prs=no_prs,
                just_closed=[1],
                confirm=untouched,
            )
        )

        assert rows == []


class TestReconcileNothingToDo:
    def test_reports_changed_false_and_touches_nothing(self) -> None:
        input_rows = [row(1), row(2, depends_on=[1])]
        rows, report = reconcile(
            ReconcileInput(
                rows=input_rows,
                issues=usable([issue(1), issue(2, "Depends on #1")]),
                prs=no_prs,
                just_closed=[],
                confirm=untouched,
            )
        )

        assert rows == input_rows
        assert report.changed is False
        assert report.deleted == []
        assert report.added == []
        assert report.status_changed == []


class TestDirtyQueueFiles:
    def test_names_every_queue_commit_path_git_reports_as_changed_and_nothing_else(self) -> None:
        assert dirty_queue_files("") == []
        assert dirty_queue_files(" M docs/todo.md\n") == ["docs/todo.md"]
        assert dirty_queue_files("?? docs/lessons.md\n M lib/a.py\nR  a.md -> docs/todo.md\n") == [
            "docs/todo.md"
        ]

    def test_queue_commit_paths_is_exactly_docs_todo_md(self) -> None:
        assert QUEUE_COMMIT_PATHS == ("docs/todo.md",)


class TestParseArgs:
    def test_reads_just_closed_and_dry_run_and_refuses_anything_else(self) -> None:
        assert parse_args([]).just_closed == []
        assert parse_args([]).dry_run is False

        args = parse_args(["--just-closed", "12, 13", "--dry-run"])
        assert args.just_closed == [12, 13]
        assert args.dry_run is True

        with pytest.raises(ValueError, match=r'--just-closed: "x" is not an issue number'):
            parse_args(["--just-closed", "12,x"])

        with pytest.raises(ValueError, match=r"unknown argument: --bogus"):
            parse_args(["--bogus"])


TODO_FIXTURE = (
    "# TODO\n"
    "\n"
    "## Queue\n"
    "\n"
    "| issue | status | title | depends on | blocked |\n"
    "|---|---|---|---|---|\n"
    "| GH-1 | Open | first | — | — |\n"
)


class TestMain:
    def test_exits_2_when_the_queue_file_has_uncommitted_changes(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        def dirty_git(_args: list[str]) -> str:
            return " M docs/todo.md\n"

        def unreachable() -> str:
            raise AssertionError("must not read docs/todo.md on a dirty guard failure")

        result = main([], git=dirty_git, read_todo=unreachable)

        assert result == 2
        assert "docs/todo.md" in capsys.readouterr().err

    def test_writes_the_reconciled_queue_and_prints_the_report_as_json(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        written: dict[str, str] = {}

        def write_todo(content: str) -> None:
            written["docs/todo.md"] = content

        result = main(
            ["--just-closed", "1"],
            git=lambda _args: "",
            read_todo=lambda: TODO_FIXTURE,
            write_todo=write_todo,
            list_issues=lambda: usable([]),
            list_prs=lambda: no_prs,
        )

        assert result == 0
        assert "docs/todo.md" in written
        assert "GH-1" not in written["docs/todo.md"]
        report = json.loads(capsys.readouterr().out)
        assert report["deleted"] == [1]
        assert report["dryRun"] is False

    def test_dry_run_does_not_write_even_when_changed(self) -> None:
        written: dict[str, str] = {}

        result = main(
            ["--just-closed", "1", "--dry-run"],
            git=lambda _args: "",
            read_todo=lambda: TODO_FIXTURE,
            write_todo=lambda content: written.update({"docs/todo.md": content}),
            list_issues=lambda: usable([]),
            list_prs=lambda: no_prs,
        )

        assert result == 0
        assert written == {}

    def test_does_not_write_when_nothing_changed(self) -> None:
        written: dict[str, str] = {}

        result = main(
            [],
            git=lambda _args: "",
            read_todo=lambda: TODO_FIXTURE,
            write_todo=lambda content: written.update({"docs/todo.md": content}),
            list_issues=lambda: usable([issue(1)]),
            list_prs=lambda: no_prs,
        )

        assert result == 0
        assert written == {}

    def test_reads_sys_argv_when_argv_is_none(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        import sys

        monkeypatch.setattr(sys, "argv", ["reconcile.py"])

        result = main(
            git=lambda _args: "",
            read_todo=lambda: TODO_FIXTURE,
            write_todo=lambda _content: None,
            list_issues=lambda: usable([issue(1)]),
            list_prs=lambda: no_prs,
        )

        assert result == 0
        assert '"dryRun": false' in capsys.readouterr().out

    def test_uses_the_live_confirmers_by_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Rows are all tracked and the list is usable, so no confirmer method
        # is ever invoked -- this proves LIVE_CONFIRMERS is wired as the
        # default without needing to fake a `gh` call.
        def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            raise AssertionError("gh must not be called in this scenario")

        monkeypatch.setattr(subprocess, "run", fake_run)

        result = main(
            [],
            git=lambda _args: "",
            read_todo=lambda: TODO_FIXTURE,
            write_todo=lambda _content: None,
            list_issues=lambda: usable([issue(1)]),
            list_prs=lambda: no_prs,
        )

        assert result == 0


def test_run_git_shells_out_to_git_and_returns_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout=" M docs/todo.md\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert run_git(["status", "--porcelain"]) == " M docs/todo.md\n"
    assert calls == [["git", "status", "--porcelain"]]


def test_read_todo_and_write_todo_operate_on_docs_todo_md(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "todo.md").write_text("hello")

    assert _read_todo() == "hello"

    _write_todo("world")
    assert (tmp_path / "docs" / "todo.md").read_text() == "world"


def test_rule_2_moves_a_blocker_that_a_re_derived_dependency_put_below_its_dependent() -> None:
    """A tracked row's body can gain a dependency on a tracked row beneath it.

    Rule 4 repairs that order for a *newly added* row, but a re-derivation
    under rule 2 reaches rows that are already in the table. Without the same
    repair the reconcile writes a file that fails
    ``test_todo_file.py::test_orders_every_issue_after_the_open_dependencies_it_declares``,
    and the ``/merge-pr`` Step 2 commit is then rejected by the pre-commit
    hook mid-merge, with no remedy documented for it.
    """
    rows, report = reconcile(
        ReconcileInput(
            rows=[row(1), row(2)],
            issues=usable([issue(1, "Depends on GH-2."), issue(2)]),
            prs=no_prs,
            just_closed=[],
            confirm=untouched,
        )
    )

    assert [r.issue for r in rows] == [2, 1]
    assert report.moved_blockers == [{"issue": 2, "aboveIssue": 1}]


def test_a_dependency_cycle_is_reported_rather_than_raising() -> None:
    """Two untracked open issues that depend on each other have no legal
    order. The source's ``findIndex`` returned -1 here and spliced the row
    into the wrong place silently; raising is worse still, because
    ``/merge-pr`` Step 2 gets a traceback instead of a report naming the
    pair."""
    rows, report = reconcile(
        ReconcileInput(
            rows=[],
            issues=usable([issue(10, "Depends on GH-20."), issue(20, "Depends on GH-10.")]),
            prs=no_prs,
            just_closed=[],
            confirm=untouched,
        )
    )

    assert sorted(r.issue for r in rows) == [10, 20]
    assert any("cycle" in warning for warning in report.warnings)


def test_a_dependency_cycle_strips_only_the_cycle_ids_so_the_file_stays_committable() -> None:
    """Two *already-tracked* rows caught in a mutual dependency have no
    legal order, and the filed order kept them exactly as filed -- with
    ``depends_on`` intact. No ordering of a cycle can satisfy
    ``test_todo_file.py::test_orders_every_issue_after_the_open_dependencies_it_declares``,
    so writing the row unchanged left ``docs/todo.md`` failing the very
    pre-commit hook ``/merge-pr`` Step 2's commit relies on -- and "commit
    or stash" cannot fix a failure the reconciliation itself produced.
    """
    rows, report = reconcile(
        ReconcileInput(
            rows=[row(1, depends_on=[2]), row(2, depends_on=[1])],
            issues=usable([issue(1, "Depends on GH-2."), issue(2, "Depends on GH-1.")]),
            prs=no_prs,
            just_closed=[],
            confirm=untouched,
        )
    )

    assert [(r.issue, r.depends_on) for r in rows] == [(1, []), (2, [])]
    assert any("cycle" in warning for warning in report.warnings)
    index_of = {r.issue: i for i, r in enumerate(rows)}
    for r in rows:
        for dependency in r.depends_on:
            assert index_of[dependency] < index_of[r.issue]


def test_a_dependency_cycle_keeps_a_dependency_on_a_row_already_placed() -> None:
    """A row can be stuck in a cycle with one row while genuinely,
    satisfiably depending on another row that placed cleanly first -- that
    id is real evidence, not part of the unresolvable pair, and stripping
    it would silently discard a dependency the queue still needs."""
    rows, report = reconcile(
        ReconcileInput(
            rows=[row(1), row(2, depends_on=[1, 3]), row(3, depends_on=[2])],
            issues=usable(
                [
                    issue(1),
                    issue(2, "Depends on GH-1, GH-3."),
                    issue(3, "Depends on GH-2."),
                ]
            ),
            prs=no_prs,
            just_closed=[],
            confirm=untouched,
        )
    )

    by_issue = {r.issue: r for r in rows}
    assert by_issue[2].depends_on == [1]
    assert by_issue[3].depends_on == []
    assert any("cycle" in warning for warning in report.warnings)


def test_a_depends_on_only_rewrite_is_reported_not_silently_committed() -> None:
    """``changed`` can be true with every other report field empty, and
    ``/merge-pr`` Step 4 reports from those fields: a depends-on-only
    reconciliation would be committed while the report described nothing,
    or worse, called the queue "already accurate"."""
    rows, report = reconcile(
        ReconcileInput(
            rows=[row(1), row(2)],
            issues=usable([issue(1), issue(2, "Depends on GH-1.")]),
            prs=no_prs,
            just_closed=[],
            confirm=untouched,
        )
    )

    assert report.changed is True
    assert report.depends_on_changed == [{"issue": 2, "from": [], "to": [1]}]
