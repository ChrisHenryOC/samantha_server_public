"""Unit tests for the reviewer-selection harness.

Ports ``chenry_research``'s ``tests/review/select.test.ts`` -- both the
``globToRegExp`` cases (the little glob lives in ``review/globs.py`` here, so
it does not shadow the stdlib ``glob``) and the ``selectReviewers`` cases,
adapted to this repo's paths and to the owner's review policy.
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from review.globs import glob_to_regex, matches_any
from review.select import BASE_AGENTS, KEYWORD_AGENTS, main, run_gh, select_reviewers


def test_glob_spans_directories_with_double_star_and_stays_in_a_segment_with_single() -> None:
    assert glob_to_regex("samantha_server/**").match("samantha_server/rules/engine.py")
    assert glob_to_regex("**/*.md").match("README.md")
    assert glob_to_regex("**/*.md").match("docs/a/b.md")
    assert glob_to_regex("**/test_*.py").match("tests/engine/test_x.py")
    assert glob_to_regex("app/**/*.tsx").match("app/i/[token]/ChatScreen.tsx")
    assert glob_to_regex("*.md").match("docs/a.md") is None
    assert glob_to_regex("eslint.config.*").match("eslint.config.mjs")


def test_matches_any_returns_the_first_matching_pattern_or_none() -> None:
    assert matches_any("x.py", ["a/**", "**/*.py"]) == "**/*.py"
    assert matches_any("x.py", ["a/**"]) is None


def test_docs_only_when_every_path_is_markdown_or_under_docs_and_none_is_code_bearing() -> None:
    selection = select_reviewers(["docs/plans/x.md", "README.md"])

    assert selection["tier"] == "docs-only"
    assert selection["docsOnly"] is True
    assert selection["agents"] == ["documentation-accuracy-reviewer"]


def test_a_slash_command_a_hook_or_codeowners_is_markdown_shaped_but_code_bearing() -> None:
    assert select_reviewers([".claude/commands/merge-pr.md"])["tier"] == "code"
    assert select_reviewers([".githooks/pre-push"])["tier"] == "code"
    assert select_reviewers([".github/CODEOWNERS"])["tier"] == "code"


def test_code_gets_the_base_four_and_nothing_else_when_no_conditional_path_is_touched() -> None:
    selection = select_reviewers(["samantha_server/engine/x.py", "tests/engine/test_x.py"])

    assert selection["tier"] == "code"
    assert selection["agents"] == list(BASE_AGENTS)
    assert "security-code-reviewer" not in selection["matched"]


def test_security_is_added_when_a_security_sensitive_path_changed() -> None:
    selection = select_reviewers(["samantha_server/config.py"])

    assert selection["agents"] == [*BASE_AGENTS, "security-code-reviewer"]
    assert selection["matched"]["security-code-reviewer"] == ["samantha_server/config.py"]


def test_performance_type_design_and_documentation_on_a_code_pr_are_keyword_only() -> None:
    selection = select_reviewers(["samantha_server/rules/compile.py", "docs/notes.md"])

    assert "performance-reviewer" not in selection["agents"]
    assert "type-design-reviewer" not in selection["agents"]
    assert "documentation-accuracy-reviewer" not in selection["agents"]
    assert select_reviewers(["samantha_server/rules/compile.py"], ["types", "perf"])["agents"] == [
        "type-design-reviewer",
        "performance-reviewer",
    ]


def test_aspect_keywords_override_the_tier_and_unknown_ones_are_reported() -> None:
    selection = select_reviewers(["docs/a.md"], ["Security", "tests", "bogus"])

    assert selection["tier"] == "docs-only"
    assert selection["agents"] == ["security-code-reviewer", "test-coverage-reviewer"]
    assert selection["keywordsUsed"] == ["Security", "tests"]
    assert selection["unknownKeywords"] == ["bogus"]


def test_keyword_agents_are_de_duplicated_preserving_first_seen_order() -> None:
    selection = select_reviewers(["samantha_server/a.py"], ["perf", "quality", "performance"])

    assert selection["agents"] == ["performance-reviewer", "code-quality-reviewer"]
    assert selection["keywordsUsed"] == ["perf", "quality", "performance"]


@pytest.mark.parametrize("keyword,agent", list(KEYWORD_AGENTS.items()))
def test_every_keyword_agents_alias_selects_its_mapped_reviewer(keyword: str, agent: str) -> None:
    assert select_reviewers(["samantha_server/a.py"], [keyword])["agents"] == [agent]


def test_an_empty_change_set_is_a_code_pr_not_docs_only() -> None:
    assert select_reviewers([])["tier"] == "code"
    assert select_reviewers([])["docsOnly"] is False


@pytest.mark.parametrize(
    "path",
    [
        ".githooks/pre-push",
        ".claude/commands/merge-pr.md",
        "samantha_server/engine/x.py",
        "tests/engine/test_x.py",
        "scripts/ci/run.sh",
        "charts/chart1_parity.py",
        "pyproject.toml",
        "uv.lock",
        ".markdownlint.jsonc",
        ".gitleaksignore",
        ".github/CODEOWNERS",
    ],
)
def test_each_code_bearing_path_alone_flips_a_docs_change_set_to_code(path: str) -> None:
    selection = select_reviewers(["docs/plans/x.md", path])

    assert selection["tier"] == "code"
    assert selection["matched"]["code-bearing"] == [path]


def test_markdown_under_a_code_bearing_tree_is_code_but_a_docs_page_alone_is_not() -> None:
    assert select_reviewers(["charts/README.md"])["tier"] == "code"
    assert select_reviewers(["docs/todo.md"])["tier"] == "docs-only"


@pytest.mark.parametrize(
    "path",
    [
        "samantha_server/config.py",
        "samantha_server/receipts/store.py",
        "samantha_server/llm/client.py",
        "samantha_server/api/rbac.py",
        ".env.example",
        ".github/CODEOWNERS",
    ],
)
def test_each_security_sensitive_path_alone_adds_the_security_reviewer(path: str) -> None:
    selection = select_reviewers([path])

    assert selection["agents"] == [*BASE_AGENTS, "security-code-reviewer"]
    assert selection["matched"]["security-code-reviewer"] == [path]


def test_the_signing_and_phi_boundary_files_trip_security_and_are_named_in_matched() -> None:
    selection = select_reviewers(
        ["samantha_server/receipts/signing.py", "samantha_server/llm/phi.py"]
    )

    assert selection["agents"] == [*BASE_AGENTS, "security-code-reviewer"]
    assert selection["matched"]["security-code-reviewer"] == [
        "samantha_server/receipts/signing.py",
        "samantha_server/llm/phi.py",
    ]


@pytest.mark.parametrize("keyword", ["invariant", "invariants"])
def test_the_invariant_keywords_map_to_the_workflow_logic_reviewer(keyword: str) -> None:
    assert select_reviewers(["samantha_server/a.py"], [keyword])["agents"] == [
        "workflow-logic-reviewer"
    ]


@pytest.mark.parametrize(
    "agent",
    ["performance-reviewer", "type-design-reviewer", "documentation-accuracy-reviewer"],
)
def test_the_keyword_only_reviewers_stay_off_a_code_pr_that_also_changed_docs(agent: str) -> None:
    selection = select_reviewers(
        ["samantha_server/config.py", "docs/plans/x.md", "README.md", "charts/README.md"]
    )

    assert selection["tier"] == "code"
    assert agent not in selection["agents"]


def test_main_prints_the_pr_number_the_path_count_and_the_selection(
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[list[str]] = []

    def fake_gh(args: list[str]) -> str:
        calls.append(args)
        return "docs/plans/x.md\n\n  README.md  \n"

    assert main(["7"], gh=fake_gh) == 0
    assert calls == [["pr", "diff", "7", "--name-only"]]
    assert json.loads(capsys.readouterr().out) == {
        "pr": 7,
        "changedPaths": 2,
        "tier": "docs-only",
        "docsOnly": True,
        "agents": ["documentation-accuracy-reviewer"],
        "matched": {},
        "keywordsUsed": [],
        "unknownKeywords": [],
    }


def test_main_passes_trailing_tokens_through_as_aspect_keywords(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["7", "types"], gh=lambda _args: "samantha_server/a.py\n") == 0
    assert json.loads(capsys.readouterr().out)["agents"] == ["type-design-reviewer"]


def test_main_reads_sys_argv_when_argv_is_none(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["review.select", "7"])

    assert main(gh=lambda _args: "samantha_server/a.py\n") == 0
    assert json.loads(capsys.readouterr().out)["pr"] == 7


@pytest.mark.parametrize("argv", [[], ["not-a-number"]])
def test_main_without_a_pr_number_prints_usage_and_returns_2(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    def unreachable_gh(_args: list[str]) -> str:
        raise AssertionError("gh must not run on a usage error")

    assert main(argv, gh=unreachable_gh) == 2
    assert capsys.readouterr().err.strip() == "usage: select.py <PR number> [aspect keywords...]"


def test_main_prints_the_gh_failure_including_stderr_and_returns_a_non_zero_code(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def failing_gh(_args: list[str]) -> str:
        raise subprocess.CalledProcessError(1, ["gh", "pr", "diff"], output="", stderr="no PR#7\n")

    result = main(["7"], gh=failing_gh)

    assert result != 0
    assert capsys.readouterr().err.strip() == "error: gh pr diff 7 failed: no PR#7"


def test_run_gh_shells_out_to_gh_and_returns_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="a.py\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert run_gh(["pr", "diff", "7", "--name-only"]) == "a.py\n"
    assert calls == [["gh", "pr", "diff", "7", "--name-only"]]
