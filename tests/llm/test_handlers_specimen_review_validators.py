"""The truncation and grammar-enforcement response validators on the specimen-review JSON path.

A truncated response and a response whose grammar was not enforced each route to
a signed refusal that leaves the order in PENDING_LLM_REVIEW with its flag set,
even when the body parses as a valid disposition. ``None`` and ``True``
grammar_enforced, and a normal finish, still review.
"""

from __future__ import annotations

import json
import logging

import pytest

from samantha_server.engine.decision import EngineDecision, LLMReviewTrace, RefusalTrace
from samantha_server.llm.client import FinishReason
from samantha_server.receipts.signing import sign_decision
from tests.llm.test_handlers_json_mode import _make_json_llm_client
from tests.llm.test_specimen_review_json_mode import _ACCEPTED_JSON, _make_llm_review_ctx

_SEED = bytes(range(32))


def _run(
    text: str = _ACCEPTED_JSON,
    *,
    finish_reason: FinishReason | None = None,
    grammar_enforced: bool | None = None,
) -> EngineDecision:
    from samantha_server.llm.handlers import handle_pending_llm_review
    from samantha_server.skills.loader import discover

    llm = _make_json_llm_client(
        text, finish_reason=finish_reason, grammar_enforced=grammar_enforced
    )
    return handle_pending_llm_review(_make_llm_review_ctx(), llm, discover())


def _assert_signed_refusal(decision: EngineDecision, reason: str, outcome: str) -> None:
    assert decision.outcome == outcome
    assert decision.next_state == "PENDING_LLM_REVIEW"
    assert decision.flags_cleared == ()
    trace = decision.decision_traces[0]
    assert isinstance(trace, RefusalTrace)
    assert trace.refusal_reason == reason
    receipt = sign_decision(decision, key_id="v1", signing_key=_SEED)
    payload = json.loads(receipt.canonical_payload_bytes())
    assert payload["outcome"] == outcome
    assert payload["decision_traces"][0]["refusal_reason"] == reason


def test_truncated_review_is_refused_and_signed(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        decision = _run(finish_reason="length")

    _assert_signed_refusal(decision, "STAGE_PRE_TRUNCATED", "refused_truncated_response")
    assert any("truncated" in r.getMessage() for r in caplog.records)


def test_unenforced_grammar_review_is_refused_and_signed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        decision = _run(grammar_enforced=False)

    _assert_signed_refusal(decision, "STAGE_PRE_GRAMMAR_UNENFORCED", "refused_grammar_unenforced")
    assert any("not enforced" in r.getMessage() for r in caplog.records)


def test_truncation_is_checked_before_grammar() -> None:
    decision = _run(finish_reason="length", grammar_enforced=False)

    _assert_signed_refusal(decision, "STAGE_PRE_TRUNCATED", "refused_truncated_response")


@pytest.mark.parametrize("grammar_enforced", [None, True])
def test_grammar_not_known_to_be_unenforced_still_reviews(grammar_enforced: bool | None) -> None:
    decision = _run(grammar_enforced=grammar_enforced)

    assert decision.next_state == "ACCEPTED"
    assert isinstance(decision.decision_traces[0], LLMReviewTrace)


def test_normal_finish_still_reviews() -> None:
    decision = _run(finish_reason="stop")

    assert decision.outcome == "accepted_llm_review"
