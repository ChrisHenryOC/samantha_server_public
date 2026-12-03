"""The LIS-style 3-key priority sort.

Moved from ``tests/llm/test_handlers.py`` with the function; assertions unchanged.
"""

from __future__ import annotations

from typing import get_args

from samantha_server.models import Priority
from samantha_server.rules.order_sort import PRIORITY_RANK, priority_sorted


def test_priority_literal_matches_priority_rank_keys() -> None:
    assert set(get_args(Priority)) == set(PRIORITY_RANK)


def test_priority_sorted_orders_rush_before_routine() -> None:
    """Rush priority comes before routine in the priority sort."""
    from samantha_server.llm.handlers import _coerce_orders

    orders = _coerce_orders(
        [
            {"order_id": "ORD-A", "priority": "routine", "created_at": "2025-01-10T00:00:00Z"},
            {"order_id": "ORD-B", "priority": "rush", "created_at": "2025-01-15T00:00:00Z"},
        ]
    )
    sorted_orders = priority_sorted(orders)
    assert [o.order_id for o in sorted_orders] == ["ORD-B", "ORD-A"], (
        "rush priority must sort before routine regardless of created_at"
    )


def test_priority_sorted_flagged_before_unflagged_within_priority() -> None:
    """Within same priority tier, flagged orders come before unflagged.

    Mirrors the skill body's 3-key sort: priority DESC, flags-present DESC,
    created_at ASC. A FIXATION_WARNING flag on a rush order bumps it ahead
    of an older unflagged rush order — clinically motivated by SOP §3.2's
    "address warnings first within priority tier" rule.
    """
    from samantha_server.llm.handlers import _coerce_orders

    orders = _coerce_orders(
        [
            {
                "order_id": "ORD-OLDER-NO-FLAGS",
                "priority": "rush",
                "flags": [],
                "created_at": "2025-01-10T00:00:00Z",
            },
            {
                "order_id": "ORD-NEWER-FLAGGED",
                "priority": "rush",
                "flags": ["FIXATION_WARNING"],
                "created_at": "2025-01-15T00:00:00Z",
            },
        ]
    )
    sorted_orders = priority_sorted(orders)
    assert [o.order_id for o in sorted_orders] == ["ORD-NEWER-FLAGGED", "ORD-OLDER-NO-FLAGS"]


def test_priority_sorted_older_first_within_tier() -> None:
    """Within same priority + flags tier, older orders come first."""
    from samantha_server.llm.handlers import _coerce_orders

    orders = _coerce_orders(
        [
            {
                "order_id": "ORD-NEWER",
                "priority": "routine",
                "flags": [],
                "created_at": "2025-01-15T10:00:00Z",
            },
            {
                "order_id": "ORD-OLDER",
                "priority": "routine",
                "flags": [],
                "created_at": "2025-01-13T08:00:00Z",
            },
            {
                "order_id": "ORD-MIDDLE",
                "priority": "routine",
                "flags": [],
                "created_at": "2025-01-14T09:00:00Z",
            },
        ]
    )
    sorted_orders = priority_sorted(orders)
    assert [o.order_id for o in sorted_orders] == ["ORD-OLDER", "ORD-MIDDLE", "ORD-NEWER"]


def test_priority_sorted_full_three_key_sort() -> None:
    """Rush+flagged, rush+oldest, rush+newest, routine+oldest, routine+newest.

    Locks in the full 3-key sort from the SKILL.md `### prioritized_list`
    section. Mirrors the QR-020 expected sequence shape: filter to ACCEPTED
    (which the LLM still does), then walk the pre-sorted list top-down.
    """
    from samantha_server.llm.handlers import _coerce_orders

    orders = _coerce_orders(
        [
            {
                "order_id": "ORD-RUSH-NEW",
                "priority": "rush",
                "flags": [],
                "created_at": "2025-01-15T10:00:00Z",
            },
            {
                "order_id": "ORD-RUSH-FLAGGED-NEW",
                "priority": "rush",
                "flags": ["FIXATION_WARNING"],
                "created_at": "2025-01-15T08:00:00Z",
            },
            {
                "order_id": "ORD-RUSH-OLD",
                "priority": "rush",
                "flags": [],
                "created_at": "2025-01-14T14:00:00Z",
            },
            {
                "order_id": "ORD-ROUTINE-OLD",
                "priority": "routine",
                "flags": [],
                "created_at": "2025-01-13T10:00:00Z",
            },
        ]
    )
    sorted_orders = priority_sorted(orders)
    assert [o.order_id for o in sorted_orders] == [
        "ORD-RUSH-FLAGGED-NEW",  # rush + flagged wins on key 2
        "ORD-RUSH-OLD",  # rush + no flags, oldest on key 3
        "ORD-RUSH-NEW",  # rush + no flags, newest
        "ORD-ROUTINE-OLD",  # routine — loses key 1
    ]


def test_priority_sorted_missing_priority_sorts_last() -> None:
    """An order with no priority field defaults to lowest tier.

    Real LIS data may have missing fields; the sort must be robust. Treat
    `None` priority as below 'routine' so unknown-priority orders surface
    only after all the explicit-priority ones.
    """
    from samantha_server.llm.handlers import _coerce_orders

    orders = _coerce_orders(
        [
            {
                "order_id": "ORD-NO-PRI",
                "created_at": "2025-01-10T00:00:00Z",
            },  # no priority field
            {
                "order_id": "ORD-ROUTINE",
                "priority": "routine",
                "created_at": "2025-01-15T00:00:00Z",
            },
        ]
    )
    sorted_orders = priority_sorted(orders)
    assert [o.order_id for o in sorted_orders] == ["ORD-ROUTINE", "ORD-NO-PRI"], (
        "an order with no priority field must sort below routine"
    )


def test_priority_sorted_empty_tuple_returns_empty_tuple() -> None:
    """Empty-tuple invariant.

    The production guard (`if canonical_orders:` in `handle_clinical_query`)
    makes this unreachable today, but pin the invariant in case the guard
    is ever removed or relocated. Cheap to assert; protects against future
    refactors.
    """
    assert priority_sorted(()) == ()


def test_priority_sorted_null_created_at_sorts_first_within_tier() -> None:
    """A missing `created_at` (None) sorts FIRST within tier.

    The implementation uses `o.created_at or ""` as the ASC sort key. An
    empty string is lexicographically less than any real ISO-8601 string,
    so a null-timestamp order surfaces ahead of all orders with real
    timestamps in the same priority+flags tier.

    This is a behavioral commitment that was previously undocumented and
    untested. The choice is defensible — production payloads with missing
    timestamps probably want operator attention sooner rather than later —
    but pin it explicitly so any future change is visible.
    """
    from samantha_server.llm.handlers import _coerce_orders

    orders = _coerce_orders(
        [
            {
                "order_id": "ORD-REAL-TS",
                "priority": "routine",
                "flags": [],
                "created_at": "2025-01-10T08:00:00Z",
            },
            {
                "order_id": "ORD-NULL-TS",
                "priority": "routine",
                "flags": [],
                # created_at omitted — defaults to None
            },
        ]
    )
    sorted_orders = priority_sorted(orders)
    assert [o.order_id for o in sorted_orders] == ["ORD-NULL-TS", "ORD-REAL-TS"], (
        "null created_at must sort first within its priority+flags tier "
        "(empty-string sort key is lexicographically smallest)"
    )


def test_priority_sorted_unrecognized_priority_string_defaults_to_lowest() -> None:
    """A priority value not in `PRIORITY_RANK` ranks 0.

    `PRIORITY_RANK.get(o.priority or "", 0)` covers None (tested) AND any
    unrecognized non-None string — `"stat"`, `"urgent"`, a case-mismatch
    like `"RUSH"`. All silently get rank 0, sorting below `"routine"`
    (rank 1). Pin this so a future LIS priority value addition is forced
    to update the map (otherwise the orders silently demote to the bottom
    of the prompt).
    """
    from samantha_server.llm.handlers import _coerce_orders

    orders = _coerce_orders(
        [
            {
                "order_id": "ORD-UPPER-RUSH",
                "priority": "RUSH",  # case-mismatch — not in map
                "created_at": "2025-01-10T00:00:00Z",
            },
            {
                "order_id": "ORD-ROUTINE",
                "priority": "routine",
                "created_at": "2025-01-15T00:00:00Z",
            },
            {
                "order_id": "ORD-STAT",
                "priority": "stat",  # hypothetical new priority — not yet in map
                "created_at": "2025-01-12T00:00:00Z",
            },
        ]
    )
    sorted_orders = priority_sorted(orders)
    # routine (rank 1) sorts first; the two unrecognized values both rank 0
    # and tie-break by created_at ASC ("stat" 2025-01-12 < "RUSH" 2025-01-10
    # is false, so RUSH 01-10 < stat 01-12 ⇒ RUSH first).
    assert [o.order_id for o in sorted_orders] == [
        "ORD-ROUTINE",
        "ORD-UPPER-RUSH",
        "ORD-STAT",
    ], "unrecognized priority strings must default to rank 0 (below 'routine')"


def test_priority_sorted_full_tie_keeps_input_order() -> None:
    """The sort is stable, so ties keep the order-id order the caller passes."""
    from samantha_server.llm.handlers import _coerce_orders

    orders = _coerce_orders(
        [
            {"order_id": order_id, "priority": "routine", "created_at": created_at}
            for order_id, created_at in (
                ("ORD-C", None),
                ("ORD-A", None),
                ("ORD-D", "2025-01-10T00:00:00Z"),
                ("ORD-B", "2025-01-10T00:00:00Z"),
            )
        ]
    )
    assert [o.order_id for o in priority_sorted(orders)] == ["ORD-A", "ORD-C", "ORD-B", "ORD-D"]
