"""``predicate_tree`` inverts ``build_predicate``; ``spec_hash`` names primitives."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from samantha_server.primitives import Equals, InEnum, IsNull, Not
from samantha_server.rules import build_predicate, load_rule_specs
from samantha_server.rules.predicate_tree import predicate_tree, spec_hash
from samantha_server.rules.spec import RuleSpec

_SPECS_DIR = Path(__file__).resolve().parents[2] / "samantha_server" / "rules" / "specs"
_SPECS = load_rule_specs(_SPECS_DIR)
_ACC_006 = next(s for s in _SPECS if s.rule_id == "ACC-006")


def test_atomic_tree_is_keyed_by_primitive_name() -> None:
    assert predicate_tree(Equals(field="priority", value="rush")) == {
        "equals": {"field": "priority", "value": "rush"}
    }


def test_not_tree_nests_the_child_tree() -> None:
    assert predicate_tree(Not(child=IsNull(field="priority"))) == {
        "not": {"is_null": {"field": "priority"}}
    }


def test_in_enum_values_render_as_a_sorted_list() -> None:
    tree = predicate_tree(InEnum(field="current_state", values=frozenset({"B", "A", "C"})))
    assert tree == {"in_enum": {"field": "current_state", "values": ["A", "B", "C"]}}


def test_in_enum_mixed_type_values_render_deterministically() -> None:
    tree = predicate_tree(InEnum(field="f", values=frozenset({"x", 42})))
    assert tree == {"in_enum": {"field": "f", "values": [42, "x"]}}
    assert build_predicate(tree) == InEnum(field="f", values=frozenset({"x", 42}))


def test_combinator_tree_lists_children_in_order() -> None:
    node: dict[str, Any] = {
        "boolean_or": [{"is_null": {"field": "a"}}, {"equals": {"field": "b", "value": 1}}]
    }
    assert predicate_tree(build_predicate(node)) == node


@pytest.mark.parametrize("spec", _SPECS, ids=[s.rule_id for s in _SPECS])
def test_round_trip_for_every_loaded_spec(spec: RuleSpec) -> None:
    assert build_predicate(predicate_tree(spec.when)) == spec.when


def test_spec_hash_is_sha256_hex_and_stable() -> None:
    digest = spec_hash(_ACC_006)
    assert len(digest) == 64
    int(digest, 16)
    assert spec_hash(_ACC_006) == digest


def _with_swapped_primitive(old: str, new: str) -> RuleSpec:
    """ACC-006 with every ``old`` primitive name replaced by ``new``."""
    tree = predicate_tree(_ACC_006.when)

    def swap(node: Any) -> Any:
        if isinstance(node, list):
            return [swap(n) for n in node]
        if isinstance(node, dict):
            return {(new if k == old else k): swap(v) for k, v in node.items()}
        return node

    swapped = swap(tree)
    assert swapped != tree
    return _ACC_006.model_copy(update={"when": build_predicate(swapped)})


@pytest.mark.parametrize(
    ("old", "new"),
    [("threshold_gte", "threshold_lte"), ("boolean_or", "boolean_and")],
)
def test_swapping_a_primitive_changes_the_hash(old: str, new: str) -> None:
    assert spec_hash(_with_swapped_primitive(old, new)) != spec_hash(_ACC_006)
