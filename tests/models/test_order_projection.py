"""Tests for OrderProjection and PROJECTION_FIELDS."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from samantha_server.models import PROJECTION_FIELDS, FieldSource, OrderProjection
from samantha_server.primitives.contains import Contains
from samantha_server.primitives.equals import Equals
from samantha_server.primitives.in_enum import InEnum
from samantha_server.primitives.is_null import IsNull
from samantha_server.rules.loader import load_rule_specs

_SPECS_DIR = Path(__file__).resolve().parents[2] / "samantha_server" / "rules" / "specs"

_FULL: dict[str, Any] = {
    "order_id": "ORD-1",
    "current_state": "DO_NOT_PROCESS",
    "specimen_type": "biopsy",
    "anatomic_site": "breast",
    "priority": "rush",
    "flags": ["INADEQUATE_SAMPLE_REJECTION", "FIXATION_WARNING"],
    "created_at": "2025-01-15T06:00:00Z",
    "fixation_time_hours": 96.0,
    "ordered_tests": ["HER2", "ER"],
}


def _full() -> OrderProjection:
    return OrderProjection.model_validate(_FULL)


# ---------------------------------------------------------------------------
# field()
# ---------------------------------------------------------------------------


def test_order_projection_satisfies_field_source() -> None:
    source: FieldSource = _full()

    assert source.field("priority") == "rush"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("order_id", "ORD-1"),
        ("current_state", "DO_NOT_PROCESS"),
        ("specimen_type", "biopsy"),
        ("anatomic_site", "breast"),
        ("priority", "rush"),
        ("flags", ("FIXATION_WARNING", "INADEQUATE_SAMPLE_REJECTION")),
        ("created_at", "2025-01-15T06:00:00Z"),
        ("fixation_time_hours", 96.0),
        ("ordered_tests", ("HER2", "ER")),
    ],
)
def test_field_returns_the_attribute_for_each_projection_name(name: str, expected: object) -> None:
    assert _full().field(name) == expected


@pytest.mark.parametrize(
    "name",
    ["patient_name", "fixative", "event.query", "event.", "event", "", "field", "model_dump"],
)
def test_field_returns_none_for_any_other_name(name: str) -> None:
    assert _full().field(name) is None


def test_field_returns_none_for_unset_optional_attributes() -> None:
    projection = OrderProjection(order_id="ORD-1")

    assert projection.field("fixation_time_hours") is None
    assert projection.field("flags") == ()


def test_model_dump_does_not_include_field_method() -> None:
    assert "field" not in _full().model_dump()
    assert set(_full().model_dump()) == {"order_id", *PROJECTION_FIELDS}


def test_projection_fields_are_the_eight_names_other_than_order_id() -> None:
    assert (
        frozenset(
            {
                "current_state",
                "specimen_type",
                "anatomic_site",
                "priority",
                "flags",
                "created_at",
                "fixation_time_hours",
                "ordered_tests",
            }
        )
        == PROJECTION_FIELDS
    )


# ---------------------------------------------------------------------------
# Tolerance: out-of-vocabulary values are accepted
# ---------------------------------------------------------------------------


def test_out_of_vocabulary_flag_and_state_are_accepted() -> None:
    projection = OrderProjection.model_validate(
        {
            "order_id": "ORD-1",
            "current_state": "NOT_A_REAL_STATE",
            "flags": ["INADEQUATE_SAMPLE_REJECTION"],
        }
    )

    assert projection.current_state == "NOT_A_REAL_STATE"
    assert projection.flags == ("INADEQUATE_SAMPLE_REJECTION",)


def test_current_state_over_50_chars_is_rejected() -> None:
    with pytest.raises(ValidationError):
        OrderProjection.model_validate({"order_id": "ORD-1", "current_state": "S" * 51})


def test_flags_are_normalized_to_a_sorted_tuple() -> None:
    projection = OrderProjection.model_validate(
        {"order_id": "ORD-1", "flags": {"B_FLAG", "A_FLAG"}}
    )

    assert projection.flags == ("A_FLAG", "B_FLAG")


def test_flags_none_normalizes_to_empty_tuple() -> None:
    assert OrderProjection.model_validate({"order_id": "ORD-1", "flags": None}).flags == ()


def test_flags_of_unsupported_type_are_rejected() -> None:
    with pytest.raises(ValidationError):
        OrderProjection.model_validate({"order_id": "ORD-1", "flags": "FIXATION_WARNING"})


def test_unknown_keys_are_ignored() -> None:
    projection = OrderProjection.model_validate({"order_id": "ORD-1", "patient_name": "X"})

    assert "patient_name" not in projection.model_dump()


def test_projection_is_frozen() -> None:
    with pytest.raises(ValidationError):
        _full().priority = "routine"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Primitives evaluate against a projection carrying out-of-vocabulary values
# ---------------------------------------------------------------------------


def test_contains_matches_an_out_of_vocabulary_flag() -> None:
    primitive = Contains(field="flags", value="INADEQUATE_SAMPLE_REJECTION")

    assert primitive.evaluate(_full()) is True
    assert primitive.trace(_full()).result is True


def test_equals_on_priority() -> None:
    assert Equals(field="priority", value="rush").evaluate(_full()) is True
    assert Equals(field="priority", value="routine").evaluate(_full()) is False


def test_in_enum_on_an_out_of_vocabulary_current_state() -> None:
    projection = OrderProjection.model_validate(
        {"order_id": "ORD-1", "current_state": "NOT_A_REAL_STATE"}
    )
    primitive = InEnum(
        field="current_state", values=frozenset({"NOT_A_REAL_STATE", "ACCESSIONING"})
    )

    assert primitive.evaluate(projection) is True
    assert primitive.trace(projection).actual == "NOT_A_REAL_STATE"


def test_is_null_on_fixation_time_hours() -> None:
    primitive = IsNull(field="fixation_time_hours")

    assert primitive.evaluate(OrderProjection(order_id="ORD-1")) is True
    assert primitive.evaluate(_full()) is False


def test_event_field_reads_as_null_on_a_projection() -> None:
    assert IsNull(field="event.query").evaluate(_full()) is True


@pytest.mark.parametrize(
    ("fixation_time_hours", "expected"),
    [(96.0, True), (3.0, True), (24.0, False), (None, False)],
)
def test_resolved_acc_006_predicate_on_a_projection(
    fixation_time_hours: float | None, expected: bool
) -> None:
    spec = next(s for s in load_rule_specs(_SPECS_DIR) if s.rule_id == "ACC-006")
    projection = OrderProjection.model_validate(
        {
            "order_id": "ORD-1",
            "current_state": "NOT_A_REAL_STATE",
            "flags": ["INADEQUATE_SAMPLE_REJECTION"],
            "ordered_tests": ["Breast IHC Panel"],
            "fixation_time_hours": fixation_time_hours,
        }
    )

    assert spec.when.evaluate(projection) is expected
    assert spec.when.trace(projection).result is expected


# ---------------------------------------------------------------------------
# Bounds (moved from the handler's order block)
# ---------------------------------------------------------------------------


def test_order_projection_accepts_fixation_and_ordered_tests() -> None:
    """OrderProjection must accept fixation_time_hours and ordered_tests. QR-023
    passes both fields in its orders payload; without this they are silently
    dropped by extra='ignore'."""
    block = OrderProjection.model_validate(
        {
            "order_id": "ORD-1",
            "fixation_time_hours": 24.0,
            "ordered_tests": ["ER", "PR"],
        }
    )
    assert block.fixation_time_hours == 24.0
    assert block.ordered_tests == ("ER", "PR")


def test_order_projection_rejects_out_of_bound_fixation_time() -> None:
    """fixation_time_hours=250.0 is above the clinical ceiling of 200 h and
    must raise ValidationError rather than silently passing through."""
    with pytest.raises(ValidationError):
        OrderProjection.model_validate({"order_id": "ORD-1", "fixation_time_hours": 250.0})


@pytest.mark.parametrize("value", [0.0, 200.0])
def test_order_projection_accepts_fixation_at_inclusive_boundary(value: float) -> None:
    """fixation_time_hours bounds are inclusive: ge=0 and le=200 must accept
    the exact boundary values."""
    block = OrderProjection.model_validate({"order_id": "ORD-1", "fixation_time_hours": value})
    assert block.fixation_time_hours == value


def test_order_projection_rejects_negative_fixation_time() -> None:
    """fixation_time_hours=-1.0 violates ge=0 and must raise.

    Pinned separately from the upper-bound test because a regression flipping
    ge=0 to gt=0 (or removing the lower bound entirely) would otherwise slip
    through — the existing 250.0 ceiling test only covers the le=200 side.
    """
    with pytest.raises(ValidationError):
        OrderProjection.model_validate({"order_id": "ORD-1", "fixation_time_hours": -1.0})


def test_order_projection_rejects_oversize_ordered_tests_tuple() -> None:
    """ordered_tests with 51 items exceeds max_length=50 and must raise.
    Pins the outer tuple cap so a regression removing
    `Field(max_length=50)` from the Annotated wrapper would surface."""
    with pytest.raises(ValidationError):
        OrderProjection.model_validate(
            {"order_id": "ORD-1", "ordered_tests": [f"t{i}" for i in range(51)]}
        )


def test_order_projection_rejects_ordered_tests_item_exceeding_100_chars() -> None:
    """An individual ordered_tests item over 100 chars must raise.
    Pins the inner per-item cap; a regression dropping
    the nested `Annotated[str, Field(max_length=100)]` would otherwise pass."""
    oversize_item = "x" * 101
    with pytest.raises(ValidationError):
        OrderProjection.model_validate({"order_id": "ORD-1", "ordered_tests": [oversize_item]})
