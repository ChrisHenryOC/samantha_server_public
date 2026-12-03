"""A scripted stub LLM that answers each query fixture with its mapped operation (D14).

``complete_json`` reads the ``<query>`` text from the user message and replies
with a ``QueryResponseV2`` built from ``tests/fixtures/query_operations/mapping.json``,
so replay through the real handler grades the corpus with no model. Keyed by
query text because that is all the handler sends that identifies the fixture;
the two fixtures that share a query (QR-001 and QR-028) share an operation,
which ``build_query_script`` asserts.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from xml.sax.saxutils import unescape

from samantha_server.llm.client import ChatMessage, FinishReason, LLMResponse
from samantha_server.scenarios.variants import load_paraphrases

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_QUERY_RE = re.compile(r"<query>(.*?)</query>", re.DOTALL)
_MODEL_ID = "scripted-query-stub"


def build_query_script() -> dict[str, dict[str, Any]]:
    """Map each query fixture's query text, and its authored paraphrase, to its operation."""
    mapping: dict[str, dict[str, Any]] = json.loads(
        (_FIXTURES / "query_operations" / "mapping.json").read_text()
    )
    script: dict[str, dict[str, Any]] = {}
    for path in sorted((_FIXTURES / "scenarios" / "query").glob("*.json")):
        fixture = json.loads(path.read_text())
        query = fixture["query"]
        operation = mapping[fixture["scenario_id"]]
        assert script.setdefault(query, operation) == operation, (
            f"{fixture['scenario_id']} shares a query with a fixture mapped to another operation"
        )
    for paraphrase in load_paraphrases(_FIXTURES / "variants" / "query_paraphrases.json"):
        operation = mapping[paraphrase.variant_of]
        assert script.setdefault(paraphrase.query, operation) == operation, (
            f"the paraphrase of {paraphrase.variant_of} collides with a query mapped to"
            " another operation"
        )
    return script


class ScriptedQueryLLM:
    """LLMClient stub: answers a QueryResponseV2 request from ``script``, nothing else."""

    model_id = _MODEL_ID

    def __init__(
        self,
        script: Mapping[str, Mapping[str, Any]] | None = None,
        *,
        finish_reason: FinishReason | None = None,
        grammar_enforced: bool | None = None,
    ) -> None:
        self.finish_reason = finish_reason
        self.grammar_enforced = grammar_enforced
        self.script: Mapping[str, Mapping[str, Any]] = (
            build_query_script() if script is None else script
        )

    def complete(
        self, prompt: str, *, max_tokens: int | None = None, temperature: float | None = None
    ) -> LLMResponse:
        raise AssertionError("ScriptedQueryLLM only answers complete_json for QueryResponseV2")

    def complete_json(
        self,
        messages: list[ChatMessage],
        *,
        schema: dict[str, Any],
        schema_name: str,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        assert schema_name == "QueryResponseV2", schema_name
        user = next(m["content"] for m in messages if m["role"] == "user")
        match = _QUERY_RE.search(user)
        assert match is not None, "no <query> block in the user message"
        operation = self.script[unescape(match.group(1))]
        return LLMResponse(
            text=json.dumps({"reasoning": "scripted", "operation": operation}),
            input_tokens=1,
            output_tokens=1,
            model_id=_MODEL_ID,
            latency_us=500,
            finish_reason=self.finish_reason,
            grammar_enforced=self.grammar_enforced,
        )
