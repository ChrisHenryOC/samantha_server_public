"""What ``merge.premerge`` and ``merge.postmerge`` share: the command runner,
the PR-number argument, and the state file that carries the reconciliation's
facts across the merge.

Both scripts exist so ``/merge-pr`` can be four steps (premerge, the bare
``gh pr merge``, postmerge, print) instead of a dozen shell commands whose
output the model interpreted by hand. The merge itself stays a model-issued
command so the auto-mode permission classifier sees it.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

from chain.args import parse_chain_args, tokenize

#: ``(returncode, stdout, stderr)``. Injected everywhere so tests never shell
#: out; ``run_live`` is the only implementation that does.
Runner = Callable[[list[str]], tuple[int, str, str]]

#: A pre-push hook runs the whole CI gate, so a failed push's stderr can run
#: to hundreds of lines. The cause is at the end.
STDERR_TAIL_LINES = 40


class CommandError(RuntimeError):
    """A command exited non-zero. The message names the command and its
    stderr, which is what a stop report must show."""


def run_live(argv: list[str]) -> tuple[int, str, str]:
    try:
        result = subprocess.run(argv, check=False, capture_output=True, text=True)
    except OSError as exc:
        # A missing binary raises before any process exists; report it as the
        # failed command it is rather than crashing with a traceback.
        return 127, "", str(exc)
    return result.returncode, result.stdout, result.stderr


def tail(text: str, lines: int = STDERR_TAIL_LINES) -> str:
    return "\n".join(text.rstrip("\n").splitlines()[-lines:])


def failure(argv: list[str], stderr: str) -> str:
    return f"`{' '.join(argv)}` failed:\n{tail(stderr)}"


def check(run: Runner, argv: list[str]) -> str:
    """Run ``argv`` and return its stdout, or raise ``CommandError``."""
    code, stdout, stderr = run(argv)
    if code != 0:
        raise CommandError(failure(argv, stderr))
    return stdout


def parse_pr_number(argv: list[str]) -> tuple[int, list[str]] | None:
    """The PR number and the non-``auto`` tokens besides it, or ``None`` when
    there is no number. Accepts the chain form ``269 auto``: ``/merge-pr`` is
    reached from a chain whose ``$ARGUMENTS`` carries the flag."""
    parsed = parse_chain_args(tokenize(argv))
    number = parsed["number"]
    if number is None:
        return None
    others = [token for token in parsed["rest"] if token != str(number)]
    return number, others


def state_path(run: Runner, pr: int) -> str:
    """Resolved through git, not hardcoded to ``.git/``, so a worktree gets its
    own gitdir's file."""
    return check(run, ["git", "rev-parse", "--git-path", f"merge-pr-{pr}.json"]).strip()


@dataclass
class State:
    branch: str
    just_closed: list[int]
    unconfirmed: list[int]
    skipped: list[str]

    def to_json(self) -> str:
        return json.dumps(
            {
                "branch": self.branch,
                "justClosed": self.just_closed,
                "unconfirmed": self.unconfirmed,
                "skipped": self.skipped,
            }
        )

    @classmethod
    def from_json(cls, text: str) -> State | None:
        try:
            raw: object = json.loads(text)
        except json.JSONDecodeError:
            return None
        if not isinstance(raw, dict):
            return None
        branch = raw.get("branch")
        just_closed = _ints(raw.get("justClosed"))
        unconfirmed = _ints(raw.get("unconfirmed"))
        skipped = _strs(raw.get("skipped"))
        if (
            isinstance(branch, str)
            and just_closed is not None
            and unconfirmed is not None
            and skipped is not None
        ):
            return cls(branch, just_closed, unconfirmed, skipped)
        return None


def _ints(value: object) -> list[int] | None:
    if isinstance(value, list) and all(isinstance(item, int) for item in value):
        return [item for item in value if isinstance(item, int)]
    return None


def _strs(value: object) -> list[str] | None:
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return [item for item in value if isinstance(item, str)]
    return None
