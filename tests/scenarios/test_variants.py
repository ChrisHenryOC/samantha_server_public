"""Mechanical query variants are built from the real query fixtures."""

from __future__ import annotations

import copy
import dataclasses
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from samantha_server.scenarios.loader import Scenario, ScenarioStep, load_scenarios
from samantha_server.scenarios.variants import (
    VARIANT_SEPARATOR,
    Paraphrase,
    Perturbation,
    check_variant_sources,
    distractor_variant,
    load_paraphrases,
    load_perturbations,
    paraphrase_variant,
    paraphrase_variants,
    perturbation_variant,
    perturbation_variants,
    query_variants,
    rename_map,
    renamed_ids_variant,
)

_CORPUS = Path(__file__).resolve().parents[1] / "fixtures" / "scenarios"
_PARAPHRASES = (
    Path(__file__).resolve().parents[1] / "fixtures" / "variants" / "query_paraphrases.json"
)


@pytest.fixture(scope="module")
def corpus() -> dict[str, Scenario]:
    return {s.scenario_id: s for s in load_scenarios(_CORPUS)}


def _orders(scenario: Scenario) -> list[dict[str, Any]]:
    return [o for step in scenario.steps for o in step.event_data["orders"]]


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list | tuple):
        for v in value:
            yield from _strings(v)


def _synthetic(
    orders: list[dict[str, Any]], query: str, expected_ids: list[str], scenario_id: str = "QR-X"
) -> Scenario:
    step = ScenarioStep(
        step_index=1,
        event_type="clinical_query",
        event_data={"query": query, "orders": orders, "scenario_id": scenario_id},
        expected_next_state="ACCESSIONING",
        expected_applied_rules=(),
        expected_flags=(),
    )
    return Scenario(
        scenario_id=scenario_id,
        category="query",
        description="",
        steps=(step,),
        raw_expected_output={"answer_type": "order_list", "order_ids": expected_ids},
    )


def _order(order_id: str, state: str) -> dict[str, Any]:
    return {"order_id": order_id, "current_state": state, "created_at": "2025-01-01T00:00:00Z"}


def test_renamed_variant_names_its_source_and_has_its_own_id(corpus: dict[str, Scenario]) -> None:
    source = corpus["QR-001"]

    variant = renamed_ids_variant(source)

    assert variant.variant_of == "QR-001"
    assert variant.scenario_id == f"QR-001{VARIANT_SEPARATOR}renamed-ids"
    assert source.variant_of is None


def test_rename_leaves_no_original_id_in_the_operative_input(corpus: dict[str, Scenario]) -> None:
    source = corpus["QR-009"]
    originals = {o["order_id"] for o in _orders(source)}

    variant = renamed_ids_variant(source)

    text = "\n".join(_strings([s.event_data for s in variant.steps]))
    assert not any(original in text for original in originals)
    assert variant.steps[0].event_data["scenario_id"] == "QR-009"


def test_rename_follows_the_subject_id_into_the_query_and_the_expected_answer(
    corpus: dict[str, Scenario],
) -> None:
    source = corpus["QR-009"]
    new_id = rename_map(source)["ORD-901"]

    variant = renamed_ids_variant(source)

    assert variant.steps[0].event_data["query"] == f"What's the next step for order {new_id}?"
    assert variant.raw_expected_output is not None
    assert variant.raw_expected_output["order_ids"] == [new_id]
    assert new_id in variant.raw_expected_output["reasoning"]
    assert variant.raw_expected_output["answer_type"] == "order_status"


@pytest.mark.parametrize("scenario_id", ["QR-020", "QR-021", "QR-022"])
def test_rename_keeps_the_ranked_answer_in_place_and_lexical_order(
    corpus: dict[str, Scenario], scenario_id: str
) -> None:
    source = corpus[scenario_id]
    mapping = rename_map(source)
    assert source.raw_expected_output is not None

    variant = renamed_ids_variant(source)

    assert variant.raw_expected_output is not None
    assert variant.raw_expected_output["order_ids"] == [
        mapping[i] for i in source.raw_expected_output["order_ids"]
    ]
    originals = sorted(mapping)
    assert [mapping[i] for i in originals] == sorted(mapping.values())
    assert set(mapping) == {o["order_id"] for o in _orders(source)}
    assert len(set(mapping.values())) == len(mapping)


def test_rename_replaces_whole_ids_only() -> None:
    source = _synthetic(
        [_order("ORD-90", "ACCEPTED"), _order("ORD-901", "HE_QC")],
        "Is ORD-90 ahead of ORD-901?",
        ["ORD-90"],
    )
    mapping = rename_map(source)

    variant = renamed_ids_variant(source)

    assert variant.steps[0].event_data["query"] == (
        f"Is {mapping['ORD-90']} ahead of {mapping['ORD-901']}?"
    )
    assert [o["order_id"] for o in _orders(variant)] == [mapping["ORD-90"], mapping["ORD-901"]]


def test_rename_does_not_mutate_the_source(corpus: dict[str, Scenario]) -> None:
    source = corpus["QR-009"]
    before = json.dumps(_orders(source)) + source.steps[0].event_data["query"]

    renamed_ids_variant(source)

    assert json.dumps(_orders(source)) + source.steps[0].event_data["query"] == before


def test_distractor_adds_one_non_matching_order_and_keeps_the_answer(
    corpus: dict[str, Scenario],
) -> None:
    source = corpus["QR-001"]
    assert source.raw_expected_output is not None
    expected_ids = set(source.raw_expected_output["order_ids"])
    expected_states = {o["current_state"] for o in _orders(source) if o["order_id"] in expected_ids}

    variant = distractor_variant(source)

    added = _orders(variant)[len(_orders(source)) :]
    assert len(_orders(variant)) == len(_orders(source)) + 1
    assert variant.variant_of == "QR-001"
    assert variant.scenario_id == f"QR-001{VARIANT_SEPARATOR}distractor"
    assert added[0]["order_id"] not in {o["order_id"] for o in _orders(source)}
    assert added[0]["order_id"] not in expected_ids
    assert added[0]["current_state"] not in expected_states
    assert variant.raw_expected_output == source.raw_expected_output
    assert variant.prompt_timestamp == source.prompt_timestamp


def test_distractor_clones_the_first_candidate_by_order_id() -> None:
    source = _synthetic(
        [
            _order("ORD-3", "ACCEPTED"),
            _order("ORD-2", "HE_QC"),
            _order("ORD-1", "ACCEPTED"),
            _order("ORD-4", "ORDER_COMPLETE"),
        ],
        "What is ready?",
        ["ORD-1", "ORD-3"],
    )

    added = _orders(distractor_variant(source))[-1]

    assert added == {**_order("ORD-2", "HE_QC"), "order_id": "ORD-2-2"}


def test_distractor_never_clones_an_order_the_question_names() -> None:
    """QR-029 shape: an uncertain answer names no ids, but the query names its subject."""
    source = _synthetic(
        [_order("ORD-1", "ACCEPTED"), _order("ORD-2", "HE_QC")],
        "Is billing complete for ORD-1?",
        [],
    )

    added = _orders(distractor_variant(source))[-1]

    assert added["order_id"] == "ORD-2-2"


def test_distractor_falls_back_to_a_terminal_clone_when_no_order_qualifies() -> None:
    """QR-029 shape: the only order is the one the question names."""
    source = _synthetic([_order("ORD-1", "ACCEPTED")], "Is billing complete for ORD-1?", [])

    added = _orders(distractor_variant(source))[-1]

    assert added == {**_order("ORD-1", "ORDER_COMPLETE"), "order_id": "ORD-1-2"}


def test_distractor_without_a_candidate_raises_naming_the_fixture() -> None:
    # Every order is expected and the terminal state is an expected one, so no fallback.
    source = _synthetic([_order("ORD-1", "ORDER_COMPLETE")], "What is done?", ["ORD-1"], "QR-NONE")

    with pytest.raises(ValueError, match="QR-NONE"):
        distractor_variant(source)


def test_distractor_id_collision_raises() -> None:
    source = _synthetic(
        [_order("ORD-1", "ACCEPTED"), _order("ORD-2", "HE_QC"), _order("ORD-2-2", "HE_QC")],
        "What is ready?",
        ["ORD-1"],
        "QR-DUP",
    )

    with pytest.raises(ValueError, match="QR-DUP"):
        distractor_variant(source)


def test_every_query_fixture_yields_both_variants_and_other_categories_none(
    corpus: dict[str, Scenario],
) -> None:
    variants = query_variants(list(corpus.values()))

    assert len(variants) == 58
    assert {v.variant_of for v in variants} == {
        s.scenario_id for s in corpus.values() if s.category == "query"
    }
    assert not any(v.variant_of and v.variant_of.startswith("LR-") for v in variants)


def test_variants_of_variants_are_not_generated(corpus: dict[str, Scenario]) -> None:
    once = query_variants(list(corpus.values()))

    assert query_variants(once) == []


# --- Authored paraphrases -------------------------------------------


def _write_paraphrases(tmp_path: Path, entries: Any) -> Path:
    path = tmp_path / "query_paraphrases.json"
    path.write_text(json.dumps(entries))
    return path


def _entry(variant_of: str = "QR-001", **overrides: Any) -> dict[str, Any]:
    return {
        "variant_of": variant_of,
        "source_query": "What is ready?",
        "query": "Which cases are ready?",
        **overrides,
    }


def test_the_authored_paraphrase_file_loads_one_entry_per_query_fixture(
    corpus: dict[str, Scenario],
) -> None:
    entries = load_paraphrases(_PARAPHRASES)

    assert len(entries) == 29
    assert {e.variant_of for e in entries} == {
        s.scenario_id for s in corpus.values() if s.category == "query"
    }


def test_a_valid_entry_loads_as_a_paraphrase(tmp_path: Path) -> None:
    path = _write_paraphrases(tmp_path, [_entry()])

    assert load_paraphrases(path) == [
        Paraphrase("QR-001", "What is ready?", "Which cases are ready?")
    ]


@pytest.mark.parametrize(
    "bad",
    [
        {"variant_of": "QR-001", "source_query": "What is ready?"},
        {**_entry(), "extra": "x"},
        _entry(query=""),
        _entry(source_query=7),
        _entry(variant_of=None),
    ],
)
def test_a_malformed_entry_is_rejected_by_name(tmp_path: Path, bad: dict[str, Any]) -> None:
    path = _write_paraphrases(tmp_path, [bad])

    with pytest.raises(ValueError, match=r"entry 0"):
        load_paraphrases(path)


def test_an_entry_that_is_not_an_object_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"entry 0"):
        load_paraphrases(_write_paraphrases(tmp_path, ["QR-001"]))


def test_a_file_that_is_not_a_list_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="list"):
        load_paraphrases(_write_paraphrases(tmp_path, {"QR-001": "x"}))


def test_a_paraphrase_identical_to_its_source_is_rejected(tmp_path: Path) -> None:
    path = _write_paraphrases(tmp_path, [_entry(query="What is ready?")])

    with pytest.raises(ValueError, match="QR-001.*must differ"):
        load_paraphrases(path)


def test_a_fixture_paraphrased_twice_is_rejected(tmp_path: Path) -> None:
    path = _write_paraphrases(tmp_path, [_entry(), _entry(query="Anything ready?")])

    with pytest.raises(ValueError, match="QR-001.*twice"):
        load_paraphrases(path)


def test_paraphrase_variant_replaces_only_the_query(corpus: dict[str, Scenario]) -> None:
    source = corpus["QR-009"]

    variant = paraphrase_variant(source, "Where does ORD-901 go next?")

    assert variant.scenario_id == f"QR-009{VARIANT_SEPARATOR}paraphrase"
    assert variant.variant_of == "QR-009"
    step = variant.steps[0]
    assert step.event_data["query"] == "Where does ORD-901 go next?"
    assert {**step.event_data, "query": source.steps[0].event_data["query"]} == (
        source.steps[0].event_data
    )
    assert variant.raw_expected_output == source.raw_expected_output
    assert variant.expected_query_content == source.expected_query_content
    assert source.variant_of is None


def test_paraphrase_variants_build_one_per_entry_whose_source_is_replayed(
    corpus: dict[str, Scenario],
) -> None:
    entries = load_paraphrases(_PARAPHRASES)
    replayed = [corpus["QR-001"], corpus["QR-009"]]

    variants = paraphrase_variants(replayed, entries)

    assert [v.scenario_id for v in variants] == [
        f"QR-001{VARIANT_SEPARATOR}paraphrase",
        f"QR-009{VARIANT_SEPARATOR}paraphrase",
    ]


def test_paraphrase_variants_skip_entries_whose_source_is_not_replayed(
    corpus: dict[str, Scenario],
) -> None:
    assert paraphrase_variants([], load_paraphrases(_PARAPHRASES)) == []
    assert paraphrase_variants([corpus["QR-001"]], []) == []


def test_paraphrase_variants_reject_a_corpus_that_drifted_from_the_authored_source(
    corpus: dict[str, Scenario],
) -> None:
    drifted = [Paraphrase("QR-001", "A different question?", "Another wording?")]

    with pytest.raises(ValueError, match="QR-001.*drifted"):
        paraphrase_variants([corpus["QR-001"]], drifted)


def test_paraphrase_variants_reject_a_source_that_is_not_a_query_fixture(
    corpus: dict[str, Scenario],
) -> None:
    other = next(s for s in corpus.values() if s.category != "query")
    entry = [Paraphrase(other.scenario_id, "q", "p")]

    with pytest.raises(ValueError, match=f"{other.scenario_id}.*query fixture"):
        paraphrase_variants([other], entry)


def test_paraphrase_variants_ignore_variants_in_the_given_scenarios(
    corpus: dict[str, Scenario],
) -> None:
    entries = load_paraphrases(_PARAPHRASES)
    renamed = renamed_ids_variant(corpus["QR-001"])

    assert paraphrase_variants([renamed], entries) == []


def test_every_authored_paraphrase_keeps_the_order_ids_its_source_names() -> None:
    """A paraphrase that drops or changes an ORD id asks about a different order."""
    for entry in load_paraphrases(_PARAPHRASES):
        assert set(re.findall(r"ORD-\d+", entry.query)) == set(
            re.findall(r"ORD-\d+", entry.source_query)
        ), entry.variant_of


def test_check_variant_sources_accepts_the_authored_file(corpus: dict[str, Scenario]) -> None:
    check_variant_sources(load_paraphrases(_PARAPHRASES), corpus)


def test_check_variant_sources_rejects_an_entry_whose_fixture_left_the_corpus(
    corpus: dict[str, Scenario],
) -> None:
    stale = [Paraphrase("QR-999", "Gone?", "Deleted?")]

    with pytest.raises(ValueError, match="QR-999.*not in the corpus"):
        check_variant_sources(stale, corpus)


# --- Authored llm_review perturbations -------------------------------

_PERTURBATIONS = (
    Path(__file__).resolve().parents[1] / "fixtures" / "variants" / "llm_review_perturbations.json"
)


_LR002_ORDER: dict[str, Any] = {
    "specimen_type": "imprint",
    "anatomic_site": "breast",
    "fixative": "formalin",
    "fixation_time_hours": 24.0,
    "ordered_tests": ["ER"],
    "priority": "routine",
    "billing_info_present": True,
    "age": 60,
}


def _perturbation(**overrides: Any) -> dict[str, Any]:
    return {
        "variant_of": "LR-002",
        "name": "context",
        "rationale": "Imprint stays outside FFPE histology.",
        "source_order": _LR002_ORDER,
        "expected_disposition": "rejected",
        "changes": {"age": 71},
        **overrides,
    }


def _write_perturbations(tmp_path: Path, raw: Any) -> Path:
    path = tmp_path / "perturbations.json"
    path.write_text(json.dumps(raw))
    return path


def test_the_operative_fields_are_exactly_what_reaches_the_review_prompt() -> None:
    from samantha_server.llm.phi import _ORDER_PASS_THROUGH
    from samantha_server.scenarios.variants import OPERATIVE_FIELDS

    assert _ORDER_PASS_THROUGH - {"order_id"} == OPERATIVE_FIELDS


def test_a_valid_entry_loads_with_its_source_and_changes(tmp_path: Path) -> None:
    raw = _perturbation(changes={"age": 71, "ordered_tests": ["ER", "PR"]})

    (entry,) = load_perturbations(_write_perturbations(tmp_path, [raw]))

    assert (entry.variant_of, entry.name) == ("LR-002", "context")
    assert entry.rationale == raw["rationale"]
    assert entry.source_order == _LR002_ORDER
    assert entry.expected_disposition == "rejected"
    assert entry.changes == {"age": 71, "ordered_tests": ["ER", "PR"]}


_NO_ORDER = {k: v for k, v in _perturbation().items() if k != "source_order"}


@pytest.mark.parametrize(
    "bad",
    [
        _NO_ORDER,
        {**_perturbation(), "extra": "x"},
        _perturbation(variant_of=""),
        _perturbation(name=None),
        _perturbation(rationale=7),
        _perturbation(name="Not A Slug"),
        _perturbation(source_order={}),
        _perturbation(source_order=["age"]),
        _perturbation(source_order={**_LR002_ORDER, "patient_name": "x"}),
        _perturbation(expected_disposition="maybe"),
        _perturbation(changes={}),
        _perturbation(changes=["age"]),
        _perturbation(changes={"patient_name": "x"}),
        _perturbation(changes={"order_id": "x"}),
        _perturbation(changes={"age": 60}),
        _perturbation(changes={"age": 71.0}),
        _perturbation(changes={"age": True}),
        _perturbation(changes={"fixation_time_hours": 18}),
        _perturbation(changes={"billing_info_present": 0}),
        _perturbation(changes={"ordered_tests": "ER"}),
        _perturbation(changes={"ordered_tests": ["ER", 1]}),
        _perturbation(changes={"specimen_type": 7}),
    ],
)
def test_a_malformed_perturbation_is_rejected_by_name(tmp_path: Path, bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match=r"perturbation entry 0"):
        load_perturbations(_write_perturbations(tmp_path, [bad]))


def test_a_change_to_a_field_the_source_order_lacks_is_rejected(tmp_path: Path) -> None:
    order = {k: v for k, v in _LR002_ORDER.items() if k != "anatomic_site"}
    raw = _perturbation(source_order=order, changes={"anatomic_site": "chest wall"})

    with pytest.raises(ValueError, match=r"LR-002.*context.*anatomic_site.*source_order"):
        load_perturbations(_write_perturbations(tmp_path, [raw]))


def test_an_unchanged_field_is_rejected_by_fixture_and_field(tmp_path: Path) -> None:
    raw = _perturbation(changes={"age": 60})

    with pytest.raises(ValueError, match=r"LR-002.*context.*age.*must differ"):
        load_perturbations(_write_perturbations(tmp_path, [raw]))


def test_a_perturbation_entry_that_is_not_an_object_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"entry 0"):
        load_perturbations(_write_perturbations(tmp_path, ["LR-002"]))


def test_a_perturbation_file_that_is_not_a_list_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="list"):
        load_perturbations(_write_perturbations(tmp_path, {"LR-002": "x"}))


def test_a_repeated_fixture_and_name_is_rejected(tmp_path: Path) -> None:
    path = _write_perturbations(tmp_path, [_perturbation(), _perturbation()])

    with pytest.raises(ValueError, match="LR-002.*context.*twice"):
        load_perturbations(path)


def test_one_fixture_may_carry_several_differently_named_perturbations(tmp_path: Path) -> None:
    path = _write_perturbations(tmp_path, [_perturbation(), _perturbation(name="other")])

    assert [e.name for e in load_perturbations(path)] == ["context", "other"]


def _lr(corpus: dict[str, Scenario], scenario_id: str = "LR-002") -> Scenario:
    return corpus[scenario_id]


def _perturb(
    variant_of: str = "LR-002",
    source_order: dict[str, Any] | None = None,
    disposition: str = "rejected",
    **changes: Any,
) -> Perturbation:
    return Perturbation(
        variant_of,
        "context",
        "rationale",
        copy.deepcopy(_LR002_ORDER if source_order is None else source_order),
        disposition,
        changes,
    )


def _age_perturbation() -> Perturbation:
    return _perturb(age=71)


def test_perturbation_variant_changes_only_the_first_steps_event_data(
    corpus: dict[str, Scenario],
) -> None:
    source = _lr(corpus)
    before = copy.deepcopy(source)

    variant = perturbation_variant(source, _age_perturbation())

    assert variant.scenario_id == f"LR-002{VARIANT_SEPARATOR}context"
    assert variant.variant_of == "LR-002"
    first, *later = variant.steps
    assert first.event_data == {**source.steps[0].event_data, "age": 71}
    assert [s.event_data for s in later] == [s.event_data for s in source.steps[1:]]
    assert variant.raw_expected_output == source.raw_expected_output
    assert source == before
    assert source.variant_of is None


def test_perturbation_variant_does_not_alias_the_authored_value(
    corpus: dict[str, Scenario],
) -> None:
    entry = _perturb(ordered_tests=["ER", "PR"])

    variant = perturbation_variant(_lr(corpus), entry)
    variant.steps[0].event_data["ordered_tests"].append("HER2")

    assert entry.changes["ordered_tests"] == ["ER", "PR"]


def test_perturbation_variants_build_one_per_entry_whose_source_is_replayed(
    corpus: dict[str, Scenario],
) -> None:
    entries = load_perturbations(_PERTURBATIONS)
    replayed = [corpus["LR-002"], corpus["LR-003"]]

    variants = perturbation_variants(replayed, entries)

    assert [v.scenario_id for v in variants] == [
        f"LR-002{VARIANT_SEPARATOR}context",
        f"LR-002{VARIANT_SEPARATOR}specimen-wording",
        f"LR-003{VARIANT_SEPARATOR}context",
        f"LR-003{VARIANT_SEPARATOR}specimen-wording",
    ]


def test_perturbation_variants_skip_entries_whose_source_is_not_replayed(
    corpus: dict[str, Scenario],
) -> None:
    assert perturbation_variants([], load_perturbations(_PERTURBATIONS)) == []
    assert perturbation_variants([corpus["LR-002"]], []) == []


def test_perturbation_variants_ignore_variants_in_the_given_scenarios(
    corpus: dict[str, Scenario],
) -> None:
    entries = load_perturbations(_PERTURBATIONS)
    renamed = dataclasses.replace(corpus["LR-002"], variant_of="LR-002")

    assert perturbation_variants([renamed], entries) == []


def test_perturbation_variants_reject_a_source_order_that_drifted(
    corpus: dict[str, Scenario],
) -> None:
    drifted = _perturb(source_order={**_LR002_ORDER, "age": 59}, fixative="alcohol")

    with pytest.raises(ValueError, match="LR-002.*drifted.*re-author"):
        perturbation_variants([corpus["LR-002"]], [drifted])


def test_perturbation_variants_reject_an_operative_field_the_authored_order_omits(
    corpus: dict[str, Scenario],
) -> None:
    partial = {k: v for k, v in _LR002_ORDER.items() if k != "priority"}

    with pytest.raises(ValueError, match="LR-002.*drifted.*re-author"):
        perturbation_variants([corpus["LR-002"]], [_perturb(source_order=partial, age=71)])


def test_perturbation_variants_compare_the_source_order_type_strictly(
    corpus: dict[str, Scenario],
) -> None:
    int_hours = {**_LR002_ORDER, "fixation_time_hours": 24}

    with pytest.raises(ValueError, match="LR-002.*drifted.*re-author"):
        perturbation_variants([corpus["LR-002"]], [_perturb(source_order=int_hours, age=71)])


def test_perturbation_variants_reject_a_disposition_that_drifted(
    corpus: dict[str, Scenario],
) -> None:
    with pytest.raises(ValueError, match="LR-002.*disposition.*drifted.*re-author"):
        perturbation_variants([corpus["LR-002"]], [_perturb(disposition="accepted", age=71)])


def test_perturbation_variants_reject_a_source_that_is_not_an_llm_review_fixture(
    corpus: dict[str, Scenario],
) -> None:
    other = next(s for s in corpus.values() if s.category != "llm_review")
    entry = _perturb(other.scenario_id, age=71)

    with pytest.raises(ValueError, match=f"{other.scenario_id}.*llm_review fixtures only"):
        perturbation_variants([other], [entry])


def test_the_authored_perturbations_cover_each_llm_review_fixture_twice(
    corpus: dict[str, Scenario],
) -> None:
    entries = load_perturbations(_PERTURBATIONS)
    llm_review = sorted(s.scenario_id for s in corpus.values() if s.category == "llm_review")

    assert len(entries) == 10
    assert sorted({e.variant_of for e in entries}) == llm_review
    assert all(sum(e.variant_of == i for e in entries) == 2 for i in llm_review)
    check_variant_sources(entries, corpus)


def test_every_authored_perturbation_builds_a_variant_that_validates(
    corpus: dict[str, Scenario],
) -> None:
    entries = load_perturbations(_PERTURBATIONS)

    variants = perturbation_variants(corpus.values(), entries)

    assert len(variants) == 10
    for variant in variants:
        assert variant.variant_of is not None
        assert variant.steps[0].event_data != corpus[variant.variant_of].steps[0].event_data
