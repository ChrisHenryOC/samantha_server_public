"""RawCaptureClient: raw LLM response capture for diagnostics.

Harness-side wrapper (``samantha_server/scenarios/``) around an
``LLMClient`` that mirrors every ``complete()`` / ``complete_json()`` call
to a local JSONL file, for diagnosing multi-model failures. Off by default;
enabled only via the replay CLI's ``--raw-capture-dir`` flag
(``samantha_server/scenarios/replay.py``).

Delegates every call to the wrapped client unchanged and returns the
identical ``LLMResponse`` object — it does not alter receipts, verdicts, or
the production LLM path (``samantha_server/llm/``, ``observability/``,
``api/`` never import this module).

Only the response's ``LLMClient``/``LLMResponse`` types are imported (under
``TYPE_CHECKING``, for annotations only), so this module carries no runtime
import of ``samantha_server.llm`` and needs no deterministic-purity
allowlist entry (see ``tests/architectural/test_deterministic_purity.py``).
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from samantha_server.llm.client import ChatMessage, LLMClient, LLMResponse

_logger = logging.getLogger(__name__)


@runtime_checkable
class StepLabelled(Protocol):
    """An LLM client the replay harness labels with ``(scenario_id, step_index)``.

    Set just before each step dispatches, so the client can attribute the
    calls that step makes. ``RawCaptureClient`` records it; test doubles
    that answer from a capture key on it.
    """

    label: tuple[str, int] | None


class RawCaptureClient:
    """Wraps an ``LLMClient``, appending one JSONL record per call to *path*.

    Attributes
    ----------
    label:
        ``(scenario_id, step_index)`` set by the replay harness before each
        step so records can be attributed to a scenario/step; ``None`` when
        unset (fields are recorded as ``null`` in that case).
    """

    def __init__(
        self,
        inner: LLMClient | None,
        path: Path,
        *,
        factory: Callable[[], LLMClient] | None = None,
    ) -> None:
        """Wrap *inner* directly, or build lazily via *factory* on first use.

        Exactly one of *inner* / *factory* must be given — use the public
        ``RawCaptureClient(inner, path)`` shape to wrap an already-built
        client, or ``from_factory()`` to defer the build.
        """
        if (inner is None) == (factory is None):
            raise ValueError("RawCaptureClient requires exactly one of inner or factory")
        self._inner = inner
        self._factory = factory
        self._path = path
        self._write_failed = False
        self.label: tuple[str, int] | None = None

    @classmethod
    def from_factory(cls, factory: Callable[[], LLMClient], path: Path) -> RawCaptureClient:
        """Wrap a client that *factory* builds on first use.

        A replay whose scenarios make no LLM call (deterministic categories
        only) then never builds one, so the capture flag does not demand a
        live LLM config that the same run without it would not need.
        """
        return cls(None, path, factory=factory)

    def _client(self) -> LLMClient:
        if self._inner is None:
            assert self._factory is not None
            self._inner = self._factory()
        return self._inner

    @property
    def model_id(self) -> str:
        """Constant model identifier, delegated to the wrapped client."""
        return self._client().model_id

    def complete(
        self,
        prompt: str,
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        return self._capture(
            call="complete",
            schema_name=None,
            invoke=lambda client: client.complete(
                prompt, max_tokens=max_tokens, temperature=temperature
            ),
        )

    def complete_json(
        self,
        messages: list[ChatMessage],
        *,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        return self._capture(
            call="complete_json",
            schema_name=schema_name,
            invoke=lambda client: client.complete_json(
                messages,
                schema=schema,
                schema_name=schema_name,
                max_tokens=max_tokens,
                temperature=temperature,
            ),
        )

    def _capture(
        self,
        *,
        call: str,
        schema_name: str | None,
        invoke: Callable[[LLMClient], LLMResponse],
    ) -> LLMResponse:
        """Run *invoke* against the wrapped client and append its record.

        Shared by ``complete()`` / ``complete_json()``: read the label before
        the inner call starts (see ``_append_record``'s docstring), then
        delegate and append a success or error record around the identical
        try/except shape.
        """
        label = self.label
        try:
            response = invoke(self._client())
        except Exception as exc:
            self._append_record(
                label=label, call=call, schema_name=schema_name, response=None, error=exc
            )
            raise
        self._append_record(
            label=label, call=call, schema_name=schema_name, response=response, error=None
        )
        return response

    def _append_record(
        self,
        *,
        label: tuple[str, int] | None,
        call: str,
        schema_name: str | None,
        response: LLMResponse | None,
        error: BaseException | None,
    ) -> None:
        """Append one JSON line to ``self._path``, creating parent dirs first.

        *label* is the one current when the call started: after a dispatch
        timeout replay moves on and relabels while the call is still in
        flight. On error, the response-derived fields are ``null`` and
        ``error`` is the exception's type name only — never its message,
        which may carry clinical detail.

        ``model_id`` is read from the already-built inner client only, and
        is ``null`` when nothing was built yet — a lazy factory that raised
        on its first call must not be invoked a second time just to fill in
        this field (that would replace the original exception).

        A write failure is logged once and swallowed: capture is diagnostic,
        so it must never turn a successful call into a refusal or replace the
        wrapped client's own exception.
        """
        scenario_id, step_index = label if label is not None else (None, None)
        record: dict[str, Any] = {
            "scenario_id": scenario_id,
            "step_index": step_index,
            "call": call,
            "schema_name": schema_name,
            "model_id": self._inner.model_id if self._inner is not None else None,
            "finish_reason": response.finish_reason if response is not None else None,
            "input_tokens": response.input_tokens if response is not None else None,
            "output_tokens": response.output_tokens if response is not None else None,
            "latency_us": response.latency_us if response is not None else None,
            "text": response.text if response is not None else None,
            "error": type(error).__name__ if error is not None else None,
        }
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
        except OSError as exc:
            if not self._write_failed:
                self._write_failed = True
                _logger.warning(
                    "raw capture: cannot write %s (%s); records are being dropped",
                    self._path,
                    type(exc).__name__,
                )
