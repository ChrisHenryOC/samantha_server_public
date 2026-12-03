"""Every provenance field is set on a new receipt from each success path.

Drives the three handler success paths (free_text query, JSON query, specimen
review) with a stub client that reports full provenance, signs the resulting
receipt, and asserts each provenance field is non-default on the trace AND
present in the signed canonical payload. A second pass drives the same paths
with a stub that reports nothing (failed probe, non-oMLX client) and asserts
the fields are "unknown" / None.

free_text mode legitimately has no grammar and no schema, so grammar_enforced
and json_schema_digest are None there even with full provenance; that is
encoded in _LEGITIMATELY_NONE, not by loosening the assertion.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock

import pytest

from samantha_server.engine.decision import EngineDecision, LLMReviewTrace, QueryTrace
from samantha_server.llm.client import LLMResponse
from tests.llm.specimen_review_helpers import make_mock_llm_review_client
from tests.llm.test_handlers_json_mode import (
    _VALID_JSON,
    _make_ctx,
    _make_free_text_llm_client,
    _make_json_llm_client,
)
from tests.llm.test_specimen_review_json_mode import _make_llm_review_ctx

_PROVENANCE_FIELDS = (
    "engine_name",
    "engine_version",
    "grammar_enforced",
    "chat_template_kwargs",
    "json_schema_digest",
    "profile_version",
)
_UNKNOWN_DEFAULTS: dict[str, Any] = {
    "engine_name": "unknown",
    "engine_version": "unknown",
    "grammar_enforced": None,
    "chat_template_kwargs": None,
    "json_schema_digest": None,
    "profile_version": None,
}
_FULL_PROVENANCE: dict[str, Any] = {
    "engine_name": "oMLX API",
    "engine_version": "0.6.4",
    "grammar_enforced": True,
    "chat_template_kwargs": {"enable_thinking": False},
    "json_schema_digest": "d" * 64,
    "profile_version": 1,
}
_SEED = bytes(range(32))
_FREE_TEXT_NONE = frozenset({"grammar_enforced", "json_schema_digest"})


def _free_text(response: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> EngineDecision:
    from samantha_server import config
    from samantha_server.llm.handlers import handle_clinical_query
    from samantha_server.skills.loader import discover

    monkeypatch.setattr(config, "SAMANTHA_LLM_OUTPUT_MODE", "free_text")
    llm = _make_free_text_llm_client()
    # complete() requests no grammar and no schema, so a real client reports
    # neither; the stub mirrors that rather than relying on the handler to drop them.
    reported = {k: v for k, v in response.items() if k not in _FREE_TEXT_NONE}
    llm.complete.return_value = _with(llm.complete.return_value, reported)
    return handle_clinical_query(_make_ctx(), llm, discover())


def _json_query(response: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> EngineDecision:
    from samantha_server import config
    from samantha_server.llm.handlers import handle_clinical_query
    from samantha_server.skills.loader import discover

    monkeypatch.setattr(config, "SAMANTHA_LLM_OUTPUT_MODE", "json")
    llm = _make_json_llm_client(_VALID_JSON)
    llm.complete_json.return_value = _with(llm.complete_json.return_value, response)
    return handle_clinical_query(_make_ctx(), llm, discover())


def _review(response: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> EngineDecision:
    from samantha_server.llm.handlers import handle_pending_llm_review
    from samantha_server.skills.loader import discover

    llm: MagicMock = make_mock_llm_review_client("accepted")
    llm.complete_json.return_value = _with(llm.complete_json.return_value, response)
    return handle_pending_llm_review(_make_llm_review_ctx(), llm, discover())


def _with(base: LLMResponse, response: dict[str, Any]) -> LLMResponse:
    return base.model_copy(update=response)


_Driver = Callable[[dict[str, Any], pytest.MonkeyPatch], EngineDecision]

# (path driver, trace type, fields that stay None even with full provenance)
_PATHS: list[tuple[_Driver, type, frozenset[str]]] = [
    (_free_text, QueryTrace, _FREE_TEXT_NONE),
    (_json_query, QueryTrace, frozenset()),
    (_review, LLMReviewTrace, frozenset()),
]
_IDS = ["free_text_query", "json_query", "specimen_review"]


def _signed_payload(decision: EngineDecision) -> dict[str, Any]:
    from samantha_server.receipts.signing import sign_decision

    receipt = sign_decision(decision, key_id="v1", signing_key=_SEED)
    payload: dict[str, Any] = json.loads(receipt.canonical_payload_bytes())
    return payload["decision_traces"][0]


@pytest.mark.parametrize(("drive", "trace_type", "legitimately_none"), _PATHS, ids=_IDS)
def test_success_path_sets_every_provenance_field(
    drive: _Driver,
    trace_type: type,
    legitimately_none: frozenset[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = drive(_FULL_PROVENANCE, monkeypatch)

    trace = decision.decision_traces[0]
    assert isinstance(trace, trace_type)
    signed = _signed_payload(decision)
    for field in _PROVENANCE_FIELDS:
        if field in legitimately_none:
            assert getattr(trace, field) is None, field
            assert field not in signed, field
        else:
            assert getattr(trace, field) == _FULL_PROVENANCE[field], field
            assert signed[field] == _FULL_PROVENANCE[field], field


@pytest.mark.parametrize(("drive", "trace_type", "legitimately_none"), _PATHS, ids=_IDS)
def test_unavailable_provenance_is_unknown_or_none(
    drive: _Driver,
    trace_type: type,
    legitimately_none: frozenset[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = drive({}, monkeypatch)

    trace = decision.decision_traces[0]
    assert isinstance(trace, trace_type)
    for field in _PROVENANCE_FIELDS:
        assert getattr(trace, field) == _UNKNOWN_DEFAULTS[field], field
