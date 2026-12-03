"""Engine provenance fields on QueryTrace and LLMReviewTrace.

The fields are default-valued so receipts signed before the change still
verify (exclude_defaults drops them from the canonical payload). When set
they are signed, survive a store-style rehydration, and tamper-evident.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from samantha_server.engine.decision import EngineDecision, LLMReviewTrace, QueryTrace
from samantha_server.receipts.signing import (
    SignedReceipt,
    VerificationResult,
    sign_decision,
    verify_signature,
)

_SEED = bytes(range(32))
_PROVENANCE: dict[str, Any] = {
    "engine_name": "oMLX API",
    "engine_version": "0.6.4",
    "grammar_enforced": True,
    "chat_template_kwargs": {"enable_thinking": False},
    "json_schema_digest": "d" * 64,
    "profile_version": 1,
}


def _query_trace(**extra: Any) -> QueryTrace:
    return QueryTrace(
        query_text_hash="1" * 64,
        skill_doc_hash="2" * 64,
        scenarios_cited=("SC-001",),
        model_id="m",
        response_text_hash="3" * 64,
        **extra,
    )


def _review_trace(**extra: Any) -> LLMReviewTrace:
    return LLMReviewTrace(
        skill_doc_hash="2" * 64,
        model_id="m",
        response_text_hash="4" * 64,
        disposition="accept",
        **extra,
    )


def _decision(trace: QueryTrace | LLMReviewTrace) -> EngineDecision:
    return EngineDecision(
        applied_rule_id=None,
        next_state="HOLD",
        flags_added=(),
        flags_cleared=(),
        outcome="llm_query",
        also_matched=(),
        dispatched_rule_ids=(),
        event_input_hash="b" * 64,
        primitive_traces={},
        latency_us=7,
        decision_traces=(trace,),
    )


@pytest.mark.parametrize("make", [_query_trace, _review_trace])
def test_provenance_defaults_mean_unavailable(make: Any) -> None:
    trace = make()
    assert trace.engine_name == "unknown"
    assert trace.engine_version == "unknown"
    assert trace.grammar_enforced is None
    assert trace.chat_template_kwargs is None
    assert trace.json_schema_digest is None
    assert trace.profile_version is None


@pytest.mark.parametrize("make", [_query_trace, _review_trace])
def test_provenance_round_trips_and_verifies(make: Any) -> None:
    decision = _decision(make(**_PROVENANCE))
    receipt = sign_decision(decision, key_id="v1", signing_key=_SEED)

    rehydrated = SignedReceipt(
        receipt_id=receipt.receipt_id,
        decision=EngineDecision.model_validate_json(receipt.canonical_payload_bytes().decode()),
        signer_key_id=receipt.signer_key_id,
        signature=receipt.signature,
        signed_at_utc=datetime.now(tz=UTC),
    )

    assert rehydrated.decision == decision
    assert verify_signature(rehydrated, current_key=_SEED, current_key_id="v1") is (
        VerificationResult.VALID
    )


@pytest.mark.parametrize("make", [_query_trace, _review_trace])
def test_provenance_is_covered_by_the_signature(make: Any) -> None:
    receipt = sign_decision(_decision(make(**_PROVENANCE)), key_id="v1", signing_key=_SEED)
    tampered_trace = make(**{**_PROVENANCE, "engine_version": "0.0.1"})
    tampered = receipt.model_copy(update={"decision": _decision(tampered_trace)})

    assert verify_signature(tampered, current_key=_SEED, current_key_id="v1") is (
        VerificationResult.INVALID_SIGNATURE
    )
