"""Tests for the FieldSource protocol."""

from __future__ import annotations

from typing import Any

from samantha_server.models import FieldSource, SpecimenContext
from samantha_server.primitives.equals import Equals
from tests.primitives.conftest import make_context


class _DictFieldSource:
    """Minimal structural FieldSource: no inheritance, only ``field``."""

    def __init__(self, values: dict[str, Any]) -> None:
        self._values = values

    def field(self, name: str) -> Any:
        return self._values.get(name)


def test_specimen_context_satisfies_field_source() -> None:
    source: FieldSource = make_context()

    assert isinstance(source, SpecimenContext)
    assert source.field("current_state") == make_context().current_state


def test_primitive_evaluates_against_a_non_specimen_context_source() -> None:
    source: FieldSource = _DictFieldSource({"priority": "rush"})

    assert Equals(field="priority", value="rush").evaluate(source) is True
    assert Equals(field="priority", value="routine").evaluate(source) is False
