"""Builders for QueryResponseV2 test payloads.

Tests that used to hand the query handler a V1 body (``answer_type``,
``order_ids``, ``reasoning``, ``caveats``) wrap the same values as the
``free_answer`` variant, which keeps the model's own answer_type and ids.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any


def order_row(order_id: str) -> dict[str, Any]:
    """A request order row (a free_answer may only name orders in the request)."""
    return {
        "order_id": order_id,
        "current_state": "ACCEPTED",
        "priority": "routine",
        "flags": [],
        "created_at": "2026-01-01T00:00:00Z",
    }


def free_answer_payload(
    answer_type: str,
    order_ids: Sequence[str] = (),
    *,
    reasoning: str = "",
    caveats: str = "",
) -> dict[str, Any]:
    """A QueryResponseV2 body whose operation is ``free_answer``."""
    return {
        "reasoning": reasoning,
        "operation": {
            "op": "free_answer",
            "answer_type": answer_type,
            "order_ids": list(order_ids),
            "caveats": caveats,
        },
    }


def free_answer_json(
    answer_type: str,
    order_ids: Sequence[str] = (),
    *,
    reasoning: str = "",
    caveats: str = "",
) -> str:
    return json.dumps(
        free_answer_payload(answer_type, order_ids, reasoning=reasoning, caveats=caveats)
    )
