"""Typed query operations: what the model chooses and the executor runs.

Design record ``docs/design/query-operations-design.md`` D1-D3.
Each variant's first property is ``op``, a one-value literal, so the variants
are disjoint. The enums are ``Literal`` types because mypy ``--strict`` cannot
check one built at runtime; tests pin each against its source vocabulary.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Final, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StrictBool

StateName = Literal[
    "ACCEPTED",
    "ACCESSIONING",
    "DO_NOT_PROCESS",
    "FISH_SEND_OUT",
    "HE_QC",
    "HE_STAINING",
    "IHC_QC",
    "IHC_SCORING",
    "IHC_STAINING",
    "MISSING_INFO_HOLD",
    "MISSING_INFO_PROCEED",
    "ORDER_COMPLETE",
    "ORDER_TERMINATED",
    "ORDER_TERMINATED_QNS",
    "PATHOLOGIST_HE_REVIEW",
    "PATHOLOGIST_SIGNOUT",
    "PENDING_HUMAN_REVIEW",
    "PENDING_LLM_REVIEW",
    "REPORT_GENERATION",
    "RESULTING",
    "RESULTING_HOLD",
    "SAMPLE_PREP_EMBEDDING",
    "SAMPLE_PREP_PROCESSING",
    "SAMPLE_PREP_QC",
    "SAMPLE_PREP_SECTIONING",
    "SUGGEST_FISH_REFLEX",
]
Priority = Literal["rush", "routine"]
StateClass = Literal["active"]
# D5: the allowlist of rules whose resolved condition a query may evaluate.
RuleFailedId = Literal["ACC-006"]
CannotAnswerReason = Literal["data_not_in_orders"]

# D3: ``active`` is exactly the 21 states ticked in the clinician's Q3b
# checklist. PENDING_LLM_REVIEW was not on it, so it is not here.
STATE_CLASSES: Final[Mapping[str, frozenset[str]]] = {
    "active": frozenset(
        {
            "ACCESSIONING",
            "MISSING_INFO_HOLD",
            "MISSING_INFO_PROCEED",
            "ACCEPTED",
            "SAMPLE_PREP_PROCESSING",
            "SAMPLE_PREP_EMBEDDING",
            "SAMPLE_PREP_SECTIONING",
            "SAMPLE_PREP_QC",
            "HE_STAINING",
            "HE_QC",
            "PATHOLOGIST_HE_REVIEW",
            "IHC_STAINING",
            "IHC_QC",
            "IHC_SCORING",
            "SUGGEST_FISH_REFLEX",
            "FISH_SEND_OUT",
            "RESULTING_HOLD",
            "RESULTING",
            "PATHOLOGIST_SIGNOUT",
            "REPORT_GENERATION",
            "PENDING_HUMAN_REVIEW",
        }
    ),
}


class Where(BaseModel, frozen=True):
    """A conjunction of five nullable filters (D2); ``None`` adds no constraint.

    ``state_class`` wins over ``state``: when both are set, ``state`` is ignored.
    """

    model_config = ConfigDict(extra="forbid")

    state: (
        Annotated[tuple[StateName, ...], Field(min_length=1, max_length=len(get_args(StateName)))]
        | None
    )
    state_class: StateClass | None
    priority: Priority | None
    has_flags: StrictBool | None
    rule_failed: RuleFailedId | None


class ListOrders(BaseModel, frozen=True):
    """Every order matching ``where``."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["list_orders"]
    where: Where


class RankOrders(BaseModel, frozen=True):
    """Orders matching ``where`` in priority order, cut to ``limit`` when set."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["rank_orders"]
    where: Where
    limit: Annotated[int, Field(ge=1, le=32)] | None


class OrderStatus(BaseModel, frozen=True):
    """One named order; membership is checked in code, not by an enum."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["order_status"]
    order_id: str = Field(min_length=1, max_length=100)


class CannotAnswer(BaseModel, frozen=True):
    """The question needs data the orders block does not carry."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["cannot_answer"]
    reason: CannotAnswerReason
