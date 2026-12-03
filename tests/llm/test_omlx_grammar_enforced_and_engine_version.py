"""Tests for LLMResponse.grammar_enforced and the oMLX engine-version probe.

All tests use httpx.MockTransport, and `sys.modules` injection for mlx_lm,
so no live server or optional dependency group is required.
"""

from __future__ import annotations

import logging
import sys
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest

from samantha_server.llm.client import LLMResponse

_MODELS_BODY = {"data": [{"id": "test-model", "object": "model"}], "object": "list"}
_CHAT_BODY = {
    "choices": [{"message": {"content": '{"ok": true}'}}],
    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
}
_COMPLETIONS_BODY = {
    "choices": [{"text": "hi"}],
    "usage": {"prompt_tokens": 3, "completion_tokens": 1},
}
_OPENAPI_BODY = {"openapi": "3.1.0", "info": {"title": "oMLX API", "version": "0.6.4"}}
_SECRET_TOKEN = "super-secret-token-gh470"


def _make_client(
    *,
    post_headers: dict[str, str] | None = None,
    post_body: dict[str, Any] = _CHAT_BODY,
    openapi: Any = None,
    requests: list[httpx.Request] | None = None,
    auth_token: str | None | object = "unset",
) -> Any:
    """Build an OMLXClient whose GET /openapi.json is controlled by *openapi*.

    *openapi* may be a dict (served as 200 JSON), an httpx.Response, an
    Exception (raised), or None (serves _OPENAPI_BODY).
    """
    from samantha_server.llm.omlx_client import OMLXClient

    def _handler(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request)
        if request.method == "POST":
            return httpx.Response(200, json=post_body, headers=post_headers)
        if request.url.path == "/openapi.json":
            if isinstance(openapi, Exception):
                raise openapi
            if isinstance(openapi, httpx.Response):
                return openapi
            return httpx.Response(200, json=_OPENAPI_BODY if openapi is None else openapi)
        return httpx.Response(200, json=_MODELS_BODY)

    transport = httpx.MockTransport(_handler)
    if auth_token == "unset":
        return OMLXClient(_transport=transport)
    return OMLXClient(_transport=transport, auth_token=auth_token)


def _complete_json(client: Any) -> LLMResponse:
    result: LLMResponse = client.complete_json(
        [{"role": "user", "content": "x"}], schema={"type": "object"}, schema_name="t"
    )
    return result


# Slice 1


def test_llm_response_grammar_enforced_defaults_to_none() -> None:
    response = LLMResponse(text="t", input_tokens=1, output_tokens=1, model_id="m", latency_us=1)
    assert response.grammar_enforced is None


# Slices 2-4


def test_complete_json_with_warning_header_is_not_grammar_enforced() -> None:
    client = _make_client(post_headers={"Warning": '299 - "response_format fell back"'})
    assert _complete_json(client).grammar_enforced is False


def test_complete_json_without_warning_header_is_grammar_enforced() -> None:
    assert _complete_json(_make_client()).grammar_enforced is True


@pytest.mark.parametrize(
    "openapi",
    [{"openapi": "3.1.0"}, httpx.Response(503)],
    ids=["missing", "probe-failed"],
)
def test_complete_json_unknown_engine_version_without_header_cannot_tell(openapi: Any) -> None:
    assert _complete_json(_make_client(openapi=openapi)).grammar_enforced is None


def test_complete_json_unknown_engine_version_with_header_is_still_not_enforced() -> None:
    client = _make_client(
        openapi=httpx.Response(503),
        post_headers={"Warning": '299 - "response_format fell back"'},
    )
    assert _complete_json(client).grammar_enforced is False


def test_complete_requests_no_grammar_so_grammar_enforced_is_none() -> None:
    client = _make_client(post_body=_COMPLETIONS_BODY)
    assert client.complete("ping").grammar_enforced is None


# Slice 5


def test_mlx_client_response_grammar_enforced_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = MagicMock()
    tokenizer = MagicMock()
    tokenizer.encode.return_value = [1, 2]
    fake.load = MagicMock(return_value=(MagicMock(), tokenizer))
    fake.generate = MagicMock(return_value="out")
    monkeypatch.setitem(sys.modules, "mlx_lm", fake)
    from samantha_server.llm.mlx_client import MLXClient

    assert MLXClient(model_path="fake-path").complete("ping").grammar_enforced is None


# Slice 6


def test_probe_records_engine_name_and_version() -> None:
    client = _make_client()
    assert client.engine_name == "oMLX API"
    assert client.engine_version == "0.6.4"


# Slice 7


_PROBE_FAILURES = pytest.mark.parametrize(
    "openapi",
    [
        httpx.Response(503, json={"error": "down"}),
        httpx.ConnectError("boom"),
        httpx.Response(200, content=b"<html>not json</html>"),
        httpx.Response(200, json=["not", "an", "object"]),
        {"openapi": "3.1.0"},
        {"info": "not-a-dict"},
        {"info": {"title": 7, "version": 3}},
    ],
    ids=["non-2xx", "transport", "non-json", "non-object", "no-info", "info-not-dict", "non-str"],
)


@_PROBE_FAILURES
def test_probe_failure_records_unknown_and_construction_succeeds(openapi: Any) -> None:
    client = _make_client(openapi=openapi)
    assert client.engine_name == "unknown"
    assert client.engine_version == "unknown"


def test_probe_records_unknown_only_for_missing_value() -> None:
    client = _make_client(openapi={"info": {"title": "oMLX API"}})
    assert client.engine_name == "oMLX API"
    assert client.engine_version == "unknown"


@_PROBE_FAILURES
def test_probe_failure_logs_one_warning(openapi: Any, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="samantha_server.llm.omlx_client"):
        _make_client(openapi=openapi)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "engine probe" in warnings[0].getMessage()


def test_probe_missing_version_logs_warning(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="samantha_server.llm.omlx_client"):
        _make_client(openapi={"info": {"title": "oMLX API"}})
    assert any("engine probe" in r.getMessage() for r in caplog.records)


def test_probe_success_logs_no_warning(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="samantha_server.llm.omlx_client"):
        _make_client()
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_warning_header_logs_fallback_warning(caplog: pytest.LogCaptureFixture) -> None:
    client = _make_client(post_headers={"Warning": '299 - "response_format fell back"'})
    with caplog.at_level(logging.WARNING, logger="samantha_server.llm.omlx_client"):
        _complete_json(client)
    assert any("prompt injection" in r.getMessage() for r in caplog.records)


def test_openapi_probe_sends_auth_header_when_token_set() -> None:
    requests: list[httpx.Request] = []
    _make_client(requests=requests, auth_token="probe-token")
    openapi_reqs = [r for r in requests if r.url.path == "/openapi.json"]
    assert len(openapi_reqs) == 1
    assert openapi_reqs[0].headers.get("Authorization") == "Bearer probe-token"


def test_probe_failure_log_does_not_leak_auth_token(caplog: pytest.LogCaptureFixture) -> None:
    exc = httpx.ConnectError(f"Authorization: Bearer {_SECRET_TOKEN}")
    with caplog.at_level(logging.DEBUG, logger="samantha_server.llm.omlx_client"):
        _make_client(openapi=exc, auth_token=_SECRET_TOKEN)
    assert _SECRET_TOKEN not in caplog.text


# Slice 8


def test_openapi_probe_issued_once_per_client() -> None:
    requests: list[httpx.Request] = []
    client = _make_client(requests=requests)
    _complete_json(client)
    _complete_json(client)
    assert [r.url.path for r in requests].count("/openapi.json") == 1
