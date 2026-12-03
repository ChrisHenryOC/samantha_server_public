"""Vendored captures replay through the real replay()."""

from __future__ import annotations

import json

import pytest

from samantha_server.scenarios.raw_capture import RawCaptureClient, StepLabelled
from samantha_server.scenarios.replay import replay
from tests.scenarios.capture_replay import (
    GEMMA_GRAMMAR_ON_CAPTURE,
    SCENARIOS_DIR,
    CaptureReplayClient,
    replay_gemma_capture,
)


def test_vendored_capture_holds_the_two_records() -> None:
    records = [
        json.loads(line) for line in GEMMA_GRAMMAR_ON_CAPTURE.read_text("utf-8").splitlines()
    ]

    assert [(r["scenario_id"], r["step_index"]) for r in records] == [("QR-001", 1), ("QR-023", 1)]
    assert all("engine_version" not in r for r in records)


def test_capture_replay_client_satisfies_step_labelled() -> None:
    client = CaptureReplayClient(
        GEMMA_GRAMMAR_ON_CAPTURE, engine_name="omlx", engine_version="0.6.4", grammar_enforced=True
    )

    assert isinstance(client, StepLabelled)
    assert isinstance(
        RawCaptureClient(None, GEMMA_GRAMMAR_ON_CAPTURE, factory=lambda: client), StepLabelled
    )


def test_replay_of_captures_grades_qr001_pass_and_qr023_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report = replay_gemma_capture(monkeypatch)

    steps = {v.scenario_id: v.step_verdicts[0] for v in report.scenario_verdicts}
    assert steps["QR-001"].status == "pass"
    assert steps["QR-023"].status == "mismatch_query_response"


def test_step_verdicts_carry_ids_match_and_engine_provenance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report = replay_gemma_capture(monkeypatch)

    steps = {v.scenario_id: v.step_verdicts[0] for v in report.scenario_verdicts}
    assert steps["QR-001"].ids_match is True
    # The capture's empty order_list is refused, so there are no ids to compare.
    assert steps["QR-023"].ids_match is None
    assert steps["QR-023"].refusal_reason == "STAGE_PRE_EMPTY_ANSWER"
    # A refusal carries no QueryTrace, hence no engine provenance.
    assert steps["QR-001"].engine_version == "0.6.4"
    assert steps["QR-001"].grammar_enforced is True


def test_query_step_carries_the_profile_version_of_its_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from samantha_server import config

    monkeypatch.setattr(config, "SAMANTHA_LLM_OUTPUT_MODE", "json")
    client = CaptureReplayClient(
        GEMMA_GRAMMAR_ON_CAPTURE,
        engine_name="omlx",
        engine_version="0.6.4",
        grammar_enforced=True,
        profile_version=3,
    )

    report = replay(SCENARIOS_DIR, _llm_client_override=client, include_scenario_ids={"QR-001"})

    assert report.scenario_verdicts[0].step_verdicts[0].profile_version == 3


def test_deterministic_step_has_no_llm_fields() -> None:
    report = replay(SCENARIOS_DIR, include_scenario_ids={"SC-001"})

    step = report.scenario_verdicts[0].step_verdicts[0]
    assert (step.ids_match, step.engine_version, step.grammar_enforced) == (None, None, None)
    assert step.profile_version is None


@pytest.mark.parametrize(
    ("parsed", "expected", "want"),
    [
        (("ORD-1", "ORD-2"), frozenset({"ORD-2", "ORD-1"}), True),
        ((), frozenset({"ORD-1"}), False),
        (("ORD-1", "ORD-9"), frozenset({"ORD-1"}), False),
        (None, frozenset({"ORD-1"}), None),
        ((), frozenset(), True),
        (("ORD-1",), frozenset(), False),
        (("ORD-1",), None, None),
    ],
)
def test_ids_match_helper(
    parsed: tuple[str, ...] | None, expected: frozenset[str] | None, want: bool | None
) -> None:
    from samantha_server.scenarios.replay import _ids_match

    assert _ids_match(parsed, expected) is want


def test_successful_llm_review_step_carries_engine_provenance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from samantha_server import config
    from samantha_server.llm.client import LLMResponse
    from tests.scenarios.capture_replay import CaptureReplayClient

    class _ReviewClient(CaptureReplayClient):
        def _answer(self) -> LLMResponse:
            return LLMResponse(
                text='{"disposition": "rejected", "reasoning": "Cytology imprint."}',
                input_tokens=1,
                output_tokens=1,
                model_id="m",
                latency_us=1,
                engine_name="omlx",
                engine_version="0.6.4",
                grammar_enforced=True,
                profile_version=2,
            )

    monkeypatch.setattr(config, "SAMANTHA_LLM_OUTPUT_MODE", "json")
    client = _ReviewClient(
        GEMMA_GRAMMAR_ON_CAPTURE, engine_name="x", engine_version="x", grammar_enforced=None
    )

    report = replay(SCENARIOS_DIR, _llm_client_override=client, include_scenario_ids={"LR-002"})

    llm_step = report.scenario_verdicts[0].step_verdicts[1]
    assert llm_step.status == "pass"
    assert (llm_step.engine_version, llm_step.grammar_enforced) == ("0.6.4", True)
    assert llm_step.profile_version == 2
