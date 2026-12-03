"""Tests for the union-schema probe (query-operations design D1, D2)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from jsonschema import Draft202012Validator

from scripts.probes import omlx_union_schema

_VALID: dict[str, Any] = {
    "reasoning": "Signouts are the next stage.",
    "operation": {
        "op": "rank_orders",
        "where": {
            "state": ["PATHOLOGIST_SIGNOUT"],
            "state_class": None,
            "priority": None,
            "has_flags": None,
            "rule_failed": None,
        },
        "limit": 3,
    },
}


def _with_operation(**changes: Any) -> dict[str, Any]:
    return {**_VALID, "operation": {**_VALID["operation"], **changes}}


def test_schema_is_valid_draft_2020_12_with_anyof_union() -> None:
    schema = omlx_union_schema._SCHEMA

    Draft202012Validator.check_schema(schema)

    assert schema["required"] == ["reasoning", "operation"]
    assert list(schema["properties"]) == ["reasoning", "operation"]
    operation = schema["properties"]["operation"]
    assert "anyOf" in operation and "oneOf" not in operation
    assert "discriminator" not in operation
    ops = {d["properties"]["op"]["const"] for k, d in schema["$defs"].items() if k != "Where"}
    assert ops == {"list_orders", "rank_orders", "order_status", "cannot_answer", "free_answer"}


def test_schema_accepts_known_good_instance() -> None:
    assert Draft202012Validator(omlx_union_schema._SCHEMA).is_valid(_VALID)


@pytest.mark.parametrize(
    "instance",
    [
        _with_operation(limit=33),
        _with_operation(op="delete_orders"),
        _with_operation(extra="x"),
    ],
    ids=["limit-33", "unknown-op", "extra-property"],
)
def test_schema_rejects_out_of_catalog_instances(instance: dict[str, Any]) -> None:
    assert not Draft202012Validator(omlx_union_schema._SCHEMA).is_valid(instance)


class _FakeResponse:
    def __init__(self, content: str, headers: dict[str, str] | None = None) -> None:
        self.headers = headers or {}
        self._content = content

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return {"choices": [{"message": {"content": self._content}, "finish_reason": "stop"}]}


def _run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    content: str,
    headers: dict[str, str] | None = None,
    sent: list[dict[str, Any]] | None = None,
) -> tuple[int, str]:
    def fake_post(url: str, **kwargs: Any) -> _FakeResponse:
        if sent is not None:
            sent.append(kwargs["json"])
        return _FakeResponse(content, headers)

    monkeypatch.setattr(omlx_union_schema.httpx, "post", fake_post)
    monkeypatch.setattr(
        "sys.argv", ["probe", "--base-url", "http://x", "--token", "t", "--model", "m"]
    )
    code = omlx_union_schema.main()
    return code, capsys.readouterr().out


def test_valid_response_without_warning_exits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _run(monkeypatch, capsys, json.dumps(_VALID))

    assert code == 0
    assert "schema-valid   : True" in out
    assert "UNION ENFORCED: True" in out


def test_request_carries_strict_json_schema(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sent: list[dict[str, Any]] = []

    _run(monkeypatch, capsys, json.dumps(_VALID), sent=sent)

    json_schema = sent[0]["response_format"]["json_schema"]
    assert json_schema["strict"] is True
    assert json_schema["schema"] == omlx_union_schema._SCHEMA


def test_out_of_schema_response_exits_one_with_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    content = json.dumps(_with_operation(limit=500))

    code, out = _run(monkeypatch, capsys, content)

    assert code == 1
    assert "schema-valid   : False" in out
    assert "500" in out
    assert "UNION ENFORCED: False" in out


def test_warning_header_exits_one_and_is_printed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _run(monkeypatch, capsys, json.dumps(_VALID), {"warning": "299 degraded"})

    assert code == 1
    assert "299 degraded" in out


def test_prose_response_exits_one_without_crashing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _run(monkeypatch, capsys, "Cats are lovely.")

    assert code == 1
    assert "parses as JSON : False" in out
    assert "schema-valid   : False" in out


def test_wrong_key_order_is_reported_but_does_not_gate_exit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    swapped = {"operation": _VALID["operation"], "reasoning": _VALID["reasoning"]}

    code, out = _run(monkeypatch, capsys, json.dumps(swapped))

    assert code == 0
    assert "reasoning first: False" in out


def test_reasoning_first_reported_true_for_declared_order(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, out = _run(monkeypatch, capsys, json.dumps(_VALID))

    assert "reasoning first: True" in out


def test_missing_config_exits_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for var in ("LLM_OMLX_BASE_URL", "LLM_OMLX_AUTH_TOKEN", "LLM_MODEL_NAME"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("sys.argv", ["probe"])

    assert omlx_union_schema.main() == 2


def test_http_error_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom(url: str, **kwargs: Any) -> None:
        raise httpx.ConnectError("down")

    monkeypatch.setattr(omlx_union_schema.httpx, "post", boom)
    monkeypatch.setattr(
        "sys.argv", ["probe", "--base-url", "http://x", "--token", "t", "--model", "m"]
    )

    assert omlx_union_schema.main() == 1


def test_out_of_schema_error_names_the_failing_keyword(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _run(monkeypatch, capsys, json.dumps(_with_operation(limit=500)))

    assert code == 1
    assert "500 is greater than the maximum of 32" in out


def test_non_object_json_exits_one_without_crashing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _run(monkeypatch, capsys, "42")

    assert code == 1
    assert "parses as JSON : True" in out
    assert "reasoning first: None" in out


class _EnvelopeResponse(_FakeResponse):
    def json(self) -> dict[str, Any]:
        return {"error": {"message": "grammar compile failed"}}


def test_malformed_200_body_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        omlx_union_schema.httpx, "post", lambda url, **kwargs: _EnvelopeResponse("")
    )
    monkeypatch.setattr(
        "sys.argv", ["probe", "--base-url", "http://x", "--token", "t", "--model", "m"]
    )

    assert omlx_union_schema.main() == 1
    assert "grammar compile failed" in capsys.readouterr().err


def test_state_max_items_tracks_valid_states() -> None:
    from samantha_server.models.context import VALID_STATES

    state = omlx_union_schema._SCHEMA["$defs"]["Where"]["properties"]["state"]["anyOf"][0]

    assert state["maxItems"] == len(VALID_STATES)


def _run_raw(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], response: Any
) -> tuple[int, str]:
    monkeypatch.setattr(omlx_union_schema.httpx, "post", lambda url, **kwargs: response)
    monkeypatch.setattr(
        "sys.argv", ["probe", "--base-url", "http://x", "--token", "t", "--model", "m"]
    )
    code = omlx_union_schema.main()
    return code, capsys.readouterr().err


@pytest.mark.parametrize(
    "body",
    [{"choices": [{"finish_reason": "stop"}]}, {"choices": [{"message": None}]}],
    ids=["no-message", "null-message"],
)
def test_malformed_choice_exits_one_with_request_failed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], body: dict[str, Any]
) -> None:
    response = httpx.Response(200, json=body, request=httpx.Request("POST", "http://x"))

    code, err = _run_raw(monkeypatch, capsys, response)

    assert code == 1
    assert "request failed" in err


def test_null_content_is_reported_as_not_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    body = {"choices": [{"message": {"content": None}, "finish_reason": "stop"}]}
    response = httpx.Response(200, json=body, request=httpx.Request("POST", "http://x"))
    monkeypatch.setattr(omlx_union_schema.httpx, "post", lambda url, **kwargs: response)
    monkeypatch.setattr(
        "sys.argv", ["probe", "--base-url", "http://x", "--token", "t", "--model", "m"]
    )

    assert omlx_union_schema.main() == 1
    assert "parses as JSON : False" in capsys.readouterr().out


def test_http_error_status_prints_the_response_body(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    response = httpx.Response(
        400,
        text="grammar compile failed: unsupported anyOf",
        request=httpx.Request("POST", "http://x"),
    )

    code, err = _run_raw(monkeypatch, capsys, response)

    assert code == 1
    assert "grammar compile failed: unsupported anyOf" in err


def test_non_string_content_exits_one_with_request_failed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    body = {"choices": [{"message": {"content": _VALID}, "finish_reason": "stop"}]}
    response = httpx.Response(200, json=body, request=httpx.Request("POST", "http://x"))

    code, err = _run_raw(monkeypatch, capsys, response)

    assert code == 1
    assert "request failed" in err
