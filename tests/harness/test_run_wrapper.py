"""Unit tests for the ``.claude/scripts/run`` wrapper.

The wrapper is the allow-list behind the ``Bash(.claude/scripts/run:*)``
permission grant: it must refuse to exec anything that isn't a module that
actually exists under ``.claude/scripts/``.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_RUN = str(_REPO_ROOT / ".claude" / "scripts" / "run")


def test_run_rejects_a_module_not_under_claude_scripts() -> None:
    result = subprocess.run(
        [_RUN, "http.server"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2, result.stderr
    assert "run: unknown harness module: http.server" in result.stderr, result.stderr


def test_run_with_no_arguments_prints_usage_and_exits_2() -> None:
    result = subprocess.run(
        [_RUN],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2, result.stderr
    assert result.stderr.strip() != ""


def test_run_still_executes_a_real_harness_module() -> None:
    result = subprocess.run(
        [_RUN, "chain.args", "283", "auto"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"autoChain": True, "number": 283, "rest": ["283"]}


def test_run_works_with_a_relative_path_from_a_different_cwd() -> None:
    result = subprocess.run(
        ["../.claude/scripts/run", "chain.args", "12", "auto"],
        cwd=_REPO_ROOT / "tests",
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"autoChain": True, "number": 12, "rest": ["12"]}
