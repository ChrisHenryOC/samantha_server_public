"""Characterization: the order encodings must not change a byte.

For every query fixture, the two encodings of ``event_data["orders"]``
(the order-id-sorted string that is HMAC'd into ``database_state_hash``, and
the priority-sorted string rendered into the prompt's ``<orders>`` block)
are pinned by SHA-256 in ``tests/fixtures/order_projection_golden.json``.
Moving ``LLMOrderBlock`` to ``OrderProjection`` must leave this test
passing unchanged.

Regenerate deliberately, only when a fixture or the encoding is meant to
change: dump ``_current_encodings()`` as sorted, indented JSON into the
golden file (run with ``PYTEST_CURRENT_TEST`` set so ``config`` imports).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from samantha_server.scenarios.loader import load_scenarios

_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
_QUERY_DIR = _FIXTURES / "scenarios" / "query"
_GOLDEN = _FIXTURES / "order_projection_golden.json"
_MIN_QUERY_FIXTURES = 29


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _current_encodings() -> dict[str, dict[str, str]]:
    """Both encodings for every clinical_query step with an orders payload."""
    # Imported here: samantha_server.config's sentinel guard only relaxes
    # while a test runs, not during collection.
    from samantha_server.llm.handlers import (
        _coerce_orders,
        _orders_canonical_json,
    )
    from samantha_server.rules.order_sort import priority_sorted

    result: dict[str, dict[str, str]] = {}
    for scenario in load_scenarios(_QUERY_DIR):
        for step in scenario.steps:
            if step.event_type != "clinical_query" or "orders" not in step.event_data:
                continue
            canonical = _coerce_orders(step.event_data["orders"])
            result[f"{scenario.scenario_id}/{step.step_index}"] = {
                "hash_path_sha256": _sha256(_orders_canonical_json(canonical)),
                "prompt_path_sha256": _sha256(_orders_canonical_json(priority_sorted(canonical))),
            }
    return result


def test_golden_covers_every_query_fixture() -> None:
    golden = json.loads(_GOLDEN.read_text())

    assert len(golden) >= _MIN_QUERY_FIXTURES


def test_order_encodings_match_golden_for_every_query_fixture() -> None:
    golden = json.loads(_GOLDEN.read_text())

    assert _current_encodings() == golden
