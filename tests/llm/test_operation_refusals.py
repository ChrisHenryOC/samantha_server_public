"""(D11): the two operation-path refusal reasons emit signed RefusalTraces."""

from __future__ import annotations

import json

import pytest

from samantha_server.engine.decision import RefusalTrace
from samantha_server.receipts.signing import sign_decision

_SEED = bytes(range(32))
_EVENT_HASH = "a" * 64


@pytest.mark.parametrize(
    ("reason", "outcome"),
    [
        ("STAGE_PRE_INVALID_OPERATION", "refused_invalid_operation"),
        ("STAGE_PRE_EXECUTOR_ERROR", "refused_executor_error"),
        ("STAGE_PRE_TRUNCATED", "refused_truncated_response"),
        ("STAGE_PRE_GRAMMAR_UNENFORCED", "refused_grammar_unenforced"),
        ("STAGE_PRE_EMPTY_ANSWER", "refused_empty_answer"),
        ("STAGE_PRE_UNKNOWN_ORDER", "refused_unknown_order"),
    ],
)
def test_refusal_reason_signs_a_refusal_trace(reason: str, outcome: str) -> None:
    from samantha_server.llm.handlers import _make_refusal_decision

    decision = _make_refusal_decision(
        reason,
        outcome,
        event_hash=_EVENT_HASH,
        current_state="ACCESSIONING",
        latency_us=5,
    )
    receipt = sign_decision(decision, key_id="v1", signing_key=_SEED)

    payload = json.loads(receipt.canonical_payload_bytes())
    assert payload["outcome"] == outcome
    trace = payload["decision_traces"][0]
    assert trace["kind"] == "refusal"
    assert trace["refusal_reason"] == reason
    assert isinstance(receipt.decision.decision_traces[0], RefusalTrace)


_MODEL_FAULT_REASONS = [
    "STAGE_PRE_INVALID_OPERATION",
    "STAGE_PRE_EXECUTOR_ERROR",
    "STAGE_PRE_TRUNCATED",
    "STAGE_PRE_GRAMMAR_UNENFORCED",
    "STAGE_PRE_EMPTY_ANSWER",
    "STAGE_PRE_UNKNOWN_ORDER",
]


@pytest.mark.parametrize("reason", _MODEL_FAULT_REASONS)
def test_new_reasons_are_not_operational_replay_statuses(reason: str) -> None:
    """D11: these are model or config faults, so they count against the model."""
    from samantha_server.scenarios.replay import (
        _CONTENT_FAILURE_REFUSAL_REASONS,
        _REFUSAL_REASON_TO_STATUS,
    )

    assert reason not in _REFUSAL_REASON_TO_STATUS
    assert reason in _CONTENT_FAILURE_REFUSAL_REASONS
