"""The operation path of handle_clinical_query (JSON mode, design record D1, D9, D11, D13).

The model chooses a typed operation; the engine executes it. Order ids and the
answer_type come from the executor and the D9 table, never from the model,
except for ``free_answer``, which keeps today's behaviour.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from samantha_server.engine.decision import EngineDecision, QueryTrace, RefusalTrace
from tests.llm.test_handlers_json_mode import _make_ctx, _make_json_llm_client

_WHERE_NONE: dict[str, Any] = {
    "state": None,
    "state_class": None,
    "priority": None,
    "has_flags": None,
    "rule_failed": None,
}


def _order(order_id: str, state: str, priority: str = "routine", **extra: Any) -> dict[str, Any]:
    return {
        "order_id": order_id,
        "current_state": state,
        "priority": priority,
        "flags": [],
        "created_at": "2026-01-01T00:00:00Z",
        **extra,
    }


_ORDERS: list[dict[str, Any]] = [
    _order("ORD-C", "HE_QC"),
    _order("ORD-B", "ACCEPTED", "routine"),
    _order("ORD-A", "ACCEPTED", "rush"),
    _order("ORD-F", "ACCEPTED", fixation_time_hours=3.0, ordered_tests=["HER2"]),
]


def _response(operation: dict[str, Any], reasoning: str = "because") -> str:
    return json.dumps({"reasoning": reasoning, "operation": operation})


def _list_where(**where: Any) -> dict[str, Any]:
    return {"op": "list_orders", "where": {**_WHERE_NONE, **where}}


@pytest.fixture(autouse=True)
def _json_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    from samantha_server import config

    monkeypatch.setattr(config, "SAMANTHA_LLM_OUTPUT_MODE", "json")


@pytest.fixture(scope="module")
def catalog() -> Mapping[str, Any]:
    from samantha_server.rules.loader import RuleIndex, load_rule_specs
    from samantha_server.rules.query_executor import build_rule_failed_catalog

    specs = Path(__file__).resolve().parents[2] / "samantha_server" / "rules" / "specs"
    return build_rule_failed_catalog(RuleIndex(load_rule_specs(specs)))


def _run(
    operation: dict[str, Any],
    *,
    orders: object = None,
    catalog: Mapping[str, Any] | None = None,
) -> tuple[EngineDecision, Any]:
    from samantha_server.llm.handlers import handle_clinical_query
    from samantha_server.skills.loader import discover

    event_data: dict[str, Any] = {"query": "q", "orders": _ORDERS if orders is None else orders}
    llm = _make_json_llm_client(_response(operation))
    decision = handle_clinical_query(
        _make_ctx(event_data=event_data), llm, discover(), rule_failed_catalog=catalog
    )
    return decision, llm


def _query_trace(decision: EngineDecision) -> QueryTrace:
    trace = decision.decision_traces[0]
    assert isinstance(trace, QueryTrace)
    return trace


def _refusal_trace(decision: EngineDecision) -> RefusalTrace:
    trace = decision.decision_traces[0]
    assert isinstance(trace, RefusalTrace)
    return trace


# ---------------------------------------------------------------------------
# The request
# ---------------------------------------------------------------------------


def test_sends_the_v2_schema_under_its_name() -> None:
    from samantha_server.llm.schemas import QUERY_RESPONSE_V2_JSON_SCHEMA

    _, llm = _run(_list_where(state=["ACCEPTED"]))

    kwargs = llm.complete_json.call_args.kwargs
    assert kwargs["schema"] is QUERY_RESPONSE_V2_JSON_SCHEMA
    assert kwargs["schema_name"] == "QueryResponseV2"


# ---------------------------------------------------------------------------
# Executed operations
# ---------------------------------------------------------------------------


def test_list_orders_ids_come_from_the_executor() -> None:
    decision, _ = _run(_list_where(state=["ACCEPTED"]))

    trace = _query_trace(decision)
    assert decision.outcome == "query_response"
    assert trace.parsed_answer_type == "order_list"
    assert set(trace.parsed_order_ids or ()) == {"ORD-A", "ORD-B", "ORD-F"}
    assert trace.operation == "list_orders"
    assert trace.operation_spec_hashes == ()


def test_list_orders_with_no_match_is_no_orders() -> None:
    decision, _ = _run(_list_where(state=["FISH_SEND_OUT"]))

    trace = _query_trace(decision)
    assert trace.parsed_answer_type == "no_orders"
    assert trace.parsed_order_ids == ()


def test_rank_orders_is_ranked_and_cut_to_the_limit() -> None:
    decision, _ = _run(
        {"op": "rank_orders", "where": {**_WHERE_NONE, "state": ["ACCEPTED"]}, "limit": 2}
    )

    trace = _query_trace(decision)
    assert trace.parsed_answer_type == "prioritized_list"
    assert trace.parsed_order_ids == ("ORD-A", "ORD-B")
    assert trace.operation == "rank_orders"


def test_order_status_names_the_subject() -> None:
    decision, _ = _run({"op": "order_status", "order_id": "ORD-C"})

    trace = _query_trace(decision)
    assert trace.parsed_answer_type == "order_status"
    assert trace.parsed_order_ids == ("ORD-C",)
    assert trace.operation == "order_status"


def test_operation_args_are_canonical_json_without_op() -> None:
    decision, _ = _run(
        {"op": "rank_orders", "where": {**_WHERE_NONE, "state": ["ACCEPTED"]}, "limit": 2}
    )

    expected = json.dumps(
        {"where": {**_WHERE_NONE, "state": ["ACCEPTED"]}, "limit": 2},
        sort_keys=True,
        separators=(",", ":"),
    )
    assert _query_trace(decision).operation_args == expected


def test_state_class_wins_over_state_and_the_trace_says_so() -> None:
    orders = [_order("ORD-A", "ACCEPTED"), _order("ORD-H", "RESULTING_HOLD")]
    where = {"state": ["ACCEPTED"], "state_class": "active"}
    decision, _ = _run(_list_where(**where), orders=orders)

    trace = _query_trace(decision)
    assert set(trace.parsed_order_ids or ()) == {"ORD-A", "ORD-H"}
    assert trace.operation_state_ignored is True
    expected = json.dumps(
        {"where": {**_WHERE_NONE, **where}}, sort_keys=True, separators=(",", ":")
    )
    assert trace.operation_args == expected


def test_state_class_alone_leaves_state_ignored_false() -> None:
    decision, _ = _run(_list_where(state_class="active"))

    assert _query_trace(decision).operation_state_ignored is False


def test_state_ignored_override_is_logged_without_order_ids_or_states(
    caplog: pytest.LogCaptureFixture,
) -> None:
    orders = [_order("ORD-A", "ACCEPTED")]
    where = {"state": ["ACCEPTED"], "state_class": "active"}

    with caplog.at_level(logging.WARNING, logger="samantha_server.llm.handlers"):
        _run(_list_where(**where), orders=orders)

    assert "where.state ignored" in caplog.text
    assert "list_orders" in caplog.text
    assert "active" in caplog.text
    assert "ORD-A" not in caplog.text
    assert "ACCEPTED" not in caplog.text


def test_state_class_alone_logs_no_override_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="samantha_server.llm.handlers"):
        _run(_list_where(state_class="active"))

    assert "where.state ignored" not in caplog.text


def test_rule_failed_runs_against_the_catalog_and_records_the_spec_hash(
    catalog: Mapping[str, Any],
) -> None:
    decision, _ = _run(_list_where(rule_failed="ACC-006"), catalog=catalog)

    trace = _query_trace(decision)
    assert trace.parsed_order_ids == ("ORD-F",)
    assert trace.operation_spec_hashes == (("ACC-006", catalog["ACC-006"].spec_hash),)


def test_response_text_hash_is_the_canonical_hash_of_the_parsed_v2_response() -> None:
    from samantha_server.llm.schemas import QueryResponseV2

    operation = _list_where(state=["ACCEPTED"])
    decision, _ = _run(operation)

    parsed = QueryResponseV2.model_validate_json(_response(operation))
    canonical = json.dumps(parsed.model_dump(), sort_keys=True, separators=(",", ":"))
    assert (
        _query_trace(decision).response_text_hash == hashlib.sha256(canonical.encode()).hexdigest()
    )


# ---------------------------------------------------------------------------
# Operations the executor never sees
# ---------------------------------------------------------------------------


def test_cannot_answer_is_uncertain_and_skips_the_executor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import samantha_server.llm.handlers as handlers

    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the executor must not run for cannot_answer")

    monkeypatch.setattr(handlers, "execute", boom)
    decision, _ = _run({"op": "cannot_answer", "reason": "data_not_in_orders"})

    trace = _query_trace(decision)
    assert trace.parsed_answer_type == "uncertain"
    assert trace.parsed_order_ids == ()
    assert trace.operation == "cannot_answer"
    assert trace.operation_args == '{"reason":"data_not_in_orders"}'


def test_free_answer_keeps_the_models_answer_type_and_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import samantha_server.llm.handlers as handlers

    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the executor must not run for free_answer")

    monkeypatch.setattr(handlers, "execute", boom)
    decision, _ = _run(
        {
            "op": "free_answer",
            "answer_type": "order_list",
            "order_ids": ["ORD-A", "ORD-B"],
            "caveats": "c",
        }
    )

    trace = _query_trace(decision)
    assert trace.parsed_answer_type == "order_list"
    assert trace.parsed_order_ids == ("ORD-A", "ORD-B")
    assert trace.operation == "free_answer"
    # caveats is model free text and stays out of the signed receipt (D13: no
    # free text in operation_args); response_text_hash still covers it.
    assert json.loads(trace.operation_args) == {
        "answer_type": "order_list",
        "order_ids": ["ORD-A", "ORD-B"],
    }


# ---------------------------------------------------------------------------
# Refusals (D11)
# ---------------------------------------------------------------------------


def test_v1_shaped_response_is_unparseable() -> None:
    from samantha_server.llm.handlers import handle_clinical_query
    from samantha_server.skills.loader import discover

    v1 = json.dumps({"answer_type": "no_orders", "order_ids": [], "reasoning": "", "caveats": ""})
    decision = handle_clinical_query(_make_ctx(), _make_json_llm_client(v1), discover())

    assert decision.outcome == "refused_unparseable_response"
    assert _refusal_trace(decision).refusal_reason == "STAGE_PRE_UNPARSEABLE"


def test_rule_failed_without_a_catalog_is_an_invalid_operation() -> None:
    decision, _ = _run(_list_where(rule_failed="ACC-006"), catalog=None)

    assert decision.outcome == "refused_invalid_operation"
    assert _refusal_trace(decision).refusal_reason == "STAGE_PRE_INVALID_OPERATION"
    assert decision.latency_us == 1000


def test_rule_failed_missing_from_the_catalog_is_an_invalid_operation() -> None:
    decision, _ = _run(_list_where(rule_failed="ACC-006"), catalog={})

    assert _refusal_trace(decision).refusal_reason == "STAGE_PRE_INVALID_OPERATION"


def test_executor_error_is_refused_and_the_code_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="samantha_server.llm.handlers"):
        decision, _ = _run({"op": "order_status", "order_id": "ORD-NOPE"})

    assert decision.outcome == "refused_executor_error"
    assert _refusal_trace(decision).refusal_reason == "STAGE_PRE_EXECUTOR_ERROR"
    assert decision.latency_us == 1000
    assert "order_not_found" in caplog.text


def test_executor_input_check_error_is_refused() -> None:
    decision, _ = _run(_list_where(), orders=[_order("ORD-X", "NOT_A_STATE")])

    assert _refusal_trace(decision).refusal_reason == "STAGE_PRE_EXECUTOR_ERROR"


_WITH_SKIPPED = [*_ORDERS, {"no_order_id": True}]


@pytest.mark.parametrize(
    "operation",
    [
        _list_where(state=["ACCEPTED"]),
        {"op": "rank_orders", "where": _WHERE_NONE, "limit": None},
    ],
)
def test_skipped_orders_refuse_list_and_rank_without_calling_the_executor(
    operation: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import samantha_server.llm.handlers as handlers

    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the executor must not run when an order was skipped")

    monkeypatch.setattr(handlers, "execute", boom)
    with caplog.at_level(logging.WARNING, logger="samantha_server.llm.handlers"):
        decision, _ = _run(operation, orders=_WITH_SKIPPED)

    assert decision.outcome == "refused_executor_error"
    assert _refusal_trace(decision).refusal_reason == "STAGE_PRE_EXECUTOR_ERROR"
    assert "skipped_orders" in caplog.text


def test_skipped_orders_do_not_refuse_order_status() -> None:
    decision, _ = _run({"op": "order_status", "order_id": "ORD-C"}, orders=_WITH_SKIPPED)

    assert _query_trace(decision).parsed_order_ids == ("ORD-C",)


def test_skipped_orders_do_not_refuse_cannot_answer_or_free_answer() -> None:
    for operation in (
        {"op": "cannot_answer", "reason": "data_not_in_orders"},
        {"op": "free_answer", "answer_type": "no_orders", "order_ids": [], "caveats": ""},
    ):
        decision, _ = _run(operation, orders=_WITH_SKIPPED)
        assert decision.outcome == "query_response"


def test_malformed_orders_payload_refuses_list_orders() -> None:
    """A non-list payload is dropped whole, so a list over it would be a silent no_orders."""
    decision, _ = _run(_list_where(state=["ACCEPTED"]), orders={"not": "a list"})

    assert decision.outcome == "refused_executor_error"
    assert _refusal_trace(decision).refusal_reason == "STAGE_PRE_EXECUTOR_ERROR"


def test_coerce_orders_counts_every_skipped_item() -> None:
    from samantha_server.llm.handlers import _coerce_orders

    coerced = _coerce_orders([_order("ORD-1", "ACCEPTED"), "not a mapping", {"no_order_id": 1}])

    assert [o.order_id for o in coerced] == ["ORD-1"]
    assert coerced.skipped == 2
    assert _coerce_orders(None).skipped == 0
