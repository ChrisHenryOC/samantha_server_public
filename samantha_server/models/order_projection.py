"""OrderProjection: the tolerant, frozen projection of one order.

Shared by the query handler's prompt block and by rule evaluation over a
query's orders. It satisfies ``FieldSource`` structurally.
"""

from __future__ import annotations

from typing import Annotated, Any, Final

from pydantic import BaseModel, ConfigDict, Field, field_validator


class OrderProjection(BaseModel, frozen=True):
    """Canonical, frozen, length-bounded projection of one order (prompt and rule evaluation).

    Review notes:
    - Frozen Pydantic model (replaces `tuple[Mapping[str, object], ...]`):
      caller-supplied dicts are validated at construction; missing required
      keys raise loudly, oversized strings are rejected, and unknown keys
      are dropped (extra="ignore").
    - `flags` is normalized to a sorted tuple so set/frozenset inputs are
      JSON-serializable and produce the same canonical form regardless of
      iteration order (review M-3, M-4).
    - String-field length caps mirror `FIELD_MAX_LENGTHS` from
      `models.context` (M-7).

    `fixation_time_hours` and `ordered_tests` were added so the
    `<orders>` prompt block carries the fields QR-023 needs (HER2 fixation
    timing). Their bounds are NOT sourced from `FIELD_MAX_LENGTHS`:

    - `fixation_time_hours` is bounded `[0, 200]` h. The clinical operating
      range for HER2 IHC is `[6, 72]` h per `samantha_server/rules/specs/
      ACC-006.yaml`; the `le=200` ceiling is a defensive data-quality guard
      at the projection boundary against malformed LIS payloads (e.g., a
      day-vs-hour unit mix-up). The bound is intentionally wider than the
      clinical range so a legitimate long-fixation outlier (e.g., a
      weekend-soaked specimen at 96-120 h) is still projected
      rather than silently dropped by `_coerce_orders`.
    - `ordered_tests` is a tuple of strings, capped at 50 items and 100
      chars per item — sized for IHC panel listings (real-world max is
      ~30 markers) with headroom.

    Tolerance: `current_state` is any string up to 50 characters, and
    `flags` may hold any strings, so a value outside `VALID_STATES` /
    `VALID_FLAGS` is carried through rather than rejected.

    PHI classification: `order_id` and `created_at` on this payload are
    **not** PHI in this project's domain — they are synthetic LIS
    identifiers and operational timestamps, not patient identifiers. Do
    not conflate with the per-event `Order.order_id` surface in
    `phi.py`'s `_ORDER_PASS_THROUGH`, which is a separate (verbatim port
    from samantha-public) field with different provenance. (Per that
    per-event `order_id` is now a pass-through too, not hashed.) `ordered_tests`
    (e.g., "ER", "PR", "HER2 IHC") names panel components — also not PHI.
    """

    order_id: str = Field(min_length=1, max_length=100)
    current_state: str | None = Field(default=None, max_length=50)
    specimen_type: str | None = Field(default=None, max_length=100)
    anatomic_site: str | None = Field(default=None, max_length=100)
    priority: str | None = Field(default=None, max_length=20)
    flags: tuple[str, ...] = ()
    created_at: str | None = Field(default=None, max_length=40)
    fixation_time_hours: float | None = Field(default=None, ge=0, le=200)
    ordered_tests: Annotated[
        tuple[Annotated[str, Field(max_length=100)], ...], Field(max_length=50)
    ] = ()

    model_config = ConfigDict(extra="ignore")

    @field_validator("flags", mode="before")
    @classmethod
    def _normalize_flags(cls, value: object) -> tuple[str, ...]:
        """Coerce list/tuple/set/frozenset of strings to a sorted tuple.

        Without this, a `set` value reaches `json.dumps` and raises
        TypeError, breaking the handler's "never raises" contract.
        """
        if value is None:
            return ()
        if isinstance(value, (list, tuple, set, frozenset)):
            return tuple(sorted(str(x) for x in value))
        raise ValueError(f"flags must be a list/tuple/set; got {type(value).__name__}")

    def field(self, name: str) -> Any:
        """FieldSource: the attribute for a projection name, else None.

        Any other name, including ``event.*``, reads as None and never raises.
        """
        if name in type(self).model_fields:
            return getattr(self, name)
        return None


# The eight names a rule can read from a projection, derived from the model so
# a new field cannot be forgotten. ``order_id`` is excluded: no rule reads it.
PROJECTION_FIELDS: Final[frozenset[str]] = frozenset(OrderProjection.model_fields) - {"order_id"}
