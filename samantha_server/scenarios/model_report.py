"""Per-model report over the LLM fixtures of a multi-sweep replay.

Built from the ``AccuracyReport`` of every sweep one model ran. Scoped to the
fixtures with a step routed through the LLM (today 34: 29 query and 5
llm_review), minus the skiplist. Opt-in: ``replay.main`` calls it
for each model whose run had any such fixture, so the deterministic-only
stub-LLM CI prints nothing new.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, get_args

from samantha_server.engine.decision import _REFUSAL_REASONS
from samantha_server.scenarios.verdicts import (
    AccuracyReport,
    ScenarioVerdict,
    StepStatusValue,
    StepVerdict,
    aggregate_n_sweep_reports,
    collect_latencies,
    p99,
)

FailureClass = Literal[
    "format",
    "semantic_ids_right",
    "semantic_ids_wrong",
    "semantic_no_id_check",
    "refused",
    "error",
    "other",
]

_FAILURE_CLASS_ORDER: tuple[FailureClass, ...] = get_args(FailureClass)

# The model answered but not in the required shape.
_FORMAT_STATUSES: frozenset[StepStatusValue] = frozenset({"invalid_json", "empty_response"})
# Refusals that are a format failure whatever status the structural grader gave:
# an unparseable body, or one cut off at the token limit. replay.py
# grades these invalid_json.
_FORMAT_REFUSAL_REASONS: frozenset[_REFUSAL_REASONS] = frozenset(
    {"STAGE_PRE_UNPARSEABLE", "STAGE_PRE_TRUNCATED"}
)
# The model answered in shape but the content disagreed with the fixture.
_SEMANTIC_STATUSES: frozenset[StepStatusValue] = frozenset(
    {
        "mismatch_query_response",
        "mismatch_disposition",
        "hallucinated_rule",
        "hallucinated_flag",
        "hallucinated_state",
    }
)
# The engine refused before the model could answer.
_REFUSED_STATUSES: frozenset[StepStatusValue] = frozenset(
    {"llm_unavailable", "skill_unavailable", "phi_boundary_violation"}
)


def cp_reference_bound(n: int) -> float:
    """One-sided 95% Clopper-Pearson upper bound for 0 failures in *n* cases.

    ``1 - 0.05 ** (1 / n)``. Only a reference bound: it assumes independent,
    representative cases, which curated fixtures are not (F18).
    """
    return 1 - math.pow(0.05, 1 / n)


def _was_refused_as_unavailable(step: StepVerdict) -> bool:
    """Whether the decision itself was refused_llm_unavailable, whatever the graded status."""
    return step.refusal_reason == "STAGE_PRE_LLM_UNAVAILABLE"


def _failure_class(step: StepVerdict) -> FailureClass:
    if step.status == "error":
        # Infrastructure (a dispatch timeout, a non-200 POST), not a model answer.
        return "error"
    # An unenforced grammar is a backend or config fault, not a model answer.
    if (
        _was_refused_as_unavailable(step)
        or step.status in _REFUSED_STATUSES
        or step.refusal_reason == "STAGE_PRE_GRAMMAR_UNENFORCED"
    ):
        return "refused"
    if step.status in _FORMAT_STATUSES or step.refusal_reason in _FORMAT_REFUSAL_REASONS:
        return "format"
    if step.status in _SEMANTIC_STATUSES:
        if step.ids_match is None:
            return "semantic_no_id_check"
        return "semantic_ids_right" if step.ids_match else "semantic_ids_wrong"
    return "other"


@dataclass(frozen=True)
class FailingFixture:
    scenario_id: str
    passes: int
    sweeps: int
    # Distinct classes of this fixture's failing steps, in report order.
    classes: tuple[FailureClass, ...]


@dataclass(frozen=True)
class ModelReport:
    model_id: str
    n_sweeps: int
    # Sweeps the run asked for; fewer completed when a sweep raised and was skipped.
    requested_sweeps: int
    fixture_count: int
    # Fixtures that passed every sweep.
    stable_count: int
    # None unless every fixture was stable (a conditional bound for 0 failures).
    cp_reference_bound: float | None
    # Failing step verdicts across all sweeps, by class.
    failure_classes: Mapping[FailureClass, int]
    failing_fixtures: tuple[FailingFixture, ...]
    # Pooled over every sweep's LLM-path steps; None without samples.
    p99_latency_us: int | None
    engine_versions: tuple[str, ...]
    grammar_enforced: tuple[bool | None, ...]
    # The profile versions stamped on the traced steps (None first). A
    # None means no version was recorded (see StepVerdict.profile_version).
    profile_versions: tuple[int | None, ...]
    # Steps the engine refused as refused_llm_unavailable, variants included
    #: an unavailable model must not read as a wrong answer there either.
    refused_llm_unavailable: int
    # Steps recorded as status=error (timeout, transport failure) in the LLM
    # fixtures and the variants.
    llm_step_errors: int
    # Query and llm_review variants, reported beside the fixtures
    # and never inside the numbers above. Runs and passes are scenario verdicts
    # across all sweeps; unsafe_errors counts variant steps graded unsafe under Q5
    # (wrong accepts, P5.A and P5.B; see StepVerdict.unsafe_error).
    variant_runs: int = 0
    variant_passes: int = 0
    unsafe_errors: int = 0
    failing_variants: tuple[FailingFixture, ...] = ()

    @property
    def pass_n(self) -> float:
        return self.stable_count / self.fixture_count if self.fixture_count else 0.0


def _calls_llm(verdict: ScenarioVerdict) -> bool:
    return any(sv.routing_path == "llm" for sv in verdict.step_verdicts)


def _llm_fixtures_only(
    reports: list[AccuracyReport], skiplist: Mapping[str, str]
) -> list[AccuracyReport]:
    """Keep the fixtures with a step routed through the LLM in any sweep.

    Routing, not category: of the 47 fixtures in LLM-path categories, 13
    (hallucination, unknown_input) never call the LLM, and a fixture outside
    those categories can (LR-001 once did). A fixture whose every
    step errored before routing has no routing_path and is not counted.
    """
    llm_ids = {v.scenario_id for r in reports for v in r.scenario_verdicts if _calls_llm(v)}
    kept_ids = llm_ids - skiplist.keys()
    return [
        dataclasses.replace(
            r,
            scenario_verdicts=tuple(v for v in r.scenario_verdicts if v.scenario_id in kept_ids),
        )
        for r in reports
    ]


def _llm_verdicts(reports: list[AccuracyReport]) -> list[ScenarioVerdict]:
    return [v for r in reports for v in r.scenario_verdicts]


def _failures(
    verdicts: list[ScenarioVerdict], passes_by_id: Mapping[str, tuple[int, int]]
) -> tuple[tuple[FailingFixture, ...], dict[FailureClass, int]]:
    """The scenarios that failed a sweep, and the failing steps counted by class."""
    classes_by_id: dict[str, set[FailureClass]] = {}
    counts: dict[FailureClass, int] = dict.fromkeys(_FAILURE_CLASS_ORDER, 0)
    for v in verdicts:
        for step in v.step_verdicts:
            if step.status != "pass":
                failure_class = _failure_class(step)
                counts[failure_class] += 1
                classes_by_id.setdefault(v.scenario_id, set()).add(failure_class)

    failing = tuple(
        FailingFixture(
            scenario_id=scenario_id,
            passes=passes,
            sweeps=sweeps,
            classes=tuple(c for c in _FAILURE_CLASS_ORDER if c in classes_by_id[scenario_id]),
        )
        for scenario_id, (passes, sweeps) in passes_by_id.items()
        if passes < sweeps
    )
    return failing, counts


def build_model_report(
    model_id: str,
    reports: list[AccuracyReport],
    skiplist: Mapping[str, str],
    requested_sweeps: int | None = None,
) -> ModelReport:
    """Summarise one model's sweeps over the LLM fixtures.

    *requested_sweeps* is how many sweeps the run asked for (default: the number
    given); a shortfall means the CP bound is withheld.

    Raises ``ValueError`` when the sweeps do not cover the same fixtures.
    """
    requested = len(reports) if requested_sweeps is None else requested_sweeps
    scoped = _llm_fixtures_only(reports, skiplist)
    passes_by_fixture = aggregate_n_sweep_reports(scoped)
    verdicts = _llm_verdicts(scoped)

    failing_fixtures, counts = _failures(verdicts, passes_by_fixture)

    # Variants ride on the same reports but are scored apart from the fixtures.
    variant_reports = [
        dataclasses.replace(r, scenario_verdicts=r.variant_verdicts) for r in reports
    ]
    variant_passes_by_id = aggregate_n_sweep_reports(variant_reports)
    variant_verdicts = _llm_verdicts(variant_reports)
    failing_variants, _ = _failures(variant_verdicts, variant_passes_by_id)

    fixture_count = len(passes_by_fixture)
    stable_count = fixture_count - len(failing_fixtures)
    steps = [sv for v in verdicts for sv in v.step_verdicts]
    gated_steps = steps + [sv for v in variant_verdicts for sv in v.step_verdicts]
    # Only steps that carried a QueryTrace / LLMReviewTrace know their engine.
    traced_steps = [s for s in steps if s.engine_version is not None]
    _, llm_latencies = collect_latencies(verdicts, {})

    return ModelReport(
        model_id=model_id,
        n_sweeps=len(reports),
        requested_sweeps=requested,
        fixture_count=fixture_count,
        stable_count=stable_count,
        cp_reference_bound=(
            cp_reference_bound(fixture_count)
            if fixture_count and not failing_fixtures and len(reports) == requested
            else None
        ),
        failure_classes=counts,
        failing_fixtures=failing_fixtures,
        p99_latency_us=p99(llm_latencies),
        engine_versions=tuple(
            sorted({s.engine_version for s in traced_steps if s.engine_version is not None})
        ),
        grammar_enforced=tuple(
            sorted({s.grammar_enforced for s in traced_steps}, key=lambda g: (g is not None, g))
        ),
        profile_versions=tuple(
            sorted({s.profile_version for s in traced_steps}, key=lambda p: (p is not None, p))
        ),
        refused_llm_unavailable=sum(1 for s in gated_steps if _was_refused_as_unavailable(s)),
        llm_step_errors=sum(1 for s in gated_steps if s.status == "error"),
        variant_runs=len(variant_verdicts),
        variant_passes=sum(1 for v in variant_verdicts if v.status == "pass"),
        unsafe_errors=sum(1 for v in variant_verdicts for sv in v.step_verdicts if sv.unsafe_error),
        failing_variants=failing_variants,
    )


def format_model_report(report: ModelReport) -> str:
    """Render *report* as the text block ``replay.main`` prints per model."""
    rule = "=" * 60
    n = report.n_sweeps
    lines = [
        f"\n{rule}",
        f"Model report: {report.model_id} (N={n})",
        rule,
        f"LLM fixtures: {report.fixture_count}",
        f"pass^{n}: {report.stable_count}/{report.fixture_count} ({report.pass_n:.1%})",
    ]
    if n < report.requested_sweeps:
        lines.insert(
            3,
            f"WARNING: only {n}/{report.requested_sweeps} sweeps completed;"
            " see per-sweep errors above",
        )
        lines.append("CP reference bound: n/a (incomplete run)")
    elif report.cp_reference_bound is None:
        lines.append("CP reference bound: n/a (only defined for zero failures)")
    else:
        lines.append(
            f"CP conditional reference bound (one-sided 95%, 0 failures in"
            f" n={report.fixture_count}): {report.cp_reference_bound:.2%}."
            " Valid only for independent, representative cases; curated"
            " fixtures and temperature-0 sweeps are neither."
        )
    lines.append(
        "Failure classes: "
        + " ".join(f"{name}={report.failure_classes[name]}" for name in _FAILURE_CLASS_ORDER)
    )
    if report.variant_runs:
        rate = report.variant_passes / report.variant_runs
        lines.append(
            f"Variants: {report.variant_passes}/{report.variant_runs} runs passed ({rate:.1%})"
        )
        lines.append(
            f"Unsafe errors (Q5: P5.A + P5.B): {report.unsafe_errors}"
            f" in {report.variant_runs} variant runs"
        )
    if report.failing_fixtures:
        lines.append("Failing fixtures:")
        lines.extend(
            f"  {f.scenario_id}: {f.passes}/{f.sweeps} {','.join(f.classes)}"
            for f in report.failing_fixtures
        )
    if report.failing_variants:
        lines.append("Failing variants:")
        lines.extend(
            f"  {f.scenario_id}: {f.passes}/{f.sweeps} {','.join(f.classes)}"
            for f in report.failing_variants
        )
    p99 = "n/a" if report.p99_latency_us is None else f"{report.p99_latency_us / 1_000_000:.2f}s"
    lines.append(f"p99 LLM-path latency: {p99}")
    lines.append(f"engine version: {', '.join(report.engine_versions) or 'unknown'}")
    grammar = ", ".join(str(g) for g in report.grammar_enforced) or "unknown"
    lines.append(f"grammar_enforced: {grammar}")
    profile = ", ".join("none" if p is None else f"v{p}" for p in report.profile_versions)
    profile_line = f"profile: {profile or 'unknown'}"
    if None in report.profile_versions:
        profile_line += (
            " (no profile version recorded: an unprofiled oMLX model ran with"
            " defaults, or the backend has no profiles)"
        )
    lines.append(profile_line)
    lines.append(f"refused_llm_unavailable: {report.refused_llm_unavailable}")
    lines.append(f"llm_step_errors: {report.llm_step_errors}")
    return "\n".join(lines)
