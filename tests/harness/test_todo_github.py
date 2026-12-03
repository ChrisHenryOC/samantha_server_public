"""Unit tests for the ``gh``-backed queue confirmers.

Ports ``chenry_research``'s ``tests/todo/github.test.ts`` for
``.claude/scripts/todo/github.py``. Monkeypatches ``subprocess.run`` the way
``tests/harness/test_review_select.py::test_run_gh_shells_out_to_gh_and_returns_stdout``
does -- no test here shells out to ``gh``.
"""

from __future__ import annotations

import subprocess

import pytest
from todo.github import (
    LIST_LIMIT,
    LIVE_CONFIRMERS,
    OpenIssue,
    OpenPr,
    UnusableList,
    UsableList,
    is_open_issue,
    is_open_pr,
    issue_state,
    issue_view,
    list_open_issues,
    list_open_prs,
    open_prs_for,
)


def prints(monkeypatch: pytest.MonkeyPatch, stdout: str) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    return calls


def fails(monkeypatch: pytest.MonkeyPatch, stderr: str) -> None:
    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.CalledProcessError(1, args, output="", stderr=stderr)

    monkeypatch.setattr(subprocess, "run", fake_run)


def missing_gh(monkeypatch: pytest.MonkeyPatch) -> None:
    """A `gh` that is not on `PATH` at all: `subprocess.run` raises
    `FileNotFoundError`, not `CalledProcessError` -- there was no process to
    exit non-zero."""

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError(2, "No such file or directory", "gh")

    monkeypatch.setattr(subprocess, "run", fake_run)


class TestIssueState:
    def test_reads_open_and_anything_else_as_open_or_closed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = prints(monkeypatch, "OPEN\n")
        assert issue_state(7) == "open"
        assert calls == [["gh", "issue", "view", "7", "--json", "state", "-q", ".state"]]

        prints(monkeypatch, "CLOSED\n")
        assert issue_state(7) == "closed"

    def test_separates_a_404_from_a_transport_failure_by_the_error_text(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fails(monkeypatch, "GraphQL: Could not resolve to an Issue with the number of 999.")
        assert issue_state(999) == "not-found"

        fails(monkeypatch, "HTTP 404: Not Found")
        assert issue_state(999) == "not-found"

        fails(monkeypatch, "error connecting to api.github.com")
        assert issue_state(999) == "transport"


class TestOpenPrsFor:
    def test_reads_an_empty_list_as_none_a_non_empty_one_as_some_and_any_failure_as_transport(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prints(monkeypatch, "[]")
        assert open_prs_for(7) == "none"

        prints(monkeypatch, '[{"number":12,"closingIssuesReferences":[{"number":7}]}]')
        assert open_prs_for(7) == "some"

        prints(monkeypatch, "not json")
        assert open_prs_for(7) == "transport"

        fails(monkeypatch, "rate limit")
        assert open_prs_for(7) == "transport"


class TestIssueView:
    def test_returns_state_and_title_and_none_for_a_failure_or_a_shape_it_cannot_read(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prints(monkeypatch, '{"state":"OPEN","title":"T"}')
        assert issue_view(7) == {"state": "OPEN", "title": "T"}

        prints(monkeypatch, '{"state":"OPEN"}')
        assert issue_view(7) is None

        prints(monkeypatch, "nope")
        assert issue_view(7) is None

        fails(monkeypatch, "boom")
        assert issue_view(7) is None


class TestListOpenIssuesAndListOpenPrs:
    def test_passes_the_limit_and_classifies_the_result(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = prints(monkeypatch, '[{"number":1,"title":"a","body":""}]')
        assert list_open_issues() == UsableList(items=[{"number": 1, "title": "a", "body": ""}])
        assert calls[0][:2] == ["gh", "issue"]
        assert "--limit" in calls[0]
        assert str(LIST_LIMIT) in calls[0]

        prints(monkeypatch, '[{"number":2,"closingIssuesReferences":[{"number":1}]}]')
        assert list_open_prs() == UsableList(
            items=[{"number": 2, "closingIssuesReferences": [{"number": 1}]}]
        )

        fails(monkeypatch, "boom")
        result = list_open_issues()
        assert isinstance(result, UnusableList)

    def test_a_list_that_is_not_json_is_unusable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        prints(monkeypatch, "not json")
        assert isinstance(list_open_issues(), UnusableList)

    def test_a_list_that_is_not_a_json_array_is_unusable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prints(monkeypatch, "{}")
        assert isinstance(list_open_issues(), UnusableList)

    def test_a_list_at_or_over_the_limit_is_unusable_as_possibly_truncated(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        items = ", ".join(f'{{"number":{n},"title":"t","body":""}}' for n in range(LIST_LIMIT))
        prints(monkeypatch, f"[{items}]")
        result = list_open_issues()
        assert isinstance(result, UnusableList)
        assert "truncated" in result.reason

    def test_a_malformed_item_makes_the_list_unusable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prints(monkeypatch, '[{"number":1,"title":"a","body":""},{"number":2}]')
        result = list_open_issues()
        assert isinstance(result, UnusableList)
        assert "item 1" in result.reason


class TestIsOpenIssueIsOpenPr:
    def test_requires_every_field_the_reconciliation_reads(self) -> None:
        issue: OpenIssue = {"number": 1, "title": "t", "body": ""}
        assert is_open_issue(issue) is True
        assert is_open_issue({"number": 1, "title": "t"}) is False
        assert is_open_issue("not a dict") is False

        pr: OpenPr = {"number": 1, "closingIssuesReferences": []}
        assert is_open_pr(pr) is True
        assert is_open_pr({"number": 1, "closingIssuesReferences": [{}]}) is False
        assert is_open_pr({"number": 1}) is False
        assert is_open_pr({"closingIssuesReferences": []}) is False
        assert is_open_pr({"number": 1, "closingIssuesReferences": "nope"}) is False


class TestLiveConfirmers:
    def test_delegates_to_the_module_level_functions(self, monkeypatch: pytest.MonkeyPatch) -> None:
        prints(monkeypatch, "OPEN\n")
        assert LIVE_CONFIRMERS.issue_state(7) == "open"

        prints(monkeypatch, "[]")
        assert LIVE_CONFIRMERS.open_prs_for(7) == "none"


def test_issue_state_reads_an_unrecognised_state_as_transport_not_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``closed`` is the one answer that deletes a row and strikes it from
    every surviving ``depends on``, destroying queue order, the one thing
    GitHub does not hold. Every other call in this module classifies an
    answer it cannot read as unusable; this one must too, rather than
    treating "not the string OPEN" as a confirmed closure."""
    prints(monkeypatch, "")
    assert issue_state(7) == "transport"

    prints(monkeypatch, "DRAFT\n")
    assert issue_state(7) == "transport"

    prints(monkeypatch, "CLOSED\n")
    assert issue_state(7) == "closed"


def test_open_prs_for_only_counts_a_pr_that_actually_closes_the_issue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--search <n>`` is free text: it matches any open PR whose title or
    body merely contains the number. This result is consulted only to
    *demote*, so a false ``some`` pins the row at ``In review`` forever and
    ``next.py`` skips it on every run, with the demotion path the only thing
    that could ever clear it. Only a PR that declares it closes the issue
    counts."""
    calls = prints(monkeypatch, '[{"number":12,"closingIssuesReferences":[{"number":416}]}]')
    assert open_prs_for(416) == "some"
    assert "closingIssuesReferences" in " ".join(calls[0])

    prints(monkeypatch, '[{"number":12,"closingIssuesReferences":[{"number":999}]}]')
    assert open_prs_for(416) == "none"

    prints(monkeypatch, '[{"number":12,"closingIssuesReferences":[]}]')
    assert open_prs_for(416) == "none"

    # JSON that parses but is not the list shape is unreadable, not an
    # answer: classified with every other unusable response, never as
    # "no open PR", which would demote a row that is genuinely in review.
    prints(monkeypatch, '{"number":12}')
    assert open_prs_for(416) == "transport"


def test_open_prs_for_is_transport_when_the_list_contains_a_malformed_item(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A `gh` schema change makes one item in the list unreadable while the
    rest parse fine. Discarding just that item read an all-malformed
    response as "no open PR" -- the same "absence is not evidence of
    absence" mistake `list_open_prs` avoids via `classify_list`. Since this
    answer only ever demotes, that misread would demote a row genuinely
    still in review."""
    prints(monkeypatch, '[{"number":12,"closingIssuesReferences":[{"number":416}]},{"number":13}]')
    assert open_prs_for(416) == "transport"


def test_a_missing_gh_binary_is_a_transport_failure_not_a_traceback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Uncaught, `FileNotFoundError` crashed `reconcile.main` / `next.main`
    with a traceback instead of the classified degraded report every other
    `gh` failure in this module produces."""
    missing_gh(monkeypatch)
    assert issue_state(7) == "transport"
    assert isinstance(list_open_prs(), UnusableList)
