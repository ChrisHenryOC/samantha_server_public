"""Tests for the Langfuse v4 move of the prefix-cache probe's Probe 7.

Langfuse v4 removed GET /api/public/observations; the probe reads the
Observations API v2, which omits field groups that are not requested.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest


class _FakeResponse:
    status_code = 200

    def json(self) -> dict[str, Any]:
        return {
            "data": [
                {"usageDetails": {"input": 5, "output": 2}, "metadata": {"attributes": {"k": "v"}}}
            ],
            "meta": {"cursor": None},
        }


class _PayloadResponse(_FakeResponse):
    def __init__(self, data: list[dict[str, Any]]) -> None:
        self._data = data

    def json(self) -> dict[str, Any]:
        return {"data": self._data, "meta": {"cursor": None}}


def _run_probe(
    monkeypatch: pytest.MonkeyPatch, response: _FakeResponse | None = None
) -> tuple[bool, dict[str, Any]]:
    from scripts.probes import omlx_prefix_cache

    seen: dict[str, Any] = {}

    def _fake_get(url: str, **kwargs: Any) -> _FakeResponse:
        seen["url"] = url
        seen.update(kwargs)
        return response or _FakeResponse()

    monkeypatch.setattr(httpx, "get", _fake_get)
    ok = omlx_prefix_cache.probe_langfuse_surface_check("http://lf:3000", "pk", "sk")
    return ok, seen


def test_langfuse_probe_uses_observations_v2_path(monkeypatch: pytest.MonkeyPatch) -> None:
    ok, seen = _run_probe(monkeypatch)

    assert ok is True
    assert seen["url"] == "http://lf:3000/api/public/v2/observations"


def test_langfuse_probe_requests_generation_fields_and_bounded_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, seen = _run_probe(monkeypatch)

    params = seen["params"]
    assert params["type"] == "GENERATION"
    assert params["limit"] == 20
    assert {"usage", "metadata"} <= set(params["fields"].split(","))
    assert params["fromStartTime"].endswith("Z")


def test_langfuse_probe_empty_observations_is_inconclusive(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ok, _ = _run_probe(monkeypatch, _PayloadResponse([]))

    out = capsys.readouterr().out
    assert ok is False
    assert "no GENERATION observations" in out
    assert "confirms the flow is one-way blocked" not in out


def test_langfuse_probe_tolerates_null_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    ok, _ = _run_probe(monkeypatch, _PayloadResponse([{"usageDetails": None, "metadata": None}]))

    assert ok is True
