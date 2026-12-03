"""Unit tests for the ``pre-commit-checks.sh`` PreToolUse hook.

Drives the real hook script via subprocess with hook JSON on stdin, a
tmp_path standing in for ``CLAUDE_PROJECT_DIR``, and a fake ``uv``
executable on PATH that records its argv and exits/prints per env vars.
Mirrors the subprocess style of ``tests/harness/test_run_wrapper.py``.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_HOOK = _REPO_ROOT / ".claude" / "hooks" / "pre-commit-checks.sh"

_FAKE_UV = """#!/bin/bash
# Fake uv: records argv, then behaves per FAKE_* env vars.
echo "$@" >> "$FAKE_UV_LOG"

if [[ "$1 $2" == "run pytest"* || "$*" == *"pytest"* ]]; then
  if [[ -n "$FAKE_PYTEST_OUTPUT" ]]; then
    echo "$FAKE_PYTEST_OUTPUT"
  fi
  exit "${FAKE_PYTEST_EXIT:-0}"
fi

if [[ "$*" == *"mypy"* ]]; then
  if [[ -n "$FAKE_MYPY_OUTPUT" ]]; then
    echo "$FAKE_MYPY_OUTPUT"
  fi
  exit "${FAKE_MYPY_EXIT:-0}"
fi

exit 0
"""


def _make_project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("")
    (tmp_path / "tests").mkdir()
    return tmp_path


def _make_fake_uv(tmp_path: Path) -> tuple[Path, Path]:
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    uv_path = bin_dir / "uv"
    uv_path.write_text(_FAKE_UV)
    uv_path.chmod(uv_path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    log_path = tmp_path / "uv.log"
    return bin_dir, log_path


def _run_hook(
    tmp_path: Path,
    command: str,
    *,
    extra_env: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], Path]:
    bin_dir, log_path = _make_fake_uv(tmp_path)
    env = dict(os.environ)
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["FAKE_UV_LOG"] = str(log_path)
    if extra_env:
        env.update(extra_env)

    result = subprocess.run(
        ["bash", str(_HOOK)],
        input=json.dumps({"tool_input": {"command": command}}),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, log_path


def test_non_commit_command_exits_0_and_never_calls_uv(tmp_path: Path) -> None:
    _make_project(tmp_path)

    result, log_path = _run_hook(tmp_path, "git status")

    assert result.returncode == 0, result.stderr
    assert not log_path.exists()


def test_pytest_and_mypy_pass_exits_0_and_mypy_called_with_run_mypy(tmp_path: Path) -> None:
    _make_project(tmp_path)

    result, log_path = _run_hook(tmp_path, "git commit -m 'msg'")

    assert result.returncode == 0, result.stderr
    lines = log_path.read_text().splitlines()
    assert "run mypy" in lines


def test_mypy_failure_exits_2_with_mypy_output_on_stderr(tmp_path: Path) -> None:
    _make_project(tmp_path)

    result, _ = _run_hook(
        tmp_path,
        "git commit -m 'msg'",
        extra_env={"FAKE_MYPY_EXIT": "1", "FAKE_MYPY_OUTPUT": "some/file.py: error: bad type"},
    )

    assert result.returncode == 2
    assert "some/file.py: error: bad type" in result.stderr


def test_pytest_failure_exits_2_and_mypy_not_invoked(tmp_path: Path) -> None:
    _make_project(tmp_path)

    result, log_path = _run_hook(
        tmp_path,
        "git commit -m 'msg'",
        extra_env={"FAKE_PYTEST_EXIT": "1", "FAKE_PYTEST_OUTPUT": "1 failed"},
    )

    assert result.returncode == 2
    lines = log_path.read_text().splitlines()
    assert "run mypy" not in lines


_OMLX_HINT = "pre-commit-checks: pytest failed because the oMLX probe failed"


# One cause string per probe-failure branch in samantha_server/llm/omlx_client.py.
@pytest.mark.parametrize(
    "probe_cause",
    [
        "oMLX server probe failed: ConnectError",
        "oMLX server probe returned HTTP 503; ensure the server is running.",
        "oMLX probe response is not valid JSON; model server not ready.",
        "oMLX probe response missing 'data' key; model server not ready.",
    ],
)
def test_pytest_failure_with_omlx_probe_cause_prints_omlx_hint(
    tmp_path: Path, probe_cause: str
) -> None:
    _make_project(tmp_path)

    result, _ = _run_hook(
        tmp_path,
        "git commit -m 'msg'",
        extra_env={"FAKE_PYTEST_EXIT": "1", "FAKE_PYTEST_OUTPUT": f"cause={probe_cause}"},
    )

    assert result.returncode == 2
    assert _OMLX_HINT in result.stderr
    # The probe targets the configured base URL, so the hint must not name a fixed address.
    assert "127.0.0.1" not in result.stderr


def test_pytest_failure_without_omlx_probe_string_has_no_omlx_hint(tmp_path: Path) -> None:
    _make_project(tmp_path)

    result, _ = _run_hook(
        tmp_path,
        "git commit -m 'msg'",
        extra_env={"FAKE_PYTEST_EXIT": "1", "FAKE_PYTEST_OUTPUT": "AssertionError: nope"},
    )

    assert result.returncode == 2
    assert _OMLX_HINT not in result.stderr


def test_settings_json_registers_pre_commit_checks_with_timeout_180() -> None:
    settings = json.loads((_REPO_ROOT / ".claude" / "settings.json").read_text())

    pre_tool_use = settings["hooks"]["PreToolUse"]
    matching = [
        hook
        for entry in pre_tool_use
        for hook in entry["hooks"]
        if "pre-commit-checks.sh" in hook["command"]
    ]
    assert len(matching) == 1
    assert matching[0]["timeout"] == 180
    assert not any(
        "pre-commit-tests.sh" in hook["command"]
        for entry in pre_tool_use
        for hook in entry["hooks"]
    )


def test_old_hook_file_no_longer_exists() -> None:
    assert not (_REPO_ROOT / ".claude" / "hooks" / "pre-commit-tests.sh").exists()


def test_uninitialised_project_exits_0_and_never_calls_uv(tmp_path: Path) -> None:
    # No pyproject.toml / tests/: the hook skips cleanly (pre-Phase-1 branch).
    result, log_path = _run_hook(tmp_path, "git commit -m 'msg'")

    assert result.returncode == 0, result.stderr
    assert not log_path.exists()


def test_unset_claude_project_dir_blocks_the_commit(tmp_path: Path) -> None:
    _make_project(tmp_path)

    result, log_path = _run_hook(
        tmp_path, "git commit -m 'msg'", extra_env={"CLAUDE_PROJECT_DIR": ""}
    )

    assert result.returncode == 2
    assert "CLAUDE_PROJECT_DIR is not set" in result.stderr
    assert not log_path.exists()


def test_unreachable_claude_project_dir_blocks_the_commit(tmp_path: Path) -> None:
    missing = tmp_path / "missing"

    result, log_path = _run_hook(
        tmp_path, "git commit -m 'msg'", extra_env={"CLAUDE_PROJECT_DIR": str(missing)}
    )

    assert result.returncode == 2
    assert f"cannot cd to {missing}" in result.stderr
    assert not log_path.exists()


def test_missing_jq_blocks_the_commit(tmp_path: Path) -> None:
    empty_bin = tmp_path / "emptybin"
    empty_bin.mkdir()

    result = subprocess.run(
        ["/bin/bash", str(_HOOK)],
        input=json.dumps({"tool_input": {"command": "git commit -m 'msg'"}}),
        env={"PATH": str(empty_bin), "CLAUDE_PROJECT_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2
    assert "jq is required" in result.stderr
