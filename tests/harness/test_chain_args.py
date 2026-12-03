"""Unit tests for the chain-command argument parser.

Ports the five `parseChainArgs` cases and the `tokenize` case from
``chenry_research``'s ``.claude/scripts/chain/args.ts`` /
``tests/chain/args.test.ts`` — the shared flag-parsing contract used by the
``/issue``, ``/review-pr``, ``/fix-review``, and ``/merge-pr`` command files.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from chain.args import main, parse_chain_args, tokenize

_REPO_ROOT = Path(__file__).resolve().parents[2]


def test_parse_chain_args_sets_flag_on_exact_auto_token_and_passes_rest_in_order() -> None:
    assert parse_chain_args(["283", "auto"]) == {
        "autoChain": True,
        "number": 283,
        "rest": ["283"],
    }
    assert parse_chain_args(["auto", "283", "tests", "security"]) == {
        "autoChain": True,
        "number": 283,
        "rest": ["283", "tests", "security"],
    }


def test_parse_chain_args_defaults_to_false_with_no_flag() -> None:
    assert parse_chain_args(["283"]) == {"autoChain": False, "number": 283, "rest": ["283"]}
    assert parse_chain_args([]) == {"autoChain": False, "number": None, "rest": []}


def test_parse_chain_args_is_idempotent_on_a_repeated_flag() -> None:
    assert parse_chain_args(["auto", "auto", "283"]) == {
        "autoChain": True,
        "number": 283,
        "rest": ["283"],
    }


def test_parse_chain_args_never_substring_matches() -> None:
    assert parse_chain_args(["automatic", "autopilot", "Auto"]) == {
        "autoChain": False,
        "number": None,
        "rest": ["automatic", "autopilot", "Auto"],
    }


def test_parse_chain_args_ignores_the_retired_full_flag_as_an_ordinary_token() -> None:
    # `full` was retired here on 2026-09-21 (upstream `chenry_research` retired
    # it 2026-09-13).
    assert parse_chain_args(["283", "auto", "full"]) == {
        "autoChain": True,
        "number": 283,
        "rest": ["283", "full"],
    }
    assert parse_chain_args(["full", "418"]) == {
        "autoChain": False,
        "number": 418,
        "rest": ["full", "418"],
    }


def test_parse_chain_args_number_is_the_first_full_digit_match_in_rest() -> None:
    assert parse_chain_args(["283", "auto"])["number"] == 283
    assert parse_chain_args(["auto", "tests", "283"]) == {
        "autoChain": True,
        "number": 283,
        "rest": ["tests", "283"],
    }
    assert parse_chain_args(["full", "418"])["number"] == 418
    assert parse_chain_args(["fix", "the", "parser"])["number"] is None
    assert parse_chain_args([])["number"] is None
    assert parse_chain_args(["12a"])["number"] is None


def test_tokenize_splits_a_single_quoted_string_and_accepts_argv_already_split() -> None:
    assert tokenize(["283 auto"]) == ["283", "auto"]
    assert tokenize(["283", "auto"]) == ["283", "auto"]
    assert tokenize(["  283\tauto  "]) == ["283", "auto"]


def test_cli_prints_json_when_run_as_a_module() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "chain.args", "283", "auto"],
        cwd=_REPO_ROOT,
        env={**os.environ, "PYTHONPATH": ".claude/scripts"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"autoChain": True, "number": 283, "rest": ["283"]}


def test_main_prints_json_for_explicit_argv(capsys: pytest.CaptureFixture[str]) -> None:
    main(["283", "auto"])

    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"autoChain": True, "number": 283, "rest": ["283"]}


def test_main_reads_sys_argv_when_argv_is_none(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["chain.args", "283", "auto"])

    main()

    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"autoChain": True, "number": 283, "rest": ["283"]}
