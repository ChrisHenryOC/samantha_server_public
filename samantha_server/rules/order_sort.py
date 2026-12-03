"""LIS-style priority sort over order projections.

Shared by the query handler's prompt builder and the query executor, so the
``<orders>`` block and an executed operation's result read in the same order.
No LLM imports. Deterministic path only.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from samantha_server.models import OrderProjection

# Priority-rank map for the LIS-style sort used by the prompt's
# `<orders>` block. Mirrors the 3-key sort documented in
# `samantha_server/skills/specs/query_routing/SKILL.md` § prioritized_list:
# key 1 (priority DESC), key 2 (flags-present DESC), key 3 (created_at ASC).
# Values: higher number = higher precedence in the sort. Unknown priority
# strings (including the None case for missing fields) get rank 0, sorting
# below the explicit-priority orders.
PRIORITY_RANK: Final[dict[str, int]] = {
    "rush": 2,
    "routine": 1,
}


def priority_sorted(
    orders: Sequence[OrderProjection],
) -> tuple[OrderProjection, ...]:
    """Re-sort orders by LIS-style 3-key priority.

    Sort keys (mirrors the SKILL.md `### prioritized_list` § specification):

    1. **Priority DESC**: rush > routine > unknown (None). Higher tier first.
    2. **Flags-present DESC**: any non-empty `flags` tuple > empty tuple.
       Flagged orders surface first within their priority tier.
    3. **Created-at ASC**: older `created_at` first. Lexicographic on
       ISO-8601 strings (older string compares as "less", which sorts first
       under ascending order — correct for "oldest first").

    Background: cross-model failures on QR-020 / QR-021 (every non-
    Gemma candidate in the 2026-05-15 model retest failed these sequence-
    ordering queries) traced back to the corpus testing the LLM at
    SQL-equivalent ORDER BY + LIMIT work that a real LIS would do server-
    side. Pre-sorting at scaffolding time matches production semantics:
    the LLM walks the pre-sorted block top-down and applies the query's
    state filter / top-N cutoff, but does not re-sort.

    The sort is stable, so callers passing the order-id-sorted tuple get ties
    broken by `order_id` ascending. The function preserves the input length
    and content; only the order of the tuple changes.
    """
    return tuple(
        sorted(
            orders,
            key=lambda o: (
                -PRIORITY_RANK.get(o.priority or "", 0),
                -1 if o.flags else 0,
                o.created_at or "",
            ),
        )
    )
