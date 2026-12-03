"""Unit tests for ``depends_on_from``.

Ports ``chenry_research``'s ``tests/todo/dependsOn.test.ts`` for
``.claude/scripts/todo/depends_on.py``.

**Divergence:** this repo writes ``GH-<n>`` in issue bodies, but older
bodies use ``#<n>``. ``depends_on_from`` scans a dependency line for both
forms, so the last two cases here (mixed and ``GH-N``-only) are new,
proving the divergence rather than porting it.
"""

from __future__ import annotations

from todo.depends_on import DependsOn, depends_on_from


def test_scans_the_filed_format_bold_markers_colon_milestone_tags() -> None:
    assert depends_on_from("**Depends on:** #12 (M1-5), #13 (M1-6)\n\nBody.") == DependsOn(
        numbers=[12, 13], prose_only=[]
    )


def test_accepts_a_list_item_dependency_line() -> None:
    assert depends_on_from("- Depends on #41\n- Depends on #42 (M2)").numbers == [41, 42]


def test_ignores_issue_references_on_lines_that_are_not_dependency_lines() -> None:
    assert depends_on_from("See #40 for context.\nDepends on #41.").numbers == [41]


def test_ignores_a_sentence_that_merely_contains_the_words() -> None:
    # Live bodies said things like "criterion 2 now depends on that port" and
    # "declared as `Depends on`"; neither declares a dependency.
    body = (
        "Criterion 2 now depends on that port landing in `momentum_research`.\n"
        "Recorded rather than declared as `Depends on`, because the choice is open."
    )
    assert depends_on_from(body) == DependsOn(numbers=[], prose_only=[])


def test_reports_a_prose_only_dependency_line_instead_of_silently_disqualifying() -> None:
    assert depends_on_from("Depends on: M1 complete") == DependsOn(
        numbers=[], prose_only=["Depends on: M1 complete"]
    )


def test_de_duplicates_preserving_first_seen_order() -> None:
    assert depends_on_from("Depends on #5 and #5\nDepends on #6").numbers == [5, 6]


def test_returns_nothing_for_a_body_with_no_dependency_line() -> None:
    assert depends_on_from("Just a body.") == DependsOn(numbers=[], prose_only=[])


def test_scans_the_current_gh_n_format() -> None:
    assert depends_on_from("Depends on GH-413, GH-414").numbers == [413, 414]


def test_scans_a_mixed_line_with_both_gh_n_and_hash_n() -> None:
    assert depends_on_from("Depends on GH-157 and #182").numbers == [157, 182]
