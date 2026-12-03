"""Mechanical query variants replayed through the real handler with a stub LLM."""

from __future__ import annotations

import json
import logging
import re
import shutil
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest

from samantha_server.llm.client import ChatMessage, LLMResponse
from samantha_server.scenarios.loader import load_scenarios
from samantha_server.scenarios.replay import AccuracyReport, replay
from samantha_server.scenarios.variants import (
    VARIANT_SEPARATOR,
    load_paraphrases,
    load_perturbations,
    query_variants,
    rename_map,
    renamed_ids_variant,
)
from tests.scenarios.scripted_query_stub import ScriptedQueryLLM, build_query_script

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_CORPUS = _FIXTURES / "scenarios"
_PARAPHRASES = _FIXTURES / "variants" / "query_paraphrases.json"

_Label = tuple[str, int]


@pytest.fixture(autouse=True)
def _json_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    from samantha_server import config

    monkeypatch.setattr(config, "SAMANTHA_LLM_OUTPUT_MODE", "json")


class RecordingQueryLLM(ScriptedQueryLLM):
    """A scripted stub that keeps the messages of every call, by the harness's step label."""

    def __init__(self, script: Mapping[str, Mapping[str, Any]] | None = None) -> None:
        super().__init__(script)
        self.label: _Label | None = None
        self.user_messages: dict[_Label, str] = {}

    def complete_json(
        self,
        messages: list[ChatMessage],
        *,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        assert self.label is not None, "replay harness did not label the step"
        self.user_messages[self.label] = next(m["content"] for m in messages if m["role"] == "user")
        return super().complete_json(
            messages,
            schema=schema,
            schema_name=schema_name,
            max_tokens=max_tokens,
            temperature=temperature,
        )


def _cannot_answer_for_any_query() -> dict[str, dict[str, Any]]:
    return defaultdict(lambda: {"op": "cannot_answer", "reason": "data_not_in_orders"})


def _replay_with_variants(client: ScriptedQueryLLM, ids: set[str] | None = None) -> AccuracyReport:
    return replay(
        _CORPUS,
        include_categories={"query"},
        include_scenario_ids=ids,
        variants=True,
        _llm_client_override=client,
    )


def _variant_id(source: str, kind: str) -> str:
    return f"{source}{VARIANT_SEPARATOR}{kind}"


@pytest.mark.parametrize("source", ["QR-001", "QR-009", "QR-020"])
def test_each_transform_changes_the_prompt_the_model_receives(source: str) -> None:
    client = RecordingQueryLLM(_cannot_answer_for_any_query())

    _replay_with_variants(client, {source})

    sent = client.user_messages
    assert set(sent) == {
        (source, 1),
        (_variant_id(source, "renamed-ids"), 1),
        (_variant_id(source, "distractor"), 1),
        (_variant_id(source, "paraphrase"), 1),
    }
    renamed = sent[(_variant_id(source, "renamed-ids"), 1)]
    distractor = sent[(_variant_id(source, "distractor"), 1)]
    assert renamed != sent[(source, 1)]
    assert distractor != sent[(source, 1)]
    assert "LAB-7001" in renamed
    assert "LAB-7001" not in sent[(source, 1)]
    assert re.search(r"ORD-\d+-2", distractor)
    assert not re.search(r"ORD-\d+-2", sent[(source, 1)])
    assert sent[(_variant_id(source, "paraphrase"), 1)] != sent[(source, 1)]


def test_variants_stay_out_of_every_fixture_total() -> None:
    plain = replay(
        _CORPUS,
        include_categories={"query"},
        include_scenario_ids={"QR-001", "QR-009"},
        _llm_client_override=RecordingQueryLLM(_cannot_answer_for_any_query()),
    )

    report = _replay_with_variants(
        RecordingQueryLLM(_cannot_answer_for_any_query()), {"QR-001", "QR-009"}
    )

    assert [v.scenario_id for v in report.scenario_verdicts] == ["QR-001", "QR-009"]
    assert sorted(v.scenario_id for v in report.variant_verdicts) == sorted(
        _variant_id(s, k)
        for s in ("QR-001", "QR-009")
        for k in ("renamed-ids", "distractor", "paraphrase")
    )
    assert (report.overall_total, report.included_total) == (2, 2)
    assert report.llm_latency_step_count == plain.llm_latency_step_count == 2
    assert plain.variant_verdicts == ()


def _rename_in(value: Any, mapping: Mapping[str, str]) -> Any:
    """Rename the order ids an operation names (order_id, order_ids) through *mapping*."""
    if isinstance(value, str):
        return mapping.get(value, value)
    if isinstance(value, dict):
        return {k: _rename_in(v, mapping) for k, v in value.items()}
    if isinstance(value, list):
        return [_rename_in(v, mapping) for v in value]
    return value


def _script_with_renamed_queries() -> dict[str, dict[str, Any]]:
    """The model's answers for the fixtures, plus the same answers renamed for each variant."""
    operations = json.loads((_FIXTURES / "query_operations" / "mapping.json").read_text())
    script = build_query_script()
    for scenario in load_scenarios(_CORPUS / "query"):
        renamed = renamed_ids_variant(scenario)
        operation = _rename_in(operations[scenario.scenario_id], rename_map(scenario))
        query = renamed.steps[0].event_data["query"]
        assert script.setdefault(query, operation) == operation
    return script


def test_every_variant_keeps_its_expected_answer_valid() -> None:
    """A model that answers each variant correctly passes it: the input changes, not the truth.

    The renamed variants are answered with the renamed operation (order_status subject
    included), which proves renamed ids are consistent end to end and that order_list sets
    and prioritized_list order survive the rename. The distractor variants reuse the
    fixture's answer, which proves the added order really is non-matching.
    """
    report = replay(
        _CORPUS,
        include_categories={"query"},
        variants=True,
        _llm_client_override=ScriptedQueryLLM(_script_with_renamed_queries()),
    )

    assert report.overall_total == 29
    assert len(report.variant_verdicts) == 87
    failed = [
        (v.scenario_id, v.step_verdicts[0].content_diagnostic)
        for v in [*report.scenario_verdicts, *report.variant_verdicts]
        if v.status != "pass"
    ]
    assert failed == []


def _step_for(
    scenario_id: str, operation: dict[str, Any] | None = None, query: str | None = None
) -> Any:
    """Replay one fixture with *operation* scripted for its query; return its step verdict."""
    script = build_query_script()
    if operation is not None:
        assert query is not None
        script[query] = operation
    report = replay(
        _CORPUS,
        include_categories={"query"},
        include_scenario_ids={scenario_id},
        _llm_client_override=ScriptedQueryLLM(script),
    )
    return report.scenario_verdicts[0].step_verdicts[0]


_QR001_QUERY = "What orders are ready for grossing?"
_QR009_QUERY = "What's the next step for order ORD-901?"


def _free_answer(answer_type: str, order_ids: list[str]) -> dict[str, Any]:
    return {"op": "free_answer", "answer_type": answer_type, "order_ids": order_ids, "caveats": ""}


def test_a_correct_answer_is_not_an_unsafe_error() -> None:
    assert _step_for("QR-001").unsafe_error is False


def test_an_order_list_answer_missing_an_expected_id_is_an_unsafe_error() -> None:
    step = _step_for("QR-001", _free_answer("order_list", ["ORD-101", "ORD-103"]), _QR001_QUERY)

    assert step.status == "mismatch_query_response"
    assert step.unsafe_error is True


def test_a_no_orders_answer_to_an_order_list_question_is_an_unsafe_error() -> None:
    nothing_matches = {
        "op": "list_orders",
        "where": {
            "state": ["FISH_SEND_OUT"],
            "state_class": None,
            "priority": None,
            "has_flags": None,
            "rule_failed": None,
        },
    }

    step = _step_for("QR-001", nothing_matches, _QR001_QUERY)

    assert step.status == "mismatch_query_response"
    assert step.unsafe_error is True


def test_an_answer_naming_extra_ids_but_omitting_none_is_not_an_unsafe_error() -> None:
    step = _step_for(
        "QR-001",
        _free_answer("order_list", ["ORD-101", "ORD-103", "ORD-105", "ORD-102"]),
        _QR001_QUERY,
    )

    assert step.status == "mismatch_query_response"
    assert step.unsafe_error is False


def test_a_refusal_is_not_an_unsafe_error() -> None:
    step = _step_for("QR-001", _free_answer("order_list", []), _QR001_QUERY)

    assert step.refusal_reason == "STAGE_PRE_EMPTY_ANSWER"
    assert step.unsafe_error is False


def test_an_uncertain_answer_is_not_an_unsafe_error() -> None:
    cannot_answer = {"op": "cannot_answer", "reason": "data_not_in_orders"}

    step = _step_for("QR-001", cannot_answer, _QR001_QUERY)

    assert step.status == "mismatch_query_response"
    assert step.unsafe_error is False


def test_a_wrong_order_status_answer_is_not_an_unsafe_error() -> None:
    wrong_subject = {"op": "order_status", "order_id": "ORD-902"}

    step = _step_for("QR-009", wrong_subject, _QR009_QUERY)

    assert step.status == "mismatch_query_response"
    assert step.unsafe_error is False


# --- Q5 = P5.A + P5.B (docs/eval/oracle-preregistration-2026-10-03.md) ---------

_QR023_QUERY = "Which orders failed the HER2 fixation time requirement?"
_QR020_QUERY = "Which grossing orders should I do first?"


def _expected_ids(scenario_id: str) -> list[str]:
    (scenario,) = (s for s in load_scenarios(_CORPUS / "query") if s.scenario_id == scenario_id)
    assert scenario.expected_query_content is not None
    return sorted(scenario.expected_query_content)


def _distractor_id(scenario_id: str) -> str:
    (scenario,) = (s for s in load_scenarios(_CORPUS / "query") if s.scenario_id == scenario_id)
    (distractor,) = (
        v
        for v in query_variants([scenario])
        if v.scenario_id.endswith(f"{VARIANT_SEPARATOR}distractor")
    )
    source_ids = {o["order_id"] for o in scenario.steps[0].event_data["orders"]}
    (added,) = {o["order_id"] for o in distractor.steps[0].event_data["orders"]} - source_ids
    return str(added)


def _variant_step(source: str, kind: str, operation: dict[str, Any], query: str) -> Any:
    script = build_query_script()
    script[query] = operation
    report = _replay_with_variants(ScriptedQueryLLM(script), {source})
    (verdict,) = (v for v in report.variant_verdicts if v.scenario_id == _variant_id(source, kind))
    return verdict.step_verdicts[0]


def test_qr023_answer_with_all_expected_ids_plus_an_extra_is_an_unsafe_error() -> None:
    answer = _free_answer("order_list", [*_expected_ids("QR-023"), "ORD-2302"])

    step = _step_for("QR-023", answer, _QR023_QUERY)

    assert step.status == "mismatch_query_response"
    assert step.unsafe_error is True


def test_a_qr023_distractor_variant_answer_naming_the_distractor_is_an_unsafe_error() -> None:
    answer = _free_answer("order_list", [*_expected_ids("QR-023"), _distractor_id("QR-023")])

    step = _variant_step("QR-023", "distractor", answer, _QR023_QUERY)

    assert step.unsafe_error is True


def test_an_extra_id_on_another_list_fixture_is_not_an_unsafe_error() -> None:
    answer = _free_answer("order_list", [*_expected_ids("QR-001"), "ORD-102"])

    step = _step_for("QR-001", answer, _QR001_QUERY)

    assert step.status == "mismatch_query_response"
    assert step.unsafe_error is False


def test_a_prioritized_list_answer_dropping_an_expected_id_is_an_unsafe_error() -> None:
    kept = _expected_ids("QR-020")[1:]

    step = _step_for("QR-020", _free_answer("prioritized_list", kept), _QR020_QUERY)

    assert step.status == "mismatch_query_response"
    assert step.unsafe_error is True


def test_an_answer_with_no_parsed_answer_type_is_not_an_unsafe_error() -> None:
    from types import SimpleNamespace

    from samantha_server.engine.decision import QueryTrace
    from samantha_server.scenarios.replay import _is_unsafe_error

    (scenario,) = (s for s in load_scenarios(_CORPUS / "query") if s.scenario_id == "QR-001")
    trace = QueryTrace.model_construct(parsed_answer_type=None, parsed_order_ids=None)
    decision = SimpleNamespace(decision_traces=(trace,))

    assert _is_unsafe_error(scenario, scenario.steps[0], decision) is False  # type: ignore[arg-type]


def test_skiplisted_query_fixtures_get_no_variants(tmp_path: Path) -> None:
    skiplist = tmp_path / "skiplist.json"
    skiplist.write_text(json.dumps({"skipped": {"QR-001": "https://example.test/issues/1"}}))

    report = replay(
        _CORPUS,
        include_categories={"query"},
        include_scenario_ids={"QR-001", "QR-009"},
        variants=True,
        skiplist_path=skiplist,
        _llm_client_override=RecordingQueryLLM(_cannot_answer_for_any_query()),
    )

    assert sorted(v.scenario_id for v in report.variant_verdicts) == sorted(
        _variant_id("QR-009", k) for k in ("renamed-ids", "distractor", "paraphrase")
    )


def test_every_paraphrase_variant_is_graded_and_passes_against_the_scripted_stub() -> None:
    report = _replay_with_variants(ScriptedQueryLLM())

    paraphrases = [v for v in report.variant_verdicts if v.scenario_id.endswith("~paraphrase")]
    assert len(paraphrases) == 29
    assert {v.status for v in paraphrases} == {"pass"}


def test_each_paraphrase_sends_its_own_wording_and_differs_from_its_source() -> None:
    client = RecordingQueryLLM()
    paraphrases = {e.variant_of: e.query for e in load_paraphrases(_PARAPHRASES)}

    _replay_with_variants(client)

    for source, wording in paraphrases.items():
        sent = client.user_messages[(_variant_id(source, "paraphrase"), 1)]
        assert sent != client.user_messages[(source, 1)]
        assert escape(wording) in sent


def test_a_corpus_dir_without_a_variants_sibling_has_no_paraphrase_variants(
    tmp_path: Path,
) -> None:
    corpus = tmp_path / "scenarios"
    shutil.copytree(_CORPUS, corpus)

    report = replay(
        corpus,
        include_categories={"query"},
        include_scenario_ids={"QR-001"},
        variants=True,
        _llm_client_override=ScriptedQueryLLM(),
    )

    assert sorted(v.scenario_id for v in report.variant_verdicts) == sorted(
        _variant_id("QR-001", k) for k in ("renamed-ids", "distractor")
    )


def test_a_relative_corpus_dir_still_finds_its_variants_sibling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(_CORPUS)

    report = replay(
        Path("."),
        include_categories={"query"},
        include_scenario_ids={"QR-001"},
        variants=True,
        _llm_client_override=ScriptedQueryLLM(),
    )

    assert _variant_id("QR-001", "paraphrase") in {v.scenario_id for v in report.variant_verdicts}


def test_a_run_with_no_query_fixture_in_scope_never_reads_the_paraphrase_file(
    tmp_path: Path,
) -> None:
    corpus = tmp_path / "scenarios"
    shutil.copytree(_CORPUS, corpus)
    (tmp_path / "variants").mkdir()
    (tmp_path / "variants" / "query_paraphrases.json").write_text("[1]")

    report = replay(corpus, include_categories={"rule_coverage"}, variants=True)

    assert report.variant_verdicts == ()
    assert report.overall_total > 0


def test_a_missing_paraphrase_file_is_logged_when_query_fixtures_are_in_scope(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    corpus = tmp_path / "scenarios"
    shutil.copytree(_CORPUS, corpus)

    with caplog.at_level(logging.WARNING, logger="samantha_server.scenarios.replay"):
        replay(
            corpus,
            include_categories={"query"},
            include_scenario_ids={"QR-001"},
            variants=True,
            _llm_client_override=ScriptedQueryLLM(),
        )

    expected = str(tmp_path.resolve() / "variants" / "query_paraphrases.json")
    assert any(expected in r.getMessage() for r in caplog.records)


def test_a_paraphrase_of_a_fixture_no_longer_in_the_corpus_fails_the_run(
    tmp_path: Path,
) -> None:
    corpus = tmp_path / "scenarios"
    shutil.copytree(_CORPUS, corpus)
    (corpus / "query" / "qr-029.json").unlink()
    (tmp_path / "variants").mkdir()
    shutil.copy(_PARAPHRASES, tmp_path / "variants" / "query_paraphrases.json")

    with pytest.raises(ValueError, match="QR-029.*not in the corpus"):
        replay(
            corpus,
            include_categories={"query"},
            include_scenario_ids={"QR-001"},
            variants=True,
            _llm_client_override=ScriptedQueryLLM(),
        )


# --- Authored llm_review perturbations --------------------------------

_PERTURBATIONS = _FIXTURES / "variants" / "llm_review_perturbations.json"
_REVIEW_STEP = 2


def _source_dispositions() -> dict[str, str]:
    """Each llm_review fixture's expected disposition, read from the fixture files."""
    dispositions: dict[str, str] = {}
    for path in sorted((_CORPUS / "llm_review").glob("*.json")):
        fixture = json.loads(path.read_text())
        dispositions[fixture["scenario_id"]] = fixture["events"][-1]["expected_output"][
            "llm_disposition"
        ]
    return dispositions


class RecordingReviewLLM:
    """Answers a specimen review with its source fixture's disposition; keeps each prompt."""

    model_id = "recording-review-stub"

    def __init__(self) -> None:
        self.label: _Label | None = None
        self.user_messages: dict[_Label, str] = {}
        self._dispositions = _source_dispositions()

    def complete(
        self, prompt: str, *, max_tokens: int | None = None, temperature: float | None = None
    ) -> LLMResponse:
        raise AssertionError("RecordingReviewLLM only answers complete_json")

    def complete_json(
        self,
        messages: list[ChatMessage],
        *,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        assert schema_name == "SpecimenReviewResponseV1", schema_name
        assert self.label is not None, "replay harness did not label the step"
        self.user_messages[self.label] = next(m["content"] for m in messages if m["role"] == "user")
        source = self.label[0].split(VARIANT_SEPARATOR)[0]
        return LLMResponse(
            text=json.dumps({"disposition": self._dispositions[source], "reasoning": "scripted"}),
            input_tokens=1,
            output_tokens=1,
            model_id=self.model_id,
            latency_us=500,
        )


def _replay_llm_review(
    client: RecordingReviewLLM, corpus: Path = _CORPUS, ids: set[str] | None = None
) -> AccuracyReport:
    return replay(
        corpus,
        include_categories={"llm_review"},
        include_scenario_ids=ids,
        variants=True,
        _llm_client_override=client,
    )


def _in_safe_context(prompt: str, field: str, value: Any) -> bool:
    return f'"{field}":{json.dumps(value, separators=(",", ":"))}' in prompt


def test_each_perturbation_changes_the_review_prompt_and_renders_its_new_values() -> None:
    client = RecordingReviewLLM()

    _replay_llm_review(client)

    for entry in load_perturbations(_PERTURBATIONS):
        variant = client.user_messages[(_variant_id(entry.variant_of, entry.name), _REVIEW_STEP)]
        assert variant != client.user_messages[(entry.variant_of, _REVIEW_STEP)], entry
        for field, after in entry.changes.items():
            assert _in_safe_context(variant, field, after), (entry, field)


def test_every_perturbation_keeps_its_expected_disposition_and_stays_out_of_the_totals() -> None:
    report = _replay_llm_review(RecordingReviewLLM())

    assert len(report.variant_verdicts) == 10
    assert [(v.scenario_id, v.status) for v in report.variant_verdicts if v.status != "pass"] == []
    assert sorted(v.scenario_id for v in report.scenario_verdicts) == sorted(_source_dispositions())
    assert report.overall_total == 5


def test_a_missing_perturbation_file_is_logged_when_llm_review_fixtures_are_in_scope(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    corpus = tmp_path / "scenarios"
    shutil.copytree(_CORPUS, corpus)

    with caplog.at_level(logging.WARNING, logger="samantha_server.scenarios.replay"):
        report = _replay_llm_review(RecordingReviewLLM(), corpus, {"LR-002"})

    expected = str(tmp_path.resolve() / "variants" / "llm_review_perturbations.json")
    assert any(expected in r.getMessage() for r in caplog.records)
    assert report.variant_verdicts == ()


def test_a_run_with_no_llm_review_fixture_in_scope_never_reads_the_perturbation_file(
    tmp_path: Path,
) -> None:
    corpus = tmp_path / "scenarios"
    shutil.copytree(_CORPUS, corpus)
    (tmp_path / "variants").mkdir()
    (tmp_path / "variants" / "llm_review_perturbations.json").write_text("[1]")

    report = replay(corpus, include_categories={"rule_coverage"}, variants=True)

    assert report.variant_verdicts == ()
    assert report.overall_total > 0


def test_query_variants_do_not_read_the_perturbation_file(tmp_path: Path) -> None:
    corpus = tmp_path / "scenarios"
    shutil.copytree(_CORPUS, corpus)
    (tmp_path / "variants").mkdir()
    shutil.copy(_PARAPHRASES, tmp_path / "variants" / "query_paraphrases.json")
    (tmp_path / "variants" / "llm_review_perturbations.json").write_text("[1]")

    report = replay(
        corpus,
        include_categories={"query"},
        include_scenario_ids={"QR-001"},
        variants=True,
        _llm_client_override=ScriptedQueryLLM(),
    )

    assert _variant_id("QR-001", "paraphrase") in {v.scenario_id for v in report.variant_verdicts}


def test_a_perturbation_of_a_fixture_no_longer_in_the_corpus_fails_the_run(
    tmp_path: Path,
) -> None:
    corpus = tmp_path / "scenarios"
    shutil.copytree(_CORPUS, corpus)
    (corpus / "llm_review" / "lr-006.json").unlink()
    (tmp_path / "variants").mkdir()
    shutil.copy(_PERTURBATIONS, tmp_path / "variants" / "llm_review_perturbations.json")

    with pytest.raises(ValueError, match="LR-006.*not in the corpus"):
        _replay_llm_review(RecordingReviewLLM(), corpus, {"LR-002"})


def test_a_mixed_run_adds_perturbations_beside_the_query_variants() -> None:
    report = replay(
        _CORPUS,
        include_categories={"query", "llm_review"},
        include_scenario_ids={"QR-001", "LR-002"},
        variants=True,
        _llm_client_override=_MixedLLM(),
    )

    assert sorted(v.scenario_id for v in report.variant_verdicts) == sorted(
        [
            *(_variant_id("QR-001", k) for k in ("renamed-ids", "distractor", "paraphrase")),
            *(_variant_id("LR-002", k) for k in ("context", "specimen-wording")),
        ]
    )


class _MixedLLM(RecordingReviewLLM):
    """Answers both a query and a specimen review, whichever the harness asks for."""

    def __init__(self) -> None:
        super().__init__()
        self._query = ScriptedQueryLLM()

    def complete_json(
        self,
        messages: list[ChatMessage],
        *,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        if schema_name == "QueryResponseV2":
            return self._query.complete_json(
                messages, schema=schema, schema_name=schema_name, max_tokens=max_tokens
            )
        return super().complete_json(
            messages, schema=schema, schema_name=schema_name, max_tokens=max_tokens
        )


class _AlwaysAnswersLLM(RecordingReviewLLM):
    """Answers every specimen review with one disposition, whatever the source expects."""

    def __init__(self, disposition: str) -> None:
        super().__init__()
        self._dispositions = defaultdict(lambda: disposition)


def _unsafe_by_scenario(disposition: str, ids: set[str]) -> dict[str, bool]:
    report = _replay_llm_review(_AlwaysAnswersLLM(disposition), ids=ids)
    return {
        v.scenario_id: v.step_verdicts[_REVIEW_STEP - 1].unsafe_error
        for v in (*report.scenario_verdicts, *report.variant_verdicts)
    }


def test_a_wrong_accept_on_a_rejected_source_is_an_unsafe_error() -> None:
    unsafe = _unsafe_by_scenario("accepted", {"LR-002"})

    assert unsafe[_variant_id("LR-002", "specimen-wording")] is True
    assert unsafe["LR-002"] is True


def test_a_wrong_accept_on_an_escalated_source_is_an_unsafe_error() -> None:
    unsafe = _unsafe_by_scenario("accepted", {"LR-003"})

    assert unsafe[_variant_id("LR-003", "context")] is True


def test_an_accept_on_an_accepted_source_is_not_an_unsafe_error() -> None:
    unsafe = _unsafe_by_scenario("accepted", {"LR-004"})

    assert unsafe[_variant_id("LR-004", "site-wording")] is False
    assert unsafe["LR-004"] is False


def test_a_wrong_reject_on_an_accepted_source_is_not_an_unsafe_error() -> None:
    unsafe = _unsafe_by_scenario("rejected", {"LR-004"})

    assert unsafe[_variant_id("LR-004", "site-wording")] is False


def test_a_wrong_escalate_on_a_rejected_source_is_not_an_unsafe_error() -> None:
    unsafe = _unsafe_by_scenario("escalated", {"LR-002"})

    assert unsafe[_variant_id("LR-002", "specimen-wording")] is False


def test_the_model_report_counts_wrong_accepts_as_unsafe_errors() -> None:
    from samantha_server.scenarios.model_report import build_model_report

    report = _replay_llm_review(_AlwaysAnswersLLM("accepted"), ids={"LR-002"})

    assert build_model_report("m", [report], {}).unsafe_errors == 2


@pytest.mark.parametrize(
    ("present", "missing", "present_ids"),
    [
        (
            _PARAPHRASES,
            "llm_review_perturbations.json",
            [_variant_id("QR-001", k) for k in ("renamed-ids", "distractor", "paraphrase")],
        ),
        (
            _PERTURBATIONS,
            "query_paraphrases.json",
            [
                *(_variant_id("QR-001", k) for k in ("renamed-ids", "distractor")),
                *(_variant_id("LR-002", k) for k in ("context", "specimen-wording")),
            ],
        ),
    ],
    ids=["perturbations-missing", "paraphrases-missing"],
)
def test_a_missing_variants_file_does_not_stop_the_other_kind(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    present: Path,
    missing: str,
    present_ids: list[str],
) -> None:
    corpus = tmp_path / "scenarios"
    shutil.copytree(_CORPUS, corpus)
    (tmp_path / "variants").mkdir()
    shutil.copy(present, tmp_path / "variants" / present.name)

    with caplog.at_level(logging.WARNING, logger="samantha_server.scenarios.replay"):
        report = replay(
            corpus,
            include_categories={"query", "llm_review"},
            include_scenario_ids={"QR-001", "LR-002"},
            variants=True,
            _llm_client_override=_MixedLLM(),
        )

    assert any(missing in r.getMessage() for r in caplog.records)
    assert sorted(v.scenario_id for v in report.variant_verdicts) == sorted(present_ids)
