"""The YAML-shaped tree of a resolved predicate, and the spec hash over it.

``predicate_tree`` is the inverse of ``loader.build_predicate``. A bare
``model_dump`` does not name the primitives, so two rules that differ only in
which primitive they use would dump identically; the tree keys each node by
its primitive name. No LLM imports. Deterministic path only.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from samantha_server.primitives import (
    PRIMITIVE_REGISTRY,
    BooleanAnd,
    BooleanOr,
    InEnum,
    Not,
    Primitive,
)
from samantha_server.rules.spec import RuleSpec

_NAME_BY_CLASS: dict[type[Primitive], str] = {cls: name for name, cls in PRIMITIVE_REGISTRY.items()}


def predicate_tree(primitive: Primitive) -> dict[str, Any]:
    """Render ``primitive`` as the one-key-per-node mapping ``build_predicate`` accepts."""
    name = _NAME_BY_CLASS[type(primitive)]
    if isinstance(primitive, Not):
        return {name: predicate_tree(primitive.child)}
    if isinstance(primitive, (BooleanAnd, BooleanOr)):
        return {name: [predicate_tree(child) for child in primitive.children]}
    fields = primitive.model_dump()
    if isinstance(primitive, InEnum):
        # A frozenset has no stable order; sort by (type, repr) so mixed types work.
        fields["values"] = sorted(primitive.values, key=lambda v: (type(v).__name__, repr(v)))
    return {name: fields}


def spec_hash(spec: RuleSpec) -> str:
    """SHA-256 hex of the rule's resolved predicate tree, as canonical JSON."""
    canonical = json.dumps(predicate_tree(spec.when), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()
