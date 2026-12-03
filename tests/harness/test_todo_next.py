"""Unit tests for the queue's ``Next:`` suggestion.

Ports ``chenry_research``'s ``tests/todo/next.test.ts`` for
``.claude/scripts/todo/next.py``.

**Divergence:** every human-facing string reads ``GH-N`` rather than ``#N``,
this repo's convention everywhere else -- including the literal
``Next: not selected — …`` line, which ``.claude/commands/merge-pr.md``
already quotes in that exact shape.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from todo.github import IssueView, ListResult, OpenIssue, UnusableList, UsableList
from todo.next import (
    NextInput,
    _read_todo,
    cross_check,
    main,
    parse_args,
    select_next,
)
from todo.parse import TodoRow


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


def usable(items: list[OpenIssue]) -> ListResult[OpenIssue]:
    return UsableList(items=items)


def base_input(**overrides: object) -> NextInput:
    defaults: dict[str, object] = {
        "rows": [],
        "issues": usable([]),
        "just_closed": [],
        "unconfirmed": [],
        "skipped": [],
    }
    defaults.update(overrides)
    return NextInput(**defaults)  # type: ignore[arg-type]


class TestSelectNext:
    def test_picks_the_first_eligible_row_top_to_bottom(self) -> None:
        result = select_next(
            base_input(
                rows=[row(3, status="In review"), row(1), row(2)],
                issues=usable([issue(1), issue(2), issue(3)]),
            )
        )

        assert result.selected == {"issue": 1, "title": "Issue 1"}
        assert result.line == "Next: GH-1 (Issue 1)"
        assert [c["issue"] for c in result.candidates] == [1, 2]
        assert result.skipped_rows == [{"issue": 3, "reason": "In review"}]

    def test_refuses_to_suggest_on_a_degraded_reconciliation(self) -> None:
        result = select_next(
            base_input(
                skipped=["gh issue list failed"],
                rows=[row(1)],
                issues=usable([issue(1)]),
            )
        )

        assert result.selected is None
        assert result.line == (
            "Next: not selected — reconciliation degraded (gh issue list failed)"
        )

    def test_refuses_when_the_open_issue_list_itself_is_unusable(self) -> None:
        result = select_next(base_input(rows=[row(1)], issues=UnusableList(reason="x")))

        assert result.line == "Next: not selected — x"

    def test_skips_the_just_closed_the_unconfirmed_and_the_blocked_each_with_its_reason(
        self,
    ) -> None:
        result = select_next(
            base_input(
                just_closed=[1],
                unconfirmed=[2],
                rows=[row(1), row(2), row(3, blocked="Owner-run: needs a decision"), row(4)],
                issues=usable([issue(1), issue(2), issue(3), issue(4)]),
            )
        )

        assert result.selected is not None
        assert result.selected["issue"] == 4
        assert result.skipped_rows == [
            {"issue": 1, "reason": "closed by the PR just merged"},
            {"issue": 2, "reason": "deletion could not be confirmed"},
            {"issue": 3, "reason": "blocked: Owner-run: needs a decision"},
        ]

    def test_skips_a_row_whose_dependency_is_still_open_naming_it(self) -> None:
        result = select_next(
            base_input(
                rows=[row(2, depends_on=[1]), row(1)],
                issues=usable([issue(1), issue(2, "**Depends on:** #1 (M1), #9 (closed)")]),
            )
        )

        assert result.selected is not None
        assert result.selected["issue"] == 1
        assert result.skipped_rows == [{"issue": 2, "reason": "depends on GH-1, still open"}]

    def test_treats_a_dependency_on_the_issue_just_merged_as_satisfied(self) -> None:
        result = select_next(
            base_input(
                just_closed=[1],
                rows=[row(2)],
                issues=usable([issue(1), issue(2, "Depends on #1")]),
            )
        )

        assert result.selected is not None
        assert result.selected["issue"] == 2

    def test_warns_on_a_prose_dependency_and_skips_the_row_rather_than_silently_disqualifying(
        self,
    ) -> None:
        result = select_next(
            base_input(rows=[row(1)], issues=usable([issue(1, "Depends on: M1 complete")]))
        )

        assert result.selected is None
        assert "GH-1" in result.warnings[0]
        assert "prose" in result.warnings[0]
        assert result.skipped_rows == [{"issue": 1, "reason": "dependency stated in prose"}]

    def test_reads_the_issue_body_from_github_not_the_depends_on_column(self) -> None:
        # The column is a reading aid; the body is authoritative.
        result = select_next(
            base_input(
                rows=[row(2, depends_on=[]), row(1)],
                issues=usable([issue(1), issue(2, "Depends on #1")]),
            )
        )

        assert result.selected is not None
        assert result.selected["issue"] == 1

    def test_says_none_eligible_and_lists_every_skip_when_nothing_qualifies(self) -> None:
        result = select_next(
            base_input(
                rows=[row(1, status="In review"), row(2, blocked="waiting on the owner")],
                issues=usable([issue(1), issue(2)]),
            )
        )

        assert result.selected is None
        assert result.line == "Next: none eligible"
        assert len(result.skipped_rows) == 2

    def test_a_row_not_in_the_open_issue_list_is_skipped_with_its_reason(self) -> None:
        result = select_next(base_input(rows=[row(1)], issues=usable([])))

        assert result.selected is None
        assert result.skipped_rows == [{"issue": 1, "reason": "not in the open-issue list"}]


def picked() -> object:
    return select_next(
        base_input(
            rows=[row(1), row(2), row(3)],
            issues=usable([issue(1), issue(2), issue(3)]),
        )
    )


def live(states: dict[int, str | None]) -> object:
    def view(n: int) -> IssueView | None:
        state = states.get(n)
        return None if state is None else {"state": state, "title": f"Live {n}"}

    return view


class TestCrossCheck:
    def test_confirms_the_top_candidate_against_github_and_takes_its_live_title(self) -> None:
        result = cross_check(picked(), live({1: "OPEN"}))  # type: ignore[arg-type]

        assert result.selected == {"issue": 1, "title": "Live 1"}
        assert result.line == "Next: GH-1 (Live 1)"
        assert result.warnings == []

    def test_passes_over_a_candidate_github_says_is_closed_with_a_warning(self) -> None:
        result = cross_check(picked(), live({1: "CLOSED", 2: "OPEN"}))  # type: ignore[arg-type]

        assert result.selected == {"issue": 2, "title": "Live 2"}
        assert result.warnings == ["GH-1 is CLOSED on GitHub"]

    def test_says_none_eligible_only_when_every_candidate_is_confirmed_closed(self) -> None:
        result = cross_check(  # type: ignore[arg-type]
            picked(), live({1: "CLOSED", 2: "CLOSED", 3: "CLOSED"})
        )

        assert result.selected is None
        assert result.line == "Next: none eligible"
        assert result.degraded is None

    def test_stops_with_not_selected_when_a_candidate_cannot_be_reached_never_skipping_past_it(
        self,
    ) -> None:
        result = cross_check(  # type: ignore[arg-type]
            picked(), live({1: "CLOSED", 2: None, 3: "OPEN"})
        )

        assert result.selected is None
        assert result.degraded == "GH-2 could not be confirmed on GitHub"
        assert result.line == "Next: not selected — GH-2 could not be confirmed on GitHub"
        assert result.warnings == ["GH-1 is CLOSED on GitHub"]

    def test_leaves_a_result_with_no_pick_alone_and_does_not_mutate_its_input(self) -> None:
        none = select_next(base_input(rows=[], issues=usable([])))

        assert cross_check(none, lambda _n: None) is none

        before = picked()
        cross_check(before, live({1: "CLOSED", 2: "OPEN"}))  # type: ignore[arg-type]

        assert before.selected == {"issue": 1, "title": "Issue 1"}  # type: ignore[attr-defined]
        assert before.warnings == []  # type: ignore[attr-defined]


class TestParseArgs:
    def test_reads_the_three_flags_and_refuses_anything_else(self) -> None:
        empty = parse_args([])
        assert empty.just_closed == []
        assert empty.unconfirmed == []
        assert empty.skipped == []

        args = parse_args(
            ["--just-closed", "1,2", "--unconfirmed", "3", "--skipped", "gh issue list failed"]
        )
        assert args.just_closed == [1, 2]
        assert args.unconfirmed == [3]
        assert args.skipped == ["gh issue list failed"]

        with pytest.raises(ValueError, match=r'--unconfirmed: "x" is not an issue number'):
            parse_args(["--unconfirmed", "x"])

        with pytest.raises(ValueError, match=r"unknown argument: --bogus"):
            parse_args(["--bogus"])

    def test_a_skipped_flag_with_no_following_value_adds_nothing(self) -> None:
        assert parse_args(["--skipped"]).skipped == []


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
    def test_prints_the_cross_checked_result_as_json(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        result = main(
            [],
            read_todo=lambda: TODO_FIXTURE,
            list_issues=lambda: usable([issue(1)]),
            view=lambda n: {"state": "OPEN", "title": "Live title"},
        )

        assert result == 0
        out = capsys.readouterr().out
        assert '"line": "Next: GH-1 (Live title)"' in out
        assert '"selected"' in out

    def test_reads_sys_argv_when_argv_is_none(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(sys, "argv", ["next.py"])

        result = main(
            read_todo=lambda: TODO_FIXTURE,
            list_issues=lambda: usable([issue(1)]),
            view=lambda n: {"state": "OPEN", "title": "Live title"},
        )

        assert result == 0
        assert '"line": "Next: GH-1 (Live title)"' in capsys.readouterr().out

    def test_omits_selected_and_degraded_when_absent(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        result = main(
            [],
            read_todo=lambda: TODO_FIXTURE,
            list_issues=lambda: UnusableList(reason="gh issue list failed"),
            view=lambda n: None,
        )

        assert result == 0
        out = capsys.readouterr().out
        assert '"selected"' not in out
        assert '"degraded": "gh issue list failed"' in out

    def test_uses_the_live_issue_view_by_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Nothing eligible, so `view` is never invoked -- this proves the
        # live issue_view is wired as the default without needing a fake
        # `gh` call.
        def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            raise AssertionError("gh must not be called in this scenario")

        monkeypatch.setattr(subprocess, "run", fake_run)

        result = main([], read_todo=lambda: TODO_FIXTURE, list_issues=lambda: usable([]))

        assert result == 0


def test_read_todo_reads_docs_todo_md(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "todo.md").write_text("hello")

    assert _read_todo() == "hello"
