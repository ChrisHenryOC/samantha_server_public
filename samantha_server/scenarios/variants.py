"""Mechanical query variants, generated in code at replay time.

A variant transforms the operative input of one query fixture (the
``events[].event_data`` the loader hands to the handler, not the descriptive
top-level copies the loader ignores), so the exact messages sent to the model
change while the routing path and the expected answer stay valid. Variants name
their source fixture in ``variant_of`` and never count as fixtures: replay
reports them beside the fixture totals, not inside them.

No LLM imports. Deterministic path only. ``llm_review`` fixtures have no safe
mechanical transform, so only ``query`` fixtures are varied in code.

Authored paraphrases are the one variant kind that is data, not code:
``tests/fixtures/variants/query_paraphrases.json`` holds one reworded query per
query fixture, and ``paraphrase_variants`` checks each against the fixture it
names before building the variant.

So are the authored ``llm_review`` perturbations:
``tests/fixtures/variants/llm_review_perturbations.json`` holds two clinically
equivalent perturbations of each ``llm_review`` fixture's order, each changing
only fields that reach the review prompt and each checked against the fixture
it names before the variant is built.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Protocol

from samantha_server.scenarios.loader import Scenario, ScenarioStep

VARIANT_SEPARATOR = "~"

_RENAMED_SUFFIX = "renamed-ids"
_DISTRACTOR_SUFFIX = "distractor"
_PARAPHRASE_SUFFIX = "paraphrase"
_TERMINAL_STATE = "ORDER_COMPLETE"
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

# The Order fields that reach the review prompt's <safe_context>: phi._ORDER_PASS_THROUGH
# less order_id, which a perturbation must not touch. patient_name and patient_sex are
# stripped before the prompt is built, so changing them would not change it. A test
# pins this set to phi.py.
OPERATIVE_FIELDS = frozenset(
    {
        "specimen_type",
        "anatomic_site",
        "fixative",
        "fixation_time_hours",
        "ordered_tests",
        "priority",
        "billing_info_present",
        "age",
    }
)


def _step_orders(step: ScenarioStep) -> list[dict[str, Any]]:
    orders: list[dict[str, Any]] = step.event_data.get("orders") or []
    return orders


def rename_map(scenario: Scenario) -> dict[str, str]:
    """Map every order id in the scenario's event data to a fresh id.

    New ids are fixed-width and assigned in the lexical order of the originals,
    so anything that breaks ties by order id (``priority_sorted``) ranks the
    renamed orders exactly as it ranked the originals.
    """
    originals = sorted({o["order_id"] for step in scenario.steps for o in _step_orders(step)})
    return {original: f"LAB-{7001 + i:04d}" for i, original in enumerate(originals)}


def _map_strings(value: Any, transform: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return transform(value)
    if isinstance(value, dict):
        return {k: _map_strings(v, transform) for k, v in value.items()}
    if isinstance(value, list):
        return [_map_strings(v, transform) for v in value]
    return value


def _whole_id_replacer(mapping: dict[str, str]) -> Callable[[str], str]:
    """Replace whole ids only: ORD-90 must not match inside ORD-901."""
    if not mapping:
        return lambda text: text
    alternatives = "|".join(re.escape(i) for i in sorted(mapping, key=len, reverse=True))
    pattern = re.compile(rf"(?<![\w-])(?:{alternatives})(?![\w-])")
    return lambda text: pattern.sub(lambda m: mapping[m.group(0)], text)


def renamed_ids_variant(scenario: Scenario) -> Scenario:
    """Rename every order id, in the event data and in the expected answer alike."""
    rename = _whole_id_replacer(rename_map(scenario))

    def renamed_step(step: ScenarioStep) -> ScenarioStep:
        event_data = {
            key: value if key == "scenario_id" else _map_strings(value, rename)
            for key, value in step.event_data.items()
        }
        return dataclasses.replace(step, event_data=event_data)

    return dataclasses.replace(
        scenario,
        scenario_id=f"{scenario.scenario_id}{VARIANT_SEPARATOR}{_RENAMED_SUFFIX}",
        variant_of=scenario.scenario_id,
        steps=tuple(renamed_step(step) for step in scenario.steps),
        raw_expected_output=_map_strings(scenario.raw_expected_output, rename),
    )


def _named_in(order_id: str, text: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(order_id)}(?![\w-])", text) is not None


def _distractor_for(scenario: Scenario, step: ScenarioStep) -> dict[str, Any]:
    """Clone the first order (by id) that is not expected, in an expected state, or named.

    An uncertain or no_orders answer expects no ids, but its query can still name
    the order it asks about (QR-029), so a named order is never cloned either.
    When no order qualifies, fall back to a terminal order.
    """
    orders = _step_orders(step)
    query = step.event_data.get("query") or ""
    expected_ids = scenario.expected_query_content or frozenset()
    expected_states = {o["current_state"] for o in orders if o["order_id"] in expected_ids}
    candidates = sorted(
        (
            o
            for o in orders
            if o["order_id"] not in expected_ids
            and o["current_state"] not in expected_states
            and not _named_in(o["order_id"], query)
        ),
        key=lambda o: o["order_id"],
    )
    if candidates:
        clone = copy.deepcopy(candidates[0])
    elif _TERMINAL_STATE not in expected_states:
        # Nothing to clone as is (QR-029's one order is the one it names): add a
        # copy of the first order moved to the terminal state, so it is a distinct
        # order the question excludes.
        clone = {
            **copy.deepcopy(min(orders, key=lambda o: o["order_id"])),
            "current_state": _TERMINAL_STATE,
        }
    else:
        raise ValueError(
            f"{scenario.scenario_id}: no order to clone as a distractor (every order is"
            " expected, shares a state with an expected order, or is named in the query)"
        )
    clone["order_id"] = f"{clone['order_id']}-2"
    if clone["order_id"] in {o["order_id"] for o in orders}:
        raise ValueError(
            f"{scenario.scenario_id}: distractor id {clone['order_id']} already exists"
        )
    return clone


def distractor_variant(scenario: Scenario) -> Scenario:
    """Add one order the question excludes; the expected answer is unchanged."""

    def with_distractor(step: ScenarioStep) -> ScenarioStep:
        orders = [*_step_orders(step), _distractor_for(scenario, step)]
        return dataclasses.replace(step, event_data={**step.event_data, "orders": orders})

    return dataclasses.replace(
        scenario,
        scenario_id=f"{scenario.scenario_id}{VARIANT_SEPARATOR}{_DISTRACTOR_SUFFIX}",
        variant_of=scenario.scenario_id,
        steps=tuple(with_distractor(step) for step in scenario.steps),
    )


def query_variants(scenarios: Iterable[Scenario]) -> list[Scenario]:
    """Both variants of every query fixture; nothing for other categories or for variants."""
    return [
        variant
        for scenario in scenarios
        if scenario.category == "query" and scenario.variant_of is None
        for variant in (renamed_ids_variant(scenario), distractor_variant(scenario))
    ]


@dataclasses.dataclass(frozen=True)
class Paraphrase:
    """One authored rewording of a query fixture's question."""

    variant_of: str
    source_query: str
    query: str


_PARAPHRASE_KEYS = frozenset({"variant_of", "source_query", "query"})


def _parse_paraphrase(index: int, raw: Any) -> Paraphrase:
    where = f"paraphrase entry {index}"
    if not isinstance(raw, dict):
        raise ValueError(f"{where}: expected an object, got {type(raw).__name__}")
    if set(raw) != _PARAPHRASE_KEYS:
        raise ValueError(
            f"{where}: keys must be exactly {sorted(_PARAPHRASE_KEYS)}, got {sorted(raw)}"
        )
    for key in sorted(_PARAPHRASE_KEYS):
        if not isinstance(raw[key], str) or not raw[key]:
            raise ValueError(f"{where}: {key!r} must be a non-empty string")
    if raw["query"] == raw["source_query"]:
        raise ValueError(
            f"{where} ({raw['variant_of']}): query must differ from source_query,"
            " or the prompt does not change"
        )
    return Paraphrase(raw["variant_of"], raw["source_query"], raw["query"])


def load_paraphrases(path: Path) -> list[Paraphrase]:
    """Read and validate the authored paraphrase file; one entry per fixture at most."""
    raw = json.loads(path.read_text())
    if not isinstance(raw, list):
        raise ValueError(f"{path}: expected a list of paraphrase entries")
    entries = [_parse_paraphrase(i, item) for i, item in enumerate(raw)]
    seen: set[str] = set()
    for entry in entries:
        if entry.variant_of in seen:
            raise ValueError(f"{entry.variant_of} is paraphrased twice in {path}")
        seen.add(entry.variant_of)
    return entries


class _AuthoredVariant(Protocol):
    @property
    def variant_of(self) -> str: ...


def check_variant_sources(entries: Iterable[_AuthoredVariant], corpus_ids: Iterable[str]) -> None:
    """Raise on an authored entry whose source fixture is no longer in the corpus at all.

    ``paraphrase_variants`` and ``perturbation_variants`` skip a source that is
    merely filtered out of the run; this check tells that apart from one that was
    deleted or renamed.
    """
    known = set(corpus_ids)
    for entry in entries:
        if entry.variant_of not in known:
            raise ValueError(
                f"{entry.variant_of}: has an authored variant but is not in the corpus;"
                " remove or re-point the entry"
            )


def paraphrase_variant(scenario: Scenario, query: str) -> Scenario:
    """Reword the question in every step; orders and the expected answer are unchanged."""

    def reworded_step(step: ScenarioStep) -> ScenarioStep:
        return dataclasses.replace(step, event_data={**step.event_data, "query": query})

    return dataclasses.replace(
        scenario,
        scenario_id=f"{scenario.scenario_id}{VARIANT_SEPARATOR}{_PARAPHRASE_SUFFIX}",
        variant_of=scenario.scenario_id,
        steps=tuple(reworded_step(step) for step in scenario.steps),
    )


def paraphrase_variants(
    scenarios: Iterable[Scenario], paraphrases: Iterable[Paraphrase]
) -> list[Scenario]:
    """A paraphrase variant for each entry whose source is among *scenarios*.

    An entry whose source is not replayed (filtered out, skiplisted) is skipped.
    One whose source has changed since it was authored raises, so a reworded
    fixture cannot silently leave a paraphrase of a question nobody asks.
    """
    sources = {s.scenario_id: s for s in scenarios if s.variant_of is None}
    variants: list[Scenario] = []
    for entry in paraphrases:
        source = sources.get(entry.variant_of)
        if source is None:
            continue
        if source.category != "query":
            raise ValueError(f"{entry.variant_of}: paraphrases apply to query fixtures only")
        if any(step.event_data.get("query") != entry.source_query for step in source.steps):
            raise ValueError(
                f"{entry.variant_of}: the fixture's query drifted from the paraphrase's"
                " source_query; re-author the paraphrase"
            )
        variants.append(paraphrase_variant(source, entry.query))
    return variants


_DISPOSITIONS = frozenset({"accepted", "rejected", "escalated"})


@dataclasses.dataclass(frozen=True)
class Perturbation:
    """One authored, clinically equivalent perturbation of an llm_review fixture.

    ``source_order`` pins every operative field the fixture's first step holds and
    ``expected_disposition`` its final answer, so a fixture that changes after the
    perturbation was judged equivalent is caught as drift. ``changes`` maps a field
    to its new value.
    """

    variant_of: str
    name: str
    rationale: str
    source_order: dict[str, Any]
    expected_disposition: str
    changes: dict[str, Any]


_PERTURBATION_KEYS = frozenset(
    {"variant_of", "name", "rationale", "source_order", "expected_disposition", "changes"}
)


def _same_type(before: Any, after: Any) -> bool:
    """JSON-type equality: bool is not int, int is not float, a list holds strings."""
    if isinstance(before, list) and isinstance(after, list):
        return all(isinstance(v, str) for v in [*before, *after])
    return type(before) is type(after)


def _strict(value: Any) -> str:
    """A canonical form under which True != 1 and 24.0 != 24."""
    return json.dumps(value, sort_keys=True)


def _parse_change(where: str, source_order: dict[str, Any], field: str, after: Any) -> None:
    if field not in OPERATIVE_FIELDS:
        raise ValueError(
            f"{where}: {field!r} does not reach the review prompt; "
            f"changes may only name {sorted(OPERATIVE_FIELDS)}"
        )
    if field not in source_order:
        raise ValueError(f"{where}: {field!r} is changed but absent from source_order")
    before = source_order[field]
    if _strict(after) == _strict(before):
        raise ValueError(f"{where}: change to {field!r}: the new value must differ from the old")
    if not _same_type(before, after):
        raise ValueError(f"{where}: change to {field!r} must keep the type of {before!r}")


def _parse_perturbation(index: int, raw: Any) -> Perturbation:
    where = f"perturbation entry {index}"
    if not isinstance(raw, dict):
        raise ValueError(f"{where}: expected an object, got {type(raw).__name__}")
    if set(raw) != _PERTURBATION_KEYS:
        raise ValueError(
            f"{where}: keys must be exactly {sorted(_PERTURBATION_KEYS)}, got {sorted(raw)}"
        )
    for key in ("variant_of", "name", "rationale"):
        if not isinstance(raw[key], str) or not raw[key]:
            raise ValueError(f"{where}: {key!r} must be a non-empty string")
    if not _SLUG.fullmatch(raw["name"]):
        raise ValueError(f"{where}: name {raw['name']!r} must be a lowercase kebab slug")
    where = f"{where} ({raw['variant_of']} {raw['name']})"
    source_order = raw["source_order"]
    if not isinstance(source_order, dict) or not source_order:
        raise ValueError(f"{where}: 'source_order' must be a non-empty object")
    if not set(source_order) <= OPERATIVE_FIELDS:
        raise ValueError(
            f"{where}: source_order may only hold {sorted(OPERATIVE_FIELDS)}, "
            f"got {sorted(set(source_order) - OPERATIVE_FIELDS)}"
        )
    if raw["expected_disposition"] not in _DISPOSITIONS:
        raise ValueError(f"{where}: expected_disposition must be one of {sorted(_DISPOSITIONS)}")
    changes = raw["changes"]
    if not isinstance(changes, dict) or not changes:
        raise ValueError(f"{where}: 'changes' must be a non-empty object")
    for field, after in changes.items():
        _parse_change(where, source_order, field, after)
    return Perturbation(
        raw["variant_of"],
        raw["name"],
        raw["rationale"],
        source_order,
        raw["expected_disposition"],
        changes,
    )


def load_perturbations(path: Path) -> list[Perturbation]:
    """Read and validate the authored perturbation file; (fixture, name) pairs are unique."""
    raw = json.loads(path.read_text())
    if not isinstance(raw, list):
        raise ValueError(f"{path}: expected a list of perturbation entries")
    entries = [_parse_perturbation(i, item) for i, item in enumerate(raw)]
    seen: set[tuple[str, str]] = set()
    for entry in entries:
        key = (entry.variant_of, entry.name)
        if key in seen:
            raise ValueError(f"{entry.variant_of} {entry.name} is perturbed twice in {path}")
        seen.add(key)
    return entries


def perturbation_variant(scenario: Scenario, perturbation: Perturbation) -> Scenario:
    """Apply the changes to the order_received step; later steps carry no order data."""
    first, *later = scenario.steps
    event_data = {**first.event_data, **copy.deepcopy(perturbation.changes)}
    return dataclasses.replace(
        scenario,
        scenario_id=f"{scenario.scenario_id}{VARIANT_SEPARATOR}{perturbation.name}",
        variant_of=scenario.scenario_id,
        steps=(dataclasses.replace(first, event_data=event_data), *later),
    )


def perturbation_variants(
    scenarios: Iterable[Scenario], perturbations: Iterable[Perturbation]
) -> list[Scenario]:
    """A perturbation variant for each entry whose source is among *scenarios*.

    An entry whose source is not replayed is skipped. One whose source order or
    disposition has changed since it was authored raises, as ``paraphrase_variants``
    does.
    """
    sources = {s.scenario_id: s for s in scenarios if s.variant_of is None}
    variants: list[Scenario] = []
    for entry in perturbations:
        source = sources.get(entry.variant_of)
        if source is None:
            continue
        if source.category != "llm_review":
            raise ValueError(f"{entry.variant_of}: perturbations apply to llm_review fixtures only")
        event_data = source.steps[0].event_data
        current = {k: event_data[k] for k in OPERATIVE_FIELDS if k in event_data}
        if _strict(current) != _strict(entry.source_order):
            raise ValueError(
                f"{entry.variant_of}: the fixture's order drifted from the {entry.name!r}"
                " perturbation's source_order; re-author the perturbation"
            )
        if source.steps[-1].llm_disposition != entry.expected_disposition:
            raise ValueError(
                f"{entry.variant_of}: the fixture's disposition drifted from the {entry.name!r}"
                " perturbation's expected_disposition; re-author the perturbation"
            )
        variants.append(perturbation_variant(source, entry))
    return variants
