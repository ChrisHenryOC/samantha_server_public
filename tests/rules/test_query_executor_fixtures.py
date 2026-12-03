"""Every query fixture's mapped operation, run through the executor.

``tests/fixtures/query_operations/mapping.json`` transcribes Part 1 of
``docs/design/query-operations-design.md``; a change to either changes both.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from samantha_server.models import (
    CannotAnswer,
    ListOrders,
    OrderProjection,
    OrderStatus,
    RankOrders,
)
from samantha_server.rules import RuleIndex, load_rule_specs
from samantha_server.rules.query_executor import build_rule_failed_catalog, execute

_ROOT = Path(__file__).resolve().parents[2]
_FIXTURES = _ROOT / "tests" / "fixtures" / "scenarios" / "query"
_MAPPING: dict[str, dict[str, Any]] = json.loads(
    (_ROOT / "tests" / "fixtures" / "query_operations" / "mapping.json").read_text()
)
_CATALOG = build_rule_failed_catalog(
    RuleIndex(load_rule_specs(_ROOT / "samantha_server/rules/specs"))
)
_MODELS: dict[str, Any] = {
    "list_orders": ListOrders,
    "rank_orders": RankOrders,
    "order_status": OrderStatus,
    "cannot_answer": CannotAnswer,
}
_EXECUTABLE = sorted(k for k, v in _MAPPING.items() if v["op"] != "cannot_answer")


def _fixture(fixture_id: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((_FIXTURES / f"{fixture_id.lower()}.json").read_text())
    return data


def test_mapping_covers_exactly_the_29_fixture_files() -> None:
    on_disk = {p.stem.upper() for p in _FIXTURES.glob("qr-*.json")}
    assert len(_MAPPING) == 29
    assert set(_MAPPING) == on_disk


@pytest.mark.parametrize("fixture_id", sorted(_MAPPING))
def test_every_entry_validates_into_its_operation_model(fixture_id: str) -> None:
    entry = _MAPPING[fixture_id]
    assert _MODELS[entry["op"]].model_validate(entry).op == entry["op"]


@pytest.mark.parametrize("fixture_id", _EXECUTABLE)
def test_executor_reproduces_the_fixture_answer(fixture_id: str) -> None:
    fixture = _fixture(fixture_id)
    operation = _MODELS[_MAPPING[fixture_id]["op"]].model_validate(_MAPPING[fixture_id])
    orders = tuple(
        sorted(
            (OrderProjection.model_validate(o) for o in fixture["database_state"]["orders"]),
            key=lambda o: o.order_id,
        )
    )
    expected = fixture["expected_output"]

    result = execute(operation, orders, _CATALOG)

    if expected["answer_type"] == "prioritized_list":
        assert list(result.order_ids) == expected["order_ids"]
    else:
        assert len(result.order_ids) == len(set(result.order_ids))
        assert set(result.order_ids) == set(expected["order_ids"])


def test_cannot_answer_fixture_expects_no_ids() -> None:
    assert isinstance(
        CannotAnswer.model_validate(_MAPPING["QR-029"]),
        CannotAnswer,
    )
    expected = _fixture("QR-029")["expected_output"]
    assert expected["answer_type"] == "uncertain"
    assert expected["order_ids"] == []
