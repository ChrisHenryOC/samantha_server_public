"""OMLXClient consults the per-model profile registry.

All tests use httpx.MockTransport; the registry is monkeypatched where a
profile needs knobs the shipped profiles deliberately do not set.
samantha_server.config and the client import inside the helpers: config
refuses to import until the test session's env is in place.
"""

from __future__ import annotations

import json
from types import MappingProxyType
from typing import Any

import httpx
import pytest

from samantha_server.llm import model_profiles
from samantha_server.llm.model_profiles import ModelProfile

_PROFILED_ID = "Qwen3.5-35B-A3B-4bit"
_UNPROFILED_ID = "some-unprofiled-model"
_MESSAGES: list[Any] = [{"role": "user", "content": "hi"}]
_SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False, "required": []}


def _transport(captured: list[dict[str, Any]]) -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"data": []})
        captured.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [{"text": "ok", "message": {"content": "{}"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1},
            },
        )

    return httpx.MockTransport(_handler)


def _client(
    monkeypatch: pytest.MonkeyPatch, model_id: str, **kwargs: Any
) -> tuple[Any, list[dict[str, Any]]]:
    from samantha_server import config
    from samantha_server.llm.omlx_client import OMLXClient

    monkeypatch.setattr(config, "LLM_MODEL_NAME", model_id)
    captured: list[dict[str, Any]] = []
    return OMLXClient(_transport=_transport(captured), **kwargs), captured


def _call(client: Any, path: str, **kwargs: Any) -> Any:
    if path == "complete":
        return client.complete("hi", **kwargs)
    return client.complete_json(_MESSAGES, schema=_SCHEMA, schema_name="s", **kwargs)


@pytest.fixture
def knobbed_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the profiled id a profile that sets both knobs."""
    profile = ModelProfile(
        version=7, chat_template_kwargs=MappingProxyType({"enable_thinking": False}), max_tokens=321
    )
    monkeypatch.setattr(model_profiles, "_PROFILES", MappingProxyType({_PROFILED_ID: profile}))


@pytest.mark.parametrize("path", ["complete", "complete_json"])
def test_profile_kwargs_reach_the_request_body_but_max_tokens_is_the_wrappers(
    monkeypatch: pytest.MonkeyPatch, knobbed_profile: None, path: str
) -> None:
    """The otel span wrappers resolve a profile's max_tokens (one place, so the
    span records what ran); a direct client call falls back to config."""
    from samantha_server import config

    client, captured = _client(monkeypatch, _PROFILED_ID)

    _call(client, path)

    assert captured[0]["max_tokens"] == config.LLM_MAX_TOKENS
    assert captured[0]["chat_template_kwargs"] == {"enable_thinking": False}


@pytest.mark.parametrize("path", ["complete", "complete_json"])
def test_caller_max_tokens_is_sent(
    monkeypatch: pytest.MonkeyPatch, knobbed_profile: None, path: str
) -> None:
    client, captured = _client(monkeypatch, _PROFILED_ID)

    _call(client, path, max_tokens=99)

    assert captured[0]["max_tokens"] == 99


@pytest.mark.parametrize("path", ["complete", "complete_json"])
def test_profile_without_max_tokens_sends_config_default(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    from samantha_server import config

    client, captured = _client(monkeypatch, _PROFILED_ID)

    _call(client, path)

    assert captured[0]["max_tokens"] == config.LLM_MAX_TOKENS
    assert "chat_template_kwargs" not in captured[0]


@pytest.mark.parametrize("path", ["complete", "complete_json"])
def test_unprofiled_id_omits_kwargs_and_sends_config_max_tokens(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    from samantha_server import config

    client, captured = _client(monkeypatch, _UNPROFILED_ID)

    _call(client, path)

    assert captured[0]["max_tokens"] == config.LLM_MAX_TOKENS
    assert "chat_template_kwargs" not in captured[0]


@pytest.mark.parametrize("path", ["complete", "complete_json"])
def test_explicit_kwargs_override_the_profile(
    monkeypatch: pytest.MonkeyPatch, knobbed_profile: None, path: str
) -> None:
    client, captured = _client(monkeypatch, _PROFILED_ID, chat_template_kwargs={"x": 1})

    _call(client, path)

    assert captured[0]["chat_template_kwargs"] == {"x": 1}


@pytest.mark.parametrize("path", ["complete", "complete_json"])
def test_profile_version_is_stamped_on_the_response(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    client, _ = _client(monkeypatch, _PROFILED_ID)

    assert _call(client, path).profile_version == 1


@pytest.mark.parametrize("path", ["complete", "complete_json"])
def test_unprofiled_response_has_no_profile_version(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    client, _ = _client(monkeypatch, _UNPROFILED_ID)

    assert _call(client, path).profile_version is None
