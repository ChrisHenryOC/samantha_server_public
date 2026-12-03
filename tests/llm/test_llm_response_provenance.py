"""Tests for engine provenance carried on LLMResponse.

LLMResponse carries engine_name, engine_version, chat_template_kwargs and
json_schema_digest so handlers can copy them onto receipt traces without
widening the LLMClient Protocol. Unavailable provenance is "unknown" / None,
never invented.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import httpx

from samantha_server.llm.client import LLMResponse
from tests.llm.test_omlx_grammar_enforced_and_engine_version import (
    _COMPLETIONS_BODY,
    _make_client,
)

_SCHEMA: dict[str, Any] = {"type": "object", "properties": {"b": {"type": "string"}, "a": {}}}
_KWARGS: dict[str, Any] = {"enable_thinking": False}


def _complete_json(client: Any) -> LLMResponse:
    result: LLMResponse = client.complete_json(
        [{"role": "user", "content": "x"}], schema=_SCHEMA, schema_name="t"
    )
    return result


def _with_kwargs(client: Any, kwargs: dict[str, Any] | None) -> Any:
    client._chat_template_kwargs = kwargs
    return client


# Slice 2


def test_llm_response_provenance_defaults_are_unknown_or_none() -> None:
    response = LLMResponse(text="t", input_tokens=1, output_tokens=1, model_id="m", latency_us=1)
    assert response.engine_name == "unknown"
    assert response.engine_version == "unknown"
    assert response.chat_template_kwargs is None
    assert response.json_schema_digest is None


# Slice 3


def test_complete_json_reports_engine_name_and_version_from_probe() -> None:
    response = _complete_json(_make_client())
    assert response.engine_name == "oMLX API"
    assert response.engine_version == "0.6.4"


def test_complete_reports_engine_name_and_version_from_probe() -> None:
    response = _make_client(post_body=_COMPLETIONS_BODY).complete("ping")
    assert response.engine_name == "oMLX API"
    assert response.engine_version == "0.6.4"


def test_failed_engine_probe_reports_unknown() -> None:
    json_client = _make_client(openapi=httpx.Response(503))
    text_client = _make_client(openapi=httpx.Response(503), post_body=_COMPLETIONS_BODY)
    for response in (_complete_json(json_client), text_client.complete("x")):
        assert response.engine_name == "unknown"
        assert response.engine_version == "unknown"


def test_complete_json_reports_chat_template_kwargs_sent() -> None:
    requests: list[httpx.Request] = []
    client = _with_kwargs(_make_client(requests=requests), _KWARGS)
    response = _complete_json(client)
    sent = json.loads(requests[-1].content)
    assert sent["chat_template_kwargs"] == _KWARGS
    assert response.chat_template_kwargs == _KWARGS


def test_complete_reports_chat_template_kwargs_sent() -> None:
    client = _with_kwargs(_make_client(post_body=_COMPLETIONS_BODY), _KWARGS)
    assert client.complete("ping").chat_template_kwargs == _KWARGS


def test_chat_template_kwargs_none_when_omitted_from_request() -> None:
    for kwargs in (None, {}):
        requests: list[httpx.Request] = []
        client = _with_kwargs(_make_client(requests=requests), kwargs)
        response = _complete_json(client)
        assert "chat_template_kwargs" not in json.loads(requests[-1].content)
        assert response.chat_template_kwargs is None
        assert (
            _with_kwargs(_make_client(post_body=_COMPLETIONS_BODY), kwargs)
            .complete("x")
            .chat_template_kwargs
            is None
        )


def test_complete_json_reports_digest_of_schema_sent() -> None:
    requests: list[httpx.Request] = []
    response = _complete_json(_make_client(requests=requests))
    sent_schema = json.loads(requests[-1].content)["response_format"]["json_schema"]["schema"]
    canonical = json.dumps(sent_schema, sort_keys=True, separators=(",", ":"))
    assert response.json_schema_digest == hashlib.sha256(canonical.encode()).hexdigest()


def test_complete_requests_no_schema_so_digest_is_none() -> None:
    response = _make_client(post_body=_COMPLETIONS_BODY).complete("ping")
    assert response.json_schema_digest is None
