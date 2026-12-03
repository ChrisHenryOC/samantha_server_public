"""Tests for the in-memory Langfuse OTLP auth header.

Per § "Exporter authentication wiring", when LANGFUSE_ENABLED is true
the OTLP exporter authenticates to Langfuse with a Basic-auth header built
from LANGFUSE_PUBLIC_KEY + LANGFUSE_SECRET_KEY. Startup keeps that header out
of ``os.environ`` (where every child process would inherit it) and hands it to
``OTLPSpanExporter(headers=...)`` in memory. The installed exporter treats an
explicit ``headers=`` as a replacement for the env headers, so the dict also
carries the operator's non-Authorization pairs.
"""

from __future__ import annotations

import base64
from typing import Any
from unittest.mock import patch

import pytest


def _set_langfuse(
    monkeypatch: pytest.MonkeyPatch,
    *,
    enabled: bool = True,
    public_key: str = "pk",
    secret_key: str = "sk",
) -> None:
    import samantha_server.config as cfg

    monkeypatch.setattr(cfg, "LANGFUSE_ENABLED", enabled)
    monkeypatch.setattr(cfg, "LANGFUSE_PUBLIC_KEY", public_key)
    monkeypatch.setattr(cfg, "LANGFUSE_SECRET_KEY", secret_key)


def _basic(creds: bytes) -> str:
    return "Basic " + base64.b64encode(creds).decode("ascii")


def test_langfuse_disabled_builds_no_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    """LANGFUSE_ENABLED=false -> None, so the exporter keeps its env behaviour."""
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "X-Tenant=lab")
    _set_langfuse(monkeypatch, enabled=False)

    from samantha_server.observability.otel import langfuse_otlp_headers

    assert langfuse_otlp_headers() is None


def test_langfuse_enabled_builds_basic_auth_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_HEADERS", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_HEADERS", raising=False)
    _set_langfuse(monkeypatch, public_key="pk-test", secret_key="sk-test")

    from samantha_server.observability.otel import langfuse_otlp_headers

    assert langfuse_otlp_headers() == {
        "Authorization": _basic(b"pk-test:sk-test"),
        "x-langfuse-ingestion-version": "4",
    }


def test_langfuse_enabled_with_empty_public_key_raises_misconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Defence in depth: config-load rejects this, but cfg.* can be monkeypatched."""
    from samantha_server.errors import MisconfiguredEnvironmentError
    from samantha_server.observability.otel import langfuse_otlp_headers

    _set_langfuse(monkeypatch, public_key="", secret_key="sk-test")

    with pytest.raises(MisconfiguredEnvironmentError, match="LANGFUSE_PUBLIC_KEY"):
        langfuse_otlp_headers()


def test_langfuse_enabled_with_empty_secret_key_raises_misconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H2: symmetric to the public-key check, and the message never echoes a key."""
    from samantha_server.errors import MisconfiguredEnvironmentError
    from samantha_server.observability.otel import langfuse_otlp_headers

    _set_langfuse(monkeypatch, public_key="pk-test", secret_key="")

    with pytest.raises(MisconfiguredEnvironmentError, match="LANGFUSE_SECRET_KEY") as excinfo:
        langfuse_otlp_headers()
    assert "pk-test" not in str(excinfo.value)


def test_langfuse_headers_preserve_existing_non_authorization_pairs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """L14: the explicit headers= replaces env headers, so operator pairs are merged in."""
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "X-Tenant=lab,X-Trace-Tag=alpha")
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_HEADERS", raising=False)
    _set_langfuse(monkeypatch)

    from samantha_server.observability.otel import langfuse_otlp_headers

    headers = langfuse_otlp_headers()

    assert headers is not None
    assert headers["x-tenant"] == "lab"
    assert headers["x-trace-tag"] == "alpha"
    assert headers["Authorization"] == _basic(b"pk:sk")


@pytest.mark.parametrize("env_name", ["Authorization", "AUTHORIZATION", "authorization"])
def test_langfuse_headers_replace_existing_authorization_pair_case_insensitively(
    monkeypatch: pytest.MonkeyPatch, env_name: str
) -> None:
    """L14: an operator-set Authorization pair never survives next to the Langfuse one."""
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", f"{env_name}={_basic(b'old-pk:old-sk')}")
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_HEADERS", raising=False)
    _set_langfuse(monkeypatch)

    from samantha_server.observability.otel import langfuse_otlp_headers

    headers = langfuse_otlp_headers()

    assert headers == {
        "Authorization": _basic(b"pk:sk"),
        "x-langfuse-ingestion-version": "4",
    }


def test_langfuse_headers_ingestion_version_overrides_env_pair_case_insensitively(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An env x-langfuse-ingestion-version pair never survives next to Langfuse's."""
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "X-Langfuse-Ingestion-Version=3")
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_HEADERS", raising=False)
    _set_langfuse(monkeypatch)

    from samantha_server.observability.otel import langfuse_otlp_headers

    headers = langfuse_otlp_headers()

    assert headers == {
        "Authorization": _basic(b"pk:sk"),
        "x-langfuse-ingestion-version": "4",
    }


def test_langfuse_headers_follow_traces_headers_env_precedence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The exporter reads OTEL_EXPORTER_OTLP_TRACES_HEADERS ahead of the generic var."""
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "X-Generic=1")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_HEADERS", "X-Traces=2")
    _set_langfuse(monkeypatch)

    from samantha_server.observability.otel import langfuse_otlp_headers

    headers = langfuse_otlp_headers()

    assert headers is not None
    assert headers["x-traces"] == "2"
    assert "x-generic" not in headers


def test_configure_otel_raises_on_missing_key_even_without_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fail-fast fires whenever Langfuse is enabled, not only when an endpoint resolves."""
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", raising=False)
    _set_langfuse(monkeypatch, public_key="", secret_key="sk-test")

    from samantha_server.errors import MisconfiguredEnvironmentError
    from samantha_server.observability.counters import CounterRegistry
    from samantha_server.observability.otel import configure_otel

    with pytest.raises(MisconfiguredEnvironmentError, match="LANGFUSE_PUBLIC_KEY"):
        configure_otel(CounterRegistry())


def test_configure_otel_raises_on_missing_key_when_reusing_installed_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fail-fast also fires on the reuse-existing-provider branch."""
    _set_langfuse(monkeypatch, public_key="pk-test", secret_key="")

    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider

    from samantha_server.errors import MisconfiguredEnvironmentError
    from samantha_server.observability.counters import CounterRegistry
    from samantha_server.observability.otel import configure_otel

    monkeypatch.setattr(trace, "get_tracer_provider", TracerProvider)

    with pytest.raises(MisconfiguredEnvironmentError, match="LANGFUSE_SECRET_KEY"):
        configure_otel(CounterRegistry())


def test_configure_otel_with_test_exporter_skips_langfuse_key_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An in-memory test_exporter needs no credential, so a missing key does not raise."""
    _set_langfuse(monkeypatch, public_key="", secret_key="")

    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from samantha_server.observability.counters import CounterRegistry
    from samantha_server.observability.otel import configure_otel

    exporter = InMemorySpanExporter()
    _tracer, _provider, returned = configure_otel(CounterRegistry(), test_exporter=exporter)

    assert returned is exporter


def test_otlp_exporter_receives_authorization_header_in_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The exporter is built with the Basic-auth header passed explicitly."""
    import os

    monkeypatch.delenv("OTEL_EXPORTER_OTLP_HEADERS", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_HEADERS", raising=False)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    _set_langfuse(monkeypatch, public_key="pk-x", secret_key="sk-x")

    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    from samantha_server.observability.counters import CounterRegistry
    from samantha_server.observability.otel import (
        _configure_tracer_provider,
        _effective_traces_endpoint,
        langfuse_otlp_headers,
    )

    constructed: list[OTLPSpanExporter] = []

    def _spy(*args: Any, **kwargs: Any) -> OTLPSpanExporter:
        exporter = OTLPSpanExporter(*args, **kwargs)
        constructed.append(exporter)
        return exporter

    resolved = _effective_traces_endpoint()
    assert resolved is not None
    with patch(
        "opentelemetry.exporter.otlp.proto.http.trace_exporter.OTLPSpanExporter", side_effect=_spy
    ):
        _configure_tracer_provider(
            CounterRegistry(),
            traces_endpoint=resolved[0],
            otlp_headers=langfuse_otlp_headers(),
        )

    (exporter,) = constructed
    assert exporter._headers["Authorization"] == _basic(b"pk-x:sk-x")
    assert "OTEL_EXPORTER_OTLP_HEADERS" not in os.environ


def test_configure_otel_builds_exporter_with_langfuse_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """configure_otel threads the header into the exporter when it builds a fresh provider."""
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_HEADERS", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_HEADERS", raising=False)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    _set_langfuse(monkeypatch, public_key="pk-y", secret_key="sk-y")

    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider

    from samantha_server.observability.counters import CounterRegistry
    from samantha_server.observability.otel import configure_otel

    captured: dict[str, Any] = {}

    def _fake_exporter(**kwargs: Any) -> Any:
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

        captured.update(kwargs)
        return InMemorySpanExporter()

    # Force the fresh-provider branch: pretend no SDK provider is installed.
    monkeypatch.setattr(trace, "get_tracer_provider", trace.ProxyTracerProvider)
    monkeypatch.setattr(trace, "set_tracer_provider", lambda provider: None)
    with patch(
        "opentelemetry.exporter.otlp.proto.http.trace_exporter.OTLPSpanExporter",
        side_effect=_fake_exporter,
    ):
        _tracer, provider, _ = configure_otel(CounterRegistry())

    assert isinstance(provider, TracerProvider)
    assert captured["headers"] == {
        "Authorization": _basic(b"pk-y:sk-y"),
        "x-langfuse-ingestion-version": "4",
    }
    assert captured["endpoint"] == "http://localhost:4318/v1/traces"
