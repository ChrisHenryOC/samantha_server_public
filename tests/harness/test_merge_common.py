"""Unit tests for the plumbing ``merge.premerge`` and ``merge.postmerge`` share."""

from __future__ import annotations

import subprocess

import pytest
from merge.common import (
    CommandError,
    State,
    check,
    parse_pr_number,
    run_live,
    state_path,
    tail,
)

from tests.harness.merge_fakes import FakeRun


class TestRunLive:
    def test_returns_the_exit_code_and_both_streams(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args, 3, stdout="out", stderr="err")

        monkeypatch.setattr(subprocess, "run", fake_run)

        assert run_live(["git", "status"]) == (3, "out", "err")

    def test_a_missing_binary_reads_as_a_failed_command_not_a_traceback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            raise FileNotFoundError("gh: not installed")

        monkeypatch.setattr(subprocess, "run", fake_run)

        code, stdout, stderr = run_live(["gh", "pr", "view"])

        assert (code, stdout) == (127, "")
        assert "not installed" in stderr


class TestTail:
    def test_keeps_only_the_last_lines_of_a_long_pre_push_gate_dump(self) -> None:
        text = "\n".join(f"line {i}" for i in range(100))

        out = tail(text, 40)

        assert out.splitlines()[0] == "line 60"
        assert out.splitlines()[-1] == "line 99"

    def test_leaves_short_text_alone_and_strips_the_trailing_newline(self) -> None:
        assert tail("a\nb\n", 40) == "a\nb"


class TestCheck:
    def test_returns_stdout_on_success(self) -> None:
        assert check(FakeRun({("git", "x"): (0, "ok\n", "")}), ["git", "x"]) == "ok\n"

    def test_raises_naming_the_command_and_its_stderr(self) -> None:
        run = FakeRun({("git", "x", "y"): (1, "", "boom\n")})

        with pytest.raises(CommandError) as err:
            check(run, ["git", "x", "y"])

        assert "git x y" in str(err.value)
        assert "boom" in str(err.value)


class TestParsePrNumber:
    def test_takes_the_bare_number(self) -> None:
        assert parse_pr_number(["269"]) == (269, [])

    def test_tolerates_the_chain_form_and_returns_the_other_tokens(self) -> None:
        assert parse_pr_number(["269 auto"]) == (269, [])
        assert parse_pr_number(["269", "full"]) == (269, ["full"])

    def test_is_none_without_a_number(self) -> None:
        assert parse_pr_number([]) is None
        assert parse_pr_number(["auto", "full"]) is None


class TestStatePath:
    def test_resolves_through_git_so_worktrees_get_their_own_gitdir(self) -> None:
        run = FakeRun(
            {("git", "rev-parse", "--git-path", "merge-pr-7.json"): (0, "x/merge-pr-7.json\n", "")}
        )

        assert state_path(run, 7) == "x/merge-pr-7.json"


class TestState:
    def test_round_trips_through_json(self) -> None:
        state = State(branch="b", just_closed=[1], unconfirmed=[2], skipped=["s"])

        assert State.from_json(state.to_json()) == state

    @pytest.mark.parametrize(
        "text",
        [
            "not json",
            "[]",
            '{"branch": 1, "justClosed": [], "unconfirmed": [], "skipped": []}',
            '{"branch": "b", "justClosed": ["x"], "unconfirmed": [], "skipped": []}',
            '{"branch": "b", "justClosed": [], "unconfirmed": "x", "skipped": []}',
            '{"branch": "b", "justClosed": [], "unconfirmed": [], "skipped": [1]}',
            '{"branch": "b"}',
        ],
    )
    def test_is_none_for_anything_that_is_not_a_state_file(self, text: str) -> None:
        assert State.from_json(text) is None
