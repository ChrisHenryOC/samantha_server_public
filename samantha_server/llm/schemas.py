"""LLM output schema definitions for structured JSON output.

QueryResponseV2: Pydantic v2 model for the query-routing JSON response:
    `reasoning`, then a typed `operation` (a plain union of the query operations
    and the `free_answer` fallback).
QUERY_RESPONSE_V2_JSON_SCHEMA: dict suitable for passing as the
    response_format.json_schema.schema value to /v1/chat/completions.
    Post-processed to add additionalProperties=False and required at
    root and $defs levels — required for strict-mode enforcement. Its
    `required` lists keep property declaration order (design record D1).

PHI boundary: the `reasoning` and `caveats` fields are LLM-generated
(not PHI). Length caps enforce the schema contract: reasoning <= 800
chars, caveats <= 200 chars.
"""

from __future__ import annotations

from typing import Annotated, Any, Final, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field

from samantha_server.models.query_operations import (
    CannotAnswer,
    ListOrders,
    OrderStatus,
    RankOrders,
)

# Single source of truth for the answer_type enumeration (review Cluster B).
# ANSWER_TYPES is the runtime tuple; AnswerType is the TypeAlias for annotations.
# Both must stay in sync — the test_answer_type_literal_synced_with_answer_types_tuple
# parity test enforces this. To add a new answer_type: append to both ANSWER_TYPES
# and AnswerType in the same edit; the parity test catches drift on each side.
ANSWER_TYPES: Final = ("order_list", "order_status", "no_orders", "uncertain", "prioritized_list")
AnswerType: TypeAlias = Literal[  # noqa: UP040
    "order_list", "order_status", "no_orders", "uncertain", "prioritized_list"
]


def _coerce_order_ids(v: object) -> object:
    """Pass-through; validation of individual items handled by Annotated type."""
    return v


def _make_strict_schema(
    schema: dict[str, Any], *, declaration_order: bool = False
) -> dict[str, Any]:
    """Post-process a Pydantic JSON schema to add strict-mode fields.

    Pydantic v2 does not always emit additionalProperties=False or a
    complete required list at every nesting level. oMLX's strict=True
    enforcement requires both to be present at the root and at each
    $defs level.

    Scope: applies to the root object and to every $defs sub-schema.
    Inline-nested objects (type=object directly under properties[field])
    are NOT recursed into — only the $defs path is processed. The
    required list at each processed level is set to sorted(properties.keys()),
    which is correct for any extra="forbid" model regardless of field name.

    ``declaration_order=True`` keeps the property declaration order instead
    (QueryResponseV2, design record D1): a grammar that orders keys by
    ``required`` must write ``reasoning`` before ``operation``. Schemas that
    already exist keep the sorted default so their ``json_schema_digest`` does
    not move.
    """
    result = dict(schema)

    # Ensure additionalProperties: False at this level.
    result["additionalProperties"] = False

    # Set required to all property keys (sorted for determinism).
    # Correct for any extra="forbid" Pydantic model; avoids hard-coding field names.
    if "properties" in result:
        keys = result["properties"].keys()
        result["required"] = list(keys) if declaration_order else sorted(keys)

    # Recursively fix $defs sub-schemas.
    if "$defs" in result:
        result["$defs"] = {
            k: _make_strict_schema(v, declaration_order=declaration_order)
            for k, v in result["$defs"].items()
        }

    return result


class FreeAnswer(BaseModel, frozen=True):
    """The fallback operation: today's answer shape, for questions no operation fits.

    ``answer_type`` and ``order_ids`` are the model's own (design record D9, last
    row). Every field is required: the wire is strict, so a backend that does not
    enforce ``required`` is caught as a schema violation instead of defaulting.
    """

    model_config = ConfigDict(extra="forbid")

    op: Literal["free_answer"]
    answer_type: AnswerType
    order_ids: Annotated[tuple[Annotated[str, Field(max_length=64)], ...], Field(max_length=32)]
    caveats: str = Field(max_length=200)


QueryOperation: TypeAlias = ListOrders | RankOrders | OrderStatus | CannotAnswer | FreeAnswer  # noqa: UP040


class QueryResponseV2(BaseModel, frozen=True):
    """Structured JSON response for the clinical query path (design record D1).

    ``reasoning`` is declared first so the model writes it before it commits to
    an operation. ``operation`` is a plain union, not a discriminated one: the
    discriminator form emits ``oneOf`` plus an OpenAPI ``discriminator`` keyword
    that a grammar compiler may reject. Each ``op`` literal keeps the variants
    disjoint.
    """

    model_config = ConfigDict(extra="forbid")

    reasoning: str = Field(max_length=800)
    operation: QueryOperation


QUERY_RESPONSE_V2_JSON_SCHEMA: dict[str, Any] = _make_strict_schema(
    QueryResponseV2.model_json_schema(), declaration_order=True
)


class SpecimenReviewResponseV1(BaseModel, frozen=True):
    """Structured JSON response for the specimen-review path.

    disposition:
        "accepted"  — specimen is clinically processable; proceed to ACCEPTED.
        "rejected"  — specimen is outside the histology workflow; route to DO_NOT_PROCESS.
        "escalated" — requires human pathologist judgment; route to PENDING_HUMAN_REVIEW.
    reasoning:
        LLM-generated; <= 200 chars; brief clinical rationale.
    """

    model_config = ConfigDict(extra="forbid")

    disposition: Literal["accepted", "rejected", "escalated"]
    # PR204 review #4: no default — let Pydantic enforce 'required' so a backend
    # not strictly enforcing the JSON-schema required[] gets caught as a
    # schema_violation rather than silently defaulting to "".
    reasoning: str = Field(max_length=200)


SPECIMEN_REVIEW_RESPONSE_V1_JSON_SCHEMA: dict[str, Any] = _make_strict_schema(
    SpecimenReviewResponseV1.model_json_schema()
)

__all__ = [
    "ANSWER_TYPES",
    "AnswerType",
    "FreeAnswer",
    "QUERY_RESPONSE_V2_JSON_SCHEMA",
    "QueryOperation",
    "QueryResponseV2",
    "SPECIMEN_REVIEW_RESPONSE_V1_JSON_SCHEMA",
    "SpecimenReviewResponseV1",
    "_make_strict_schema",
]
