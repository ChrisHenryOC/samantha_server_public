"""Test support: answer LLM calls from a vendored raw capture.

``CaptureReplayClient`` is an ``LLMClient`` that returns the recorded response
text for the ``(scenario_id, step_index)`` the replay harness labels each step
with (see ``StepLabelled`` in ``samantha_server/scenarios/raw_capture.py``).
Driving the real ``replay()`` with it exercises the production grading path
against a real model's real output, with no live LLM.

The capture predates engine provenance, so the caller supplies it.
It also predates QueryResponseV2: the recorded text is a V1 answer, and the handler now
parses a QueryResponseV2. The client re-wraps a V1 body as the ``free_answer``
variant when it answers, so the vendored bytes stay untouched and the replayed
step still grades the model's own answer_type and ids.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from samantha_server.llm.client import ChatMessage, FinishReason, LLMResponse
from samantha_server.scenarios.replay import AccuracyReport, replay
from samantha_server.scenarios.variants import VARIANT_SEPARATOR
from tests.llm.query_response_helpers import free_answer_json

CAPTURE_DIR = Path(__file__).parent.parent / "fixtures" / "raw_capture"
GEMMA_GRAMMAR_ON_CAPTURE = CAPTURE_DIR / "gemma-grammar-on-sweep1.jsonl"
SCENARIOS_DIR = Path(__file__).parent.parent / "fixtures" / "scenarios"


def _as_v2(text: str) -> str:
    """Wrap a recorded V1 body (answer_type, order_ids, reasoning, caveats) as free_answer."""
    try:
        v1 = json.loads(text)
    except json.JSONDecodeError:
        return text
    if not isinstance(v1, dict) or "answer_type" not in v1:
        return text
    return free_answer_json(
        v1["answer_type"],
        v1.get("order_ids", []),
        reasoning=v1.get("reasoning", ""),
        caveats=v1.get("caveats", ""),
    )


class CaptureReplayClient:
    def __init__(
        self,
        capture_path: Path,
        *,
        engine_name: str,
        engine_version: str,
        grammar_enforced: bool | None,
        profile_version: int | None = None,
    ) -> None:
        self._records: dict[tuple[str, int], dict[str, Any]] = {}
        for line in capture_path.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            self._records[(record["scenario_id"], record["step_index"])] = record
        self._engine_name = engine_name
        self._engine_version = engine_version
        self._grammar_enforced = grammar_enforced
        self._profile_version = profile_version
        self.label: tuple[str, int] | None = None

    @property
    def model_id(self) -> str:
        return str(next(iter(self._records.values()))["model_id"])

    def complete(
        self,
        prompt: str,
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        return self._answer()

    def complete_json(
        self,
        messages: list[ChatMessage],
        *,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        return self._answer()

    def _answer(self) -> LLMResponse:
        assert self.label is not None, "replay harness did not label the step"
        scenario_id, step_index = self.label
        # A variant has no record of its own; it replays its source fixture's
        # recorded answer unchanged, ids and all, so the variant grades what a model
        # that ignored the transform would have produced.
        record = self._records[(scenario_id.split(VARIANT_SEPARATOR)[0], step_index)]
        finish_reason: FinishReason | None = record["finish_reason"]
        return LLMResponse(
            text=_as_v2(record["text"]),
            input_tokens=record["input_tokens"],
            output_tokens=record["output_tokens"],
            model_id=record["model_id"],
            latency_us=record["latency_us"],
            finish_reason=finish_reason,
            grammar_enforced=self._grammar_enforced,
            engine_name=self._engine_name,
            engine_version=self._engine_version,
            profile_version=self._profile_version,
        )


def replay_gemma_capture(
    monkeypatch: pytest.MonkeyPatch,
    scenario_ids: set[str] | None = None,
    *,
    variants: bool = False,
) -> AccuracyReport:
    """Run the real replay() over the vendored gemma captures (QR-001, QR-023)."""
    from samantha_server import config

    monkeypatch.setattr(config, "SAMANTHA_LLM_OUTPUT_MODE", "json")
    client = CaptureReplayClient(
        GEMMA_GRAMMAR_ON_CAPTURE,
        engine_name="omlx",
        engine_version="0.6.4",
        grammar_enforced=True,
    )
    return replay(
        SCENARIOS_DIR,
        _llm_client_override=client,
        include_scenario_ids=scenario_ids or {"QR-001", "QR-023"},
        variants=variants,
    )
