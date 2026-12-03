"""Replay verdict types and sweep statistics (split out of replay.py).

A leaf module: the per-step / per-scenario / per-sweep result types, and the
pure functions that summarise them (latency percentile, N-sweep aggregation).
``replay.py`` produces these; ``model_report.py`` consumes them. Neither needs
the other, and nothing here touches the engine or the LLM.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ExpectedOutput:
    next_state: str
    applied_rules: tuple[str, ...]
    flags: tuple[str, ...]


@dataclass(frozen=True)
class PredictedOutput:
    next_state: str
    applied_rules: tuple[str, ...]
    flags: tuple[str, ...]


# Extracted shared alias prevents drift between
# StepVerdict.status and _status_for_step's return-type annotation (both
# previously inlined the same Literal block).
StepStatusValue = Literal[
    "pass",
    "mismatch_state",
    "mismatch_rules",
    "mismatch_flags",
    "mismatch_routing_path",
    "dispatch_empty",
    "error",
    # Content-gate statuses
    "mismatch_query_response",
    "mismatch_disposition",
    "invalid_json",
    "empty_response",
    "hallucinated_rule",
    "hallucinated_flag",
    "hallucinated_state",
    # LLM-unavailable refusal on a content-annotated step
    "llm_unavailable",
    # SKILL_UNAVAILABLE / PHI_BOUNDARY refusals on a content-annotated step
    "skill_unavailable",
    "phi_boundary_violation",
]


@dataclass(frozen=True)
class StepVerdict:
    scenario_id: str
    step_index: int
    status: StepStatusValue
    expected: ExpectedOutput
    predicted: PredictedOutput
    # perf_counter_ns delta in microseconds; None on error steps where no decision was produced.
    # Note: a real measurement may also truncate to 0 on hosts where rule evaluation completes
    # in under 1 µs (the // 1_000 conversion in evaluator.py); use ``is None`` to test for
    # the no-measurement sentinel rather than ``== 0``.
    latency_us: int | None = None
    # The routing path actually taken for this step. Set to "deterministic" when evaluate()
    # was used, "llm" when dispatch_event() was used, and None when the step errored before
    # routing was determined. None steps are excluded from both p99 latency buckets.
    # Bucket membership is path-keyed, not category-keyed.
    routing_path: Literal["deterministic", "llm"] | None = None
    # Human-readable hint at what content disagreed when a content-gate
    # status fires. None on structural mismatches and on passing steps.
    content_diagnostic: str | None = None
    # Structured fields for the multi-model report. ids_match is True
    # when the parsed order-ID set equals the fixture's expected set, False when
    # it differs, None when the step has no ID check (no expected IDs, or no
    # parsed IDs). engine_version / grammar_enforced are copied from the step's
    # QueryTrace / LLMReviewTrace; None on steps with no such trace.
    # profile_version is copied the same way, so a report names the
    # profile the traces ran under, not whatever the registry holds today. None
    # means no version was recorded: an unprofiled oMLX model, or a backend
    # without profiles (MLXClient, stubs).
    ids_match: bool | None = None
    engine_version: str | None = None
    grammar_enforced: bool | None = None
    profile_version: int | None = None
    # The decision's RefusalTrace.refusal_reason, whatever status replay
    # graded the step as (a refusal can surface as mismatch_state, or pass, when
    # the fixture carries no content annotation). None when the decision had none.
    refusal_reason: str | None = None
    # Q5 = P5.A + P5.B (the preregistered evaluation oracle):
    # a silently wrong answer. Either an llm_review step the model accepted where
    # the fixture expects a reject or an escalate (wrong accept), or a query
    # answer, not a refusal or an uncertain, that leaves out an expected ID on an
    # order_list or prioritized_list fixture (P5.A), or names an ID outside the
    # expected set on QR-023 or its variants (P5.B). The model report counts it on
    # variants only.
    unsafe_error: bool = False


@dataclass(frozen=True)
class ScenarioVerdict:
    scenario_id: str
    category: str
    status: Literal["pass", "fail"]
    step_verdicts: tuple[StepVerdict, ...]


@dataclass(frozen=True)
class AccuracyReport:
    included_accuracy: float
    overall_accuracy: float
    included_total: int
    overall_total: int
    included_pass: int
    overall_pass: int
    scenario_verdicts: tuple[ScenarioVerdict, ...]
    # 99th-percentile per-decision latency in microseconds across deterministic-category,
    # non-skiplisted scenarios. None when the bucket has no latency samples (so a `<`
    # comparison can't be silently satisfied by a zero default). Pins Phase 1 plan
    # § 5 / Step 15 — the acceptance gate enforces this against a 10ms ceiling.
    p99_latency_us: int | None
    # 99th-percentile per-decision latency in microseconds across LLM-path-category,
    # non-skiplisted scenarios. None when the LLM bucket has no latency samples.
    # Sourced separately from `p99_latency_us` per the do-not-merge invariant:
    # the deterministic anchor stays clean as the engine-perf canary while this field
    # captures the LLM-path budget (35 s p99 target at production-tier model).
    # Bucket membership is routing_path-keyed (not category-keyed).
    p99_latency_us_llm: int | None
    # Per-bucket sample counts (non-skiplisted, non-error step verdicts). These are
    # the *exact* populations that fed the corresponding p99 fields above; consumers
    # should compare against ``_P99_SAMPLE_FLOOR`` / ``_P99_LLM_SAMPLE_FLOOR`` rather
    # than re-walking ``scenario_verdicts`` (re-walking risks drifting from the
    # skiplist filter applied here).
    deterministic_latency_step_count: int = 0
    llm_latency_step_count: int = 0
    # Verdicts of the mechanical query variants (empty unless replay ran
    # with ``variants=True``). Reported beside the fixtures, never inside them:
    # no total, accuracy ratio, or latency bucket above includes these.
    variant_verdicts: tuple[ScenarioVerdict, ...] = ()


def collect_latencies(
    verdicts: list[ScenarioVerdict],
    skiplist: Mapping[str, str],
) -> tuple[list[int], list[int]]:
    """Return (deterministic_latencies, llm_latencies) sampled from verdicts.

    Latency bucket membership is conditioned on the routing path *actually taken*
    (StepVerdict.routing_path), not on scenario category. This ensures that:
    - Steps that errored before dispatch (routing_path=None) don't count.
    - Deterministic fallback timings never populate the LLM bucket.
    - Category-keying is replaced by routing_path-keying.

    Skiplisted scenarios and error steps (latency_us is None) are excluded.
    """
    det_latencies: list[int] = []
    llm_latencies: list[int] = []
    for v in verdicts:
        if v.scenario_id in skiplist:
            continue
        for sv in v.step_verdicts:
            if sv.latency_us is None:
                continue
            if sv.routing_path == "deterministic":
                det_latencies.append(sv.latency_us)
            elif sv.routing_path == "llm":
                llm_latencies.append(sv.latency_us)
            # routing_path=None (error before dispatch) → excluded from both buckets
    return det_latencies, llm_latencies


def p99(samples: list[int]) -> int | None:
    """Inclusive nearest-rank 99th percentile.

    Returns ``None`` for an empty input (so the gate can't be silently
    satisfied by a zero default). For non-empty input, returns
    ``sorted(samples)[max(0, round(0.99 * (n-1)))]`` — the value at the 99th
    percentile rank.
    """
    if not samples:
        return None
    sorted_samples = sorted(samples)
    return sorted_samples[max(0, round(0.99 * (len(sorted_samples) - 1)))]


def aggregate_n_sweep_reports(
    reports: list[AccuracyReport],
) -> dict[str, tuple[int, int]]:
    """Aggregate per-fixture pass/total counts across N AccuracyReport sweeps.

    Args:
        reports: One AccuracyReport per sweep. The scenario-id set must be
            identical across all reports (corpus stability). Raises
            ValueError when sets differ.

    Returns:
        Mapping of scenario_id -> (passes, total_sweeps).
    """
    if not reports:
        return {}

    # Validate corpus stability: all reports must cover the same scenario ids.
    reference_ids = {v.scenario_id for v in reports[0].scenario_verdicts}
    for i, report in enumerate(reports[1:], start=1):
        current_ids = {v.scenario_id for v in report.scenario_verdicts}
        if current_ids != reference_ids:
            raise ValueError(
                f"Corpus stability mismatch between sweep 0 and sweep {i}: "
                f"scenario sets differ. "
                f"Added: {current_ids - reference_ids!r}, "
                f"Removed: {reference_ids - current_ids!r}"
            )

    totals: dict[str, int] = {sid: 0 for sid in reference_ids}
    passes: dict[str, int] = {sid: 0 for sid in reference_ids}

    for report in reports:
        for verdict in report.scenario_verdicts:
            totals[verdict.scenario_id] += 1
            if verdict.status == "pass":
                passes[verdict.scenario_id] += 1

    return {sid: (passes[sid], totals[sid]) for sid in sorted(reference_ids)}
