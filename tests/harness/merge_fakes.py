"""A scripted stand-in for the ``(argv) -> (returncode, stdout, stderr)``
runner ``merge.premerge`` / ``merge.postmerge`` inject, so no test shells out.

Not a test module (no ``test_`` prefix); both merge test files import it.
"""

from __future__ import annotations

Result = tuple[int, str, str]


class FakeRun:
    """Answers by the longest registered argv prefix; anything unregistered
    succeeds with empty output, so a test names only the calls it cares
    about. A list of results answers successive calls in order and repeats
    its last entry. ``calls`` records every argv in order."""

    def __init__(
        self, responses: dict[tuple[str, ...], Result | list[Result]] | None = None
    ) -> None:
        self.responses = dict(responses or {})
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> Result:
        self.calls.append(argv)
        for size in range(len(argv), 0, -1):
            key = tuple(argv[:size])
            hit = self.responses.get(key)
            if hit is None:
                continue
            if isinstance(hit, list):
                return hit.pop(0) if len(hit) > 1 else hit[0]
            return hit
        return (0, "", "")

    def ran(self, *prefix: str) -> bool:
        return any(call[: len(prefix)] == list(prefix) for call in self.calls)

    def count(self, *prefix: str) -> int:
        return sum(1 for call in self.calls if call[: len(prefix)] == list(prefix))
