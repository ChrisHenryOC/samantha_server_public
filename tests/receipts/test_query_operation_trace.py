"""(D13): operation fields on QueryTrace.

The three fields are default-valued so a receipt signed before they existed
still verifies (exclude_defaults drops them from the canonical payload). When
set they are signed, survive a store-style rehydration, and are tamper-evident.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from samantha_server.engine.decision import EngineDecision, QueryTrace
from samantha_server.receipts.signing import (
    SignedReceipt,
    VerificationResult,
    sign_decision,
    verify_signature,
)

_SEED = bytes(range(32))
_OPERATION: dict[str, Any] = {
    "operation": "rank_orders",
    "operation_args": '{"limit":3,"where":{"state":["PATHOLOGIST_SIGNOUT"]}}',
    "operation_spec_hashes": (("ACC-006", "a" * 64),),
}
_NEW_KEYS = ("operation", "operation_args", "operation_spec_hashes")


def _decision(**extra: Any) -> EngineDecision:
    trace = QueryTrace(
        query_text_hash="1" * 64,
        skill_doc_hash="2" * 64,
        scenarios_cited=(),
        model_id="m",
        response_text_hash="3" * 64,
        **extra,
    )
    return EngineDecision(
        applied_rule_id=None,
        next_state="HOLD",
        flags_added=(),
        flags_cleared=(),
        outcome="query_response",
        also_matched=(),
        dispatched_rule_ids=(),
        event_input_hash="b" * 64,
        primitive_traces={},
        latency_us=7,
        decision_traces=(trace,),
    )


def test_operation_fields_default_to_absent() -> None:
    trace = _decision().decision_traces[0]
    assert isinstance(trace, QueryTrace)
    assert trace.operation is None
    assert trace.operation_args == ""
    assert trace.operation_spec_hashes == ()


def test_receipt_signed_without_operation_fields_still_verifies() -> None:
    """A legacy payload carries none of the new keys and verifies unchanged."""
    receipt = sign_decision(_decision(), key_id="v1", signing_key=_SEED)
    payload = receipt.canonical_payload_bytes().decode()
    trace_payload = json.loads(payload)["decision_traces"][0]
    assert not any(key in trace_payload for key in _NEW_KEYS)

    rehydrated = SignedReceipt(
        receipt_id=receipt.receipt_id,
        decision=EngineDecision.model_validate_json(payload),
        signer_key_id=receipt.signer_key_id,
        signature=receipt.signature,
        signed_at_utc=datetime.now(tz=UTC),
    )
    assert verify_signature(rehydrated, current_key=_SEED, current_key_id="v1") is (
        VerificationResult.VALID
    )


def test_operation_fields_round_trip_and_verify() -> None:
    receipt = sign_decision(_decision(**_OPERATION), key_id="v1", signing_key=_SEED)
    payload = receipt.canonical_payload_bytes().decode()
    trace_payload = json.loads(payload)["decision_traces"][0]
    assert all(key in trace_payload for key in _NEW_KEYS)

    rehydrated = SignedReceipt(
        receipt_id=receipt.receipt_id,
        decision=EngineDecision.model_validate_json(payload),
        signer_key_id=receipt.signer_key_id,
        signature=receipt.signature,
        signed_at_utc=datetime.now(tz=UTC),
    )
    assert rehydrated.decision == receipt.decision
    assert verify_signature(rehydrated, current_key=_SEED, current_key_id="v1") is (
        VerificationResult.VALID
    )


def test_operation_fields_are_covered_by_the_signature() -> None:
    receipt = sign_decision(_decision(**_OPERATION), key_id="v1", signing_key=_SEED)
    tampered = receipt.model_copy(
        update={"decision": _decision(**{**_OPERATION, "operation_args": '{"limit":1}'})}
    )
    assert verify_signature(tampered, current_key=_SEED, current_key_id="v1") is (
        VerificationResult.INVALID_SIGNATURE
    )


def test_operation_state_ignored_defaults_to_false_and_stays_out_of_the_payload() -> None:
    """A receipt signed before the field existed verifies unchanged."""
    decision = _decision(**_OPERATION)
    trace = decision.decision_traces[0]
    assert isinstance(trace, QueryTrace)
    assert trace.operation_state_ignored is False

    receipt = sign_decision(decision, key_id="v1", signing_key=_SEED)
    trace_payload = json.loads(receipt.canonical_payload_bytes().decode())["decision_traces"][0]
    assert "operation_state_ignored" not in trace_payload
    assert verify_signature(receipt, current_key=_SEED, current_key_id="v1") is (
        VerificationResult.VALID
    )


def test_operation_state_ignored_round_trips_and_verifies() -> None:
    receipt = sign_decision(
        _decision(**_OPERATION, operation_state_ignored=True), key_id="v1", signing_key=_SEED
    )
    payload = receipt.canonical_payload_bytes().decode()
    assert json.loads(payload)["decision_traces"][0]["operation_state_ignored"] is True

    rehydrated = SignedReceipt(
        receipt_id=receipt.receipt_id,
        decision=EngineDecision.model_validate_json(payload),
        signer_key_id=receipt.signer_key_id,
        signature=receipt.signature,
        signed_at_utc=datetime.now(tz=UTC),
    )
    assert rehydrated.decision == receipt.decision
    assert verify_signature(rehydrated, current_key=_SEED, current_key_id="v1") is (
        VerificationResult.VALID
    )


def test_operation_state_ignored_is_covered_by_the_signature() -> None:
    receipt = sign_decision(
        _decision(**_OPERATION, operation_state_ignored=True), key_id="v1", signing_key=_SEED
    )
    tampered = receipt.model_copy(update={"decision": _decision(**_OPERATION)})
    assert verify_signature(tampered, current_key=_SEED, current_key_id="v1") is (
        VerificationResult.INVALID_SIGNATURE
    )
