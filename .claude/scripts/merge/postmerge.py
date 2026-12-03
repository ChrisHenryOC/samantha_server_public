"""The scripted last half of ``/merge-pr``: confirm the merge landed, bring
local ``main`` up to date, drop the local branch, and name the next issue.

    .claude/scripts/run merge.postmerge <N>

Prints one JSON object and exits 0 (``done``), 1 (``stop``: ``reason`` says
why), or 2 (usage). It reads the state ``merge.premerge`` left behind, so it
refuses to run without it: the reconciliation's ``unconfirmed`` and
``skipped`` facts are what keep the ``Next:`` line honest.

The gate is the PR's **state**, not ``gh pr merge``'s exit code. That command
also exits non-zero when the merge landed but ``--delete-branch`` failed on a
protected or already-deleted branch, and a merge that landed must still be
cleaned up. ``.claude/commands/merge-pr.md`` Step 3 is the spec.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from todo.github import issue_view, list_open_issues
from todo.next import NextResult, compute_next, result_to_json

from merge.common import (
    CommandError,
    Runner,
    State,
    check,
    failure,
    parse_pr_number,
    run_live,
    state_path,
    tail,
)

#: ``(just_closed, unconfirmed, skipped) -> NextResult``; injected so tests
#: need neither a queue file nor ``gh``.
NextFn = Callable[[list[int], list[int], list[str]], NextResult]

USAGE = "usage: .claude/scripts/run merge.postmerge <PR number>"

_QUEUE_FILE = Path("docs/todo.md")

#: The one spelling of the command the owner pastes into a fresh session.
_NEXT_COMMAND = "/issue {issue} auto"


def _pr_state(run: Runner, pr: int) -> str:
    argv = ["gh", "pr", "view", str(pr), "--json", "state"]
    try:
        raw: object = json.loads(check(run, argv))
    except json.JSONDecodeError:
        raw = None
    state = raw.get("state") if isinstance(raw, dict) else None
    if not isinstance(state, str):
        raise CommandError(failure(argv, "output was not the expected JSON"))
    return state


def _sync_main(run: Runner) -> None:
    for argv in (
        ["git", "checkout", "main"],
        ["git", "pull", "origin", "main"],
        ["git", "fetch", "--prune", "origin"],
    ):
        try:
            check(run, argv)
        except CommandError as exc:
            raise CommandError(
                f"{exc}\nThe local repo may be half-updated; finish the remaining "
                "git commands by hand."
            ) from None


def _delete_branch(run: Runner, branch: str) -> list[str]:
    """Best-effort. ``gh pr merge --delete-branch`` usually removed the local
    branch already, so "not found" is the ordinary outcome and says nothing;
    any other failure is worth a line."""
    argv = ["git", "branch", "-d", branch]
    code, _, stderr = run(argv)
    if code == 0 or "not found" in stderr:
        return []
    return [f"`{' '.join(argv)}` failed: {tail(stderr)}"]


def _remote_branch(run: Runner, branch: str) -> list[str]:
    """``gh pr merge --delete-branch`` can land the merge and still fail to
    delete the head branch, a failure this script proceeds past, so this is
    the one place left to notice the branch survived. A lookup that fails
    says nothing either way and is not worth a line."""
    code, stdout, _ = run(["git", "ls-remote", "--heads", "origin", branch])
    if code != 0 or not stdout.strip():
        return []
    return [
        f"Remote branch {branch} still exists; delete it by hand: git push origin --delete {branch}"
    ]


#: Seconds before a blocked ``pbcopy`` is abandoned.
_COPY_TIMEOUT = 5


def _copy_to_clipboard(text: str) -> str | None:
    """Best-effort ``pbcopy``: ``None`` on success, otherwise why it failed, so
    the report line can say whether to install something, fix the session, or
    just paste by hand. Never raises: the merge already landed.

    The timeout is for a ``pbcopy`` that blocks on an unreachable pasteboard
    server (SSH, outside the Aqua session), which would otherwise hang the run
    before it prints the ``Next:`` line."""
    try:
        proc = subprocess.run(
            ["pbcopy"],
            input=text,
            text=True,
            check=False,
            capture_output=True,
            timeout=_COPY_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return f"pbcopy timed out after {_COPY_TIMEOUT}s"
    except OSError as exc:
        return f"pbcopy not available: {exc}"
    if proc.returncode == 0:
        return None
    stderr = proc.stderr.strip()
    return f"pbcopy exited {proc.returncode}" + (f": {stderr}" if stderr else "")


def _stop(pr: int, reason: str) -> dict[str, object]:
    return {"outcome": "stop", "pr": pr, "next": None, "reason": reason, "report": []}


def postmerge(
    pr: int,
    *,
    run: Runner,
    read_state: Callable[[str], str | None],
    delete_state: Callable[[str], None],
    next_fn: NextFn,
    copy: Callable[[str], str | None] = _copy_to_clipboard,
) -> dict[str, object]:
    try:
        path = state_path(run, pr)
        try:
            text = read_state(path)
        except OSError as exc:
            raise CommandError(f"Could not read the state file {path}: {exc}") from None
        state = State.from_json(text) if text is not None else None
        if state is None:
            return _stop(pr, f"No usable state for PR #{pr}; run merge.premerge {pr} first.")

        merged = _pr_state(run, pr)
        if merged != "MERGED":
            return _stop(pr, f"PR #{pr} is {merged}; not merged")

        _sync_main(run)
    except CommandError as exc:
        return _stop(pr, str(exc))

    report = [
        f"PR #{pr} merged. On branch main.",
        *_delete_branch(run, state.branch),
        *_remote_branch(run, state.branch),
    ]
    # The merge is real by now, so a queue that cannot be read must not undo
    # that: the outcome stays ``done`` and only the Next line says what failed.
    result: NextResult | None
    next_command: str | None = None
    try:
        result = next_fn(state.just_closed, state.unconfirmed, state.skipped)
        report.append(result.line)
        if result.selected is not None:
            next_command = _NEXT_COMMAND.format(issue=result.selected["issue"])
            error = copy(next_command)
            report.append(
                f"Copied {next_command} to the clipboard."
                if error is None
                else f"Clipboard copy failed ({error}); run {next_command} by hand."
            )
        else:
            report.extend(f"GH-{row['issue']}: {row['reason']}" for row in result.skipped_rows)
        report.extend(f"Warning: {warning}" for warning in result.warnings)
    except (ValueError, OSError) as exc:
        result = None
        report.append(f"Next: not selected \u2014 could not read the queue: {exc}")

    try:
        delete_state(path)
    except OSError as exc:
        report.append(f"Could not remove the state file {path}: {exc}; delete it by hand.")

    return {
        "outcome": "done",
        "pr": pr,
        "next": result_to_json(result) if result is not None else None,
        "nextCommand": next_command,
        "report": report,
    }


def _live_next(just_closed: list[int], unconfirmed: list[int], skipped: list[str]) -> NextResult:
    return compute_next(
        just_closed,
        unconfirmed,
        skipped,
        read_todo=_QUEUE_FILE.read_text,
        list_issues=list_open_issues,
        view=issue_view,
    )


def _read_state(path: str) -> str | None:
    file = Path(path)
    return file.read_text() if file.exists() else None


def _delete_state(path: str) -> None:
    Path(path).unlink(missing_ok=True)


def main(
    argv: list[str] | None = None,
    *,
    run: Runner = run_live,
    read_state: Callable[[str], str | None] = _read_state,
    delete_state: Callable[[str], None] = _delete_state,
    next_fn: NextFn = _live_next,
    copy: Callable[[str], str | None] = _copy_to_clipboard,
) -> int:
    if argv is None:
        argv = sys.argv[1:]
    parsed = parse_pr_number(argv)
    if parsed is None:
        print(USAGE, file=sys.stderr)
        return 2

    result = postmerge(
        parsed[0],
        run=run,
        read_state=read_state,
        delete_state=delete_state,
        next_fn=next_fn,
        copy=copy,
    )
    print(json.dumps(result, indent=2))
    return 1 if result["outcome"] == "stop" else 0


if __name__ == "__main__":
    raise SystemExit(main())
