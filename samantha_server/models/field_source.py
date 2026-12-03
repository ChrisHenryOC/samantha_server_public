"""FieldSource: the read-only seam primitives evaluate against."""

from __future__ import annotations

from typing import Any, Protocol


class FieldSource(Protocol):
    """Anything that can answer ``field(name)`` for a rule predicate.

    Primitives access their context only through ``field``. ``SpecimenContext``
    satisfies this structurally; so does ``OrderProjection``.
    """

    def field(self, name: str) -> Any: ...
