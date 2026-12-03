"""Deterministic executor for the typed query operations (design D4, D5, D8).

The model chooses an operation; this module computes the answer from the
orders. It imports only from ``models``, ``primitives`` and ``rules``, so the
purity test covers it. No LLM imports. Deterministic path only.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, get_args

from samantha_server.models import (
    PROJECTION_FIELDS,
    STATE_CLASSES,
    VALID_STATES,
    ListOrders,
    OrderProjection,
    OrderStatus,
    RankOrders,
    RuleFailedId,
    Where,
)
from samantha_server.primitives import Equals, InEnum
from samantha_server.rules.loader import RuleIndex
from samantha_server.rules.order_sort import PRIORITY_RANK, priority_sorted
from samantha_server.rules.predicate_tree import spec_hash
from samantha_server.rules.spec import RuleSpec

ExecutorErrorCode = Literal["null_state", "unknown_state", "unknown_priority", "order_not_found"]


class QueryExecutorError(Exception):
    """An operation the executor refuses; ``code`` says why."""

    def __init__(self, code: ExecutorErrorCode) -> None:
        super().__init__(code)
        self.code: ExecutorErrorCode = code


@dataclass(frozen=True)
class ExecutionResult:
    """The computed order ids and a ``(rule_id, hash)`` pair per rule evaluated.

    ``state_ignored`` is True when ``where.state`` was set beside ``state_class``
    and so played no part in the answer.
    """

    order_ids: tuple[str, ...]
    spec_hashes: tuple[tuple[str, str], ...]
    state_ignored: bool = False


@dataclass(frozen=True)
class CatalogEntry:
    """One allowlisted ``rule_failed`` rule: its resolved spec and spec hash."""

    spec: RuleSpec
    spec_hash: str


def _fields_read(node: Any) -> set[str]:
    """Every value under a ``field`` key in a dumped predicate."""
    if isinstance(node, Mapping):
        found = {node["field"]} if "field" in node else set()
        return found.union(*(_fields_read(v) for v in node.values()))
    if isinstance(node, (list, tuple)):
        return set().union(*(_fields_read(v) for v in node))
    return set()


def rule_is_eligible(spec: RuleSpec) -> bool:
    """True when every field the resolved predicate reads is one the projection carries."""
    return _fields_read(spec.when.model_dump()) <= PROJECTION_FIELDS


def build_rule_failed_catalog(rule_index: RuleIndex) -> Mapping[str, CatalogEntry]:
    """Resolve each ``RuleFailedId`` against the index; raise on a missing or ineligible rule."""
    catalog: dict[str, CatalogEntry] = {}
    for rule_id in get_args(RuleFailedId):
        spec = next((s for s in rule_index.all_rules if s.rule_id == rule_id), None)
        if spec is None:
            raise ValueError(f"rule_failed rule '{rule_id}' is not in the rule index")
        if not rule_is_eligible(spec):
            raise ValueError(
                f"rule_failed rule '{rule_id}' reads fields outside the order projection"
            )
        catalog[rule_id] = CatalogEntry(spec=spec, spec_hash=spec_hash(spec))
    return catalog


def _check_orders(orders: Sequence[OrderProjection]) -> None:
    """Fail the whole query on one order the filter and the sort could mishandle (D8)."""
    for order in orders:
        if order.current_state is None:
            raise QueryExecutorError("null_state")
        if order.current_state not in VALID_STATES:
            raise QueryExecutorError("unknown_state")
        if order.priority is not None and order.priority not in PRIORITY_RANK:
            raise QueryExecutorError("unknown_priority")


def _predicates(
    where: Where, catalog: Mapping[str, CatalogEntry]
) -> list[Callable[[OrderProjection], bool]]:
    """One predicate per non-null ``where`` field; ``state_class`` wins over ``state``."""
    predicates: list[Callable[[OrderProjection], bool]] = []
    if where.state_class is not None:
        states = STATE_CLASSES[where.state_class]
        predicates.append(InEnum(field="current_state", values=states).evaluate)
    elif where.state is not None:
        predicates.append(InEnum(field="current_state", values=frozenset(where.state)).evaluate)
    if where.priority is not None:
        predicates.append(Equals(field="priority", value=where.priority).evaluate)
    if where.has_flags is not None:
        wanted = where.has_flags
        predicates.append(lambda order: bool(order.field("flags")) == wanted)
    if where.rule_failed is not None:
        predicates.append(catalog[where.rule_failed].spec.when.evaluate)
    return predicates


def execute(
    operation: ListOrders | RankOrders | OrderStatus,
    orders: tuple[OrderProjection, ...],
    catalog: Mapping[str, CatalogEntry],
) -> ExecutionResult:
    """Compute the operation's answer over ``orders`` (the order-id-sorted tuple).

    Precondition: a non-null ``where.rule_failed`` is a key of ``catalog``. The
    caller refuses the operation otherwise (D5), so a missing key is a caller
    bug and raises ``KeyError``, not a ``QueryExecutorError``.
    """
    if isinstance(operation, OrderStatus):
        if not any(order.order_id == operation.order_id for order in orders):
            raise QueryExecutorError("order_not_found")
        return ExecutionResult(order_ids=(operation.order_id,), spec_hashes=())

    _check_orders(orders)
    predicates = _predicates(operation.where, catalog)
    matches = [o for o in priority_sorted(orders) if all(p(o) for p in predicates)]
    if isinstance(operation, RankOrders) and operation.limit is not None:
        matches = matches[: operation.limit]

    rule_id = operation.where.rule_failed
    spec_hashes = () if rule_id is None else ((rule_id, catalog[rule_id].spec_hash),)
    state_ignored = operation.where.state is not None and operation.where.state_class is not None
    return ExecutionResult(
        order_ids=tuple(o.order_id for o in matches),
        spec_hashes=spec_hashes,
        state_ignored=state_ignored,
    )
