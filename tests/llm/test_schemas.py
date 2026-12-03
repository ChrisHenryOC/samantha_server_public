"""Tests for samantha_server.llm.schemas.

The QueryResponseV2 model and wire schema are tested in test_query_response_v2.py
(QueryResponseV2 replaced QueryResponseV1, whose field-level tests went with it).

Tests:
- _make_strict_schema: $defs sub-schema required uses sorted property keys, not hard-coded names.
- _make_strict_schema: inline-nested objects (type=object under properties) left untouched.
- _make_strict_schema: declaration_order=True keeps property declaration order in required.
- FreeAnswer.answer_type, AnswerType and QueryTrace.parsed_answer_type match ANSWER_TYPES.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Fix #2: _make_strict_schema must not inject alien keys into $defs sub-schemas
# ---------------------------------------------------------------------------


def test_make_strict_schema_defs_required_uses_property_keys_not_hardcoded() -> None:
    """_make_strict_schema adds required=[sorted property keys] to $defs sub-schemas.

    The old elif unconditionally injected "answer_type" into any existing required
    list — including $defs sub-schemas that do not have that field. This test uses
    a synthetic nested schema with a SubObj having properties {x, y} and asserts
    that _make_strict_schema produces required=["x","y"], NOT ["answer_type","x","y"].
    """
    from samantha_server.llm.schemas import _make_strict_schema

    synthetic: dict = {
        "type": "object",
        "properties": {
            "answer_type": {"type": "string"},
        },
        "$defs": {
            "SubObj": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "string"},
                },
                "required": ["x"],  # pre-existing partial required list
            }
        },
    }
    result = _make_strict_schema(synthetic)

    sub = result["$defs"]["SubObj"]
    # Must be sorted property keys — NOT have "answer_type" injected
    assert sorted(sub["required"]) == ["x", "y"]
    assert "answer_type" not in sub["required"]


# ---------------------------------------------------------------------------
# Fix #15: inline-nested objects left untouched; docstring matches behavior
# ---------------------------------------------------------------------------


def test_make_strict_schema_inline_nested_left_untouched() -> None:
    """_make_strict_schema does not recurse into inline-nested property objects.

    Pydantic v2 sometimes inlines nested objects under properties[field].properties
    rather than promoting them to $defs. The function only recurses into $defs;
    inline-nested objects are left as-is. This test pins that behavior so a
    future accidental broadening of recursion is caught.
    """
    from samantha_server.llm.schemas import _make_strict_schema

    schema_with_inline_nested: dict = {
        "type": "object",
        "properties": {
            "nested": {
                "type": "object",
                "properties": {
                    "a": {"type": "string"},
                    "b": {"type": "integer"},
                },
                # No additionalProperties at inline level — left untouched
            }
        },
    }
    result = _make_strict_schema(schema_with_inline_nested)

    # Root gets additionalProperties: False
    assert result["additionalProperties"] is False
    # Inline-nested does NOT get additionalProperties injected
    nested = result["properties"]["nested"]
    assert "additionalProperties" not in nested


def test_make_strict_schema_declaration_order_keeps_required_in_property_order() -> None:
    """(D1): declaration_order=True lists required in property order, at every level."""
    from samantha_server.llm.schemas import _make_strict_schema

    schema: dict = {
        "type": "object",
        "properties": {"b": {"type": "string"}, "a": {"type": "string"}},
        "$defs": {"Sub": {"type": "object", "properties": {"z": {}, "y": {}}}},
    }

    result = _make_strict_schema(schema, declaration_order=True)

    assert result["required"] == ["b", "a"]
    assert result["$defs"]["Sub"]["required"] == ["z", "y"]
    assert _make_strict_schema(schema)["required"] == ["a", "b"]


# ---------------------------------------------------------------------------
# Answer-type vocabulary parity
# ---------------------------------------------------------------------------


def test_answer_type_literal_synced_with_answer_types_tuple() -> None:
    """Cluster B (#2, #7): ANSWER_TYPES tuple, FreeAnswer.answer_type Literal, and
    QueryTrace.parsed_answer_type Literal must all contain the same set of values.

    Uses typing.get_args to extract values from both Literal annotations and asserts
    they equal set(ANSWER_TYPES). Guards against silent drift when widens the set.
    """
    import typing

    from samantha_server.engine.decision import QueryTrace
    from samantha_server.llm.schemas import ANSWER_TYPES, AnswerType, FreeAnswer

    # Extract the Literal args from FreeAnswer.answer_type field annotation.
    schema_annotation = FreeAnswer.model_fields["answer_type"].annotation
    schema_args = set(typing.get_args(schema_annotation))

    # Extract the Literal args from QueryTrace.parsed_answer_type (Optional[AnswerType]).
    # The annotation is AnswerType | None; get_args yields (AnswerType, None).
    trace_annotation = QueryTrace.model_fields["parsed_answer_type"].annotation
    trace_inner_args = typing.get_args(trace_annotation)
    # AnswerType is the non-None arg; get its Literal values.
    answer_type_args: set[str] = set()
    for arg in trace_inner_args:
        inner = typing.get_args(arg)
        if inner:
            answer_type_args.update(inner)

    tuple_set = set(ANSWER_TYPES)
    answer_type_set = set(typing.get_args(AnswerType))

    assert schema_args == tuple_set, (
        f"FreeAnswer.answer_type Literal {schema_args!r} diverges from ANSWER_TYPES {tuple_set!r}"
    )
    assert answer_type_args == tuple_set, (
        f"QueryTrace.parsed_answer_type Literal {answer_type_args!r} "
        f"diverges from ANSWER_TYPES {tuple_set!r}"
    )
    assert answer_type_set == tuple_set, (
        f"AnswerType TypeAlias Literal {answer_type_set!r} diverges from ANSWER_TYPES {tuple_set!r}"
    )
