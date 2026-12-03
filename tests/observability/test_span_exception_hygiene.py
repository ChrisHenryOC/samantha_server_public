"""(R2): spans record exception type names only, never messages.

OTel's default ``record_exception`` serialises ``str(exc)`` and the stack trace
onto the span, and ``set_status_on_exception`` copies ``str(exc)`` into the
status description. An exception whose message carries a credential or a path
would then ride out to Langfuse. These tests raise an exception holding a
synthetic secret and assert that nothing exported carries it.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from tests.observability.span_hygiene import (
    CANARY,
    assert_no_secret_exported,
    assert_type_only_error,
)


def _make_provider_and_exporter() -> tuple[TracerProvider, InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider, exporter


def test_add_exception_type_event_records_type_only() -> None:
    from samantha_server.observability.otel import add_exception_type_event

    provider, exporter = _make_provider_and_exporter()
    with provider.get_tracer("t").start_as_current_span("s") as span:
        add_exception_type_event(span, ValueError(CANARY))

    spans = assert_no_secret_exported(exporter)
    events = spans[0].events
    assert [e.name for e in events] == ["exception"]
    assert dict(events[0].attributes or {}) == {"exception.type": "ValueError"}


def test_start_type_only_span_marks_error_with_type_and_reraises() -> None:
    from samantha_server.observability.otel import start_type_only_span

    provider, exporter = _make_provider_and_exporter()
    with pytest.raises(KeyError), start_type_only_span(provider.get_tracer("t"), "s"):
        raise KeyError(CANARY)

    spans = assert_no_secret_exported(exporter)
    assert_type_only_error(spans[0], "KeyError")


def test_start_type_only_span_clean_exit_has_no_error() -> None:
    from samantha_server.observability.otel import start_type_only_span

    provider, exporter = _make_provider_and_exporter()
    with start_type_only_span(provider.get_tracer("t"), "s"):
        pass

    (span,) = exporter.get_finished_spans()
    assert span.status.status_code == StatusCode.UNSET
    assert span.events == ()


def _redirect_tracer(monkeypatch: pytest.MonkeyPatch, provider: TracerProvider) -> None:
    from opentelemetry import trace as otel_trace

    monkeypatch.setattr(otel_trace, "get_tracer", lambda name: provider.get_tracer(name))


def test_llm_complete_with_span_does_not_export_exception_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from samantha_server.observability.otel import LLM_CHILD_SPAN_NAME, llm_complete_with_span

    provider, exporter = _make_provider_and_exporter()
    _redirect_tracer(monkeypatch, provider)
    llm: Any = MagicMock()
    llm.complete.side_effect = RuntimeError(CANARY)

    with pytest.raises(RuntimeError):
        llm_complete_with_span(llm, "the prompt")

    spans = assert_no_secret_exported(exporter)
    (child,) = [s for s in spans if s.name == LLM_CHILD_SPAN_NAME]
    assert_type_only_error(child, "RuntimeError")


def test_llm_complete_json_with_span_does_not_export_exception_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from samantha_server.observability.otel import (
        LLM_CHILD_SPAN_NAME,
        llm_complete_json_with_span,
    )

    provider, exporter = _make_provider_and_exporter()
    _redirect_tracer(monkeypatch, provider)
    llm: Any = MagicMock()
    llm.complete_json.side_effect = RuntimeError(CANARY)

    with pytest.raises(RuntimeError):
        llm_complete_json_with_span(
            llm, [{"role": "user", "content": "hi"}], schema={}, schema_name="s"
        )

    spans = assert_no_secret_exported(exporter)
    (child,) = [s for s in spans if s.name == LLM_CHILD_SPAN_NAME]
    assert_type_only_error(child, "RuntimeError")


def test_llm_wrapper_escape_from_baseexception_is_type_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BaseException (e.g. KeyboardInterrupt) escaping the span is type-only too."""
    from samantha_server.observability.otel import LLM_CHILD_SPAN_NAME, llm_complete_with_span

    provider, exporter = _make_provider_and_exporter()
    _redirect_tracer(monkeypatch, provider)
    llm: Any = MagicMock()
    llm.complete.side_effect = KeyboardInterrupt(CANARY)

    with pytest.raises(KeyboardInterrupt):
        llm_complete_with_span(llm, "the prompt")

    spans = assert_no_secret_exported(exporter)
    (child,) = [s for s in spans if s.name == LLM_CHILD_SPAN_NAME]
    assert_type_only_error(child, "KeyboardInterrupt")
