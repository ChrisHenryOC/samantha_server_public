"""Unit tests for the queue-table parser and its inverse.

Ports ``chenry_research``'s ``tests/todo/parse.test.ts`` for
``.claude/scripts/todo/parse.py``, plus a handful of cases for
``.claude/scripts/todo/args.py::issue_numbers`` (untested upstream --
it has no dedicated source test file, so these are new).

**Divergence (decision D2a, ``docs/plans/harness-upgrade-plan.md`` § 2):**
the issue-id format in the table is ``GH-N``, not ``#N`` -- this repo's
convention everywhere else. The one case that read the live
``docs/todo.md`` file is replaced here with a fixture-based identity
test, since that file did not exist yet (it landed in a later slice).
"""

from __future__ import annotations

import pytest
from todo.args import issue_numbers
from todo.parse import EMPTY_CELL, TodoRow, format_row, parse_queue, replace_queue, title_cell


def fixture(rows: str) -> str:
    return "\n".join(
        [
            "# TODO",
            "",
            "Intro prose.",
            "",
            "## Queue",
            "",
            "| issue | status | title | depends on | blocked |",
            "|---|---|---|---|---|",
            rows,
        ]
    )


class TestIssueNumbers:
    def test_parses_a_comma_separated_list(self) -> None:
        assert issue_numbers("12,13", "--just-closed") == [12, 13]

    def test_trims_whitespace_around_each_token(self) -> None:
        assert issue_numbers(" 12 , 13 ", "--just-closed") == [12, 13]

    def test_skips_empty_tokens(self) -> None:
        assert issue_numbers("12,,13", "--just-closed") == [12, 13]

    def test_empty_value_yields_an_empty_list(self) -> None:
        assert issue_numbers("", "--just-closed") == []

    def test_rejects_a_non_numeric_token_naming_the_flag(self) -> None:
        with pytest.raises(ValueError, match=r'--just-closed: "x" is not an issue number'):
            issue_numbers("12,x", "--just-closed")


class TestParseQueue:
    def test_accepts_a_well_formed_row(self) -> None:
        assert parse_queue(fixture("| GH-7 | Open | A title | GH-6 | — |")) == [
            TodoRow(issue=7, status="Open", title="A title", depends_on=[6], blocked="—")
        ]

    def test_accepts_a_table_with_no_data_rows(self) -> None:
        # The queue's terminal state -- an empty queue is "done".
        assert parse_queue(fixture("")) == []

    def test_rejects_markdown_with_no_queue_section(self) -> None:
        with pytest.raises(ValueError, match=r"no `## Queue` section"):
            parse_queue("# TODO\n\nNo table here.\n")

    def test_rejects_a_row_with_the_wrong_column_count(self) -> None:
        with pytest.raises(ValueError, match=r"expected 5 columns"):
            parse_queue(fixture("| GH-7 | Open | A title | — |"))

    def test_rejects_a_title_containing_an_unescaped_pipe(self) -> None:
        # Six cells, not five -- the failure mode an appended GitHub title can carry.
        with pytest.raises(ValueError, match=r"expected 5 columns"):
            parse_queue(fixture("| GH-7 | Open | a | b | — | — |"))

    def test_rejects_an_issue_cell_that_is_not_gh_digits(self) -> None:
        with pytest.raises(ValueError, match=r"issue cell must be"):
            parse_queue(fixture("| 7 | Open | A title | — | — |"))

    def test_rejects_a_malformed_depends_on_cell(self) -> None:
        with pytest.raises(ValueError, match=r"depends on"):
            parse_queue(fixture("| GH-7 | Open | A title | GH-6x | — |"))

    def test_rejects_an_empty_depends_on_cell_which_must_be_an_em_dash(self) -> None:
        with pytest.raises(ValueError, match=r"depends on"):
            parse_queue(fixture("| GH-7 | Open | A title |  | — |"))


class TestFormatRow:
    def test_round_trips_through_parse_queue(self) -> None:
        row = TodoRow(issue=7, status="In review", title="A title", depends_on=[6, 5], blocked="—")
        assert parse_queue(fixture(format_row(row))) == [row]

    def test_writes_an_em_dash_for_no_dependencies(self) -> None:
        row = TodoRow(issue=7, status="Open", title="t", depends_on=[], blocked="—")
        assert format_row(row) == "| GH-7 | Open | t | — | — |"


class TestTitleCell:
    def test_replaces_a_pipe_which_would_add_a_column(self) -> None:
        assert title_cell(" a | b ") == "a / b"


class TestReplaceQueue:
    def test_is_the_identity_on_a_fixture_with_prose_a_trailing_newline_and_trailing_content(
        self,
    ) -> None:
        markdown = (
            "# TODO\n"
            "\n"
            "Intro prose.\n"
            "\n"
            "## Queue\n"
            "\n"
            "| issue | status | title | depends on | blocked |\n"
            "|---|---|---|---|---|\n"
            "| GH-7 | Open | A title | GH-6 | — |\n"
            "\n"
            "## Notes\n"
            "\n"
            "Trailing content after the table.\n"
        )
        assert replace_queue(markdown, parse_queue(markdown)) == markdown

    def test_replaces_only_the_data_rows_keeping_the_prose_and_header(self) -> None:
        markdown = fixture("| GH-7 | Open | a | — | — |\n| GH-8 | Open | b | GH-7 | — |")
        rows = parse_queue(markdown)
        row_eight = next(row for row in rows if row.issue == 8)
        row_eight.depends_on = []
        out = replace_queue(markdown, [row_eight])
        assert out == fixture("| GH-8 | Open | b | — | — |")
        assert parse_queue(out) == [
            TodoRow(issue=8, status="Open", title="b", depends_on=[], blocked="—")
        ]

    def test_can_fill_an_empty_table(self) -> None:
        out = replace_queue(
            fixture(""),
            [TodoRow(issue=1, status="Open", title="first", depends_on=[], blocked="—")],
        )
        assert len(parse_queue(out)) == 1

    def test_preserves_a_trailing_newline_and_anything_after_the_table(self) -> None:
        markdown = fixture("| GH-7 | Open | a | — | — |") + "\n"
        assert replace_queue(markdown, parse_queue(markdown)) == markdown

    def test_rejects_markdown_with_no_queue_section(self) -> None:
        with pytest.raises(ValueError, match=r"no `## Queue` section"):
            replace_queue("# TODO\n\nNo table here.\n", [])

    def test_rejects_a_queue_section_with_no_header_and_separator_rows(self) -> None:
        markdown = "# TODO\n\n## Queue\n\nJust prose, no table.\n"
        with pytest.raises(ValueError, match=r"no header and separator rows"):
            replace_queue(markdown, [])


def test_empty_cell_is_the_em_dash() -> None:
    assert EMPTY_CELL == "—"
