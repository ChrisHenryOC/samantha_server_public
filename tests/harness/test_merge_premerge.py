"""Unit tests for ``merge.premerge`` -- the scripted first half of
``/merge-pr`` (resolve, check out, reconcile, commit gate, persist state).

The runner is faked throughout: no test shells out to ``git`` or ``gh``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from merge import premerge as premerge_module
from merge.common import Runner, State, check
from merge.premerge import (
    _live_reconcile,
    _write_state,
    describe,
    main,
    premerge,
)

from tests.harness.merge_fakes import FakeRun, Result

VIEW = ("gh", "pr", "view", "269")
STATE_PATH = "/gitdir/merge-pr-269.json"


MOVED = "! [rejected]        feature/issue-1-x -> feature/issue-1-x (non-fast-forward)"
FETCH_FIRST = "! [rejected]        feature/issue-1-x -> feature/issue-1-x (fetch first)"
HOOK_DECLINED = (
    "! [remote rejected] feature/issue-1-x -> feature/issue-1-x (pre-receive hook declined)"
)


def view_ok(state: str = "OPEN", closing: list[int] | None = None) -> tuple[int, str, str]:
    payload = {
        "number": 269,
        "state": state,
        "headRefName": "feature/issue-1-x",
        "closingIssuesReferences": [
            {"number": n} for n in (closing if closing is not None else [1])
        ],
    }
    return 0, json.dumps(payload), ""


def clean_report(**overrides: object) -> dict[str, object]:
    report: dict[str, object] = {
        "deleted": [],
        "statusChanged": [],
        "added": [],
        "movedBlockers": [],
        "dependsOnChanged": [],
        "skipped": [],
        "unconfirmed": [],
        "warnings": [],
        "changed": False,
        "dryRun": False,
    }
    report.update(overrides)
    return report


def make_run(
    responses: dict[tuple[str, ...], Result | list[Result]] | None = None,
) -> FakeRun:
    """A happy-path OPEN PR whose queue needs nothing; ``responses`` overrides
    or adds entries by argv prefix."""
    base: dict[tuple[str, ...], Result | list[Result]] = {
        VIEW: view_ok(),
        ("git", "rev-parse", "--git-path"): (0, STATE_PATH + "\n", ""),
        ("git", "status", "--porcelain", "docs/todo.md"): (0, "", ""),
        ("git", "rev-list", "--count"): (0, "0\n", ""),
    }
    base.update(responses or {})
    return FakeRun(base)


class Recorder:
    def __init__(self, report: dict[str, object] | list[str] | None = None) -> None:
        self.report: dict[str, object] | list[str] = clean_report() if report is None else report
        self.reconcile_calls: list[list[int]] = []
        self.written: dict[str, str] = {}

    def reconcile(self, just_closed: list[int], run: Runner) -> dict[str, object] | list[str]:
        self.reconcile_calls.append(just_closed)
        return self.report

    def write_state(self, path: str, content: str) -> None:
        self.written[path] = content


def go(
    run: FakeRun, rec: Recorder | None = None, notes: list[str] | None = None
) -> dict[str, object]:
    rec = rec or Recorder()
    return premerge(269, notes or [], run=run, reconcile=rec.reconcile, write_state=rec.write_state)


def report_of(out: dict[str, object]) -> list[str]:
    report = out["report"]
    assert isinstance(report, list)
    return report


class TestOpenPath:
    def test_checks_out_the_branch_in_order_then_reports_ready(self) -> None:
        run = make_run()

        out = go(run)

        assert out["outcome"] == "ready"
        assert out["pr"] == 269
        assert out["branch"] == "feature/issue-1-x"
        assert out["justClosed"] == [1]
        assert out["queueCommit"] == "none needed"
        assert "reason" not in out
        git_calls = [c for c in run.calls if c[0] == "git"][:3]
        assert git_calls == [
            ["git", "fetch", "origin", "feature/issue-1-x"],
            ["git", "checkout", "feature/issue-1-x"],
            ["git", "pull", "--ff-only", "origin", "feature/issue-1-x"],
        ]

    def test_reconciles_with_the_closing_issue_numbers_and_returns_the_raw_report(self) -> None:
        rec = Recorder(clean_report(deleted=[1], changed=True))

        out = go(make_run(), rec)

        assert rec.reconcile_calls == [[1]]
        assert out["reconcile"] == rec.report

    def test_persists_the_state_postmerge_needs(self) -> None:
        rec = Recorder(
            clean_report(
                skipped=["gh pr list failed: x"],
                unconfirmed=[{"issue": 12, "reason": "not found"}],
            )
        )

        go(make_run(), rec)

        assert State.from_json(rec.written[STATE_PATH]) == State(
            branch="feature/issue-1-x",
            just_closed=[1],
            unconfirmed=[12],
            skipped=["gh pr list failed: x"],
        )

    def test_prepends_the_notes_to_the_report(self) -> None:
        assert report_of(go(make_run(), notes=["note"]))[0] == "note"


class TestResolveFailures:
    def test_stops_when_gh_pr_view_fails_naming_the_command_and_stderr(self) -> None:
        out = go(make_run({VIEW: (1, "", "no such pr")}))

        assert out["outcome"] == "stop"
        assert "gh pr view 269" in str(out["reason"])
        assert "no such pr" in str(out["reason"])

    @pytest.mark.parametrize(
        "stdout",
        [
            "not json",
            "[]",
            '{"state": "OPEN"}',
            '{"state": "OPEN", "headRefName": "b", "closingIssuesReferences": "x"}',
            '{"state": "OPEN", "headRefName": "b", "closingIssuesReferences": [{"number": "x"}]}',
            '{"state": "OPEN", "headRefName": "b", "closingIssuesReferences": [1]}',
        ],
    )
    def test_stops_on_output_it_cannot_parse(self, stdout: str) -> None:
        out = go(make_run({VIEW: (0, stdout, "")}))

        assert out["outcome"] == "stop"
        assert "gh pr view 269" in str(out["reason"])

    def test_stops_on_a_closed_pr_without_touching_git(self) -> None:
        run = make_run({VIEW: view_ok("CLOSED")})

        out = go(run)

        assert out["outcome"] == "stop"
        assert out["reason"] == "PR #269 is CLOSED; nothing to merge"
        assert not run.ran("git", "checkout")

    @pytest.mark.parametrize("failing", ["fetch", "checkout", "pull"])
    def test_stops_on_a_git_failure_naming_the_exact_command(self, failing: str) -> None:
        out = go(make_run({("git", failing): (1, "", "fatal: nope")}))

        assert out["outcome"] == "stop"
        assert f"git {failing}" in str(out["reason"])
        assert "fatal: nope" in str(out["reason"])

    def test_stops_when_the_state_path_cannot_be_resolved(self) -> None:
        out = go(make_run({("git", "rev-parse", "--git-path"): (1, "", "not a repo")}))

        assert out["outcome"] == "stop"
        assert "rev-parse" in str(out["reason"])


class TestReconcileRefusal:
    def test_a_dirty_queue_file_stops_with_the_remedy(self) -> None:
        rec = Recorder(["docs/todo.md"])

        out = go(make_run(), rec)

        assert out["outcome"] == "stop"
        reason = str(out["reason"])
        assert "docs/todo.md has uncommitted changes" in reason
        assert "Commit or stash" in reason
        assert "/merge-pr 269" in reason
        assert rec.written == {}

    def test_a_command_failure_inside_the_reconcile_stops(self) -> None:
        def failing(just_closed: list[int], run: Runner) -> dict[str, object] | list[str]:
            check(run, ["git", "status"])
            return clean_report()

        out = premerge(
            269,
            [],
            run=make_run({("git", "status"): (1, "", "bad index")}),
            reconcile=failing,
            write_state=lambda _p, _c: None,
        )

        assert out["outcome"] == "stop"
        assert "bad index" in str(out["reason"])

    @pytest.mark.parametrize("error", [ValueError("bad row 3"), OSError("no such file")])
    def test_an_unreadable_queue_file_stops_naming_it_and_the_error(self, error: Exception) -> None:
        def failing(just_closed: list[int], run: Runner) -> dict[str, object] | list[str]:
            raise error

        out = premerge(
            269,
            [],
            run=make_run(),
            reconcile=failing,
            write_state=lambda _p, _c: None,
        )

        assert out["outcome"] == "stop"
        assert out["reason"] == f"Could not reconcile docs/todo.md: {error}"


class TestCommitGate:
    def dirty(self, *extra: tuple[tuple[str, ...], Result | list[Result]]) -> FakeRun:
        run = make_run(
            {("git", "status", "--porcelain", "docs/todo.md"): (0, " M docs/todo.md\n", "")}
        )
        run.responses.update(dict(extra))
        return run

    def test_a_dirty_queue_is_committed_with_the_documented_message_and_pushed(self) -> None:
        run = self.dirty((("git", "rev-list", "--count"), [(0, "1\n", ""), (0, "0\n", "")]))

        out = go(run)

        assert out["outcome"] == "ready"
        assert out["queueCommit"] == "pushed"
        assert run.ran("git", "add", "docs/todo.md")
        assert run.ran("git", "commit", "-m", "docs: reconcile the queue for GH-269")
        assert run.ran("git", "push", "origin", "feature/issue-1-x")

    def test_a_clean_file_with_an_unpushed_commit_pushes_without_staging(self) -> None:
        run = make_run({("git", "rev-list", "--count"): [(0, "1\n", ""), (0, "0\n", "")]})

        out = go(run)

        assert out["queueCommit"] == "pushed"
        assert not run.ran("git", "add")
        assert not run.ran("git", "commit")
        assert run.ran("git", "push", "origin", "feature/issue-1-x")

    def test_clean_and_fully_pushed_skips_both(self) -> None:
        run = make_run()

        out = go(run)

        assert out["queueCommit"] == "none needed"
        assert not run.ran("git", "push")

    def test_a_rejected_push_is_rebased_and_retried_once(self) -> None:
        run = make_run(
            {
                ("git", "rev-list", "--count"): [(0, "1\n", ""), (0, "0\n", "")],
                ("git", "push"): [(1, "", MOVED), (0, "", "")],
            }
        )

        out = go(run)

        assert out["outcome"] == "ready"
        assert run.count("git", "push") == 2
        assert run.ran("git", "pull", "--rebase", "origin", "feature/issue-1-x")

    def test_git_s_fetch_first_wording_is_a_moved_branch_too(self) -> None:
        run = make_run(
            {
                ("git", "rev-list", "--count"): [(0, "1\n", ""), (0, "0\n", "")],
                ("git", "push"): [(1, "", FETCH_FIRST), (0, "", "")],
            }
        )

        out = go(run)

        assert out["outcome"] == "ready"
        assert run.count("git", "push") == 2
        assert run.ran("git", "pull", "--rebase", "origin", "feature/issue-1-x")

    def test_a_remote_hook_declining_the_push_is_not_a_moved_branch(self) -> None:
        run = make_run(
            {
                ("git", "rev-list", "--count"): (0, "1\n", ""),
                ("git", "push"): (1, "", HOOK_DECLINED),
            }
        )

        out = go(run)

        assert out["outcome"] == "stop"
        assert "pre-receive hook declined" in str(out["reason"])
        assert run.count("git", "push") == 1
        assert not run.ran("git", "pull", "--rebase")

    def test_a_failed_rebase_is_aborted_and_stops_with_the_remedy_and_its_stderr(self) -> None:
        run = make_run(
            {
                ("git", "rev-list", "--count"): (0, "1\n", ""),
                ("git", "push"): (1, "", MOVED),
                ("git", "pull", "--rebase"): (1, "", "CONFLICT"),
            }
        )

        out = go(run)

        reason = str(out["reason"])
        assert out["outcome"] == "stop"
        assert run.ran("git", "rebase", "--abort")
        assert (
            "origin/feature/issue-1-x moved and conflicts with the local queue commit. "
            "The rebase was aborted, so the working tree is unchanged. Run "
            "`git reset --keep origin/feature/issue-1-x` (safe: the only unpushed commits "
            "touch docs/todo.md, which the re-run regenerates), then re-run /merge-pr 269."
        ) in reason
        assert "git pull --rebase origin feature/issue-1-x" in reason
        assert "CONFLICT" in reason

    def test_a_failing_abort_does_not_hide_the_stop(self) -> None:
        run = make_run(
            {
                ("git", "rev-list", "--count"): (0, "1\n", ""),
                ("git", "push"): (1, "", MOVED),
                ("git", "pull", "--rebase"): (1, "", "CONFLICT"),
                ("git", "rebase", "--abort"): (128, "", "no rebase in progress"),
            }
        )

        out = go(run)

        assert out["outcome"] == "stop"
        assert "git reset --keep" in str(out["reason"])

    def test_an_unpushed_commit_that_is_not_the_queue_commit_stops_before_any_push(self) -> None:
        run = make_run(
            {
                ("git", "rev-list", "--count"): (0, "2\n", ""),
                ("git", "diff", "--name-only"): (0, "docs/todo.md\nsamantha_server/x.py\n", ""),
            }
        )

        out = go(run)

        assert out["outcome"] == "stop"
        assert out["reason"] == (
            "Unpushed commits on feature/issue-1-x touch samantha_server/x.py, not only "
            "docs/todo.md. Those commits were never reviewed: push them and re-review, "
            "or drop them, then re-run /merge-pr 269."
        )
        assert run.ran("git", "diff", "--name-only", "origin/feature/issue-1-x..HEAD")
        assert not run.ran("git", "push")

    def test_a_queue_only_unpushed_commit_is_still_pushed(self) -> None:
        run = make_run(
            {
                ("git", "rev-list", "--count"): [(0, "1\n", ""), (0, "0\n", "")],
                ("git", "diff", "--name-only"): (0, "docs/todo.md\n", ""),
            }
        )

        out = go(run)

        assert out["queueCommit"] == "pushed"
        assert run.ran("git", "push", "origin", "feature/issue-1-x")

    def test_stops_when_the_diff_cannot_be_read(self) -> None:
        run = make_run(
            {
                ("git", "rev-list", "--count"): (0, "1\n", ""),
                ("git", "diff"): (128, "", "bad revision"),
            }
        )

        out = go(run)

        assert out["outcome"] == "stop"
        assert "bad revision" in str(out["reason"])
        assert not run.ran("git", "push")

    def test_a_gate_rejection_stops_at_once_keeping_only_the_stderr_tail(self) -> None:
        # The pre-push hook runs the whole CI gate. A red gate is not a moved
        # branch: rebasing and pushing again would rerun minutes of gate for
        # the same failure.
        long_stderr = "\n".join(f"gate line {i}" for i in range(200))
        run = make_run(
            {
                ("git", "rev-list", "--count"): (0, "1\n", ""),
                ("git", "push"): (1, "", long_stderr),
            }
        )

        out = go(run)

        reason = str(out["reason"])
        assert out["outcome"] == "stop"
        assert "git push origin feature/issue-1-x" in reason
        assert "gate line 199" in reason
        assert "gate line 100" not in reason
        assert run.count("git", "push") == 1
        assert not run.ran("git", "pull", "--rebase")

    def test_a_second_push_failure_after_the_rebase_stops(self) -> None:
        run = make_run(
            {
                ("git", "rev-list", "--count"): (0, "1\n", ""),
                ("git", "push"): [(1, "", MOVED), (1, "", "gate failed")],
            }
        )

        out = go(run)

        assert out["outcome"] == "stop"
        assert run.count("git", "push") == 2
        assert "gate failed" in str(out["reason"])

    def test_stops_when_the_branch_is_still_ahead_after_the_push(self) -> None:
        run = make_run({("git", "rev-list", "--count"): (0, "1\n", "")})

        out = go(run)

        assert out["outcome"] == "stop"
        assert "origin/feature/issue-1-x..HEAD" in str(out["reason"])

    def test_stops_when_the_commit_fails(self) -> None:
        run = self.dirty((("git", "commit"), (1, "", "hook rejected")))

        out = go(run)

        assert out["outcome"] == "stop"
        assert "hook rejected" in str(out["reason"])

    def test_stops_when_the_count_is_not_a_number(self) -> None:
        out = go(make_run({("git", "rev-list", "--count"): (0, "lots\n", "")}))

        assert out["outcome"] == "stop"
        assert "rev-list" in str(out["reason"])


class TestWriteState:
    def test_a_failed_write_stops_naming_the_path_and_saying_a_rerun_is_safe(self) -> None:
        def failing(path: str, content: str) -> None:
            raise OSError("disk full")

        out = premerge(269, [], run=make_run(), reconcile=Recorder().reconcile, write_state=failing)

        assert out["outcome"] == "stop"
        assert out["reason"] == (
            f"Could not write the state file {STATE_PATH}: disk full. "
            "Any queue commit is already pushed, so a re-run of /merge-pr 269 is safe."
        )


class TestAlreadyMerged:
    def merged(self, status: str = "") -> FakeRun:
        return make_run(
            {
                VIEW: view_ok("MERGED"),
                ("git", "status", "--porcelain", "docs/todo.md"): (0, status, ""),
            }
        )

    def test_syncs_main_instead_of_the_branch_and_never_commits(self) -> None:
        run = self.merged(" M docs/todo.md\n")

        out = go(run)

        assert out["outcome"] == "already-merged"
        assert out["queueCommit"] == "uncommitted on main"
        assert run.ran("git", "checkout", "main")
        assert run.ran("git", "pull", "origin", "main")
        assert not run.ran("git", "fetch")
        assert not run.ran("git", "add")
        assert not run.ran("git", "commit")
        assert not run.ran("git", "push")

    def test_a_clean_queue_needs_no_commit(self) -> None:
        out = go(self.merged())

        assert out["outcome"] == "already-merged"
        assert out["queueCommit"] == "none needed"

    def test_still_persists_state_for_postmerge(self) -> None:
        rec = Recorder()

        go(self.merged(), rec)

        assert STATE_PATH in rec.written

    def test_stops_when_main_cannot_be_updated(self) -> None:
        run = make_run({VIEW: view_ok("MERGED"), ("git", "pull"): (1, "", "diverged")})

        out = go(run)

        assert out["outcome"] == "stop"
        assert "git pull origin main" in str(out["reason"])

    def test_stops_when_the_post_reconcile_status_check_fails(self) -> None:
        run = self.merged()
        run.responses[("git", "status", "--porcelain", "docs/todo.md")] = (1, "", "bad index")

        assert go(run)["outcome"] == "stop"


class TestDescribe:
    def lines(self, report: dict[str, object] | None = None, **kw: object) -> list[str]:
        return describe(
            269,
            kw.get("just_closed", [1]),  # type: ignore[arg-type]
            report if report is not None else clean_report(),
            str(kw.get("queue_commit", "none needed")),
        )

    def test_names_the_issues_closed_on_merge(self) -> None:
        assert self.lines(just_closed=[1, 2])[0] == "Closed on merge: GH-1, GH-2"

    def test_says_none_when_the_pr_closes_nothing(self) -> None:
        assert self.lines(just_closed=[])[0] == "Closed on merge: none"

    def test_a_clean_run_is_already_accurate_and_has_exactly_one_verdict(self) -> None:
        lines = self.lines()

        assert [line for line in lines if line.startswith("Queue:")] == ["Queue: already accurate"]

    def test_every_change_field_gets_a_line_and_the_verdict_is_reconciled(self) -> None:
        report = clean_report(
            deleted=[1, 2],
            statusChanged=[{"issue": 3, "from": "Open", "to": "In review"}],
            dependsOnChanged=[{"issue": 4, "from": [1, 2], "to": []}],
            movedBlockers=[{"issue": 5, "aboveIssue": 6}],
        )

        lines = self.lines(report)

        assert "Deleted: GH-1, GH-2" in lines
        assert "Status changed: GH-3 Open to In review" in lines
        assert "Depends on changed: GH-4 from GH-1, GH-2 to none" in lines
        assert "Moved blockers: GH-5 above GH-6" in lines
        assert [line for line in lines if line.startswith("Queue:")] == ["Queue: reconciled"]

    def test_each_added_row_says_it_is_unordered_and_where_it_landed(self) -> None:
        report = clean_report(
            added=[
                {"issue": 512, "position": 7, "placedAbove": 498},
                {"issue": 513, "position": 9},
            ]
        )

        lines = self.lines(report)

        assert "Added GH-512 at row 7, above GH-498: unordered, move it by hand" in lines
        assert "Added GH-513 at row 9, last: unordered, move it by hand" in lines

    def test_skipped_makes_the_queue_unverified_not_accurate(self) -> None:
        lines = self.lines(clean_report(skipped=["gh issue list failed: x"]))

        assert "Skipped: gh issue list failed: x" in lines
        verdict = [line for line in lines if line.startswith("Queue:")]
        assert len(verdict) == 1
        assert verdict[0].startswith("Queue: unverified (")
        assert "gh issue list failed: x" in verdict[0]

    def test_a_404_unconfirmed_entry_says_it_needs_human_resolution(self) -> None:
        report = clean_report(
            unconfirmed=[{"issue": 12, "reason": "not found — needs human resolution"}],
        )

        lines = self.lines(report)

        assert "Unconfirmed: GH-12: not found — needs human resolution" in lines
        verdict = next(line for line in lines if line.startswith("Queue:"))
        assert verdict.startswith("Queue: unverified (")
        assert "needs human resolution" in verdict

    def test_a_transport_unconfirmed_entry_is_unverified_without_the_human_phrase(self) -> None:
        report = clean_report(unconfirmed=[{"issue": 12, "reason": "could not confirm — row kept"}])

        verdict = next(line for line in self.lines(report) if line.startswith("Queue:"))

        assert verdict.startswith("Queue: unverified (")
        assert "needs human resolution" not in verdict

    def test_unverified_wins_over_reconciled_even_when_rows_changed(self) -> None:
        report = clean_report(deleted=[1], skipped=["gh pr list failed: x"])

        verdict = next(line for line in self.lines(report) if line.startswith("Queue:"))

        assert verdict.startswith("Queue: unverified (")

    def test_warnings_are_printed_verbatim(self) -> None:
        assert "Warning: GH-9: dependency stated in prose" in self.lines(
            clean_report(warnings=["GH-9: dependency stated in prose"])
        )

    @pytest.mark.parametrize(
        ("queue_commit", "line"),
        [
            ("pushed", "Queue commit: in PR #269"),
            ("none needed", "Queue commit: none needed"),
            (
                "uncommitted on main",
                "Queue commit: uncommitted on main, awaiting your decision",
            ),
        ],
    )
    def test_says_where_the_queue_commit_is(self, queue_commit: str, line: str) -> None:
        assert self.lines(queue_commit=queue_commit)[-1] == line


class TestMain:
    def run_main(self, argv: list[str], run: FakeRun, rec: Recorder | None = None) -> int:
        rec = rec or Recorder()
        return main(argv, run=run, reconcile=rec.reconcile, write_state=rec.write_state)

    def test_prints_one_json_object_and_exits_0_on_ready(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = self.run_main(["269"], make_run())

        assert code == 0
        assert json.loads(capsys.readouterr().out)["outcome"] == "ready"

    def test_exits_1_on_stop(self, capsys: pytest.CaptureFixture[str]) -> None:
        code = self.run_main(["269"], make_run({VIEW: view_ok("CLOSED")}))

        assert code == 1
        assert json.loads(capsys.readouterr().out)["outcome"] == "stop"

    def test_exits_0_on_already_merged(self) -> None:
        assert self.run_main(["269"], make_run({VIEW: view_ok("MERGED")})) == 0

    def test_exits_2_with_usage_on_stderr_when_there_is_no_number(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = self.run_main([], make_run())

        captured = capsys.readouterr()
        assert code == 2
        assert "usage" in captured.err
        assert captured.out == ""

    def test_tolerates_the_chain_form(self, capsys: pytest.CaptureFixture[str]) -> None:
        code = self.run_main(["269 auto"], make_run())

        assert code == 0
        assert json.loads(capsys.readouterr().out)["pr"] == 269

    def test_notes_that_the_full_flag_was_retired(self, capsys: pytest.CaptureFixture[str]) -> None:
        self.run_main(["269", "full"], make_run())

        report = json.loads(capsys.readouterr().out)["report"]
        assert "The `full` flag was retired on 2026-09-21; ignored." in report

    def test_reads_sys_argv_when_argv_is_none(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr("sys.argv", ["premerge.py", "269"])
        rec = Recorder()

        code = main(run=make_run(), reconcile=rec.reconcile, write_state=rec.write_state)

        assert code == 0
        assert json.loads(capsys.readouterr().out)["pr"] == 269


def test_live_reconcile_drives_run_reconcile_with_the_live_collaborators(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def fake_run_reconcile(just_closed: list[int], **kwargs: object) -> dict[str, object]:
        seen["just_closed"] = just_closed
        seen.update(kwargs)
        git = kwargs["git"]
        assert callable(git)
        seen["git_out"] = git(["status"])
        return clean_report()

    monkeypatch.setattr(premerge_module, "run_reconcile", fake_run_reconcile)
    run = FakeRun({("git", "status"): (0, "porcelain", "")})

    assert _live_reconcile([4], run) == clean_report()

    assert seen["just_closed"] == [4]
    assert seen["dry_run"] is False
    assert seen["git_out"] == "porcelain"
    assert run.ran("git", "status")


def test_write_state_writes_the_file(tmp_path: Path) -> None:
    target = tmp_path / "merge-pr-1.json"

    _write_state(str(target), "{}")

    assert target.read_text() == "{}"
