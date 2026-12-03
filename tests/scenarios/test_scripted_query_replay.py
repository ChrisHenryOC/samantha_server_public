"""(D14): replay the 29 query fixtures through the real handler with a scripted stub.

Plan F17: no offline test graded the query corpus end to end. The stub answers
each fixture with the operation from ``mapping.json``; the handler executes it
and replay grades the computed ids. Replay's normal path is used throughout
(``/events`` -> handler -> receipt), JSON output mode, ``_llm_client_override``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from samantha_server.scenarios.replay import AccuracyReport, replay
from tests.scenarios.scripted_query_stub import ScriptedQueryLLM, build_query_script

_CORPUS = Path(__file__).resolve().parents[1] / "fixtures" / "scenarios"


@pytest.fixture(autouse=True)
def _json_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    from samantha_server import config

    monkeypatch.setattr(config, "SAMANTHA_LLM_OUTPUT_MODE", "json")


def _replay_queries(script: dict[str, dict[str, Any]] | None = None) -> AccuracyReport:
    return replay(
        _CORPUS,
        include_categories={"query"},
        _llm_client_override=ScriptedQueryLLM(script),
    )


def test_all_29_query_fixtures_pass_through_the_real_handler() -> None:
    report = _replay_queries()

    assert report.overall_total == 29
    failed = [v.scenario_id for v in report.scenario_verdicts if v.status != "pass"]
    assert failed == []


def _verdict_for(report: AccuracyReport, scenario_id: str) -> Any:
    return next(v for v in report.scenario_verdicts if v.scenario_id == scenario_id)


def _query_of(scenario_id: str) -> str:
    import json

    path = _CORPUS / "query" / f"{scenario_id.lower()}.json"
    query: str = json.loads(path.read_text())["query"]
    return query


def test_executor_error_is_graded_a_content_failure() -> None:
    """D11: a hallucinated order_id is a model error, so replay must not grade it a pass."""
    script = build_query_script()
    script[_query_of("QR-009")] = {"op": "order_status", "order_id": "ORD-NOPE"}

    verdict = _verdict_for(_replay_queries(script), "QR-009")

    assert verdict.status == "fail"
    step = verdict.step_verdicts[0]
    assert step.status == "mismatch_query_response"
    assert step.content_diagnostic == "refusal_reason=STAGE_PRE_EXECUTOR_ERROR"
    assert step.refusal_reason == "STAGE_PRE_EXECUTOR_ERROR"


def test_empty_order_list_answer_is_graded_a_content_failure() -> None:
    """An order_list free_answer naming no orders is refused, never graded a pass."""
    script = build_query_script()
    script[_query_of("QR-009")] = {
        "op": "free_answer",
        "answer_type": "order_list",
        "order_ids": [],
        "caveats": "",
    }

    verdict = _verdict_for(_replay_queries(script), "QR-009")

    assert verdict.status == "fail"
    step = verdict.step_verdicts[0]
    assert step.content_diagnostic == "refusal_reason=STAGE_PRE_EMPTY_ANSWER"
    assert step.refusal_reason == "STAGE_PRE_EMPTY_ANSWER"


def test_unknown_order_answer_is_graded_a_content_failure() -> None:
    """A free_answer naming an order not in the request is refused, never a pass."""
    script = build_query_script()
    script[_query_of("QR-009")] = {
        "op": "free_answer",
        "answer_type": "order_list",
        "order_ids": ["ORD-NOPE"],
        "caveats": "",
    }

    verdict = _verdict_for(_replay_queries(script), "QR-009")

    assert verdict.status == "fail"
    step = verdict.step_verdicts[0]
    assert step.status == "mismatch_query_response"
    assert step.content_diagnostic == "refusal_reason=STAGE_PRE_UNKNOWN_ORDER"
    assert step.refusal_reason == "STAGE_PRE_UNKNOWN_ORDER"


def test_truncated_response_is_graded_invalid_json() -> None:
    """A truncated response is a format failure, as it was when it failed the parse."""
    report = replay(
        _CORPUS,
        include_categories={"query"},
        _llm_client_override=ScriptedQueryLLM(finish_reason="length"),
    )

    step = _verdict_for(report, "QR-009").step_verdicts[0]
    assert step.status == "invalid_json"
    assert step.content_diagnostic == "refusal_reason=STAGE_PRE_TRUNCATED"


def test_unenforced_grammar_is_graded_a_content_failure() -> None:
    """An unenforced grammar still counts as a failure in replay."""
    report = replay(
        _CORPUS,
        include_categories={"query"},
        _llm_client_override=ScriptedQueryLLM(grammar_enforced=False),
    )

    step = _verdict_for(report, "QR-009").step_verdicts[0]
    assert step.status == "mismatch_query_response"
    assert step.content_diagnostic == "refusal_reason=STAGE_PRE_GRAMMAR_UNENFORCED"


def test_invalid_operation_is_graded_a_content_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """D11: a rule_failed with no catalog entry is refused, and replay must not grade it a pass."""
    import samantha_server.rules.query_executor as executor

    monkeypatch.setattr(executor, "build_rule_failed_catalog", lambda _index: {})

    verdict = _verdict_for(_replay_queries(), "QR-023")

    assert verdict.status == "fail"
    step = verdict.step_verdicts[0]
    assert step.status == "mismatch_query_response"
    assert step.content_diagnostic == "refusal_reason=STAGE_PRE_INVALID_OPERATION"


def test_unparseable_response_is_still_invalid_json() -> None:
    script = build_query_script()
    script[_query_of("QR-009")] = {"op": "delete_everything"}

    step = _verdict_for(_replay_queries(script), "QR-009").step_verdicts[0]

    assert step.status == "invalid_json"
