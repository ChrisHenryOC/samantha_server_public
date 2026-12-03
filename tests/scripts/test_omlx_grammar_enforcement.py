"""Tests for the grammar-enforcement probe's response handling."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from scripts.probes import omlx_grammar_enforcement

_ARGV = ["probe", "--base-url", "http://x", "--token", "t", "--model", "m"]


def _response(status: int, **kwargs: Any) -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("POST", "http://x"), **kwargs)


def _run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], response: httpx.Response
) -> tuple[int, str, str]:
    monkeypatch.setattr(omlx_grammar_enforcement.httpx, "post", lambda url, **kwargs: response)
    monkeypatch.setattr("sys.argv", _ARGV)
    code = omlx_grammar_enforcement.main()
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_enforced_json_response_exits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    body = {"choices": [{"message": {"content": '{"answer": "yes", "n": 3}'}}]}

    code, out, _ = _run(monkeypatch, capsys, _response(200, json=body))

    assert code == 0
    assert "ENFORCED: True" in out


@pytest.mark.parametrize(
    "body",
    [{"error": "x"}, {"choices": [{"finish_reason": "stop"}]}, {"choices": [{"message": None}]}],
    ids=["no-choices", "no-message", "null-message"],
)
def test_malformed_body_exits_one_with_request_failed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], body: dict[str, Any]
) -> None:
    code, _, err = _run(monkeypatch, capsys, _response(200, json=body))

    assert code == 1
    assert "request failed" in err


def test_http_error_status_prints_the_response_body(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    response = _response(400, text="grammar compile failed: unsupported keyword")

    code, _, err = _run(monkeypatch, capsys, response)

    assert code == 1
    assert "grammar compile failed: unsupported keyword" in err


def test_non_string_content_exits_one_with_request_failed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    body = {"choices": [{"message": {"content": {"answer": "yes", "n": 3}}}]}

    code, out, err = _run(monkeypatch, capsys, _response(200, json=body))

    assert code == 1
    assert "request failed" in err
    assert "ENFORCED: True" not in out


def test_non_json_body_exits_one_with_request_failed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = _run(monkeypatch, capsys, _response(200, text="<html>proxy error</html>"))

    assert code == 1
    assert "request failed" in err


def test_transport_error_exits_one_with_request_failed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom(url: str, **kwargs: Any) -> None:
        raise httpx.ConnectError("down")

    monkeypatch.setattr(omlx_grammar_enforcement.httpx, "post", boom)
    monkeypatch.setattr("sys.argv", _ARGV)

    assert omlx_grammar_enforcement.main() == 1
    assert "request failed" in capsys.readouterr().err
