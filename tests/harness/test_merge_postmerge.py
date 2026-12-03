"""Unit tests for ``merge.postmerge`` -- the scripted last half of
``/merge-pr`` (verify the merge landed, sync main, clean up, suggest next).

The runner is faked throughout: no test shells out to ``git`` or ``gh``.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from merge import postmerge as postmerge_module
from merge.common import State
from merge.postmerge import (
    _copy_to_clipboard,
    _delete_state,
    _live_next,
    _read_state,
    main,
    postmerge,
)
from todo.next import NextResult

from tests.harness.merge_fakes import FakeRun, Result

STATE_PATH = "/gitdir/merge-pr-269.json"
VIEW = ("gh", "pr", "view", "269")
STATE = State(branch="feature/x", just_closed=[1], unconfirmed=[12], skipped=["s"])


def make_run(responses: dict[tuple[str, ...], Result | list[Result]] | None = None) -> FakeRun:
    base: dict[tuple[str, ...], Result | list[Result]] = {
        VIEW: (0, '{"state": "MERGED"}', ""),
        ("git", "rev-parse", "--git-path"): (0, STATE_PATH + "\n", ""),
    }
    base.update(responses or {})
    return FakeRun(base)


class Harness:
    def __init__(
        self, state_text: str | None = STATE.to_json(), result: NextResult | None = None
    ) -> None:
        self.state_text = state_text
        self.result = result or NextResult(
            selected={"issue": 7, "title": "Seven"}, line="Next: GH-7 (Seven)"
        )
        self.deleted: list[str] = []
        self.next_error: Exception | None = None
        self.read_error: Exception | None = None
        self.delete_error: Exception | None = None
        self.next_calls: list[tuple[list[int], list[int], list[str]]] = []
        self.copy_calls: list[str] = []
        #: ``None`` is a successful copy; a string is the failure reason.
        self.copy_error: str | None = None

    def read_state(self, path: str) -> str | None:
        assert path == STATE_PATH
        if self.read_error:
            raise self.read_error
        return self.state_text

    def delete_state(self, path: str) -> None:
        if self.delete_error:
            raise self.delete_error
        self.deleted.append(path)

    def next_fn(
        self, just_closed: list[int], unconfirmed: list[int], skipped: list[str]
    ) -> NextResult:
        self.next_calls.append((just_closed, unconfirmed, skipped))
        if self.next_error:
            raise self.next_error
        return self.result

    def copy(self, text: str) -> str | None:
        self.copy_calls.append(text)
        return self.copy_error


def go(run: FakeRun, harness: Harness | None = None) -> dict[str, object]:
    h = harness or Harness()
    return postmerge(
        269,
        run=run,
        read_state=h.read_state,
        delete_state=h.delete_state,
        next_fn=h.next_fn,
        copy=h.copy,
    )


def report_of(out: dict[str, object]) -> list[str]:
    report = out["report"]
    assert isinstance(report, list)
    return report


class TestDone:
    def test_syncs_main_in_order_then_deletes_the_branch(self) -> None:
        run = make_run()

        out = go(run)

        assert out["outcome"] == "done"
        assert [c for c in run.calls if c[0] == "git" and c[1] != "rev-parse"] == [
            ["git", "checkout", "main"],
            ["git", "pull", "origin", "main"],
            ["git", "fetch", "--prune", "origin"],
            ["git", "branch", "-d", "feature/x"],
            ["git", "ls-remote", "--heads", "origin", "feature/x"],
        ]

    def test_asks_for_the_next_issue_with_the_persisted_state_then_deletes_it(self) -> None:
        h = Harness()

        out = go(make_run(), h)

        assert h.next_calls == [([1], [12], ["s"])]
        assert h.deleted == [STATE_PATH]
        assert out["pr"] == 269
        assert out["next"] == {
            "selected": {"issue": 7, "title": "Seven"},
            "candidates": [],
            "skippedRows": [],
            "warnings": [],
            "line": "Next: GH-7 (Seven)",
        }
        assert out["nextCommand"] == "/issue 7 auto"

    def test_the_report_is_the_merged_line_then_the_next_line(self) -> None:
        assert report_of(go(make_run())) == [
            "PR #269 merged. On branch main.",
            "Next: GH-7 (Seven)",
            "Copied /issue 7 auto to the clipboard.",
        ]

    def test_when_nothing_is_selected_the_report_lists_every_skipped_row_and_warning(self) -> None:
        h = Harness(
            result=NextResult(
                skipped_rows=[
                    {"issue": 3, "reason": "In review"},
                    {"issue": 4, "reason": "depends on GH-3, still open"},
                ],
                warnings=["GH-9: dependency stated in prose, not checkable"],
                line="Next: none eligible",
            )
        )

        assert report_of(go(make_run(), h)) == [
            "PR #269 merged. On branch main.",
            "Next: none eligible",
            "GH-3: In review",
            "GH-4: depends on GH-3, still open",
            "Warning: GH-9: dependency stated in prose, not checkable",
        ]

    def test_warnings_are_reported_even_when_an_issue_is_selected(self) -> None:
        # cross_check passes over a candidate GitHub says is closed and warns;
        # the pick it lands on must not swallow that warning.
        h = Harness(
            result=NextResult(
                selected={"issue": 8, "title": "Eight"},
                warnings=["GH-7 is CLOSED on GitHub"],
                line="Next: GH-8 (Eight)",
            )
        )

        assert report_of(go(make_run(), h)) == [
            "PR #269 merged. On branch main.",
            "Next: GH-8 (Eight)",
            "Copied /issue 8 auto to the clipboard.",
            "Warning: GH-7 is CLOSED on GitHub",
        ]


class TestCopyNextCommand:
    """The owner pastes the next ``/issue N auto`` into a fresh session, so a
    selected issue's command goes to the clipboard. Anything else leaves the
    clipboard alone: a stale command is worse than none."""

    def test_a_selected_issue_copies_its_command_once(self) -> None:
        h = Harness()

        go(make_run(), h)

        assert h.copy_calls == ["/issue 7 auto"]

    def test_a_failed_copy_says_to_run_it_by_hand_and_never_changes_the_outcome(self) -> None:
        h = Harness()
        h.copy_error = "pbcopy timed out after 5s"

        out = go(make_run(), h)

        assert out["outcome"] == "done"
        assert report_of(out)[:3] == [
            "PR #269 merged. On branch main.",
            "Next: GH-7 (Seven)",
            "Clipboard copy failed (pbcopy timed out after 5s); run /issue 7 auto by hand.",
        ]

    def test_nothing_eligible_leaves_the_clipboard_alone(self) -> None:
        h = Harness(result=NextResult(line="Next: none eligible"))

        out = go(make_run(), h)

        assert h.copy_calls == []
        assert out["nextCommand"] is None
        assert not any("clipboard" in line.lower() for line in report_of(out))

    def test_an_unreadable_queue_leaves_the_clipboard_alone(self) -> None:
        h = Harness()
        h.next_error = ValueError("bad row")

        out = go(make_run(), h)

        assert h.copy_calls == []
        assert out["nextCommand"] is None

    def test_a_stop_has_no_next_command_and_copies_nothing(self) -> None:
        h = Harness(state_text=None)

        out = go(make_run(), h)

        assert h.copy_calls == []
        assert out.get("nextCommand") is None


class TestCopyToClipboard:
    def test_pipes_the_text_to_pbcopy_and_reports_success_on_exit_0(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, object] = {}

        def fake_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            seen.update(argv=argv, **kwargs)
            return subprocess.CompletedProcess(argv, 0)

        monkeypatch.setattr(postmerge_module.subprocess, "run", fake_run)

        assert _copy_to_clipboard("/issue 7 auto") is None
        assert seen == {
            "argv": ["pbcopy"],
            "input": "/issue 7 auto",
            "text": True,
            "check": False,
            "capture_output": True,
            "timeout": 5,
        }

    def test_a_non_zero_exit_is_a_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            postmerge_module.subprocess,
            "run",
            lambda argv, **kwargs: subprocess.CompletedProcess(
                argv, 1, stdout="", stderr="no pasteboard\n"
            ),
        )

        assert _copy_to_clipboard("x") == "pbcopy exited 1: no pasteboard"

    def test_a_non_zero_exit_without_stderr_still_names_the_code(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            postmerge_module.subprocess,
            "run",
            lambda argv, **kwargs: subprocess.CompletedProcess(argv, 1, stdout="", stderr=""),
        )

        assert _copy_to_clipboard("x") == "pbcopy exited 1"

    def test_a_missing_pbcopy_is_a_failure_not_a_raise(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def missing(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            raise FileNotFoundError("pbcopy")

        monkeypatch.setattr(postmerge_module.subprocess, "run", missing)

        assert _copy_to_clipboard("x") == "pbcopy not available: pbcopy"

    def test_a_hung_pbcopy_times_out_as_a_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Over SSH or outside the Aqua session pbcopy can block on the
        # pasteboard server; the merge already landed, so it must not hang.
        def hung(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(argv, 5)

        monkeypatch.setattr(postmerge_module.subprocess, "run", hung)

        assert _copy_to_clipboard("x") == "pbcopy timed out after 5s"


class TestBranchDelete:
    def test_a_branch_that_is_already_gone_is_silent(self) -> None:
        run = make_run({("git", "branch"): (1, "", "error: branch 'feature/x' not found.")})

        assert report_of(go(run)) == [
            "PR #269 merged. On branch main.",
            "Next: GH-7 (Seven)",
            "Copied /issue 7 auto to the clipboard.",
        ]

    def test_any_other_failure_is_reported_with_its_stderr_and_never_stops(self) -> None:
        run = make_run({("git", "branch"): (1, "", "error: not fully merged")})

        out = go(run)

        assert out["outcome"] == "done"
        assert "`git branch -d feature/x` failed: error: not fully merged" in report_of(out)


class TestRemoteBranch:
    """``gh pr merge --delete-branch`` can land the merge and still fail to
    delete the head branch; a failure ``postmerge`` proceeds past, so it is the
    one place left to notice the branch is still on the remote."""

    def test_a_remote_branch_that_survived_the_merge_is_reported(self) -> None:
        run = make_run({("git", "ls-remote"): (0, "abc123\trefs/heads/feature/x\n", "")})

        out = go(run)

        assert out["outcome"] == "done"
        assert (
            "Remote branch feature/x still exists; delete it by hand: "
            "git push origin --delete feature/x"
        ) in report_of(out)

    def test_a_failed_lookup_is_silent_and_never_stops(self) -> None:
        run = make_run({("git", "ls-remote"): (128, "", "fatal: unable to access")})

        assert report_of(go(run)) == [
            "PR #269 merged. On branch main.",
            "Next: GH-7 (Seven)",
            "Copied /issue 7 auto to the clipboard.",
        ]


class TestPostMergeFailures:
    """The merge has landed by the time ``next_fn`` and ``delete_state`` run,
    so neither may turn into a traceback: the outcome stays ``done``."""

    @pytest.mark.parametrize("error", [ValueError("bad row 3"), OSError("no such file")])
    def test_an_unreadable_queue_still_finishes_and_says_why(self, error: Exception) -> None:
        h = Harness()
        h.next_error = error

        out = go(make_run(), h)

        assert out["outcome"] == "done"
        assert out["next"] is None
        assert report_of(out)[-1] == f"Next: not selected \u2014 could not read the queue: {error}"
        assert h.deleted == [STATE_PATH]

    def test_a_state_file_that_cannot_be_removed_is_reported_not_raised(self) -> None:
        h = Harness()
        h.delete_error = OSError("permission denied")

        out = go(make_run(), h)

        assert out["outcome"] == "done"
        assert report_of(out)[-1] == (
            f"Could not remove the state file {STATE_PATH}: permission denied; delete it by hand."
        )

    def test_an_unreadable_state_file_stops_naming_its_path(self) -> None:
        h = Harness()
        h.read_error = OSError("permission denied")

        out = go(make_run(), h)

        assert out["outcome"] == "stop"
        assert out["reason"] == f"Could not read the state file {STATE_PATH}: permission denied"


class TestStops:
    def test_without_a_state_file_it_says_to_run_premerge_first(self) -> None:
        h = Harness(state_text=None)

        out = go(make_run(), h)

        assert out["outcome"] == "stop"
        assert "merge.premerge 269" in str(out["reason"])
        assert h.next_calls == []

    def test_an_unreadable_state_file_stops_the_same_way(self) -> None:
        out = go(make_run(), Harness(state_text="garbage"))

        assert out["outcome"] == "stop"
        assert "merge.premerge 269" in str(out["reason"])

    def test_an_unresolvable_state_path_stops(self) -> None:
        out = go(make_run({("git", "rev-parse", "--git-path"): (1, "", "not a repo")}))

        assert out["outcome"] == "stop"
        assert "rev-parse" in str(out["reason"])

    def test_an_unmerged_pr_stops_and_leaves_main_alone(self) -> None:
        run = make_run({VIEW: (0, '{"state": "OPEN"}', "")})
        h = Harness()

        out = go(run, h)

        assert out["outcome"] == "stop"
        assert out["reason"] == "PR #269 is OPEN; not merged"
        assert not run.ran("git", "checkout")
        assert h.deleted == []

    @pytest.mark.parametrize("stdout", ["not json", "[]", '{"state": 1}'])
    def test_unparseable_pr_state_stops(self, stdout: str) -> None:
        out = go(make_run({VIEW: (0, stdout, "")}))

        assert out["outcome"] == "stop"
        assert "gh pr view 269" in str(out["reason"])

    def test_gh_failure_stops_with_its_stderr(self) -> None:
        out = go(make_run({VIEW: (1, "", "rate limited")}))

        assert out["outcome"] == "stop"
        assert "rate limited" in str(out["reason"])

    @pytest.mark.parametrize("failing", [("git", "checkout"), ("git", "pull"), ("git", "fetch")])
    def test_a_main_sync_failure_names_the_command_and_warns_the_repo_may_be_half_updated(
        self, failing: tuple[str, ...]
    ) -> None:
        h = Harness()

        out = go(make_run({failing: (1, "", "fatal: boom")}), h)

        reason = str(out["reason"])
        assert out["outcome"] == "stop"
        assert " ".join(failing) in reason
        assert "fatal: boom" in reason
        assert "half-updated" in reason
        assert h.deleted == []


class TestMain:
    def run_main(self, argv: list[str], run: FakeRun, h: Harness | None = None) -> int:
        h = h or Harness()
        return main(
            argv,
            run=run,
            read_state=h.read_state,
            delete_state=h.delete_state,
            next_fn=h.next_fn,
            copy=h.copy,
        )

    def test_prints_one_json_object_and_exits_0_when_done(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = self.run_main(["269"], make_run())

        assert code == 0
        assert json.loads(capsys.readouterr().out)["outcome"] == "done"

    def test_exits_1_on_stop(self, capsys: pytest.CaptureFixture[str]) -> None:
        code = self.run_main(["269"], make_run(), Harness(state_text=None))

        assert code == 1
        assert json.loads(capsys.readouterr().out)["outcome"] == "stop"

    def test_exits_2_with_usage_when_there_is_no_number(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = self.run_main(["auto"], make_run())

        captured = capsys.readouterr()
        assert code == 2
        assert "usage" in captured.err
        assert captured.out == ""

    def test_tolerates_the_chain_form(self) -> None:
        assert self.run_main(["269 auto"], make_run()) == 0

    def test_reads_sys_argv_when_argv_is_none(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr("sys.argv", ["postmerge.py", "269"])
        h = Harness()

        code = main(
            run=make_run(),
            read_state=h.read_state,
            delete_state=h.delete_state,
            next_fn=h.next_fn,
            copy=h.copy,
        )

        assert code == 0
        assert json.loads(capsys.readouterr().out)["pr"] == 269


def test_live_next_drives_compute_next_with_the_live_collaborators(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}
    sentinel = NextResult(line="Next: none eligible")

    def fake_compute_next(
        just_closed: list[int], unconfirmed: list[int], skipped: list[str], **kwargs: object
    ) -> NextResult:
        seen.update(just_closed=just_closed, unconfirmed=unconfirmed, skipped=skipped, **kwargs)
        return sentinel

    monkeypatch.setattr(postmerge_module, "compute_next", fake_compute_next)

    assert _live_next([1], [2], ["s"]) is sentinel

    assert (seen["just_closed"], seen["unconfirmed"], seen["skipped"]) == ([1], [2], ["s"])
    assert callable(seen["read_todo"])
    assert callable(seen["list_issues"])
    assert callable(seen["view"])


def test_read_state_returns_none_for_a_missing_file_and_the_text_otherwise(
    tmp_path: Path,
) -> None:
    target = tmp_path / "merge-pr-1.json"
    assert _read_state(str(target)) is None

    target.write_text("{}")
    assert _read_state(str(target)) == "{}"


def test_delete_state_removes_the_file_and_tolerates_a_missing_one(tmp_path: Path) -> None:
    target = tmp_path / "merge-pr-1.json"
    target.write_text("{}")

    _delete_state(str(target))
    _delete_state(str(target))

    assert not target.exists()
