"""The --variants flag reaches both replay call sites."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import samantha_server.scenarios.replay as replay_module
from samantha_server.scenarios.replay import AccuracyReport, _build_replay_parser

_EMPTY_REPORT = AccuracyReport(
    included_accuracy=1.0,
    overall_accuracy=1.0,
    included_total=0,
    overall_total=0,
    included_pass=0,
    overall_pass=0,
    scenario_verdicts=(),
    p99_latency_us=None,
    p99_latency_us_llm=None,
)


def test_variants_flag_is_opt_in() -> None:
    parser = _build_replay_parser()

    assert parser.parse_args(["corpus"]).variants is False
    assert parser.parse_args(["corpus", "--variants"]).variants is True


@pytest.mark.parametrize("flags", [[], ["--variants"]])
def test_main_forwards_the_flag_to_replay(tmp_path: Path, flags: list[str]) -> None:
    import samantha_server.config as cfg

    mock_replay = MagicMock(return_value=_EMPTY_REPORT)

    with (
        patch.object(cfg, "LANGFUSE_ENABLED", False),
        patch.object(replay_module, "replay", mock_replay),
    ):
        replay_module.main([str(tmp_path), "--no-warm-up", *flags])

    assert mock_replay.call_args.kwargs["variants"] is bool(flags)


@pytest.mark.parametrize("flags", [[], ["--variants"]])
def test_main_forwards_the_flag_to_the_langfuse_export(tmp_path: Path, flags: list[str]) -> None:
    import samantha_server.config as cfg

    mock_export = MagicMock(return_value=(_EMPTY_REPORT, []))

    with (
        patch.object(cfg, "LANGFUSE_ENABLED", True),
        patch.object(cfg, "LANGFUSE_PUBLIC_KEY", "pk"),
        patch.object(cfg, "LANGFUSE_SECRET_KEY", "sk"),
        patch.object(cfg, "LANGFUSE_BASE_URL", "http://localhost:3000"),
        patch.object(replay_module, "replay_with_langfuse_export", mock_export),
    ):
        replay_module.main([str(tmp_path), "--no-warm-up", *flags])

    assert mock_export.call_args.kwargs["variants"] is bool(flags)


def test_langfuse_export_forwards_variants_to_replay() -> None:
    mock_replay = MagicMock(return_value=_EMPTY_REPORT)

    with patch.object(replay_module, "replay", mock_replay):
        replay_module.replay_with_langfuse_export(
            Path("corpus"),
            langfuse_base_url="http://localhost:3000",
            langfuse_public_key="pk",
            langfuse_secret_key="sk",
            release="r",
            variants=True,
        )

    assert mock_replay.call_args.kwargs["variants"] is True
