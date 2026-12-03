"""D9: answer_type and order_ids are derived from the operation by a fixed table."""

from __future__ import annotations

from samantha_server.llm.schemas import FreeAnswer, QueryOperation
from samantha_server.models.query_operations import (
    CannotAnswer,
    ListOrders,
    OrderStatus,
    RankOrders,
    Where,
)


def _derive_answer(operation: QueryOperation, ids: tuple[str, ...]) -> tuple[str, tuple[str, ...]]:
    # Imported lazily: handlers imports config, which the test session cannot
    # import at collection time.
    from samantha_server.llm.handlers import _derive_answer as derive

    return derive(operation, ids)


_WHERE = Where(state=None, state_class=None, priority=None, has_flags=None, rule_failed=None)


def test_list_orders_non_empty_is_order_list() -> None:
    assert _derive_answer(ListOrders(op="list_orders", where=_WHERE), ("A", "B")) == (
        "order_list",
        ("A", "B"),
    )


def test_list_orders_empty_is_no_orders() -> None:
    assert _derive_answer(ListOrders(op="list_orders", where=_WHERE), ()) == ("no_orders", ())


def test_rank_orders_non_empty_is_prioritized_list() -> None:
    operation = RankOrders(op="rank_orders", where=_WHERE, limit=None)
    assert _derive_answer(operation, ("B", "A")) == ("prioritized_list", ("B", "A"))


def test_rank_orders_empty_is_no_orders() -> None:
    operation = RankOrders(op="rank_orders", where=_WHERE, limit=2)
    assert _derive_answer(operation, ()) == ("no_orders", ())


def test_order_status_is_order_status_with_the_subject() -> None:
    operation = OrderStatus(op="order_status", order_id="ORD-1")
    assert _derive_answer(operation, ("ORD-1",)) == ("order_status", ("ORD-1",))


def test_cannot_answer_is_uncertain_with_no_ids() -> None:
    operation = CannotAnswer(op="cannot_answer", reason="data_not_in_orders")
    assert _derive_answer(operation, ()) == ("uncertain", ())


def test_free_answer_keeps_the_models_answer_type_and_ids() -> None:
    operation = FreeAnswer(
        op="free_answer", answer_type="prioritized_list", order_ids=("Z", "Y"), caveats=""
    )
    assert _derive_answer(operation, ()) == ("prioritized_list", ("Z", "Y"))
