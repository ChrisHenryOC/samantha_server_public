"""D4/D5/D8: the deterministic query executor and the rule_failed catalog."""

from __future__ import annotations

from pathlib import Path
from typing import Any, get_args

import pytest

from samantha_server.models import (
    ListOrders,
    OrderProjection,
    OrderStatus,
    RankOrders,
    RuleFailedId,
    Where,
)
from samantha_server.rules import RuleIndex, RuleSpec, load_rule_specs
from samantha_server.rules.predicate_tree import spec_hash
from samantha_server.rules.query_executor import (
    CatalogEntry,
    ExecutionResult,
    QueryExecutorError,
    build_rule_failed_catalog,
    execute,
    rule_is_eligible,
)

_SPECS_DIR = Path(__file__).resolve().parents[2] / "samantha_server" / "rules" / "specs"
_SPECS = load_rule_specs(_SPECS_DIR)
_INDEX = RuleIndex(_SPECS)
_CATALOG = build_rule_failed_catalog(_INDEX)


def _order(order_id: str, state: str | None = "ACCEPTED", **extra: Any) -> OrderProjection:
    return OrderProjection.model_validate({"order_id": order_id, "current_state": state, **extra})


def _where(**overrides: Any) -> Where:
    base: dict[str, Any] = {
        "state": None,
        "state_class": None,
        "priority": None,
        "has_flags": None,
        "rule_failed": None,
    }
    return Where.model_validate({**base, **overrides})


def _list(**where: Any) -> ListOrders:
    return ListOrders(op="list_orders", where=_where(**where))


def _rank(limit: int | None = None, **where: Any) -> RankOrders:
    return RankOrders(op="rank_orders", where=_where(**where), limit=limit)


def _ids(
    operation: ListOrders | RankOrders | OrderStatus, orders: tuple[OrderProjection, ...]
) -> tuple[str, ...]:
    return execute(operation, orders, _CATALOG).order_ids


# --- catalog and eligibility -------------------------------------------------


def _spec(rule_id: str) -> RuleSpec:
    return next(s for s in _SPECS if s.rule_id == rule_id)


def test_acc_006_is_eligible() -> None:
    assert rule_is_eligible(_spec("ACC-006"))


def test_acc_008_is_not_eligible() -> None:
    assert not rule_is_eligible(_spec("ACC-008"))


def test_catalog_holds_each_allowlisted_rule_with_its_spec_hash() -> None:
    assert set(_CATALOG) == set(get_args(RuleFailedId))
    entry = _CATALOG["ACC-006"]
    assert entry == CatalogEntry(spec=_spec("ACC-006"), spec_hash=spec_hash(_spec("ACC-006")))


def test_catalog_raises_when_an_allowlisted_rule_is_missing() -> None:
    index = RuleIndex([s for s in _SPECS if s.rule_id != "ACC-006"])
    with pytest.raises(ValueError, match="ACC-006"):
        build_rule_failed_catalog(index)


def test_catalog_raises_when_an_allowlisted_rule_is_ineligible() -> None:
    ineligible = _spec("ACC-006").model_copy(update={"when": _spec("ACC-008").when})
    index = RuleIndex([ineligible, *(s for s in _SPECS if s.rule_id != "ACC-006")])
    with pytest.raises(ValueError, match="ACC-006"):
        build_rule_failed_catalog(index)


# --- input check -------------------------------------------------------------


@pytest.mark.parametrize("make", [_list, _rank])
def test_null_state_raises_null_state(make: Any) -> None:
    with pytest.raises(QueryExecutorError) as exc:
        _ids(make(), (_order("A"), _order("B", state=None)))
    assert exc.value.code == "null_state"


@pytest.mark.parametrize("make", [_list, _rank])
def test_unknown_state_raises_unknown_state(make: Any) -> None:
    with pytest.raises(QueryExecutorError) as exc:
        _ids(make(), (_order("A", state="accepted"),))
    assert exc.value.code == "unknown_state"


@pytest.mark.parametrize("make", [_list, _rank])
def test_unknown_priority_raises_unknown_priority(make: Any) -> None:
    with pytest.raises(QueryExecutorError) as exc:
        _ids(make(), (_order("A", priority="Rush"),))
    assert exc.value.code == "unknown_priority"


def test_one_bad_order_fails_even_when_the_filter_would_exclude_it() -> None:
    with pytest.raises(QueryExecutorError):
        _ids(_list(state=["HE_QC"]), (_order("A", state="HE_QC"), _order("B", state=None)))


def test_null_priority_is_allowed() -> None:
    assert _ids(_list(), (_order("A", priority=None),)) == ("A",)


def test_order_status_skips_the_input_check() -> None:
    orders = (_order("A", state=None), _order("B", state="bogus", priority="Rush"))
    assert _ids(OrderStatus(op="order_status", order_id="B"), orders) == ("B",)


# --- order_status ------------------------------------------------------------


def test_order_status_returns_the_exact_match() -> None:
    result = execute(
        OrderStatus(op="order_status", order_id="ORD-2"),
        (_order("ORD-1"), _order("ORD-2")),
        _CATALOG,
    )
    assert result == ExecutionResult(order_ids=("ORD-2",), spec_hashes=())


@pytest.mark.parametrize("order_id", ["ord-2", "ORD-", "ORD-22"])
def test_order_status_without_exact_match_raises_order_not_found(order_id: str) -> None:
    with pytest.raises(QueryExecutorError) as exc:
        _ids(OrderStatus(op="order_status", order_id=order_id), (_order("ORD-2"),))
    assert exc.value.code == "order_not_found"


# --- where -------------------------------------------------------------------


def test_all_null_where_matches_every_order() -> None:
    assert set(_ids(_list(), (_order("A"), _order("B", state="HE_QC")))) == {"A", "B"}


def test_state_filter_keeps_listed_states_only() -> None:
    orders = (_order("A"), _order("B", state="HE_QC"), _order("C", state="IHC_QC"))
    assert set(_ids(_list(state=["HE_QC", "IHC_QC"]), orders)) == {"B", "C"}


def test_state_class_active_excludes_terminal_and_pending_llm_review() -> None:
    orders = (
        _order("A"),
        _order("B", state="ORDER_COMPLETE"),
        _order("C", state="DO_NOT_PROCESS"),
        _order("D", state="PENDING_LLM_REVIEW"),
    )
    assert _ids(_list(state_class="active"), orders) == ("A",)


def test_state_class_wins_over_a_partial_state_list() -> None:
    orders = (_order("A"), _order("B", state="RESULTING_HOLD"))
    assert set(_ids(_list(state=["ACCEPTED"], state_class="active"), orders)) == {"A", "B"}


def test_state_class_wins_so_a_listed_terminal_state_is_still_excluded() -> None:
    orders = (_order("A"), _order("B", state="ORDER_COMPLETE"))
    assert _ids(_list(state=["ACCEPTED", "ORDER_COMPLETE"], state_class="active"), orders) == ("A",)


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        (_list(state=["ACCEPTED"], state_class="active"), True),
        (_rank(state=["ACCEPTED"], state_class="active"), True),
        (_list(state=["ACCEPTED"]), False),
        (_list(state_class="active"), False),
        (_list(), False),
        (OrderStatus(op="order_status", order_id="A"), False),
    ],
)
def test_state_ignored_is_true_only_when_state_and_state_class_are_both_set(
    operation: ListOrders | RankOrders | OrderStatus, expected: bool
) -> None:
    result = execute(operation, (_order("A"),), _CATALOG)
    assert result.state_ignored is expected


def test_priority_filter_matches_only_that_priority() -> None:
    orders = (
        _order("A", priority="rush"),
        _order("B", priority="routine"),
        _order("C", priority=None),
    )
    assert _ids(_list(priority="rush"), orders) == ("A",)


def test_has_flags_true_and_false_with_an_out_of_vocabulary_flag() -> None:
    orders = (
        _order("A", flags=["INADEQUATE_SAMPLE_REJECTION"]),
        _order("B", flags=[]),
        _order("C", flags=["FIXATION_WARNING"]),
    )
    assert set(_ids(_list(has_flags=True), orders)) == {"A", "C"}
    assert _ids(_list(has_flags=False), orders) == ("B",)


def test_where_fields_combine_with_and() -> None:
    orders = (
        _order("A", priority="rush", flags=["X"]),
        _order("B", priority="rush"),
        _order("C", priority="routine", flags=["X"]),
    )
    assert _ids(_list(priority="rush", has_flags=True), orders) == ("A",)


# --- rule_failed -------------------------------------------------------------


def _her2(order_id: str, hours: float | None, tests: tuple[str, ...] = ("HER2",)) -> Any:
    return _order(order_id, fixation_time_hours=hours, ordered_tests=tests)


def test_rule_failed_acc_006_evaluates_the_resolved_condition() -> None:
    orders = (
        _her2("under", 2.0),
        _her2("ok", 24.0),
        _her2("over", 80.0),
        _her2("null_hours", None),
        _her2("no_panel", 2.0, tests=("ER",)),
        _her2("panel", 100.0, tests=("Breast IHC Panel",)),
    )
    result = execute(_list(rule_failed="ACC-006"), orders, _CATALOG)
    assert set(result.order_ids) == {"under", "over", "panel"}
    assert result.spec_hashes == (("ACC-006", spec_hash(_spec("ACC-006"))),)


def test_spec_hashes_empty_when_no_rule_is_evaluated() -> None:
    assert execute(_list(state=["ACCEPTED"]), (_order("A"),), _CATALOG).spec_hashes == ()


def test_rank_orders_reports_the_evaluated_rule_too() -> None:
    result = execute(_rank(rule_failed="ACC-006"), (_her2("a", 2.0),), _CATALOG)
    assert result.spec_hashes == (("ACC-006", spec_hash(_spec("ACC-006"))),)


# --- ordering and limit ------------------------------------------------------


def _ranked_orders() -> tuple[OrderProjection, ...]:
    return (
        _order("A", priority="routine", created_at="2025-01-01"),
        _order("B", priority="rush", created_at="2025-01-03"),
        _order("C", priority="rush", created_at="2025-01-02"),
    )


def test_rank_orders_returns_priority_sorted_order() -> None:
    assert _ids(_rank(), _ranked_orders()) == ("C", "B", "A")


def test_rank_orders_cuts_to_limit() -> None:
    assert _ids(_rank(limit=2), _ranked_orders()) == ("C", "B")


def test_rank_orders_limit_larger_than_matches_returns_every_match() -> None:
    assert _ids(_rank(limit=32, priority="rush"), _ranked_orders()) == ("C", "B")


def test_list_orders_is_in_priority_sorted_order() -> None:
    assert _ids(_list(), _ranked_orders()) == ("C", "B", "A")


@pytest.mark.parametrize("created_at", ["2025-01-02", None])
def test_full_tie_breaks_by_order_id_ascending(created_at: str | None) -> None:
    """Every sort key ties, so the order-id-sorted input order decides, and limit cuts by it."""
    orders = tuple(
        _order(order_id, priority="rush", flags=["FIXATION_WARNING"], created_at=created_at)
        for order_id in ("A", "B", "C")
    )
    assert _ids(_list(), orders) == ("A", "B", "C")
    assert _ids(_rank(), orders) == ("A", "B", "C")
    assert _ids(_rank(limit=2), orders) == ("A", "B")
