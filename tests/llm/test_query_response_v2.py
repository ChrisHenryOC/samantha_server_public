"""QueryResponseV2 and its wire schema (design record D1).

The wire shape is pinned here: top-level property order, a plain ``anyOf`` of
``$ref`` variants (no ``oneOf``, no ``discriminator``), the five ``op`` values,
each variant's properties, the ``where`` enums, and the bounds. ``required``
lists keep declaration order so a grammar that orders keys by ``required``
writes ``reasoning`` before ``operation``.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest
from pydantic import ValidationError

from samantha_server.llm.schemas import (
    QUERY_RESPONSE_V2_JSON_SCHEMA,
    SPECIMEN_REVIEW_RESPONSE_V1_JSON_SCHEMA,
    FreeAnswer,
    QueryResponseV2,
)
from samantha_server.models.query_operations import (
    CannotAnswer,
    ListOrders,
    OrderStatus,
    RankOrders,
)

_SCHEMA = QUERY_RESPONSE_V2_JSON_SCHEMA
_DEFS: dict[str, Any] = _SCHEMA["$defs"]

_FREE = {
    "op": "free_answer",
    "answer_type": "order_list",
    "order_ids": ["ORD-1"],
    "caveats": "",
}
_LIST = {
    "op": "list_orders",
    "where": {
        "state": ["ACCEPTED"],
        "state_class": None,
        "priority": None,
        "has_flags": None,
        "rule_failed": None,
    },
}


def _ref_name(node: dict[str, Any]) -> str:
    return str(node["$ref"]).rsplit("/", 1)[-1]


def _all_keys(node: object) -> set[str]:
    if isinstance(node, dict):
        return set(node) | {k for v in node.values() for k in _all_keys(v)}
    if isinstance(node, list):
        return {k for v in node for k in _all_keys(v)}
    return set()


def _variant(op: str) -> dict[str, Any]:
    for ref in _SCHEMA["properties"]["operation"]["anyOf"]:
        definition: dict[str, Any] = _DEFS[_ref_name(ref)]
        if definition["properties"]["op"]["const"] == op:
            return definition
    raise AssertionError(f"no variant for op {op!r}")


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


def test_free_answer_carries_v1_fields() -> None:
    free = FreeAnswer.model_validate(_FREE)
    assert free.answer_type == "order_list"
    assert free.order_ids == ("ORD-1",)


@pytest.mark.parametrize("missing", ["answer_type", "order_ids", "caveats"])
def test_free_answer_fields_are_required(missing: str) -> None:
    payload = {k: v for k, v in _FREE.items() if k != missing}
    with pytest.raises(ValidationError):
        FreeAnswer.model_validate(payload)


def test_free_answer_order_ids_bounded() -> None:
    with pytest.raises(ValidationError):
        FreeAnswer.model_validate({**_FREE, "order_ids": [f"O{i}" for i in range(33)]})
    with pytest.raises(ValidationError):
        FreeAnswer.model_validate({**_FREE, "order_ids": ["x" * 65]})


def test_free_answer_caveats_bounded() -> None:
    with pytest.raises(ValidationError):
        FreeAnswer.model_validate({**_FREE, "caveats": "x" * 201})


def test_free_answer_rejects_unknown_answer_type() -> None:
    with pytest.raises(ValidationError):
        FreeAnswer.model_validate({**_FREE, "answer_type": "bogus"})


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        (_LIST, ListOrders),
        (
            {**_LIST, "op": "rank_orders", "limit": None},
            RankOrders,
        ),
        ({"op": "order_status", "order_id": "ORD-1"}, OrderStatus),
        ({"op": "cannot_answer", "reason": "data_not_in_orders"}, CannotAnswer),
        (_FREE, FreeAnswer),
    ],
)
def test_query_response_v2_selects_variant_by_op(operation: dict[str, Any], expected: type) -> None:
    parsed = QueryResponseV2.model_validate({"reasoning": "r", "operation": operation})
    assert type(parsed.operation) is expected


def test_query_response_v2_rejects_unknown_op() -> None:
    with pytest.raises(ValidationError):
        QueryResponseV2.model_validate({"reasoning": "r", "operation": {"op": "delete_orders"}})


def test_query_response_v2_reasoning_bounded_and_required() -> None:
    with pytest.raises(ValidationError):
        QueryResponseV2.model_validate({"reasoning": "x" * 801, "operation": _FREE})
    with pytest.raises(ValidationError):
        QueryResponseV2.model_validate({"operation": _FREE})
    assert QueryResponseV2.model_validate({"reasoning": "x" * 800, "operation": _FREE})


def test_query_response_v2_rejects_extra_property() -> None:
    with pytest.raises(ValidationError):
        QueryResponseV2.model_validate({"reasoning": "r", "operation": _FREE, "extra": 1})


# ---------------------------------------------------------------------------
# Wire schema
# ---------------------------------------------------------------------------


def test_wire_schema_top_level_property_order_is_reasoning_then_operation() -> None:
    assert list(_SCHEMA["properties"]) == ["reasoning", "operation"]
    assert _SCHEMA["required"] == ["reasoning", "operation"]
    assert _SCHEMA["properties"]["reasoning"]["maxLength"] == 800


def test_wire_schema_operation_is_plain_anyof_of_refs() -> None:
    operation = _SCHEMA["properties"]["operation"]
    assert len(operation["anyOf"]) == 5
    assert all(set(branch) == {"$ref"} for branch in operation["anyOf"])
    assert not {"oneOf", "discriminator"} & _all_keys(_SCHEMA)


def test_wire_schema_has_the_five_op_values() -> None:
    ops = {
        _DEFS[_ref_name(ref)]["properties"]["op"]["const"]
        for ref in _SCHEMA["properties"]["operation"]["anyOf"]
    }
    assert ops == {"list_orders", "rank_orders", "order_status", "cannot_answer", "free_answer"}


@pytest.mark.parametrize(
    ("op", "properties"),
    [
        ("list_orders", ["op", "where"]),
        ("rank_orders", ["op", "where", "limit"]),
        ("order_status", ["op", "order_id"]),
        ("cannot_answer", ["op", "reason"]),
        ("free_answer", ["op", "answer_type", "order_ids", "caveats"]),
    ],
)
def test_wire_schema_variant_properties_and_required_in_declaration_order(
    op: str, properties: list[str]
) -> None:
    variant = _variant(op)
    assert list(variant["properties"]) == properties
    assert variant["required"] == properties


def test_wire_schema_every_object_is_closed() -> None:
    assert _SCHEMA["additionalProperties"] is False
    for name, definition in _DEFS.items():
        assert definition["additionalProperties"] is False, name


def test_wire_schema_where_properties_enums_and_bounds() -> None:
    where = _DEFS["Where"]
    assert where["required"] == list(where["properties"])
    assert list(where["properties"]) == [
        "state",
        "state_class",
        "priority",
        "has_flags",
        "rule_failed",
    ]

    def non_null(node: dict[str, Any]) -> dict[str, Any]:
        branches = [b for b in node["anyOf"] if b != {"type": "null"}]
        assert len(branches) == 1
        assert {"type": "null"} in node["anyOf"]
        return branches[0]

    state = non_null(where["properties"]["state"])
    assert state["type"] == "array"
    assert (state["minItems"], state["maxItems"]) == (1, 26)
    assert len(state["items"]["enum"]) == 26
    assert non_null(where["properties"]["state_class"]) == {"const": "active", "type": "string"}
    assert non_null(where["properties"]["priority"])["enum"] == ["rush", "routine"]
    assert non_null(where["properties"]["has_flags"])["type"] == "boolean"
    assert non_null(where["properties"]["rule_failed"])["const"] == "ACC-006"


def test_wire_schema_rank_limit_is_bounded_integer_or_null() -> None:
    limit = _variant("rank_orders")["properties"]["limit"]
    integer = [b for b in limit["anyOf"] if b != {"type": "null"}][0]
    assert integer["type"] == "integer"
    assert (integer["minimum"], integer["maximum"]) == (1, 32)
    assert {"type": "null"} in limit["anyOf"]


def test_wire_schema_string_bounds() -> None:
    assert _variant("order_status")["properties"]["order_id"]["maxLength"] == 100
    assert _variant("order_status")["properties"]["order_id"]["minLength"] == 1
    free = _variant("free_answer")["properties"]
    assert free["order_ids"]["maxItems"] == 32
    assert free["order_ids"]["items"]["maxLength"] == 64
    assert free["caveats"]["maxLength"] == 200


# ---------------------------------------------------------------------------
# Existing schemas keep their digests
# ---------------------------------------------------------------------------


def test_specimen_review_schema_digest_has_not_moved() -> None:
    """Sorted ``required`` lists are kept for existing schemas (json_schema_digest)."""
    canonical = json.dumps(
        SPECIMEN_REVIEW_RESPONSE_V1_JSON_SCHEMA, sort_keys=True, separators=(",", ":")
    )
    assert (
        hashlib.sha256(canonical.encode()).hexdigest()
        == "29e249c90ace5040326443462a61827573a96a07f770e959d0c2047f54a31c20"
    )
