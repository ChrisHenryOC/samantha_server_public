"""The scripted first half of ``/merge-pr``: resolve the PR, put the working
tree on its branch, reconcile ``docs/todo.md``, and make sure the queue edit
is committed and pushed, so the merge that follows carries it.

    .claude/scripts/run merge.premerge <N>

Prints one JSON object and exits 0 (``ready`` / ``already-merged``: go on to
``gh pr merge``), 1 (``stop``: ``reason`` says why), or 2 (usage). The merge
itself is deliberately not here: ``gh pr merge`` stays a bare, model-issued
command so the auto-mode permission classifier sees the irreversible action.

Why each step is what it is is argued in ``.claude/commands/merge-pr.md``
Steps 1 and 2. The one worth restating is the commit gate: it keys on the
status of ``docs/todo.md`` **and** on ``git rev-list --count``, because a
first run whose push the pre-push gate rejected leaves a clean file with an
unpushed commit, and a skip keyed on the status alone would merge the PR
without the queue commit while the report said it rode in it.

State for ``merge.postmerge`` is written to ``git rev-parse --git-path
merge-pr-<N>.json``, resolved through git so a worktree gets its own.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from todo.github import LIVE_CONFIRMERS, list_open_issues, list_open_prs
from todo.reconcile import _read_todo, _write_todo, run_reconcile

from merge.common import (
    CommandError,
    Runner,
    State,
    check,
    failure,
    parse_pr_number,
    run_live,
    state_path,
)

#: ``(just_closed, run) -> report | dirty paths``; injected so tests supply a
#: canned report instead of a queue file and ``gh``.
Reconciler = Callable[[list[int], Runner], dict[str, object] | list[str]]

QUEUE_FILE = "docs/todo.md"

USAGE = "usage: .claude/scripts/run merge.premerge <PR number>"

FULL_RETIRED = "The `full` flag was retired on 2026-09-21; ignored."


@dataclass
class _Pr:
    state: str
    branch: str
    closing: list[int]


@dataclass
class _Progress:
    """What is known when a step fails, so a ``stop`` report still names it."""

    branch: str | None = None
    just_closed: list[int] = field(default_factory=list)
    queue_commit: str | None = None
    reconcile: dict[str, object] | None = None


def _parse_view(stdout: str) -> _Pr | None:
    try:
        raw: object = json.loads(stdout)
    except json.JSONDecodeError:
        return None
    if not isinstance(raw, dict):
        return None
    state, branch, refs = (
        raw.get("state"),
        raw.get("headRefName"),
        raw.get("closingIssuesReferences"),
    )
    if not isinstance(state, str) or not isinstance(branch, str) or not isinstance(refs, list):
        return None
    closing: list[int] = []
    for ref in refs:
        number = ref.get("number") if isinstance(ref, dict) else None
        if not isinstance(number, int):
            return None
        closing.append(number)
    return _Pr(state, branch, closing)


def _unpushed(run: Runner, branch: str) -> int:
    argv = ["git", "rev-list", "--count", f"origin/{branch}..HEAD"]
    out = check(run, argv)
    try:
        return int(out.strip())
    except ValueError:
        raise CommandError(f"`{' '.join(argv)}` printed {out.strip()!r}, not a count") from None


def _branch_moved(stderr: str) -> bool:
    """Git's wording for a push refused because the remote branch has commits
    this one lacks, the only refusal a rebase can fix."""
    return "[rejected]" in stderr and ("non-fast-forward" in stderr or "fetch first" in stderr)


def _commit_gate(run: Runner, pr: int, branch: str) -> str:
    """Commit and push the queue edit if either check says there is work.
    Returns the ``queueCommit`` value."""
    acted = False
    if check(run, ["git", "status", "--porcelain", QUEUE_FILE]).strip():
        check(run, ["git", "add", QUEUE_FILE])
        check(run, ["git", "commit", "-m", f"docs: reconcile the queue for GH-{pr}"])
        acted = True
    if _unpushed(run, branch) != 0:
        # Only the queue commit may ride in the PR unreviewed. Anything else
        # unpushed (WIP left after /fix-review) would be merged without a
        # review while the report said the queue commit was in the PR.
        diff = check(run, ["git", "diff", "--name-only", f"origin/{branch}..HEAD"])
        others = [path for path in diff.split() if path != QUEUE_FILE]
        if others:
            raise CommandError(
                f"Unpushed commits on {branch} touch {', '.join(others)}, not only "
                f"{QUEUE_FILE}. Those commits were never reviewed: push them and "
                f"re-review, or drop them, then re-run /merge-pr {pr}."
            )
        push = ["git", "push", "origin", branch]
        code, _, stderr = run(push)
        if code != 0:
            if not _branch_moved(stderr):
                # The pre-push hook runs the whole CI gate; a red gate is
                # not cured by a rebase, and a retry would rerun it for the
                # same failure.
                raise CommandError(failure(push, stderr))
            # The branch moved. Rebase onto it and try once more; a second
            # failure is reported, with the tail of the pre-push gate's output.
            pull = ["git", "pull", "--rebase", "origin", branch]
            code, _, stderr = run(pull)
            if code != 0:
                # Leave no half-done rebase behind; best-effort, since a
                # failure to start the rebase leaves nothing to abort.
                run(["git", "rebase", "--abort"])
                raise CommandError(
                    f"origin/{branch} moved and conflicts with the local queue commit. "
                    "The rebase was aborted, so the working tree is unchanged. Run "
                    f"`git reset --keep origin/{branch}` (safe: the only unpushed commits "
                    f"touch {QUEUE_FILE}, which the re-run regenerates), "
                    f"then re-run /merge-pr {pr}.\n{failure(pull, stderr)}"
                )
            check(run, push)
        left = _unpushed(run, branch)
        if left != 0:
            raise CommandError(
                f"`git rev-list --count origin/{branch}..HEAD` still reports {left} "
                "after the push; the queue commit is not on the remote"
            )
        acted = True
    return "pushed" if acted else "none needed"


def _entries(report: dict[str, object], key: str) -> list[dict[str, object]]:
    value = report.get(key)
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _ints(report: dict[str, object], key: str) -> list[int]:
    value = report.get(key)
    return [item for item in value if isinstance(item, int)] if isinstance(value, list) else []


def _strs(report: dict[str, object], key: str) -> list[str]:
    value = report.get(key)
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _gh_list(numbers: object) -> str:
    items = numbers if isinstance(numbers, list) else []
    return ", ".join(f"GH-{n}" for n in items) or "none"


def describe(
    pr: int,
    just_closed: list[int],
    report: dict[str, object],
    queue_commit: str,
) -> list[str]:
    """``/merge-pr`` Step 4's first four bullets as lines. Pure, so the rule
    that "already accurate" is claimed only when nothing at all happened and
    nothing is unverified is testable without a repo."""
    lines = [f"Closed on merge: {_gh_list(just_closed)}"]

    deleted = _ints(report, "deleted")
    status_changed = _entries(report, "statusChanged")
    added = _entries(report, "added")
    depends = _entries(report, "dependsOnChanged")
    moved = _entries(report, "movedBlockers")
    skipped = _strs(report, "skipped")
    unconfirmed = _entries(report, "unconfirmed")
    warnings = _strs(report, "warnings")

    if deleted:
        lines.append(f"Deleted: {_gh_list(deleted)}")
    if status_changed:
        lines.append(
            "Status changed: "
            + "; ".join(f"GH-{e['issue']} {e['from']} to {e['to']}" for e in status_changed)
        )
    for entry in added:
        above = entry.get("placedAbove")
        where = f"above GH-{above}" if above is not None else "last"
        lines.append(
            f"Added GH-{entry['issue']} at row {entry['position']}, {where}: "
            "unordered, move it by hand"
        )
    if depends:
        lines.append(
            "Depends on changed: "
            + "; ".join(
                f"GH-{e['issue']} from {_gh_list(e['from'])} to {_gh_list(e['to'])}"
                for e in depends
            )
        )
    if moved:
        lines.append(
            "Moved blockers: "
            + "; ".join(f"GH-{e['issue']} above GH-{e['aboveIssue']}" for e in moved)
        )

    unconfirmed_text = [f"GH-{e['issue']}: {e['reason']}" for e in unconfirmed]
    if skipped or unconfirmed:
        lines.append(f"Queue: unverified ({'; '.join([*skipped, *unconfirmed_text])})")
    elif deleted or status_changed or added or depends or moved:
        lines.append("Queue: reconciled")
    else:
        lines.append("Queue: already accurate")

    lines.extend(f"Skipped: {reason}" for reason in skipped)
    lines.extend(f"Unconfirmed: {text}" for text in unconfirmed_text)
    lines.extend(f"Warning: {warning}" for warning in warnings)

    where_commit = {
        "pushed": f"in PR #{pr}",
        "uncommitted on main": "uncommitted on main, awaiting your decision",
    }.get(queue_commit, queue_commit)
    lines.append(f"Queue commit: {where_commit}")
    return lines


def _output(
    outcome: str, pr: int, progress: _Progress, report: list[str], reason: str | None = None
) -> dict[str, object]:
    out: dict[str, object] = {
        "outcome": outcome,
        "pr": pr,
        "branch": progress.branch,
        "justClosed": progress.just_closed,
        "queueCommit": progress.queue_commit,
        "reconcile": progress.reconcile,
        "report": report,
    }
    if reason is not None:
        out["reason"] = reason
    return out


def _resolve(run: Runner, pr: int, progress: _Progress) -> str:
    """Resolve the PR and sync the working tree; returns the PR state."""
    argv = [
        "gh",
        "pr",
        "view",
        str(pr),
        "--json",
        "number,state,headRefName,closingIssuesReferences",
    ]
    parsed = _parse_view(check(run, argv))
    if parsed is None:
        raise CommandError(failure(argv, "output was not the expected JSON"))
    progress.branch = parsed.branch
    progress.just_closed = parsed.closing
    if parsed.state == "OPEN":
        check(run, ["git", "fetch", "origin", parsed.branch])
        check(run, ["git", "checkout", parsed.branch])
        check(run, ["git", "pull", "--ff-only", "origin", parsed.branch])
    elif parsed.state == "MERGED":
        check(run, ["git", "checkout", "main"])
        check(run, ["git", "pull", "origin", "main"])
    else:
        raise CommandError(f"PR #{pr} is {parsed.state}; nothing to merge")
    return parsed.state


def premerge(
    pr: int,
    notes: list[str],
    *,
    run: Runner,
    reconcile: Reconciler,
    write_state: Callable[[str, str], None],
) -> dict[str, object]:
    progress = _Progress()
    try:
        state = _resolve(run, pr, progress)
        assert progress.branch is not None
        branch = progress.branch

        try:
            outcome = reconcile(progress.just_closed, run)
        except (ValueError, OSError) as exc:
            raise CommandError(f"Could not reconcile {QUEUE_FILE}: {exc}") from None
        if isinstance(outcome, list):
            raise CommandError(
                f"{', '.join(outcome)} has uncommitted changes this run did not make. "
                f"Commit or stash it, then re-run /merge-pr {pr}."
            )
        progress.reconcile = outcome

        if state == "OPEN":
            progress.queue_commit = _commit_gate(run, pr, branch)
        else:
            # The branch is gone, so the queue edit cannot ride in the PR, and
            # a commit on main is the one thing this command must not decide.
            dirty = check(run, ["git", "status", "--porcelain", QUEUE_FILE]).strip()
            progress.queue_commit = "uncommitted on main" if dirty else "none needed"

        unconfirmed = [
            entry["issue"]
            for entry in _entries(outcome, "unconfirmed")
            if isinstance(entry["issue"], int)
        ]
        path = state_path(run, pr)
        try:
            write_state(
                path,
                State(
                    branch, progress.just_closed, unconfirmed, _strs(outcome, "skipped")
                ).to_json(),
            )
        except OSError as exc:
            raise CommandError(
                f"Could not write the state file {path}: {exc}. "
                f"Any queue commit is already pushed, so a re-run of /merge-pr {pr} is safe."
            ) from None
    except CommandError as exc:
        return _output("stop", pr, progress, notes, reason=str(exc))

    assert progress.queue_commit is not None
    report = [*notes, *describe(pr, progress.just_closed, outcome, progress.queue_commit)]
    return _output("ready" if state == "OPEN" else "already-merged", pr, progress, report)


def _live_reconcile(just_closed: list[int], run: Runner) -> dict[str, object] | list[str]:
    return run_reconcile(
        just_closed,
        dry_run=False,
        git=lambda args: check(run, ["git", *args]),
        read_todo=_read_todo,
        write_todo=_write_todo,
        list_issues=list_open_issues,
        list_prs=list_open_prs,
        confirm=LIVE_CONFIRMERS,
    )


def _write_state(path: str, content: str) -> None:
    Path(path).write_text(content)


def main(
    argv: list[str] | None = None,
    *,
    run: Runner = run_live,
    reconcile: Reconciler = _live_reconcile,
    write_state: Callable[[str, str], None] = _write_state,
) -> int:
    if argv is None:
        argv = sys.argv[1:]
    parsed = parse_pr_number(argv)
    if parsed is None:
        print(USAGE, file=sys.stderr)
        return 2
    pr, others = parsed

    notes = [FULL_RETIRED] if "full" in others else []
    result = premerge(pr, notes, run=run, reconcile=reconcile, write_state=write_state)
    print(json.dumps(result, indent=2))
    return 1 if result["outcome"] == "stop" else 0


if __name__ == "__main__":
    raise SystemExit(main())
