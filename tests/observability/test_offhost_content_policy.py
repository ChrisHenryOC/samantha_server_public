"""Fail-closed off-host content export policy for ``configure_otel``.

Content stamping means ``gen_ai.prompt`` OR ``gen_ai.completion``. When the
effective OTLP traces destination is not loopback and either is stamped,
startup raises ``MisconfiguredEnvironmentError`` unless
``SAMANTHA_ALLOW_OFFHOST_CONTENT`` carries an explicit truthy token.
"""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from samantha_server.errors import MisconfiguredEnvironmentError
from samantha_server.llm.client import LLMResponse
from samantha_server.observability.counters import CounterRegistry

_OTLP_PATCH_TARGET = "opentelemetry.exporter.otlp.proto.http.trace_exporter.OTLPSpanExporter"
_OTEL_LOGGER = "samantha_server.observability.otel"
_POLICY_ENV_VARS = (
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    "SAMANTHA_STAMP_PROMPT",
    "SAMANTHA_STAMP_COMPLETION",
    "SAMANTHA_ALLOW_OFFHOST_CONTENT",
)
_OFFHOST = "http://lab-host:4318"
_LOOPBACK = "http://localhost:4318"


@pytest.fixture(autouse=True)
def _clean_policy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop ambient .env values so each test starts from the default state."""
    for name in _POLICY_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def _fake_exporter_class(captured: dict[str, Any]) -> MagicMock:
    def _build(**kwargs: Any) -> MagicMock:
        captured.update(kwargs)
        return MagicMock()

    return MagicMock(side_effect=_build)


@pytest.fixture
def fresh_global_provider(monkeypatch: pytest.MonkeyPatch) -> list[TracerProvider]:
    """Make ``configure_otel`` see no installed SDK provider, hermetically.

    OTel's ``set_tracer_provider`` is one-shot per process, so the fixture
    patches the two module functions ``configure_otel`` uses (restored by
    monkeypatch) instead of touching the real global. Returns the list of
    providers ``configure_otel`` tried to install.
    """
    from opentelemetry import trace as otel_trace
    from opentelemetry.trace import ProxyTracerProvider

    installed: list[TracerProvider] = []
    monkeypatch.setattr(otel_trace, "get_tracer_provider", lambda: ProxyTracerProvider())
    monkeypatch.setattr(otel_trace, "set_tracer_provider", installed.append)
    return installed


def _build_provider(captured: dict[str, Any]) -> None:
    from samantha_server.observability.otel import configure_otel

    with patch(_OTLP_PATCH_TARGET, _fake_exporter_class(captured)):
        configure_otel(CounterRegistry())


# ---------------------------------------------------------------------------
# Slice 1: SAMANTHA_STAMP_COMPLETION gates gen_ai.completion
# ---------------------------------------------------------------------------


def _run_wrappers(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Run both LLM wrappers under an isolated provider; return child-span attrs."""
    from opentelemetry import trace as otel_trace

    import samantha_server.config as cfg
    from samantha_server.observability.otel import (
        LLM_CHILD_SPAN_NAME,
        llm_complete_json_with_span,
        llm_complete_with_span,
    )

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(otel_trace, "get_tracer", lambda name: provider.get_tracer(name))
    monkeypatch.setattr(cfg, "LLM_PROVIDER", "test-provider")
    monkeypatch.setattr(cfg, "LLM_MODEL_NAME", "test-model-v1")
    monkeypatch.setattr(cfg, "LLM_TEMPERATURE", 0.0)
    monkeypatch.setattr(cfg, "LLM_MAX_TOKENS", 512)

    response = LLMResponse(
        text="completion text",
        input_tokens=1,
        output_tokens=1,
        model_id="test-model-v1",
        latency_us=1,
    )
    client = MagicMock()
    client.complete.return_value = response
    client.complete_json.return_value = response

    llm_complete_with_span(client, "p")
    llm_complete_json_with_span(client, [], schema={}, schema_name="s")

    spans = [s for s in exporter.get_finished_spans() if s.name == LLM_CHILD_SPAN_NAME]
    assert len(spans) == 2
    return [dict(s.attributes or {}) for s in spans]


def test_completion_stamped_by_default_in_both_wrappers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for attrs in _run_wrappers(monkeypatch):
        assert attrs["gen_ai.completion"] == "completion text"


@pytest.mark.parametrize("token", ["0", "false", "no", "off", " OFF ", "False\n"])
def test_completion_not_stamped_when_disabled_in_both_wrappers(
    monkeypatch: pytest.MonkeyPatch, token: str
) -> None:
    monkeypatch.setenv("SAMANTHA_STAMP_COMPLETION", token)

    for attrs in _run_wrappers(monkeypatch):
        assert "gen_ai.completion" not in attrs


def test_disabling_completion_leaves_prompt_stamping_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SAMANTHA_STAMP_COMPLETION", "off")

    for attrs in _run_wrappers(monkeypatch):
        assert "gen_ai.prompt" in attrs


def test_stamp_completion_typo_warns_at_startup(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from samantha_server.observability.otel import _warn_if_stamp_prompt_misconfigured

    monkeypatch.setenv("SAMANTHA_STAMP_COMPLETION", "flase")

    with caplog.at_level(logging.WARNING, logger=_OTEL_LOGGER):
        _warn_if_stamp_prompt_misconfigured()

    messages = [r.getMessage() for r in caplog.records]
    assert any("SAMANTHA_STAMP_COMPLETION" in m and "flase" in m for m in messages)


def test_stamp_completion_recognized_values_do_not_warn(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from samantha_server.observability.otel import _warn_if_stamp_prompt_misconfigured

    monkeypatch.setenv("SAMANTHA_STAMP_COMPLETION", "off")

    with caplog.at_level(logging.WARNING, logger=_OTEL_LOGGER):
        _warn_if_stamp_prompt_misconfigured()

    assert not caplog.records


# ---------------------------------------------------------------------------
# Slice 2: _endpoint_is_localhost is a security boundary
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://localhost:4318",
        "http://LOCALHOST:4318/v1/traces",
        "http://127.0.0.1:4318",
        "http://127.1.2.3:4318",
        "http://[::1]:4318",
    ],
)
def test_loopback_endpoints_are_local(endpoint: str) -> None:
    from samantha_server.observability.otel import _endpoint_is_localhost

    assert _endpoint_is_localhost(endpoint) is True


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://127.example.com:4318",
        "http://localhost.example.com:4318",
        "http://lab-host:4318",
        "http://100.64.0.5:4318",
        "http://[2001:db8::1]:4318",
        "lab-host:4318",
        "unix:///var/run/otel.sock",
        "http://localhost@evil.example:4318",
        "",
    ],
)
def test_non_loopback_endpoints_are_not_local(endpoint: str) -> None:
    from samantha_server.observability.otel import _endpoint_is_localhost

    assert _endpoint_is_localhost(endpoint) is False


# ---------------------------------------------------------------------------
# Slice 3: effective endpoint resolution
# ---------------------------------------------------------------------------


def test_effective_endpoint_traces_var_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    from samantha_server.observability.otel import _effective_traces_endpoint

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", _LOOPBACK)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", f"{_OFFHOST}/custom")

    assert _effective_traces_endpoint() == (
        f"{_OFFHOST}/custom",
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    )


def test_effective_endpoint_none_when_neither_var_set() -> None:
    from samantha_server.observability.otel import _effective_traces_endpoint

    assert _effective_traces_endpoint() is None


def test_effective_endpoint_traces_var_alone_resolves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from samantha_server.observability.otel import _effective_traces_endpoint

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", f"{_OFFHOST}/custom")

    assert _effective_traces_endpoint() == (
        f"{_OFFHOST}/custom",
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    )


@pytest.mark.parametrize("blank", ["", "   ", "\n"])
def test_effective_endpoint_none_when_vars_blank(
    monkeypatch: pytest.MonkeyPatch, blank: str
) -> None:
    from samantha_server.observability.otel import _effective_traces_endpoint

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", blank)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", blank)

    assert _effective_traces_endpoint() is None


def test_effective_endpoint_blank_traces_var_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from samantha_server.observability.otel import _effective_traces_endpoint

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", _LOOPBACK)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "   ")

    assert _effective_traces_endpoint() == (
        f"{_LOOPBACK}/v1/traces",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
    )


@pytest.mark.parametrize(
    ("generic", "expected"),
    [
        ("http://localhost:4318", "http://localhost:4318/v1/traces"),
        ("http://localhost:4318/", "http://localhost:4318/v1/traces"),
    ],
)
def test_effective_endpoint_appends_traces_path_like_exporter(
    monkeypatch: pytest.MonkeyPatch, generic: str, expected: str
) -> None:
    from samantha_server.observability.otel import _effective_traces_endpoint

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", generic)

    resolved = _effective_traces_endpoint()
    assert resolved is not None
    assert resolved[0] == expected


# ---------------------------------------------------------------------------
# Slice 4: enforce_offhost_content_policy
# ---------------------------------------------------------------------------


def test_policy_loopback_is_silent(caplog: pytest.LogCaptureFixture) -> None:
    from samantha_server.observability.otel import enforce_offhost_content_policy

    with caplog.at_level(logging.INFO, logger=_OTEL_LOGGER):
        enforce_offhost_content_policy(_LOOPBACK, source="TEST_SOURCE")

    assert not caplog.records


def test_policy_offhost_without_opt_in_raises_actionable_error() -> None:
    from samantha_server.observability.otel import enforce_offhost_content_policy

    with pytest.raises(MisconfiguredEnvironmentError) as exc_info:
        enforce_offhost_content_policy(_OFFHOST, source="TEST_SOURCE")

    message = str(exc_info.value)
    for needle in (
        "TEST_SOURCE",
        "SAMANTHA_ALLOW_OFFHOST_CONTENT",
        "SAMANTHA_STAMP_PROMPT",
        "SAMANTHA_STAMP_COMPLETION",
    ):
        assert needle in message


def test_policy_error_does_not_echo_url() -> None:
    from samantha_server.observability.otel import enforce_offhost_content_policy

    secret_url = "http://user:hunter2@lab-host:4318"

    with pytest.raises(MisconfiguredEnvironmentError) as exc_info:
        enforce_offhost_content_policy(secret_url, source="TEST_SOURCE")

    message = str(exc_info.value)
    assert "hunter2" not in message
    assert "lab-host" not in message


@pytest.mark.parametrize("token", ["1", "true", "YES", " on ", "True\n"])
def test_policy_offhost_with_opt_in_logs_warning_and_returns(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, token: str
) -> None:
    from samantha_server.observability.otel import enforce_offhost_content_policy

    monkeypatch.setenv("SAMANTHA_ALLOW_OFFHOST_CONTENT", token)

    with caplog.at_level(logging.WARNING, logger=_OTEL_LOGGER):
        enforce_offhost_content_policy(_OFFHOST, source="TEST_SOURCE")

    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "SAMANTHA_ALLOW_OFFHOST_CONTENT" in warnings[0]
    assert "gen_ai.prompt" in warnings[0]
    assert "gen_ai.completion" in warnings[0]


def test_policy_opt_in_warning_names_only_stamped_attributes(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from samantha_server.observability.otel import enforce_offhost_content_policy

    monkeypatch.setenv("SAMANTHA_ALLOW_OFFHOST_CONTENT", "1")
    monkeypatch.setenv("SAMANTHA_STAMP_COMPLETION", "0")

    with caplog.at_level(logging.WARNING, logger=_OTEL_LOGGER):
        enforce_offhost_content_policy(_OFFHOST, source="TEST_SOURCE")

    warning = next(r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)
    assert "gen_ai.prompt" in warning
    assert "gen_ai.completion" not in warning


@pytest.mark.parametrize("token", ["", "0", "false", "maybe", "enabled"])
def test_policy_non_truthy_opt_in_still_raises(monkeypatch: pytest.MonkeyPatch, token: str) -> None:
    from samantha_server.observability.otel import enforce_offhost_content_policy

    monkeypatch.setenv("SAMANTHA_ALLOW_OFFHOST_CONTENT", token)

    with pytest.raises(MisconfiguredEnvironmentError):
        enforce_offhost_content_policy(_OFFHOST, source="TEST_SOURCE")


def test_policy_offhost_raises_when_only_prompt_stamped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from samantha_server.observability.otel import enforce_offhost_content_policy

    monkeypatch.setenv("SAMANTHA_STAMP_COMPLETION", "off")

    with pytest.raises(MisconfiguredEnvironmentError):
        enforce_offhost_content_policy(_OFFHOST, source="TEST_SOURCE")


def test_policy_offhost_raises_when_only_completion_stamped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from samantha_server.observability.otel import enforce_offhost_content_policy

    monkeypatch.setenv("SAMANTHA_STAMP_PROMPT", "off")

    with pytest.raises(MisconfiguredEnvironmentError):
        enforce_offhost_content_policy(_OFFHOST, source="TEST_SOURCE")


def test_policy_offhost_starts_when_both_stamps_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from samantha_server.observability.otel import enforce_offhost_content_policy

    monkeypatch.setenv("SAMANTHA_STAMP_PROMPT", "off")
    monkeypatch.setenv("SAMANTHA_STAMP_COMPLETION", "off")

    enforce_offhost_content_policy(_OFFHOST, source="TEST_SOURCE")


# ---------------------------------------------------------------------------
# Slice 5: configure_otel wiring (fresh-build path)
# ---------------------------------------------------------------------------


def test_configure_offhost_without_opt_in_raises_before_building_exporter(
    monkeypatch: pytest.MonkeyPatch, fresh_global_provider: list[TracerProvider]
) -> None:
    from samantha_server.observability.otel import configure_otel

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", _OFFHOST)
    exporter_cls = _fake_exporter_class({})

    with (
        patch(_OTLP_PATCH_TARGET, exporter_cls),
        pytest.raises(MisconfiguredEnvironmentError, match="OTEL_EXPORTER_OTLP_ENDPOINT"),
    ):
        configure_otel(CounterRegistry())

    exporter_cls.assert_not_called()
    assert fresh_global_provider == []


def test_configure_offhost_with_opt_in_starts_and_logs_once(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    fresh_global_provider: list[TracerProvider],
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", _OFFHOST)
    monkeypatch.setenv("SAMANTHA_ALLOW_OFFHOST_CONTENT", "1")
    captured: dict[str, Any] = {}

    with caplog.at_level(logging.WARNING, logger=_OTEL_LOGGER):
        _build_provider(captured)

    assert captured["endpoint"] == f"{_OFFHOST}/v1/traces"
    opt_in = [r for r in caplog.records if "SAMANTHA_ALLOW_OFFHOST_CONTENT" in r.getMessage()]
    assert len(opt_in) == 1
    assert len(fresh_global_provider) == 1


def test_configure_loopback_unchanged_and_silent(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    fresh_global_provider: list[TracerProvider],
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", _LOOPBACK)
    captured: dict[str, Any] = {}

    with caplog.at_level(logging.INFO, logger=_OTEL_LOGGER):
        _build_provider(captured)

    assert captured["endpoint"] == f"{_LOOPBACK}/v1/traces"
    assert not caplog.records


def test_configure_offhost_starts_when_both_stamps_disabled(
    monkeypatch: pytest.MonkeyPatch, fresh_global_provider: list[TracerProvider]
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", _OFFHOST)
    monkeypatch.setenv("SAMANTHA_STAMP_PROMPT", "off")
    monkeypatch.setenv("SAMANTHA_STAMP_COMPLETION", "off")
    captured: dict[str, Any] = {}

    _build_provider(captured)

    assert captured["endpoint"] == f"{_OFFHOST}/v1/traces"


def test_configure_offhost_traces_endpoint_bypasses_loopback_generic(
    monkeypatch: pytest.MonkeyPatch, fresh_global_provider: list[TracerProvider]
) -> None:
    """A loopback generic endpoint must not mask an off-host traces endpoint."""
    from samantha_server.observability.otel import configure_otel

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", _LOOPBACK)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", f"{_OFFHOST}/v1/traces")

    with (
        patch(_OTLP_PATCH_TARGET, _fake_exporter_class({})),
        pytest.raises(MisconfiguredEnvironmentError, match="OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"),
    ):
        configure_otel(CounterRegistry())


def test_configure_passes_traces_endpoint_explicitly(
    monkeypatch: pytest.MonkeyPatch, fresh_global_provider: list[TracerProvider]
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", _OFFHOST)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://127.0.0.1:9999/t")
    captured: dict[str, Any] = {}

    _build_provider(captured)

    assert captured["endpoint"] == "http://127.0.0.1:9999/t"


def test_configure_traces_endpoint_alone_builds_exporter(
    monkeypatch: pytest.MonkeyPatch, fresh_global_provider: list[TracerProvider]
) -> None:
    """Valid OTel config: only the traces-specific var set must still export."""
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://127.0.0.1:9999/t")
    captured: dict[str, Any] = {}

    _build_provider(captured)

    assert captured["endpoint"] == "http://127.0.0.1:9999/t"


def test_configure_offhost_traces_endpoint_alone_without_opt_in_raises(
    monkeypatch: pytest.MonkeyPatch, fresh_global_provider: list[TracerProvider]
) -> None:
    from samantha_server.observability.otel import configure_otel

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", f"{_OFFHOST}/v1/traces")

    with (
        patch(_OTLP_PATCH_TARGET, _fake_exporter_class({})),
        pytest.raises(MisconfiguredEnvironmentError, match="OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"),
    ):
        configure_otel(CounterRegistry())


def test_configure_without_endpoint_builds_no_exporter(
    fresh_global_provider: list[TracerProvider],
) -> None:
    from samantha_server.observability.otel import configure_otel

    exporter_cls = _fake_exporter_class({})

    with patch(_OTLP_PATCH_TARGET, exporter_cls):
        configure_otel(CounterRegistry())

    exporter_cls.assert_not_called()


def test_configure_whitespace_generic_endpoint_builds_no_exporter_and_does_not_raise(
    monkeypatch: pytest.MonkeyPatch, fresh_global_provider: list[TracerProvider]
) -> None:
    from samantha_server.observability.otel import configure_otel

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "   ")
    exporter_cls = _fake_exporter_class({})

    with patch(_OTLP_PATCH_TARGET, exporter_cls):
        configure_otel(CounterRegistry())

    exporter_cls.assert_not_called()


# ---------------------------------------------------------------------------
# Slice 6: the policy runs on every configure_otel path
# ---------------------------------------------------------------------------


def test_configure_otel_reuse_path_offhost_without_opt_in_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An already-installed SDK provider must not bypass the policy."""
    from opentelemetry import trace as otel_trace

    from samantha_server.observability.otel import configure_otel

    monkeypatch.setattr(otel_trace, "get_tracer_provider", lambda: TracerProvider())
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", _OFFHOST)

    with pytest.raises(MisconfiguredEnvironmentError, match="OTEL_EXPORTER_OTLP_ENDPOINT"):
        configure_otel(CounterRegistry())


def test_configure_otel_reuse_path_with_opt_in_logs_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from opentelemetry import trace as otel_trace

    from samantha_server.observability.otel import configure_otel

    existing = TracerProvider()
    monkeypatch.setattr(otel_trace, "get_tracer_provider", lambda: existing)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", _OFFHOST)
    monkeypatch.setenv("SAMANTHA_ALLOW_OFFHOST_CONTENT", "1")

    with caplog.at_level(logging.WARNING, logger=_OTEL_LOGGER):
        _tracer, provider, _exporter = configure_otel(CounterRegistry())

    assert provider is existing
    opt_in = [r for r in caplog.records if "SAMANTHA_ALLOW_OFFHOST_CONTENT" in r.getMessage()]
    assert len(opt_in) == 1


def test_lifespan_startup_propagates_policy_error(
    monkeypatch: pytest.MonkeyPatch, fresh_global_provider: list[TracerProvider]
) -> None:
    """The fail-closed error escapes lifespan startup rather than being swallowed."""
    import asyncio

    from samantha_server.api.app import lifespan
    from tests.api.helpers import make_minimal_app_state

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", _OFFHOST)

    class _StubApp:
        class _State:
            engine: object = None

        state = _State()

    async def run_lifespan() -> None:
        with (
            patch(
                "samantha_server.api.lifespan.build_app_state",
                return_value=make_minimal_app_state(),
            ),
            patch(_OTLP_PATCH_TARGET, _fake_exporter_class({})),
        ):
            async with lifespan(_StubApp()):  # type: ignore[arg-type]
                pytest.fail("startup must not complete")

    with pytest.raises(MisconfiguredEnvironmentError):
        asyncio.run(run_lifespan())
