"""/ D1-D3: the query operation models and their enum vocabularies."""

from __future__ import annotations

from typing import Any, get_args

import pytest
from pydantic import ValidationError

from samantha_server.models import VALID_STATES
from samantha_server.models.query_operations import (
    STATE_CLASSES,
    CannotAnswer,
    CannotAnswerReason,
    ListOrders,
    OrderStatus,
    Priority,
    RankOrders,
    RuleFailedId,
    StateClass,
    StateName,
    Where,
)

# D3: the 21 states the clinician ticked in Q3b. PENDING_LLM_REVIEW is not one.
_ACTIVE_STATES = frozenset(
    {
        "ACCESSIONING",
        "MISSING_INFO_HOLD",
        "MISSING_INFO_PROCEED",
        "ACCEPTED",
        "SAMPLE_PREP_PROCESSING",
        "SAMPLE_PREP_EMBEDDING",
        "SAMPLE_PREP_SECTIONING",
        "SAMPLE_PREP_QC",
        "HE_STAINING",
        "HE_QC",
        "PATHOLOGIST_HE_REVIEW",
        "IHC_STAINING",
        "IHC_QC",
        "IHC_SCORING",
        "SUGGEST_FISH_REFLEX",
        "FISH_SEND_OUT",
        "RESULTING_HOLD",
        "RESULTING",
        "PATHOLOGIST_SIGNOUT",
        "REPORT_GENERATION",
        "PENDING_HUMAN_REVIEW",
    }
)


def test_state_name_literal_matches_valid_states() -> None:
    assert set(get_args(StateName)) == VALID_STATES
    assert len(get_args(StateName)) == 26


def test_state_class_literal_matches_state_classes_keys() -> None:
    assert set(get_args(StateClass)) == set(STATE_CLASSES)


def test_state_classes_active_is_pinned_to_the_d3_list() -> None:
    assert len(_ACTIVE_STATES) == 21
    assert STATE_CLASSES["active"] == _ACTIVE_STATES


def test_state_classes_active_excludes_pending_llm_review() -> None:
    assert "PENDING_LLM_REVIEW" not in STATE_CLASSES["active"]


def test_state_classes_are_subsets_of_valid_states() -> None:
    for states in STATE_CLASSES.values():
        assert states <= VALID_STATES


def test_priority_literal_values() -> None:
    assert set(get_args(Priority)) == {"rush", "routine"}


def test_rule_failed_id_literal_is_acc_006_only() -> None:
    assert get_args(RuleFailedId) == ("ACC-006",)


def test_cannot_answer_reason_literal() -> None:
    assert get_args(CannotAnswerReason) == ("data_not_in_orders",)


def _where(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "state": None,
        "state_class": None,
        "priority": None,
        "has_flags": None,
        "rule_failed": None,
    }
    return {**base, **overrides}


def test_where_property_order_is_declaration_order() -> None:
    assert list(Where.model_fields) == [
        "state",
        "state_class",
        "priority",
        "has_flags",
        "rule_failed",
    ]


def test_where_accepts_all_null() -> None:
    where = Where.model_validate(_where())
    assert where.state is None
    assert where.has_flags is None


def test_where_accepts_full_state_list() -> None:
    where = Where.model_validate(_where(state=sorted(VALID_STATES)))
    assert where.state is not None
    assert len(where.state) == 26


@pytest.mark.parametrize(
    "overrides",
    [
        {"state": []},
        {"state": sorted(VALID_STATES) + ["ACCEPTED"]},
        {"state": ["NOT_A_STATE"]},
        {"state_class": "closed"},
        {"priority": "stat"},
        {"rule_failed": "ACC-008"},
        {"has_flags": "yes"},
        {"surprise": 1},
    ],
)
def test_where_rejects_out_of_vocabulary_or_extra(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Where.model_validate(_where(**overrides))


def test_where_is_frozen() -> None:
    where = Where.model_validate(_where())
    with pytest.raises(ValidationError):
        where.priority = "rush"  # type: ignore[misc]


def test_list_orders_op_is_first_and_fixed() -> None:
    assert list(ListOrders.model_fields) == ["op", "where"]
    op = ListOrders.model_validate({"op": "list_orders", "where": _where(state=["ACCEPTED"])})
    assert op.op == "list_orders"
    with pytest.raises(ValidationError):
        ListOrders.model_validate({"op": "rank_orders", "where": _where()})


def test_list_orders_rejects_extra_keys() -> None:
    with pytest.raises(ValidationError):
        ListOrders.model_validate({"op": "list_orders", "where": _where(), "limit": 3})


def test_rank_orders_property_order() -> None:
    assert list(RankOrders.model_fields) == ["op", "where", "limit"]


@pytest.mark.parametrize("limit", [1, 32, None])
def test_rank_orders_accepts_limit_in_bounds(limit: int | None) -> None:
    op = RankOrders.model_validate({"op": "rank_orders", "where": _where(), "limit": limit})
    assert op.limit == limit


@pytest.mark.parametrize("limit", [0, 33, -1])
def test_rank_orders_rejects_limit_out_of_bounds(limit: int) -> None:
    with pytest.raises(ValidationError):
        RankOrders.model_validate({"op": "rank_orders", "where": _where(), "limit": limit})


def test_order_status_property_order() -> None:
    assert list(OrderStatus.model_fields) == ["op", "order_id"]


@pytest.mark.parametrize("order_id", ["", "x" * 101])
def test_order_status_rejects_order_id_out_of_bounds(order_id: str) -> None:
    with pytest.raises(ValidationError):
        OrderStatus.model_validate({"op": "order_status", "order_id": order_id})


def test_order_status_accepts_100_char_order_id() -> None:
    op = OrderStatus.model_validate({"op": "order_status", "order_id": "x" * 100})
    assert len(op.order_id) == 100


def test_cannot_answer_validates_and_rejects_unknown_reason() -> None:
    op = CannotAnswer.model_validate({"op": "cannot_answer", "reason": "data_not_in_orders"})
    assert op.reason == "data_not_in_orders"
    with pytest.raises(ValidationError):
        CannotAnswer.model_validate({"op": "cannot_answer", "reason": "because"})
    assert list(CannotAnswer.model_fields) == ["op", "reason"]
