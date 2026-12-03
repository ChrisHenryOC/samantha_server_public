"""Unit tests for the cold-review verifier.

Ports ``chenry_research``'s ``tests/review/verify.test.ts``, with decision D3
applied: this repo keeps review artifacts gitignored (no Step 2b commit), so
only the queue-commit paths may move the head, and the legacy
``high-stakes`` / ``routine`` tier labels are gone.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from review.verify import (
    QUEUE_COMMIT_PATHS,
    MatrixRow,
    VerifyInput,
    count_actionable,
    count_by_severity,
    head_is_current,
    is_workflow_path,
    parse_matrix,
    read_head,
    read_tier,
    run_gh,
    run_git,
    verify_review,
)
from review.verify import main as verify_main


def fail_git(args: list[str]) -> str:
    """A git that cannot reach the remote -- the headDiffFailed path."""
    raise subprocess.CalledProcessError(128, ["git", *args])


HEADER = "| # | Severity | Issue | File:Line | Reviewer(s) | In PR Scope? | Actionable? |"

CONSOLIDATED = "\n".join(
    [
        "# Consolidated Review for PR 9",
        "",
        "## Summary",
        "Fine.",
        "",
        "Stakes tier: code",
        "Head: abc1234def",
        "",
        "## Issue Matrix",
        "",
        HEADER,
        "|---|----------|-------|-----------|-------------|--------------|-------------|",
        "| 1 | Critical | a | x.py:1 | r | Yes | Yes |",
        "| 2 | High | b | x.py:2 | r | Yes | No |",
        "| 3 | Medium | c | x.py:3 | r | Yes | Yes (mitigation) |",
        "| 4 | Low | d | x.py:4 | r | Yes | Yes |",
        "| 5 | High | e | y.py:5 | r | No | Yes |",
        "",
        "## Actionable Issues",
        "",
        "| 9 | High | not a matrix row | z.py:1 | r | Yes | Yes |",
    ]
)


def with_matrix(body: str) -> str:
    """The fixture with its matrix section swapped for ``body`` (heading included)."""
    return re.sub(
        r"## Issue Matrix.*?(?=\n## Actionable)",
        lambda _match: body,
        CONSOLIDATED,
        flags=re.DOTALL,
    )


def test_parse_matrix_reads_only_the_issue_matrix_rows_by_header_name() -> None:
    parsed = parse_matrix(CONSOLIDATED)

    assert len(parsed.rows) == 5
    assert parsed.problems == []
    assert parsed.rows[2] == MatrixRow(severity="Medium", inScope=True, actionable=True)
    assert read_tier(CONSOLIDATED) == "code"
    assert read_tier("Stakes tier: docs-only\n") == "docs-only"
    assert read_tier("Stakes tier: bogus\n") is None
    assert read_head(CONSOLIDATED) == "abc1234def"
    assert read_head("no head line\n") is None


def test_read_tier_does_not_accept_the_retired_high_stakes_and_routine_labels() -> None:
    # D3: no review in this repo ever carried those labels, so they are not
    # mapped -- an unreadable tier is a reason not to chain.
    assert read_tier("Stakes tier: high-stakes\n") is None
    assert read_tier("Stakes tier: routine\n") is None


def test_parse_matrix_keeps_an_escaped_pipe_from_shifting_the_scope_columns() -> None:
    parsed = parse_matrix(
        with_matrix(
            "\n".join(
                [
                    "## Issue Matrix",
                    HEADER,
                    "|---|---|---|---|---|---|---|",
                    r"| 1 | Critical | `a \| b` shifts | x.py:1 | r | Yes | Yes |",
                ]
            )
        )
    )

    assert parsed.problems == []
    assert parsed.rows == [MatrixRow(severity="Critical", inScope=True, actionable=True)]


def test_parse_matrix_reads_the_columns_wherever_the_header_puts_them() -> None:
    parsed = parse_matrix(
        with_matrix(
            "\n".join(
                [
                    "## Issue Matrix (1 finding)",
                    "| Actionable? | Severity | In PR Scope? | Issue |",
                    "|---|---|---|---|",
                    "| Yes | High | No | a |",
                ]
            )
        )
    )

    assert parsed.problems == []
    assert parsed.rows == [MatrixRow(severity="High", inScope=False, actionable=True)]


def test_parse_matrix_reports_a_row_with_the_wrong_cell_count_instead_of_dropping_it() -> None:
    parsed = parse_matrix(
        with_matrix(
            "\n".join(
                [
                    "## Issue Matrix",
                    HEADER,
                    "|---|---|---|---|---|---|---|",
                    "| 1 | Critical | a | b | c | x.py:1 | r | Yes | Yes |",
                    "| 2 | Low | fine | x.py:2 | r | Yes | Yes |",
                ]
            )
        )
    )

    assert parsed.rows == [MatrixRow(severity="Low", inScope=True, actionable=True)]
    assert parsed.problems == ['Issue Matrix row "1" has 9 cells, expected 7']


def test_parse_matrix_reports_a_missing_section_header_or_findings_outside_a_table() -> None:
    assert (
        "no `## Issue Matrix` section"
        in parse_matrix(with_matrix("## Findings\n| 1 | High | a | b | c | Yes | Yes |")).problems[
            0
        ]
    )
    assert (
        "no header row"
        in parse_matrix(with_matrix("## Issue Matrix\n| # | Sev |\n|---|---|")).problems[0]
    )
    assert parse_matrix(
        with_matrix(
            "## Issue Matrix\n| # | Severity | In PR Scope? | Actionable? |"
            "\n|---|---|---|---|\n- High: a thing"
        )
    ).problems == ["the Issue Matrix has no table rows, but is not empty"]


def test_parse_matrix_normalizes_a_severity_cell_written_with_markdown_emphasis_or_case() -> None:
    parsed = parse_matrix(
        with_matrix(
            "\n".join(
                [
                    "## Issue Matrix",
                    HEADER,
                    "|---|---|---|---|---|---|---|",
                    "| 1 | **Critical** | a | x.py:1 | r | Yes | Yes |",
                    "| 2 | high | b | x.py:2 | r | Yes | Yes |",
                ]
            )
        )
    )

    assert parsed.problems == []
    assert parsed.rows == [
        MatrixRow(severity="Critical", inScope=True, actionable=True),
        MatrixRow(severity="High", inScope=True, actionable=True),
    ]


def test_parse_matrix_reports_an_unrecognized_severity_instead_of_a_silent_zero() -> None:
    parsed = parse_matrix(
        with_matrix(
            "\n".join(
                [
                    "## Issue Matrix",
                    HEADER,
                    "|---|---|---|---|---|---|---|",
                    "| 1 | Critical (unverified) | a | x.py:1 | r | Yes | Yes |",
                ]
            )
        )
    )

    assert parsed.rows == []
    assert parsed.problems == [
        'Issue Matrix row "1" has an unrecognized Severity "Critical (unverified)"'
    ]


def test_count_by_severity_keys_the_normalized_value_so_emphasis_does_not_split_a_bucket() -> None:
    parsed = parse_matrix(
        with_matrix(
            "\n".join(
                [
                    "## Issue Matrix",
                    HEADER,
                    "|---|---|---|---|---|---|---|",
                    "| 1 | **High** | a | x.py:1 | r | Yes | Yes |",
                    "| 2 | High | b | x.py:2 | r | Yes | Yes |",
                ]
            )
        )
    )

    assert count_by_severity(parsed.rows) == {"High": 2}


def test_parse_matrix_accepts_a_header_with_no_rows_as_a_clean_review() -> None:
    parsed = parse_matrix(
        with_matrix(
            "## Issue Matrix\n\n| # | Severity | In PR Scope? | Actionable? |\n|---|---|---|---|\n"
        )
    )

    assert (parsed.rows, parsed.problems) == ([], [])


def test_count_actionable_counts_critical_high_medium_on_a_code_pr() -> None:
    assert count_actionable(parse_matrix(CONSOLIDATED).rows, "code") == 2


def test_count_actionable_counts_only_critical_and_high_on_a_docs_only_pr() -> None:
    assert count_actionable(parse_matrix(CONSOLIDATED).rows, "docs-only") == 1


def test_count_by_severity_tallies_every_row_in_scope_or_not() -> None:
    assert count_by_severity(parse_matrix(CONSOLIDATED).rows) == {
        "Critical": 1,
        "High": 2,
        "Medium": 1,
        "Low": 1,
    }


def test_only_the_queue_commit_paths_may_move_the_head() -> None:
    # D3: review artifacts stay gitignored in this repo, so there is no
    # Step 2b commit and `code_reviews/` is not a workflow path.
    assert head_is_current(["docs/todo.md"]) is True
    assert head_is_current([]) is True
    assert head_is_current(["code_reviews/PR9-x/a.md"]) is False
    assert head_is_current(["docs/queue-notes.md"]) is False
    assert head_is_current(["docs/todo.md", "lib/a.py"]) is False
    assert head_is_current(["docs/issue-plan.md"]) is False


def test_is_workflow_path_is_exactly_the_queue_commit_paths() -> None:
    assert [path for path in QUEUE_COMMIT_PATHS if not is_workflow_path(path)] == []
    assert is_workflow_path("code_reviews/PR9-x/a.md") is False


COMPLETE: VerifyInput = {
    "dirs": ["code_reviews/PR9-x"],
    "agentsLaunched": ["a", "b"],
    "findingsPresent": {"a": True, "b": True},
    "consolidated": CONSOLIDATED,
    "headRefOid": "abc1234def",
    "commentCount": 1,
}


def test_verify_review_passes_a_complete_run_and_counts_it() -> None:
    assert verify_review(COMPLETE) == {
        "partial": False,
        "reasons": [],
        "dir": "code_reviews/PR9-x",
        "tier": "code",
        "head": "abc1234def",
        "actionable": 2,
        "bySeverity": {"Critical": 1, "High": 2, "Medium": 1, "Low": 1},
        "rows": 5,
    }


def test_verify_review_is_partial_on_zero_or_several_directories() -> None:
    assert verify_review({**COMPLETE, "dirs": []}) == {
        "partial": True,
        "reasons": ["no code_reviews/PR<N>-* directory"],
    }
    several = verify_review({**COMPLETE, "dirs": ["x", "y"]})
    assert several["partial"] is True
    assert several["reasons"] == [
        "more than one review directory: x, y (a retitled PR leaves the old one behind)"
    ]


def test_verify_review_names_each_missing_agent_an_absent_list_and_an_absent_review() -> None:
    assert verify_review({**COMPLETE, "findingsPresent": {"a": True}})["reasons"] == [
        "MISSING: b returned no findings"
    ]
    without_list: VerifyInput = {**COMPLETE}
    del without_list["agentsLaunched"]
    assert verify_review(without_list)["reasons"] == ["agents-launched.txt is absent"]
    assert verify_review({**COMPLETE, "agentsLaunched": [], "findingsPresent": {}})["reasons"] == [
        "agents-launched.txt is empty"
    ]
    assert verify_review({**COMPLETE, "consolidated": ""})["reasons"] == [
        "the consolidated review is absent or empty"
    ]


def test_verify_review_reports_a_consolidated_review_with_no_tier_or_head_line() -> None:
    stripped = CONSOLIDATED.replace("Stakes tier: code\n", "").replace("Head: abc1234def\n", "")

    result = verify_review({**COMPLETE, "consolidated": stripped})

    assert result["reasons"] == [
        "no `Stakes tier:` line in the consolidated review",
        "no `Head:` line in the consolidated review",
    ]
    assert "tier" not in result
    assert "actionable" not in result


def test_verify_review_is_partial_when_the_matrix_cannot_be_read() -> None:
    result = verify_review(
        {
            **COMPLETE,
            "consolidated": with_matrix(
                "## Issue Matrix\n| # | Severity | In PR Scope? | Actionable? |"
                "\n|---|---|---|---|\n| 1 | Critical | Yes |"
            ),
        }
    )

    assert result["partial"] is True
    assert result["reasons"] == ['Issue Matrix row "1" has 3 cells, expected 4']
    assert result["actionable"] == 0


def test_verify_review_is_partial_when_the_comment_is_missing() -> None:
    assert verify_review({**COMPLETE, "commentCount": 0})["reasons"] == [
        "the review comment is not on the PR"
    ]


def test_verify_review_allows_a_head_moved_only_by_the_queue_commit() -> None:
    moved: VerifyInput = {**COMPLETE, "headRefOid": "fff9999"}

    assert verify_review({**moved, "changedSinceHead": ["docs/todo.md"]})["partial"] is False
    assert verify_review({**moved, "changedSinceHead": []})["partial"] is False

    stale = verify_review({**moved, "changedSinceHead": ["docs/todo.md", "lib/a.py"]})
    assert stale["partial"] is True
    assert stale["reasons"] == ["Head: abc1234def is stale -- the PR head fff9999 changed lib/a.py"]
    # D3: a review artifact is not a workflow path here.
    assert verify_review({**moved, "changedSinceHead": ["code_reviews/PR9-x/a.md"]})["partial"]
    assert verify_review({**moved, "headDiffFailed": True})["reasons"] == [
        "Head: abc1234def differs from the PR head fff9999 and the difference could not be read"
    ]
    assert verify_review(moved)["reasons"] == [
        "Head: abc1234def differs from the PR head fff9999 and the difference could not be read"
    ]


def fake_gh(head: str = "abc1234def", comments: str = "1") -> Callable[[list[str]], str]:
    def gh(args: list[str]) -> str:
        return head if "headRefOid" in args else comments

    return gh


def _on_disk(
    tmp_path: Path, *, consolidated: str = CONSOLIDATED, validated_findings: str | None = "[]"
) -> Path:
    """A review directory as the cold fork leaves it, plus two decoys: a
    file (not a directory) and another PR's directory. ``validated_findings=None``
    omits ``validated-findings.json`` (the absent case); pass a string, including
    ``""``, to control its content."""
    reviews = tmp_path / "code_reviews"
    review = reviews / "PR9-x"
    review.mkdir(parents=True)
    (reviews / "PR9-not-a-directory").write_text("")
    (reviews / "PR10-y").mkdir()
    (review / "agents-launched.txt").write_text("a\n\n  b  \n")
    (review / "a.md").write_text("# findings\n")
    (review / "b.md").write_text("")
    (review / "PR9-CONSOLIDATED-REVIEW.md").write_text(consolidated)
    if validated_findings is not None:
        (review / "validated-findings.json").write_text(validated_findings)
    return review


def test_verify_main_reads_the_review_off_disk_and_the_head_and_comments_off_github(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _on_disk(tmp_path)
    monkeypatch.chdir(tmp_path)
    calls: list[list[str]] = []

    def gh(args: list[str]) -> str:
        calls.append(args)
        return "abc1234def" if "headRefOid" in args else "1"

    assert verify_main(["9"], gh=gh, git=fail_git) == 0
    assert calls == [
        ["pr", "view", "9", "--json", "headRefOid", "-q", ".headRefOid"],
        [
            "pr",
            "view",
            "9",
            "--json",
            "comments",
            "-q",
            f'[.comments[].body | select(startswith("## Code Review — PR #{9}"))] | length',
        ],
    ]
    assert json.loads(capsys.readouterr().out) == {
        "partial": True,
        "reasons": ["MISSING: b returned no findings"],
        "dir": "code_reviews/PR9-x",
        "tier": "code",
        "head": "abc1234def",
        "actionable": 2,
        "bySeverity": {"Critical": 1, "High": 2, "Medium": 1, "Low": 1},
        "rows": 5,
    }


def test_verify_main_without_a_code_reviews_directory_is_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)

    assert verify_main(["9"], gh=fake_gh(comments=""), git=fail_git) == 0
    assert json.loads(capsys.readouterr().out) == {
        "partial": True,
        "reasons": ["no code_reviews/PR<N>-* directory"],
    }


def test_verify_main_reports_more_than_one_review_directory_for_a_retitled_pr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "code_reviews" / "PR9-old-title").mkdir(parents=True)
    (tmp_path / "code_reviews" / "PR9-new-title").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)

    assert verify_main(["9"], gh=fake_gh(), git=fail_git) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["partial"] is True
    assert out["reasons"] == [
        "more than one review directory: code_reviews/PR9-new-title, code_reviews/PR9-old-title "
        "(a retitled PR leaves the old one behind)"
    ]


def test_verify_main_diffs_a_stale_head_against_the_pr_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _on_disk(tmp_path)
    monkeypatch.chdir(tmp_path)
    calls: list[list[str]] = []

    def git(args: list[str]) -> str:
        calls.append(args)
        return "docs/todo.md\n\nsamantha_server/a.py\n"

    assert verify_main(["9"], gh=fake_gh(head="fff9999"), git=git) == 0
    assert calls == [
        ["fetch", "--quiet", "origin"],
        ["merge-base", "--is-ancestor", "abc1234def", "fff9999"],
        ["diff", "--name-only", "abc1234def..fff9999"],
    ]
    assert json.loads(capsys.readouterr().out)["reasons"] == [
        "MISSING: b returned no findings",
        "Head: abc1234def is stale -- the PR head fff9999 changed samantha_server/a.py",
    ]


def test_verify_main_reports_a_head_that_is_not_an_ancestor_of_the_pr_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A force-push, or a change-and-revert, can leave an empty net diff between the
    stamped head and the PR head -- ``head_is_current`` alone would wrongly pass that
    as current, so the ancestor check must catch it first."""
    _on_disk(tmp_path)
    monkeypatch.chdir(tmp_path)
    calls: list[list[str]] = []

    def git(args: list[str]) -> str:
        calls.append(args)
        if "--is-ancestor" in args:
            raise subprocess.CalledProcessError(1, ["git", *args])
        return ""

    assert verify_main(["9"], gh=fake_gh(head="fff9999"), git=git) == 0
    assert calls == [
        ["fetch", "--quiet", "origin"],
        ["merge-base", "--is-ancestor", "abc1234def", "fff9999"],
        ["diff", "--name-only", "abc1234def..fff9999"],
    ]
    assert json.loads(capsys.readouterr().out)["reasons"] == [
        "MISSING: b returned no findings",
        "Head: abc1234def is not an ancestor of the PR head fff9999 (force-pushed or rewritten)",
    ]


def test_verify_main_treats_a_merge_base_error_as_an_unreadable_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--is-ancestor`` exits 1 for "not an ancestor" but any other nonzero exit is a
    genuine git failure (e.g. an unknown object), not a force-push signal."""
    _on_disk(tmp_path)
    monkeypatch.chdir(tmp_path)

    def git(args: list[str]) -> str:
        if "--is-ancestor" in args:
            raise subprocess.CalledProcessError(128, ["git", *args], stderr="fatal: bad object")
        return ""

    assert verify_main(["9"], gh=fake_gh(head="fff9999"), git=git) == 0
    assert json.loads(capsys.readouterr().out)["reasons"][1] == (
        "Head: abc1234def differs from the PR head fff9999 and the difference could not be read"
        " -- fatal: bad object"
    )


def test_verify_main_reports_a_head_diff_that_could_not_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _on_disk(tmp_path)
    monkeypatch.chdir(tmp_path)

    assert verify_main(["9"], gh=fake_gh(head="fff9999"), git=fail_git) == 0
    assert json.loads(capsys.readouterr().out)["reasons"][1] == (
        "Head: abc1234def differs from the PR head fff9999 and the difference could not be read"
    )


def test_verify_main_tolerates_a_directory_without_a_launch_list_or_a_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "code_reviews" / "PR9-x").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)

    assert verify_main(["9"], gh=fake_gh(), git=fail_git) == 0
    assert json.loads(capsys.readouterr().out)["reasons"] == [
        "agents-launched.txt is absent",
        "validated-findings.json is absent or empty",
        "the consolidated review is absent or empty",
    ]


def test_verify_main_reports_an_empty_agents_launched_list_instead_of_a_clean_fan_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _on_disk(tmp_path)
    (tmp_path / "code_reviews" / "PR9-x" / "agents-launched.txt").write_text("\n  \n")
    monkeypatch.chdir(tmp_path)

    assert verify_main(["9"], gh=fake_gh(), git=fail_git) == 0
    assert "agents-launched.txt is empty" in json.loads(capsys.readouterr().out)["reasons"]


def test_verify_main_reports_a_missing_validated_findings_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _on_disk(tmp_path, validated_findings=None)
    monkeypatch.chdir(tmp_path)

    assert verify_main(["9"], gh=fake_gh(), git=fail_git) == 0
    assert (
        "validated-findings.json is absent or empty"
        in json.loads(capsys.readouterr().out)["reasons"]
    )


def test_verify_main_reports_an_empty_validated_findings_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _on_disk(tmp_path, validated_findings="")
    monkeypatch.chdir(tmp_path)

    assert verify_main(["9"], gh=fake_gh(), git=fail_git) == 0
    assert (
        "validated-findings.json is absent or empty"
        in json.loads(capsys.readouterr().out)["reasons"]
    )


def test_verify_main_reports_unparseable_json_in_the_validated_findings_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _on_disk(tmp_path, validated_findings="{not json")
    monkeypatch.chdir(tmp_path)

    assert verify_main(["9"], gh=fake_gh(), git=fail_git) == 0
    assert (
        "validated-findings.json is not valid JSON"
        in json.loads(capsys.readouterr().out)["reasons"]
    )


def test_verify_main_reads_sys_argv_when_argv_is_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["review.verify", "9"])

    assert verify_main(gh=fake_gh(), git=fail_git) == 0
    assert json.loads(capsys.readouterr().out)["partial"] is True


@pytest.mark.parametrize("argv", [[], ["not-a-number"]])
def test_verify_main_without_a_pr_number_prints_usage_and_returns_2(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    def unreachable_gh(_args: list[str]) -> str:
        raise AssertionError("gh must not run on a usage error")

    assert verify_main(argv, gh=unreachable_gh, git=fail_git) == 2
    assert capsys.readouterr().err.strip() == "usage: verify.py <PR number>"


def failing_gh(stderr: str = "") -> Callable[[list[str]], str]:
    def gh(args: list[str]) -> str:
        raise subprocess.CalledProcessError(1, ["gh", *args], stderr=stderr)

    return gh


def test_verify_main_reports_a_gh_failure_as_partial_instead_of_raising(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)

    assert verify_main(["9"], gh=failing_gh(), git=fail_git) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["partial"] is True
    assert len(out["reasons"]) == 1
    assert "gh pr view 9 failed" in out["reasons"][0]


def test_verify_main_includes_captured_stderr_in_a_gh_failure_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)

    assert verify_main(["9"], gh=failing_gh(stderr="HTTP 401: Bad credentials"), git=fail_git) == 0
    out = json.loads(capsys.readouterr().out)
    assert "HTTP 401: Bad credentials" in out["reasons"][0]


def test_verify_main_includes_captured_stderr_in_a_stale_head_unreadable_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _on_disk(tmp_path)
    monkeypatch.chdir(tmp_path)

    def git(args: list[str]) -> str:
        raise subprocess.CalledProcessError(128, ["git", *args], stderr="fatal: no route to host")

    assert verify_main(["9"], gh=fake_gh(head="fff9999"), git=git) == 0
    assert json.loads(capsys.readouterr().out)["reasons"][1] == (
        "Head: abc1234def differs from the PR head fff9999 and the difference could not be read"
        " -- fatal: no route to host"
    )


def test_run_gh_and_run_git_shell_out_and_return_stripped_stdout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="abc1234def\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert run_gh(["pr", "view", "9"]) == "abc1234def"
    assert run_git(["fetch", "--quiet", "origin"]) == "abc1234def"
    assert calls == [["gh", "pr", "view", "9"], ["git", "fetch", "--quiet", "origin"]]
