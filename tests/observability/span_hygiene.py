"""Shared assertions for the span exception-hygiene tests."""

from __future__ import annotations

from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

CANARY = "canary-gh468-must-not-export"


def assert_no_secret_exported(exporter: InMemorySpanExporter) -> list[ReadableSpan]:
    """Fail if CANARY appears in any attribute, event, or status of any exported span."""
    spans = list(exporter.get_finished_spans())
    assert spans, "expected at least one exported span"
    for span in spans:
        haystack = [span.name, span.status.description or ""]
        haystack += [str(v) for v in (span.attributes or {}).values()]
        for event in span.events:
            haystack.append(event.name)
            haystack += [str(v) for v in (event.attributes or {}).values()]
        assert not any(CANARY in item for item in haystack), (
            f"secret leaked on span {span.name!r}: {haystack}"
        )
    return spans


def assert_type_only_error(span: ReadableSpan, type_name: str) -> None:
    assert span.status.status_code == StatusCode.ERROR
    assert span.status.description == type_name
    events = [e for e in span.events if e.name == "exception"]
    assert len(events) == 1
    assert dict(events[0].attributes or {}) == {"exception.type": type_name}
