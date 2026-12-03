"""Per-model report over the LLM fixtures, driven by vendored captures."""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

import pytest

from samantha_server.scenarios.model_report import (
    FailingFixture,
    ModelReport,
    build_model_report,
    cp_reference_bound,
    format_model_report,
)
from samantha_server.scenarios.replay import (
    AccuracyReport,
    ExpectedOutput,
    PredictedOutput,
    ScenarioVerdict,
    StepStatusValue,
    StepVerdict,
)
from tests.scenarios.capture_replay import replay_gemma_capture

_EMPTY = ExpectedOutput(next_state="X", applied_rules=(), flags=())
_PREDICTED = PredictedOutput(next_state="X", applied_rules=(), flags=())
_MODEL = "model-x"


def _step(
    scenario_id: str,
    status: StepStatusValue,
    *,
    ids_match: bool | None = None,
    latency_us: int | None = 1_000,
    routing_path: Literal["deterministic", "llm"] | None = "llm",
    engine_version: str | None = "0.6.4",
    grammar_enforced: bool | None = True,
    profile_version: int | None = 1,
    refusal_reason: str | None = None,
    unsafe_error: bool = False,
) -> StepVerdict:
    return StepVerdict(
        scenario_id=scenario_id,
        step_index=1,
        status=status,
        expected=_EMPTY,
        predicted=_PREDICTED,
        latency_us=latency_us,
        routing_path=routing_path,
        ids_match=ids_match,
        engine_version=engine_version,
        grammar_enforced=grammar_enforced,
        profile_version=profile_version,
        refusal_reason=refusal_reason,
        unsafe_error=unsafe_error,
    )


def _verdict(
    scenario_id: str, status: StepStatusValue, category: str = "query", **kwargs: Any
) -> ScenarioVerdict:
    step = _step(scenario_id, status, **kwargs)
    return ScenarioVerdict(
        scenario_id=scenario_id,
        category=category,
        status="pass" if status == "pass" else "fail",
        step_verdicts=(step,),
    )


def _report(*verdicts: ScenarioVerdict) -> AccuracyReport:
    return AccuracyReport(
        included_accuracy=1.0,
        overall_accuracy=1.0,
        included_total=len(verdicts),
        overall_total=len(verdicts),
        included_pass=len(verdicts),
        overall_pass=len(verdicts),
        scenario_verdicts=verdicts,
        p99_latency_us=None,
        p99_latency_us_llm=None,
    )


def _passing_report(n_fixtures: int) -> AccuracyReport:
    return _report(*(_verdict(f"QR-{i:03d}", "pass") for i in range(n_fixtures)))


# --- conditional Clopper-Pearson reference bound (F18) -----------------------


@pytest.mark.parametrize(("n", "want"), [(35, 0.0820), (6, 0.3930), (151, 0.0196)])
def test_cp_reference_bound_matches_plan_values(n: int, want: float) -> None:
    assert cp_reference_bound(n) == pytest.approx(1 - 0.05 ** (1 / n))
    assert cp_reference_bound(n) == pytest.approx(want, abs=5e-5)


def test_cp_bound_is_reported_when_every_fixture_is_stable() -> None:
    report = build_model_report(_MODEL, [_passing_report(35)] * 5, {})

    assert report.cp_reference_bound == pytest.approx(1 - 0.05 ** (1 / 35))


def test_cp_bound_is_absent_when_any_fixture_fails() -> None:
    reports = [_report(_verdict("QR-001", "pass"), _verdict("QR-002", "mismatch_query_response"))]

    assert build_model_report(_MODEL, reports, {}).cp_reference_bound is None


def test_cp_bound_is_absent_for_zero_fixtures() -> None:
    reports = [
        _report(_verdict("SC-001", "pass", category="rule_coverage", routing_path="deterministic"))
    ]

    report = build_model_report(_MODEL, reports, {})

    assert report.fixture_count == 0
    assert report.cp_reference_bound is None


# --- scoping -----------------------------------------------------------------


def test_report_is_scoped_to_llm_fixtures_minus_skiplist() -> None:
    reports = [
        _report(
            _verdict("QR-001", "pass"),
            _verdict("LR-001", "pass", category="llm_review"),
            _verdict("QR-009", "error"),
            _verdict(
                "SC-001", "mismatch_state", category="rule_coverage", routing_path="deterministic"
            ),
        )
    ]

    report = build_model_report(_MODEL, reports, {"QR-009": "https://example/issue"})

    assert report.fixture_count == 2
    assert report.stable_count == 2
    assert report.failing_fixtures == ()


# --- failure classes ---------------------------------------------------------


def test_failure_classes_are_counted_per_failing_step_across_sweeps() -> None:
    reports = [
        _report(
            _verdict("QR-001", "invalid_json"),
            _verdict("QR-002", "mismatch_query_response", ids_match=True),
            _verdict("QR-003", "mismatch_query_response", ids_match=False),
            _verdict("QR-004", "mismatch_disposition", category="llm_review"),
            _verdict("QR-005", "llm_unavailable", refusal_reason="STAGE_PRE_LLM_UNAVAILABLE"),
            _verdict("QR-006", "hallucinated_rule", category="hallucination"),
            _verdict("QR-007", "error"),
            _verdict("QR-008", "pass"),
        ),
        _report(
            _verdict("QR-001", "empty_response"),
            _verdict("QR-002", "pass"),
            _verdict("QR-003", "mismatch_query_response", ids_match=False),
            _verdict("QR-004", "pass", category="llm_review"),
            _verdict("QR-005", "pass"),
            _verdict("QR-006", "pass", category="hallucination"),
            _verdict("QR-007", "pass"),
            _verdict("QR-008", "pass"),
        ),
    ]

    report = build_model_report(_MODEL, reports, {})

    assert report.failure_classes == {
        "format": 2,
        "semantic_ids_right": 1,
        "semantic_ids_wrong": 2,
        "semantic_no_id_check": 2,
        "refused": 1,
        "error": 1,
        "other": 0,
    }
    by_id = {f.scenario_id: f for f in report.failing_fixtures}
    assert set(by_id) == {f"QR-00{i}" for i in range(1, 8)}
    assert (by_id["QR-003"].passes, by_id["QR-003"].sweeps) == (0, 2)
    assert by_id["QR-003"].classes == ("semantic_ids_wrong",)
    assert by_id["QR-001"].classes == ("format",)
    assert report.refused_llm_unavailable == 1
    assert report.stable_count == 1
    assert report.pass_n == pytest.approx(1 / 8)


def test_a_fixture_failing_in_two_ways_lists_both_classes_once() -> None:
    reports = [
        _report(_verdict("QR-001", "invalid_json")),
        _report(_verdict("QR-001", "mismatch_query_response", ids_match=False)),
        _report(_verdict("QR-001", "invalid_json")),
    ]

    (failing,) = build_model_report(_MODEL, reports, {}).failing_fixtures

    assert failing.classes == ("format", "semantic_ids_wrong")


def test_corpus_mismatch_between_sweeps_raises() -> None:
    reports = [_report(_verdict("QR-001", "pass")), _report(_verdict("QR-002", "pass"))]

    with pytest.raises(ValueError, match="Corpus stability"):
        build_model_report(_MODEL, reports, {})


# --- latency and provenance --------------------------------------------------


def test_p99_pools_llm_path_latency_over_all_sweeps() -> None:
    reports = [
        _report(_verdict("QR-001", "pass", latency_us=100)),
        _report(_verdict("QR-001", "pass", latency_us=9_000)),
        _report(_verdict("QR-001", "pass", latency_us=500, routing_path="deterministic")),
    ]

    assert build_model_report(_MODEL, reports, {}).p99_latency_us == 9_000


def test_p99_is_none_without_llm_path_samples() -> None:
    reports = [_report(_verdict("QR-001", "pass", latency_us=None))]

    assert build_model_report(_MODEL, reports, {}).p99_latency_us is None


def test_engine_versions_and_grammar_values_are_distinct_and_sorted() -> None:
    reports = [
        _report(_verdict("QR-001", "pass", engine_version="0.6.4", grammar_enforced=True)),
        _report(_verdict("QR-001", "pass", engine_version="0.3.12", grammar_enforced=None)),
        _report(_verdict("QR-001", "pass", engine_version="0.6.4", grammar_enforced=True)),
        _report(_verdict("QR-001", "pass", engine_version=None, grammar_enforced=None)),
    ]

    report = build_model_report(_MODEL, reports, {})

    assert report.engine_versions == ("0.3.12", "0.6.4")
    assert report.grammar_enforced == (None, True)


def test_profile_versions_come_from_the_traced_steps_not_the_registry() -> None:
    reports = [
        _report(_verdict("QR-001", "pass", profile_version=2)),
        _report(_verdict("QR-001", "pass", profile_version=1)),
        _report(_verdict("QR-001", "pass", profile_version=None)),
        _report(_verdict("QR-001", "pass", profile_version=2)),
        # An untraced step knows no engine, so its profile version is not counted.
        _report(_verdict("QR-001", "pass", engine_version=None, profile_version=9)),
    ]

    # "Qwen3.5-35B-A3B-4bit" is profiled today at v1; the traces still decide.
    report = build_model_report("Qwen3.5-35B-A3B-4bit", reports, {})

    assert report.profile_versions == (None, 1, 2)


# --- driven from the vendored gemma captures ---------------------------------


def test_report_from_vendored_gemma_captures(monkeypatch: pytest.MonkeyPatch) -> None:
    reports = [replay_gemma_capture(monkeypatch) for _ in range(3)]

    report = build_model_report("gemma-4-26B-A4B-it-MLX-4bit", reports, {})

    assert report.model_id == "gemma-4-26B-A4B-it-MLX-4bit"
    assert report.n_sweeps == 3
    assert report.fixture_count == 2
    assert report.stable_count == 1
    assert report.pass_n == 0.5
    assert report.cp_reference_bound is None
    assert report.failure_classes == {
        "format": 0,
        "semantic_ids_right": 0,
        "semantic_ids_wrong": 0,
        "semantic_no_id_check": 3,
        "refused": 0,
        "error": 0,
        "other": 0,
    }
    (failing,) = report.failing_fixtures
    assert (failing.scenario_id, failing.passes, failing.sweeps) == ("QR-023", 0, 3)
    # The capture's empty order_list is now refused, so ids_match is unset.
    assert failing.classes == ("semantic_no_id_check",)
    llm_latencies = [
        sv.latency_us
        for r in reports
        for v in r.scenario_verdicts
        for sv in v.step_verdicts
        if sv.latency_us is not None
    ]
    assert report.p99_latency_us == max(llm_latencies)
    assert report.engine_versions == ("0.6.4",)
    assert report.grammar_enforced == (True,)
    assert report.refused_llm_unavailable == 0


def test_stable_capture_reports_the_cp_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    reports = [replay_gemma_capture(monkeypatch, {"QR-001"}) for _ in range(2)]

    report = build_model_report("gemma", reports, {})

    assert (report.stable_count, report.fixture_count) == (1, 1)
    assert report.cp_reference_bound == pytest.approx(0.95)


# --- formatting --------------------------------------------------------------


def _model_report() -> ModelReport:
    return build_model_report(_MODEL, [_passing_report(35)] * 5, {})


def test_format_of_a_clean_run_labels_the_cp_value_as_conditional() -> None:
    text = format_model_report(_model_report())

    assert "model-x" in text
    assert "pass^5: 35/35" in text
    assert "conditional reference bound" in text
    assert "8.20%" in text
    assert "engine version: 0.6.4" in text
    assert "grammar_enforced: True" in text
    assert "refused_llm_unavailable: 0" in text
    assert "Failing fixtures" not in text


def test_format_flags_an_unprofiled_model() -> None:
    report = dataclasses.replace(_model_report(), profile_versions=(None,))

    text = format_model_report(report)

    assert (
        "profile: none (no profile version recorded: an unprofiled oMLX model ran with"
        " defaults, or the backend has no profiles)"
    ) in text


def test_format_says_when_the_model_is_profiled() -> None:
    text = format_model_report(_model_report())

    assert "profile: v1\n" in text
    assert "unprofiled" not in text


def test_format_lists_mixed_profile_versions_and_flags_the_unprofiled_one() -> None:
    report = dataclasses.replace(_model_report(), profile_versions=(None, 1, 2))

    text = format_model_report(report)

    assert "profile: none, v1, v2 (no profile version recorded:" in text


def test_format_without_traced_steps_says_unknown_profile() -> None:
    report = dataclasses.replace(_model_report(), profile_versions=())

    text = format_model_report(report)

    assert "profile: unknown\n" in text
    assert "unprofiled" not in text


def test_format_without_traced_steps_says_unknown_provenance() -> None:
    report = dataclasses.replace(_model_report(), engine_versions=(), grammar_enforced=())

    text = format_model_report(report)

    assert "engine version: unknown" in text
    assert "grammar_enforced: unknown" in text


def test_format_of_a_failing_run_omits_the_bound_and_lists_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports = [replay_gemma_capture(monkeypatch) for _ in range(2)]

    text = format_model_report(build_model_report("gemma", reports, {}))

    assert "n/a" in text
    assert "QR-023: 0/2 semantic_no_id_check" in text
    assert "semantic_no_id_check=2" in text
    assert "8.20%" not in text


# --- refusal detection (real replay, both LLM fixture kinds) ------------------


def test_refused_llm_unavailable_is_counted_for_query_and_llm_review_fixtures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import MagicMock

    from samantha_server import config
    from samantha_server.errors import LLMInferenceError
    from samantha_server.scenarios.replay import replay
    from tests.scenarios.capture_replay import SCENARIOS_DIR

    monkeypatch.setattr(config, "SAMANTHA_LLM_OUTPUT_MODE", "json")
    client = MagicMock()
    client.model_id = "stub-model"
    error = LLMInferenceError(model_id="stub-model", cause="down")
    client.complete.side_effect = error
    client.complete_json.side_effect = error

    report = replay(
        SCENARIOS_DIR, _llm_client_override=client, include_scenario_ids={"QR-001", "LR-002"}
    )
    model_report = build_model_report("stub", [report], {})

    assert model_report.refused_llm_unavailable == 2
    assert model_report.failure_classes["refused"] == 2
    assert model_report.stable_count == 0


# --- main(): opt-in print and the refusal gate --------------------------------


def _run_main(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    reports: Sequence[AccuracyReport | Exception],
    *extra_args: str,
) -> tuple[int, str, str]:
    """Run replay.main() with replay() answering from *reports*, one per call."""
    from unittest.mock import patch

    import samantha_server.scenarios.replay as replay_module

    # A list side_effect returns each item in turn and raises any exception item.
    with patch.object(replay_module, "replay", side_effect=list(reports)):
        code = replay_module.main([str(tmp_path), "--no-warm-up", *extra_args])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_main_prints_the_model_report_per_model(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    reports = [replay_gemma_capture(monkeypatch) for _ in range(2)]

    code, out, _ = _run_main(tmp_path, capsys, reports, "--models=gemma-x", "--n-sweeps=2")

    assert code == 1
    assert "Model report: gemma-x (N=2)" in out
    assert "QR-023: 0/2 semantic_no_id_check" in out


def test_main_fails_on_any_refused_llm_unavailable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Accuracy fields say 100%, so only the refusal gate can fail this run.
    reports = [
        _report(_verdict("QR-001", "llm_unavailable", refusal_reason="STAGE_PRE_LLM_UNAVAILABLE"))
    ]

    code, out, err = _run_main(tmp_path, capsys, reports, "--models=m1")

    assert code == 1
    assert "refused_llm_unavailable: 1" in out
    assert "FAIL: 1 refused_llm_unavailable" in err


def test_main_passes_a_clean_llm_run_and_prints_the_bound(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = _run_main(tmp_path, capsys, [_passing_report(3)], "--models=m1")

    assert code == 0
    assert "conditional reference bound" in out
    assert "refused_llm_unavailable" not in err


def test_main_prints_no_model_report_for_a_deterministic_only_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    reports = [
        _report(_verdict("SC-001", "pass", category="rule_coverage", routing_path="deterministic"))
    ]

    code, out, _ = _run_main(tmp_path, capsys, reports)

    assert code == 0
    assert "Model report" not in out


def test_main_warns_and_fails_when_sweeps_cover_different_fixtures(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    reports = [_report(_verdict("QR-001", "pass")), _report(_verdict("QR-002", "pass"))]

    code, out, err = _run_main(tmp_path, capsys, reports, "--n-sweeps=2")

    assert code == 1
    assert "Model report: " not in out
    assert "N-sweep aggregation failed" in err


# --- review fixes -------------------------------------------------------------


def _refusing_client() -> Any:
    from unittest.mock import MagicMock

    from samantha_server.errors import LLMInferenceError

    client = MagicMock()
    client.model_id = "stub-model"
    error = LLMInferenceError(model_id="stub-model", cause="down")
    client.complete.side_effect = error
    client.complete_json.side_effect = error
    return client


def test_scope_follows_routing_not_category() -> None:
    reports = [
        _report(
            # Outside the LLM categories, yet it reaches the LLM.
            _verdict("LR-X", "pass", category="rule_coverage"),
            # In an LLM-path category, yet it never calls the LLM.
            _verdict("SC-100", "pass", category="hallucination", routing_path="deterministic"),
        )
    ]

    report = build_model_report(_MODEL, reports, {})

    assert report.fixture_count == 1


def test_real_corpus_scope_is_the_fixtures_that_call_the_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from samantha_server import config
    from samantha_server.scenarios.loader import load_scenarios
    from samantha_server.scenarios.replay import replay
    from tests.scenarios.capture_replay import SCENARIOS_DIR

    monkeypatch.setattr(config, "SAMANTHA_LLM_OUTPUT_MODE", "json")
    report = replay(SCENARIOS_DIR, _llm_client_override=_refusing_client())

    # The fixtures that call the LLM today are exactly the query and
    # llm_review ones; derive the count rather than pinning the corpus size.
    expected = sum(
        1 for s in load_scenarios(SCENARIOS_DIR) if s.category in {"query", "llm_review"}
    )

    model_report = build_model_report("stub", [report], {})

    assert model_report.fixture_count == expected
    assert model_report.refused_llm_unavailable >= expected


def test_refusal_is_counted_from_the_decision_not_the_graded_status() -> None:
    reports = [
        _report(
            _verdict(
                "QR-001",
                "mismatch_state",
                refusal_reason="STAGE_PRE_LLM_UNAVAILABLE",
            )
        )
    ]

    report = build_model_report(_MODEL, reports, {})

    assert report.refused_llm_unavailable == 1
    assert report.failure_classes["refused"] == 1
    assert report.failure_classes["other"] == 0


def test_main_exits_1_when_an_llm_review_fixture_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from samantha_server import config
    from samantha_server.scenarios.replay import replay
    from tests.scenarios.capture_replay import SCENARIOS_DIR

    monkeypatch.setattr(config, "SAMANTHA_LLM_OUTPUT_MODE", "json")
    report = replay(
        SCENARIOS_DIR, _llm_client_override=_refusing_client(), include_scenario_ids={"LR-002"}
    )
    # Accuracy gates are not under test here; isolate the refusal gate.
    report = dataclasses.replace(report, included_accuracy=1.0)

    code, _, err = _run_main(tmp_path, capsys, [report], "--models=m1")

    assert code == 1
    assert "refused_llm_unavailable" in err


def test_provenance_comes_only_from_steps_that_carried_an_llm_trace() -> None:
    reports = [
        _report(
            _verdict("QR-001", "pass", engine_version="0.6.4", grammar_enforced=True),
            _verdict(
                "QR-002",
                "pass",
                routing_path="deterministic",
                engine_version=None,
                grammar_enforced=None,
            ),
            _verdict("QR-003", "llm_unavailable", engine_version=None, grammar_enforced=None),
        )
    ]

    report = build_model_report(_MODEL, reports, {})

    assert report.grammar_enforced == (True,)
    assert report.engine_versions == ("0.6.4",)


# --- LLM-routed step errors (M1) ----------------------------------------------


def test_llm_routed_error_step_is_its_own_class_and_is_counted() -> None:
    reports = [_report(_verdict("QR-001", "error"), _verdict("QR-002", "pass"))]

    report = build_model_report(_MODEL, reports, {})

    assert report.failure_classes["error"] == 1
    assert report.failure_classes["other"] == 0
    assert report.llm_step_errors == 1


def test_format_lists_the_error_class_and_count() -> None:
    reports = [_report(_verdict("QR-001", "error"))]

    text = format_model_report(build_model_report(_MODEL, reports, {}))

    assert "error=1" in text
    assert "llm_step_errors: 1" in text


def test_main_fails_on_an_llm_routed_step_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Accuracy fields say 100%, so only the error gate can fail this run.
    reports = [_report(_verdict("QR-001", "error"))]

    code, _, err = _run_main(tmp_path, capsys, reports, "--models=m1")

    assert code == 1
    assert "FAIL: 1 LLM-routed step error(s)" in err


# --- incomplete runs (M3) -----------------------------------------------------


def test_incomplete_run_has_no_cp_bound_and_says_so() -> None:
    report = build_model_report(_MODEL, [_passing_report(5)], {}, requested_sweeps=2)

    assert report.cp_reference_bound is None
    text = format_model_report(report)
    assert "WARNING: only 1/2 sweeps completed" in text
    assert "incomplete run" in text
    assert "conditional reference bound" not in text


def test_main_flags_a_skipped_sweep_in_the_model_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    reports = [_passing_report(5), RuntimeError("boom")]

    code, out, _ = _run_main(tmp_path, capsys, reports, "--models=m1", "--n-sweeps=2")

    assert code == 1
    assert "Model report: m1 (N=1)" in out
    assert "WARNING: only 1/2 sweeps completed" in out
    assert "conditional reference bound" not in out


def test_truncated_refusal_is_a_format_failure() -> None:
    """Replay grades a truncated response invalid_json, so it stays ``format``."""
    reports = [_report(_verdict("QR-001", "invalid_json", refusal_reason="STAGE_PRE_TRUNCATED"))]

    report = build_model_report(_MODEL, reports, {})

    assert report.failure_classes["format"] == 1
    assert report.failure_classes["other"] == 0


def test_truncated_refusal_graded_structurally_is_still_a_format_failure() -> None:
    reports = [_report(_verdict("QR-001", "mismatch_state", refusal_reason="STAGE_PRE_TRUNCATED"))]

    report = build_model_report(_MODEL, reports, {})

    assert report.failure_classes["format"] == 1
    assert report.failure_classes["other"] == 0


def test_unenforced_grammar_refusal_is_a_backend_fault_not_a_semantic_failure() -> None:
    reports = [
        _report(
            _verdict(
                "QR-001", "mismatch_query_response", refusal_reason="STAGE_PRE_GRAMMAR_UNENFORCED"
            )
        )
    ]

    report = build_model_report(_MODEL, reports, {})

    assert report.failure_classes["refused"] == 1
    assert report.failure_classes["semantic_no_id_check"] == 0


def test_unparseable_refusal_graded_structurally_is_still_a_format_failure() -> None:
    reports = [
        _report(_verdict("QR-001", "mismatch_state", refusal_reason="STAGE_PRE_UNPARSEABLE"))
    ]

    report = build_model_report(_MODEL, reports, {})

    assert report.failure_classes["format"] == 1
    assert report.failure_classes["other"] == 0


# --- mechanical query variants ---------------------------------------


def _with_variants(report: AccuracyReport, *variants: ScenarioVerdict) -> AccuracyReport:
    return dataclasses.replace(report, variant_verdicts=variants)


def _variant_sweeps() -> list[AccuracyReport]:
    """Two sweeps over two fixtures and their two variants; one variant fails once, unsafely."""
    fixtures = _passing_report(2)
    first = _with_variants(
        fixtures,
        _verdict("QR-000~renamed-ids", "pass"),
        _verdict("QR-001~distractor", "mismatch_query_response", ids_match=False),
    )
    second = _with_variants(
        fixtures,
        _verdict("QR-000~renamed-ids", "pass"),
        _verdict(
            "QR-001~distractor",
            "mismatch_query_response",
            ids_match=False,
            unsafe_error=True,
        ),
    )
    return [first, second]


def test_variant_fields_count_runs_passes_and_unsafe_errors() -> None:
    report = build_model_report(_MODEL, _variant_sweeps(), {})

    assert (report.variant_runs, report.variant_passes, report.unsafe_errors) == (4, 2, 1)
    (failing,) = report.failing_variants
    assert failing == FailingFixture("QR-001~distractor", 0, 2, ("semantic_ids_wrong",))


def test_variants_never_change_the_fixture_numbers() -> None:
    with_variants = build_model_report(_MODEL, _variant_sweeps(), {})
    without = build_model_report(_MODEL, [_passing_report(2)] * 2, {})

    assert (with_variants.fixture_count, with_variants.stable_count) == (2, 2)
    assert with_variants.failure_classes == without.failure_classes
    assert with_variants.failing_fixtures == () == without.failing_fixtures
    assert with_variants.p99_latency_us == without.p99_latency_us


def test_unsafe_errors_are_counted_on_variants_only() -> None:
    fixture = _verdict("QR-001", "mismatch_query_response", unsafe_error=True)

    report = build_model_report(_MODEL, [_report(fixture)], {})

    assert report.unsafe_errors == 0


def test_no_variants_means_zero_variant_fields() -> None:
    report = build_model_report(_MODEL, [_passing_report(2)], {})

    assert (report.variant_runs, report.variant_passes, report.unsafe_errors) == (0, 0, 0)
    assert report.failing_variants == ()


def test_format_prints_variant_lines_after_the_fixture_block_and_a_failing_variants_list() -> None:
    text = format_model_report(build_model_report(_MODEL, _variant_sweeps(), {}))

    lines = text.splitlines()
    # The CP bound and failure classes describe the fixtures, so they stay beside pass^N.
    pass_n = lines.index("pass^2: 2/2 (100.0%)")
    assert lines[pass_n + 1].startswith("CP conditional reference bound")
    assert lines[pass_n + 2].startswith("Failure classes: ")
    assert lines[pass_n + 3 : pass_n + 5] == [
        "Variants: 2/4 runs passed (50.0%)",
        "Unsafe errors (Q5: P5.A + P5.B): 1 in 4 variant runs",
    ]
    assert (
        lines[lines.index("Failing variants:") + 1] == "  QR-001~distractor: 0/2 semantic_ids_wrong"
    )
    assert "Failing fixtures" not in text


def test_format_is_unchanged_without_variants() -> None:
    text = format_model_report(_model_report())

    assert "Variants" not in text
    assert "Unsafe errors" not in text
    assert "Failing variants" not in text


def test_variant_step_errors_and_unavailable_refusals_count_toward_the_run_gates() -> None:
    """An unavailable model must not read as a wrong answer on a variant either."""
    reports = [
        _with_variants(
            _passing_report(1),
            _verdict("QR-000~renamed-ids", "error"),
            _verdict(
                "QR-000~distractor",
                "llm_unavailable",
                refusal_reason="STAGE_PRE_LLM_UNAVAILABLE",
            ),
        )
    ]

    report = build_model_report(_MODEL, reports, {})

    assert (report.llm_step_errors, report.refused_llm_unavailable) == (1, 1)


def test_variant_sets_that_differ_between_sweeps_raise() -> None:
    first, second = _variant_sweeps()
    second = dataclasses.replace(second, variant_verdicts=second.variant_verdicts[:1])

    with pytest.raises(ValueError, match="Corpus stability"):
        build_model_report(_MODEL, [first, second], {})


def test_variants_of_the_vendored_gemma_captures(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each variant replays its source's recorded answer unchanged (ids are not rewritten).

    - QR-001~distractor passes: the recorded answer (ORD-101, ORD-103, ORD-105) is still
      right, because the added order is non-matching.
    - QR-001~renamed-ids fails: the recorded answer still names the old ids, which are
      not in the renamed request. The handler refuses it (STAGE_PRE_UNKNOWN_ORDER),
      so it is not an unsafe error (a refusal tells the clinician no answer was given).
      A refusal has no ids to check, so it is classed semantic_no_id_check (the default
      _failure_class path), as the QR-023 refusals are.
    - QR-023~renamed-ids and QR-023~distractor fail as QR-023 does: the recorded answer
      is an empty order_list, which the handler refuses (STAGE_PRE_EMPTY_ANSWER). A
      refusal tells the clinician no answer was given, so it is not an unsafe error.
    - The authored paraphrases replay the same record: QR-001~paraphrase passes
      and QR-023~paraphrase is refused as QR-023 is.
    """
    report = replay_gemma_capture(monkeypatch, variants=True)

    steps = {v.scenario_id: v.step_verdicts[0] for v in report.variant_verdicts}
    assert {k: (s.status, s.unsafe_error) for k, s in steps.items()} == {
        "QR-001~renamed-ids": ("mismatch_query_response", False),
        "QR-001~distractor": ("pass", False),
        "QR-023~renamed-ids": ("mismatch_query_response", False),
        "QR-023~distractor": ("mismatch_query_response", False),
        "QR-001~paraphrase": ("pass", False),
        "QR-023~paraphrase": ("mismatch_query_response", False),
    }
    assert steps["QR-001~renamed-ids"].refusal_reason == "STAGE_PRE_UNKNOWN_ORDER"
    assert steps["QR-023~renamed-ids"].refusal_reason == "STAGE_PRE_EMPTY_ANSWER"
    assert steps["QR-023~distractor"].refusal_reason == "STAGE_PRE_EMPTY_ANSWER"
    assert steps["QR-023~paraphrase"].refusal_reason == "STAGE_PRE_EMPTY_ANSWER"

    lines = format_model_report(build_model_report("gemma", [report], {})).splitlines()

    assert lines[lines.index("Variants: 2/6 runs passed (33.3%)") + 1] == (
        "Unsafe errors (Q5: P5.A + P5.B): 0 in 6 variant runs"
    )
    assert lines[lines.index("Failing variants:") :][:5] == [
        "Failing variants:",
        "  QR-001~renamed-ids: 0/1 semantic_no_id_check",
        "  QR-023~distractor: 0/1 semantic_no_id_check",
        "  QR-023~paraphrase: 0/1 semantic_no_id_check",
        "  QR-023~renamed-ids: 0/1 semantic_no_id_check",
    ]


def test_main_warns_when_variants_yield_no_variant_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = _run_main(tmp_path, capsys, [_passing_report(3)], "--models=m1", "--variants")

    assert code == 0
    assert "WARNING: --variants produced no variant runs for model m1" in err


def test_main_warns_about_no_variant_runs_even_when_the_model_has_no_llm_fixtures(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    reports = [
        _report(_verdict("SC-001", "pass", category="rule_coverage", routing_path="deterministic"))
    ]

    code, out, err = _run_main(tmp_path, capsys, reports, "--models=m1", "--variants")

    assert code == 0
    assert "Model report" not in out
    assert "WARNING: --variants produced no variant runs for model m1" in err


def test_main_does_not_warn_about_variants_when_they_ran(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    reports = [_with_variants(_passing_report(1), _verdict("QR-000~renamed-ids", "pass"))]

    _, _, err = _run_main(tmp_path, capsys, reports, "--models=m1", "--variants")

    assert "produced no variant runs" not in err


def test_main_warns_and_fails_when_sweeps_cover_different_variants(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first, second = _variant_sweeps()
    second = dataclasses.replace(second, variant_verdicts=second.variant_verdicts[:1])

    code, out, err = _run_main(
        tmp_path, capsys, [first, second], "--models=m1", "--n-sweeps=2", "--variants"
    )

    assert code == 1
    assert "Model report: " not in out
    assert "WARNING: model report skipped for model m1: " in err
    assert "Corpus stability" in err
