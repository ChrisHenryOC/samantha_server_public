"""ids_match and the semantic ids right/wrong split, per answer type.

Each case replays a one-step query fixture through the real gate with a canned
model answer, then classes the step the way the model report does.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from samantha_server.llm.client import LLMResponse
from samantha_server.scenarios.model_report import FailureClass, build_model_report
from samantha_server.scenarios.replay import replay
from tests.llm.query_response_helpers import free_answer_json, order_row

_ID = "QR-IDS-1"


def _write_fixture(
    tmp_path: Path, answer_type: str, order_ids: list[str], request_ids: list[str]
) -> None:
    subdir = tmp_path / "query"
    subdir.mkdir(parents=True, exist_ok=True)
    fixture = {
        "scenario_id": _ID,
        "category": "query",
        "description": "ids_match gate fixture",
        "query": "Which orders?",
        "database_state": {"orders": []},
        "expected_output": {"answer_type": answer_type, "order_ids": order_ids},
        "events": [
            {
                "step": 1,
                "event_type": "clinical_query",
                "event_data": {
                    "query": "Which orders?",
                    "orders": [order_row(order_id) for order_id in request_ids],
                    "scenario_id": _ID,
                },
                "expected_output": {
                    "next_state": "ACCESSIONING",
                    "applied_rules": [],
                    "flags": [],
                    "routing_path": "llm",
                },
            }
        ],
    }
    (subdir / "qr-ids-1.json").write_text(json.dumps(fixture))


def _answer(answer_type: str, order_ids: list[str]) -> str:
    return free_answer_json(answer_type, order_ids)


@pytest.mark.parametrize(
    ("fixture_type", "expected_ids", "model_type", "model_ids", "status", "ids_match", "klass"),
    [
        # order_status: subject
        ("order_status", ["ORD-1"], "order_status", ["ORD-1"], "pass", True, None),
        (
            "order_status",
            ["ORD-1"],
            "order_status",
            ["ORD-2"],
            "mismatch_query_response",
            False,
            "semantic_ids_wrong",
        ),
        (
            "order_status",
            ["ORD-1"],
            "order_list",
            ["ORD-1"],
            "mismatch_query_response",
            True,
            "semantic_ids_right",
        ),
        # prioritized_list: sequence, so right IDs in the wrong order is ids-right
        (
            "prioritized_list",
            ["ORD-1", "ORD-2"],
            "prioritized_list",
            ["ORD-1", "ORD-2"],
            "pass",
            True,
            None,
        ),
        (
            "prioritized_list",
            ["ORD-1", "ORD-2"],
            "prioritized_list",
            ["ORD-2", "ORD-1"],
            "mismatch_query_response",
            True,
            "semantic_ids_right",
        ),
        (
            "prioritized_list",
            ["ORD-1", "ORD-2"],
            "prioritized_list",
            ["ORD-1", "ORD-9"],
            "mismatch_query_response",
            False,
            "semantic_ids_wrong",
        ),
        # no_orders / uncertain: the model must return an empty list
        ("no_orders", [], "no_orders", [], "pass", True, None),
        (
            "no_orders",
            [],
            "no_orders",
            ["ORD-1"],
            "mismatch_query_response",
            False,
            "semantic_ids_wrong",
        ),
        (
            "no_orders",
            [],
            "order_list",
            ["ORD-1"],
            "mismatch_query_response",
            False,
            "semantic_ids_wrong",
        ),
        ("uncertain", [], "uncertain", [], "pass", True, None),
        (
            "uncertain",
            [],
            "uncertain",
            ["ORD-1"],
            "mismatch_query_response",
            False,
            "semantic_ids_wrong",
        ),
    ],
)
def test_ids_match_and_failure_class_per_answer_type(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_type: str,
    expected_ids: list[str],
    model_type: str,
    model_ids: list[str],
    status: str,
    ids_match: bool,
    klass: FailureClass | None,
) -> None:
    from samantha_server import config

    monkeypatch.setattr(config, "SAMANTHA_LLM_OUTPUT_MODE", "json")
    # The request carries every order either side names, so the gate under
    # test sees a content mismatch rather than the handler's unknown-order refusal.
    request_ids = sorted({*expected_ids, *model_ids})
    _write_fixture(tmp_path, fixture_type, expected_ids, request_ids)
    client = MagicMock()
    client.model_id = "stub-model"
    client.complete_json.return_value = LLMResponse(
        text=_answer(model_type, model_ids),
        input_tokens=1,
        output_tokens=1,
        model_id="stub-model",
        latency_us=1,
    )

    report = replay(tmp_path, _llm_client_override=client)

    (step,) = report.scenario_verdicts[0].step_verdicts
    assert (step.status, step.ids_match) == (status, ids_match)
    model_report = build_model_report("stub", [report], {})
    if klass is None:
        assert model_report.failing_fixtures == ()
    else:
        assert model_report.failure_classes[klass] == 1
