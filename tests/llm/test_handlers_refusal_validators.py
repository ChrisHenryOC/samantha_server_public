"""(v0.2 plan 5.1): response validators on the clinical-query JSON path.

A truncated response, a response whose grammar was not enforced, and an empty
order_list fallback answer each route to a signed refusal instead of an answer.
A free_answer naming an order that is not in the request is refused too.
``None`` and ``True`` grammar_enforced, and a normal finish, still answer.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import pytest

from samantha_server.engine.decision import EngineDecision, QueryTrace, RefusalTrace
from samantha_server.llm.client import FinishReason
from samantha_server.receipts.signing import sign_decision
from tests.llm.query_response_helpers import free_answer_json
from tests.llm.test_handlers_json_mode import _make_ctx, _make_json_llm_client

_SEED = bytes(range(32))

_LIST_ORDERS = json.dumps(
    {
        "reasoning": "r",
        "operation": {
            "op": "list_orders",
            "where": {
                "state": ["ACCEPTED"],
                "state_class": None,
                "priority": None,
                "has_flags": None,
                "rule_failed": None,
            },
        },
    }
)
_ORDERS = [
    {
        "order_id": "ORD-A",
        "current_state": "ACCEPTED",
        "priority": "routine",
        "flags": [],
        "created_at": "2026-01-01T00:00:00Z",
    }
]


@pytest.fixture(autouse=True)
def _json_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    from samantha_server import config

    monkeypatch.setattr(config, "SAMANTHA_LLM_OUTPUT_MODE", "json")


def _run(
    text: str,
    *,
    finish_reason: FinishReason | None = None,
    grammar_enforced: bool | None = None,
    orders: list[Any] | None = None,
) -> EngineDecision:
    from samantha_server.llm.handlers import handle_clinical_query
    from samantha_server.skills.loader import discover

    llm = _make_json_llm_client(
        text, finish_reason=finish_reason, grammar_enforced=grammar_enforced
    )
    event_data: dict[str, Any] = {"query": "q", "orders": _ORDERS if orders is None else orders}
    return handle_clinical_query(_make_ctx(event_data=event_data), llm, discover())


def _assert_signed_refusal(decision: EngineDecision, reason: str, outcome: str) -> None:
    assert decision.outcome == outcome
    trace = decision.decision_traces[0]
    assert isinstance(trace, RefusalTrace)
    assert trace.refusal_reason == reason
    receipt = sign_decision(decision, key_id="v1", signing_key=_SEED)
    payload = json.loads(receipt.canonical_payload_bytes())
    assert payload["outcome"] == outcome
    assert payload["decision_traces"][0]["refusal_reason"] == reason


def test_truncated_response_is_refused_and_signed(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        decision = _run(_LIST_ORDERS, finish_reason="length")

    _assert_signed_refusal(decision, "STAGE_PRE_TRUNCATED", "refused_truncated_response")
    assert any("truncated" in r.getMessage() for r in caplog.records)


def test_truncated_response_is_refused_before_parsing() -> None:
    """A cut-off body is not valid JSON; truncation, not unparseable, is the reason."""
    decision = _run('{"reasoning": "cut', finish_reason="length")

    _assert_signed_refusal(decision, "STAGE_PRE_TRUNCATED", "refused_truncated_response")


def test_unenforced_grammar_is_refused_and_signed(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        decision = _run(_LIST_ORDERS, grammar_enforced=False)

    _assert_signed_refusal(decision, "STAGE_PRE_GRAMMAR_UNENFORCED", "refused_grammar_unenforced")
    assert any("not enforced" in r.getMessage() for r in caplog.records)


def test_truncation_is_checked_before_grammar() -> None:
    decision = _run(_LIST_ORDERS, finish_reason="length", grammar_enforced=False)

    assert _refusal_reason(decision) == "STAGE_PRE_TRUNCATED"


def test_empty_order_list_fallback_is_refused_and_signed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        decision = _run(free_answer_json("order_list", [], reasoning="r"))

    _assert_signed_refusal(decision, "STAGE_PRE_EMPTY_ANSWER", "refused_empty_answer")
    assert any("empty" in r.getMessage() for r in caplog.records)


def _refusal_reason(decision: EngineDecision) -> str:
    trace = decision.decision_traces[0]
    assert isinstance(trace, RefusalTrace)
    return trace.refusal_reason


@pytest.mark.parametrize("grammar_enforced", [None, True])
def test_grammar_not_known_to_be_unenforced_answers(grammar_enforced: bool | None) -> None:
    decision = _run(_LIST_ORDERS, grammar_enforced=grammar_enforced)

    assert decision.outcome == "query_response"
    assert isinstance(decision.decision_traces[0], QueryTrace)


def test_normal_finish_answers() -> None:
    decision = _run(_LIST_ORDERS, finish_reason="stop")

    assert decision.outcome == "query_response"


def test_order_list_with_ids_answers() -> None:
    decision = _run(free_answer_json("order_list", ["ORD-A"], reasoning="r"))

    assert decision.outcome == "query_response"


def test_no_orders_with_empty_ids_still_answers() -> None:
    decision = _run(free_answer_json("no_orders", [], reasoning="r"))

    assert decision.outcome == "query_response"


def test_free_answer_naming_an_unknown_order_is_refused_and_signed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        decision = _run(
            free_answer_json("order_list", ["ORD-A", "ORD-NOPE", "ORD-NOPE"], reasoning="r")
        )

    _assert_signed_refusal(decision, "STAGE_PRE_UNKNOWN_ORDER", "refused_unknown_order")
    assert not any(isinstance(t, QueryTrace) for t in decision.decision_traces)
    messages = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    # The count is of distinct unknown ids, not occurrences.
    assert "free_answer names 1 unknown order id(s); refusing the answer." in messages
    assert not any("ORD-NOPE" in m for m in messages)


def test_unknown_order_is_refused_for_any_answer_type() -> None:
    decision = _run(free_answer_json("order_status", ["ORD-NOPE"], reasoning="r"))

    assert _refusal_reason(decision) == "STAGE_PRE_UNKNOWN_ORDER"


def test_id_that_may_belong_to_a_skipped_order_is_refused() -> None:
    """D11: a malformed order is skipped, so an id it might carry is not in the request."""
    skipped_orders = [*_ORDERS, {"current_state": "ACCEPTED"}, "not-a-mapping"]

    decision = _run(free_answer_json("order_list", ["ORD-B"], reasoning="r"), orders=skipped_orders)

    assert _refusal_reason(decision) == "STAGE_PRE_UNKNOWN_ORDER"
