"""Tests for RawCaptureClient (raw LLM response capture).

Off-by-default harness-side wrapper that mirrors every LLMClient call to a
local JSONL file for multi-model diagnostics. Must not alter the wrapped
response, receipts, or verdicts.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from samantha_server.errors import LLMInferenceError
from samantha_server.llm.client import LLMClient, LLMResponse
from samantha_server.scenarios.raw_capture import RawCaptureClient
from tests.llm.query_response_helpers import free_answer_json

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_inner_stub(response_text: str = "hello world") -> MagicMock:
    """Return a MagicMock(spec=LLMClient) whose calls return a canned LLMResponse."""
    mock = MagicMock(spec=LLMClient)
    mock.model_id = "stub-model"
    canned = LLMResponse(
        text=response_text,
        input_tokens=11,
        output_tokens=7,
        model_id="stub-model",
        latency_us=1234,
        finish_reason="stop",
    )
    mock.complete.return_value = canned
    mock.complete_json.return_value = canned
    return mock


def _read_jsonl(path: Path) -> list[dict]:  # type: ignore[type-arg]
    return [json.loads(line) for line in path.read_text().splitlines() if line]


# ---------------------------------------------------------------------------
# Unit tests
# ---------------------------------------------------------------------------


class TestRawCaptureClientModelId:
    def test_model_id_delegates_to_inner(self, tmp_path: Path) -> None:
        inner = _make_inner_stub()
        client = RawCaptureClient(inner, tmp_path / "capture.jsonl")

        assert client.model_id == "stub-model"


class TestRawCaptureClientComplete:
    def test_returns_identical_response_object(self, tmp_path: Path) -> None:
        inner = _make_inner_stub("free text response")
        path = tmp_path / "capture.jsonl"
        client = RawCaptureClient(inner, path)

        result = client.complete("some prompt", max_tokens=50, temperature=0.1)

        assert result is inner.complete.return_value
        inner.complete.assert_called_once_with("some prompt", max_tokens=50, temperature=0.1)

    def test_writes_one_record_with_expected_fields(self, tmp_path: Path) -> None:
        inner = _make_inner_stub("free text response")
        path = tmp_path / "capture.jsonl"
        client = RawCaptureClient(inner, path)
        client.label = ("SC-001", 2)

        client.complete("some prompt")

        records = _read_jsonl(path)
        assert len(records) == 1
        record = records[0]
        assert record == {
            "scenario_id": "SC-001",
            "step_index": 2,
            "call": "complete",
            "schema_name": None,
            "model_id": "stub-model",
            "finish_reason": "stop",
            "input_tokens": 11,
            "output_tokens": 7,
            "latency_us": 1234,
            "text": "free text response",
            "error": None,
        }

    def test_writes_null_scenario_fields_when_label_unset(self, tmp_path: Path) -> None:
        inner = _make_inner_stub()
        path = tmp_path / "capture.jsonl"
        client = RawCaptureClient(inner, path)

        client.complete("prompt")

        record = _read_jsonl(path)[0]
        assert record["scenario_id"] is None
        assert record["step_index"] is None


class TestRawCaptureClientCompleteJson:
    def test_returns_identical_response_object(self, tmp_path: Path) -> None:
        inner = _make_inner_stub('{"answer_type": "no_orders"}')
        path = tmp_path / "capture.jsonl"
        client = RawCaptureClient(inner, path)
        messages = [{"role": "user", "content": "hi"}]
        schema = {"type": "object"}

        result = client.complete_json(
            messages,  # type: ignore[arg-type]
            schema=schema,
            schema_name="QueryResponseV1",
            max_tokens=100,
            temperature=0.0,
        )

        assert result is inner.complete_json.return_value
        inner.complete_json.assert_called_once_with(
            messages, schema=schema, schema_name="QueryResponseV1", max_tokens=100, temperature=0.0
        )

    def test_writes_one_record_with_schema_name(self, tmp_path: Path) -> None:
        inner = _make_inner_stub('{"answer_type": "no_orders"}')
        path = tmp_path / "capture.jsonl"
        client = RawCaptureClient(inner, path)
        client.label = ("SC-002", 1)

        client.complete_json(
            [{"role": "user", "content": "hi"}],  # type: ignore[list-item]
            schema={"type": "object"},
            schema_name="QueryResponseV1",
        )

        record = _read_jsonl(path)[0]
        assert record["call"] == "complete_json"
        assert record["schema_name"] == "QueryResponseV1"
        assert record["scenario_id"] == "SC-002"
        assert record["step_index"] == 1
        assert record["text"] == '{"answer_type": "no_orders"}'
        assert record["error"] is None


class TestRawCaptureClientErrorPath:
    def test_complete_reraises_and_writes_error_record(self, tmp_path: Path) -> None:
        inner = MagicMock(spec=LLMClient)
        inner.model_id = "stub-model"
        inner.complete.side_effect = LLMInferenceError(
            model_id="stub-model", cause="boom: sensitive detail"
        )
        path = tmp_path / "capture.jsonl"
        client = RawCaptureClient(inner, path)
        client.label = ("SC-003", 1)

        with pytest.raises(LLMInferenceError):
            client.complete("prompt")

        record = _read_jsonl(path)[0]
        assert record["error"] == "LLMInferenceError"
        assert record["text"] is None
        assert record["finish_reason"] is None
        assert record["input_tokens"] is None
        assert record["output_tokens"] is None
        assert record["latency_us"] is None
        # Never write exception messages (may carry PHI/clinical detail).
        assert "sensitive detail" not in json.dumps(record)

    def test_complete_json_reraises_and_writes_error_record(self, tmp_path: Path) -> None:
        inner = MagicMock(spec=LLMClient)
        inner.model_id = "stub-model"
        inner.complete_json.side_effect = LLMInferenceError(model_id="stub-model", cause="boom")
        path = tmp_path / "capture.jsonl"
        client = RawCaptureClient(inner, path)

        with pytest.raises(LLMInferenceError):
            client.complete_json(
                [{"role": "user", "content": "hi"}],  # type: ignore[list-item]
                schema={"type": "object"},
                schema_name="QueryResponseV1",
            )

        record = _read_jsonl(path)[0]
        assert record["call"] == "complete_json"
        assert record["schema_name"] == "QueryResponseV1"
        assert record["error"] == "LLMInferenceError"


class TestRawCaptureClientFileHandling:
    def test_creates_parent_directories(self, tmp_path: Path) -> None:
        inner = _make_inner_stub()
        path = tmp_path / "nested" / "dir" / "capture.jsonl"
        client = RawCaptureClient(inner, path)

        client.complete("prompt")

        assert path.exists()

    def test_appends_across_multiple_calls(self, tmp_path: Path) -> None:
        inner = _make_inner_stub()
        path = tmp_path / "capture.jsonl"
        client = RawCaptureClient(inner, path)

        client.complete("prompt 1")
        client.complete("prompt 2")

        assert len(_read_jsonl(path)) == 2


class TestRawCaptureClientLabelTiming:
    def test_label_is_read_when_the_call_starts(self, tmp_path: Path) -> None:
        # A dispatch timeout lets replay move on (setting the next label)
        # while this call is still in flight; its record must keep the label
        # that was current when the call started.
        inner = _make_inner_stub()
        path = tmp_path / "capture.jsonl"
        client = RawCaptureClient(inner, path)
        client.label = ("SC-001", 1)
        canned = inner.complete.return_value

        def relabel_then_return(*args: object, **kwargs: object) -> LLMResponse:
            client.label = ("SC-002", 1)
            return canned  # type: ignore[no-any-return]

        inner.complete.side_effect = relabel_then_return

        client.complete("prompt")

        record = _read_jsonl(path)[0]
        assert record["scenario_id"] == "SC-001"
        assert record["step_index"] == 1


class TestRawCaptureClientWriteFailure:
    def test_write_failure_returns_the_response_unchanged(self, tmp_path: Path) -> None:
        inner = _make_inner_stub()
        blocker = tmp_path / "not_a_dir"
        blocker.write_text("")
        client = RawCaptureClient(inner, blocker / "capture.jsonl")

        response = client.complete("prompt")

        assert response is inner.complete.return_value

    def test_write_failure_keeps_the_original_llm_exception(self, tmp_path: Path) -> None:
        inner = MagicMock(spec=LLMClient)
        inner.model_id = "stub-model"
        inner.complete_json.side_effect = LLMInferenceError(model_id="stub-model", cause="boom")
        blocker = tmp_path / "not_a_dir"
        blocker.write_text("")
        client = RawCaptureClient(inner, blocker / "capture.jsonl")

        with pytest.raises(LLMInferenceError):
            client.complete_json(
                [{"role": "user", "content": "hi"}],  # type: ignore[list-item]
                schema={"type": "object"},
                schema_name="QueryResponseV1",
            )


class TestRawCaptureClientFromFactory:
    def test_factory_is_not_called_until_the_first_call(self, tmp_path: Path) -> None:
        inner = _make_inner_stub()
        factory = MagicMock(return_value=inner)

        client = RawCaptureClient.from_factory(factory, tmp_path / "capture.jsonl")

        factory.assert_not_called()
        client.complete("prompt 1")
        client.complete("prompt 2")
        factory.assert_called_once_with()
        assert len(_read_jsonl(tmp_path / "capture.jsonl")) == 2

    def test_factory_failure_on_first_call_propagates_once_with_null_model_id(
        self, tmp_path: Path
    ) -> None:
        # A factory that raises on the first call must not be invoked a second
        # time by the error-record path (which used to read self.model_id,
        # triggering a second build attempt whose exception replaced the
        # original). No client was ever built, so model_id is null.
        factory = MagicMock(side_effect=LLMInferenceError(model_id="x", cause="boom"))
        path = tmp_path / "capture.jsonl"
        client = RawCaptureClient.from_factory(factory, path)

        with pytest.raises(LLMInferenceError):
            client.complete("prompt")

        assert factory.call_count == 1
        records = _read_jsonl(path)
        assert len(records) == 1
        assert records[0]["error"] == "LLMInferenceError"
        assert records[0]["model_id"] is None


class TestRawCaptureClientInit:
    def test_requires_exactly_one_of_inner_or_factory(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError):
            RawCaptureClient(None, tmp_path / "capture.jsonl")  # type: ignore[arg-type]

    def test_rejects_both_inner_and_factory(self, tmp_path: Path) -> None:
        inner = _make_inner_stub()

        with pytest.raises(ValueError):
            RawCaptureClient(
                inner,
                tmp_path / "capture.jsonl",
                factory=lambda: inner,  # type: ignore[call-arg]
            )


# ---------------------------------------------------------------------------
# Integration: replay() with a RawCaptureClient override
# ---------------------------------------------------------------------------


def _write_query_scenario(tmp_path: Path, scenario_id: str, filename: str) -> None:
    """Write a minimal single-step 'query' fixture that routes through the LLM."""
    scenario = {
        "scenario_id": scenario_id,
        "category": "query",
        "description": "raw capture integration test",
        "events": [
            {
                "step": 1,
                "event_type": "clinical_query",
                "event_data": {
                    "patient_name": "TEST, RC",
                    "age": 50,
                    "sex": "M",
                    "specimen_type": "biopsy",
                    "anatomic_site": "breast",
                    "fixative": "formalin",
                    "fixation_time_hours": 24.0,
                    "ordered_tests": ["HER2_IHC"],
                    "priority": "ROUTINE",
                    "billing_info_present": True,
                },
                "expected_output": {
                    "next_state": "ACCESSIONING",
                    "applied_rules": [],
                    "flags": [],
                    "routing_path": "llm",
                },
            }
        ],
        "expected_output": {"answer_type": "no_orders", "order_ids": []},
    }
    subdir = tmp_path / "query"
    subdir.mkdir(exist_ok=True)
    (subdir / filename).write_text(json.dumps(scenario))


def _make_no_orders_stub() -> MagicMock:
    """Stub LLM whose complete_json() always parses to answer_type='no_orders'."""
    payload = free_answer_json("no_orders")
    mock = MagicMock(spec=LLMClient)
    mock.model_id = "stub-model"
    canned = LLMResponse(
        text=payload, input_tokens=10, output_tokens=5, model_id="stub-model", latency_us=500
    )
    mock.complete.return_value = canned
    mock.complete_json.return_value = canned
    return mock


def _fetch_normalized_payloads(db_path: Path) -> list[dict]:  # type: ignore[type-arg]
    """Fetch every receipt's payload_json from *db_path*, minus volatile fields.

    Ordered by receipt_id (ULID: creation-time-ordered), which is stable
    across two runs fed the same scenario files in the same order.
    latency_us is popped because it's wall-clock timing, not decision content.
    """
    import sqlite3

    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute("SELECT payload_json FROM receipts ORDER BY receipt_id").fetchall()
    finally:
        conn.close()
    normalized = []
    for (payload_json,) in rows:
        payload = json.loads(payload_json)
        payload.pop("latency_us", None)
        normalized.append(payload)
    return normalized


class TestRawCaptureIntegrationWithReplay:
    """RawCaptureClient wraps a stub LLM inside replay(); receipts/verdicts unchanged."""

    def _rule_index(self) -> object:
        from samantha_server.rules.loader import RuleIndex, load_rule_specs

        specs_dir = Path(__file__).resolve().parents[2] / "samantha_server" / "rules" / "specs"
        return RuleIndex(load_rule_specs(specs_dir))

    def test_one_jsonl_record_per_llm_call_labeled_by_scenario_and_step(
        self, tmp_path: Path
    ) -> None:
        from samantha_server.scenarios.replay import replay

        corpus_dir = tmp_path / "corpus"
        corpus_dir.mkdir()
        _write_query_scenario(corpus_dir, "SC-RC-001", "sc-rc-001.json")
        _write_query_scenario(corpus_dir, "SC-RC-002", "sc-rc-002.json")

        capture_path = tmp_path / "capture.jsonl"
        stub = _make_no_orders_stub()
        wrapped = RawCaptureClient(stub, capture_path)

        report = replay(
            corpus_dir,
            rule_index=self._rule_index(),  # type: ignore[arg-type]
            _llm_client_override=wrapped,  # type: ignore[arg-type]
        )

        assert report.overall_total == 2
        records = _read_jsonl(capture_path)
        assert len(records) == stub.complete_json.call_count
        assert len(records) == 2
        labels = {(r["scenario_id"], r["step_index"]) for r in records}
        assert labels == {("SC-RC-001", 1), ("SC-RC-002", 1)}

    def test_verdicts_identical_to_unwrapped_run(self, tmp_path: Path) -> None:
        """Wrapping the LLM client in RawCaptureClient must not change pass/fail
        or predicted output — receipts/verdicts unchanged."""
        from samantha_server.scenarios.replay import replay

        corpus_dir = tmp_path / "corpus"
        corpus_dir.mkdir()
        _write_query_scenario(corpus_dir, "SC-RC-001", "sc-rc-001.json")
        _write_query_scenario(corpus_dir, "SC-RC-002", "sc-rc-002.json")

        rule_index = self._rule_index()

        wrapped_receipts_path = tmp_path / "wrapped.db"
        wrapped_stub = _make_no_orders_stub()
        wrapped_report = replay(
            corpus_dir,
            rule_index=rule_index,  # type: ignore[arg-type]
            _llm_client_override=RawCaptureClient(wrapped_stub, tmp_path / "capture.jsonl"),  # type: ignore[arg-type]
            receipts_db_path=wrapped_receipts_path,
        )

        plain_receipts_path = tmp_path / "plain.db"
        plain_stub = _make_no_orders_stub()
        plain_report = replay(
            corpus_dir,
            rule_index=rule_index,  # type: ignore[arg-type]
            _llm_client_override=plain_stub,  # type: ignore[arg-type]
            receipts_db_path=plain_receipts_path,
        )

        def _verdict_shape(report: object) -> list[tuple]:  # type: ignore[type-arg]
            return [
                (
                    v.scenario_id,
                    v.status,
                    tuple((sv.status, sv.predicted, sv.expected) for sv in v.step_verdicts),
                )
                for v in report.scenario_verdicts  # type: ignore[attr-defined]
            ]

        assert _verdict_shape(wrapped_report) == _verdict_shape(plain_report)

        wrapped_payloads = _fetch_normalized_payloads(wrapped_receipts_path)
        plain_payloads = _fetch_normalized_payloads(plain_receipts_path)
        assert wrapped_payloads == plain_payloads
        assert len(wrapped_payloads) == 2


# ---------------------------------------------------------------------------
# CLI: --raw-capture-dir
# ---------------------------------------------------------------------------


def _write_deterministic_scenario(tmp_path: Path, scenario_id: str = "SC-RC-CLI-01") -> None:
    """Minimal deterministic (non-LLM-routed) scenario used to exercise main()
    without needing has_llm_path=True in the corpus itself. Per the raw-capture
    design, --raw-capture-dir wraps the LLM client lazily (RawCaptureClient.from_factory),
    so a deterministic-only run like this one never builds one; tests that need to
    observe the build still monkeypatch _build_llm_client_for_replay.
    """
    subdir = tmp_path / "rule_coverage"
    subdir.mkdir(parents=True, exist_ok=True)
    fixture = {
        "scenario_id": scenario_id,
        "category": "rule_coverage",
        "description": "raw capture CLI test",
        "events": [
            {
                "step": 1,
                "event_type": "order_received",
                "event_data": {
                    "patient_name": "TEST, RC-CLI",
                    "age": 45,
                    "sex": "F",
                    "specimen_type": "biopsy",
                    "anatomic_site": "breast",
                    "fixative": "formalin",
                    "fixation_time_hours": 24.0,
                    "ordered_tests": ["Breast IHC Panel"],
                    "priority": "routine",
                    "billing_info_present": True,
                },
                "expected_output": {
                    "next_state": "ACCEPTED",
                    "applied_rules": ["ACC-008"],
                    "flags": [],
                    "routing_path": "deterministic",
                },
            }
        ],
    }
    (subdir / f"{scenario_id.lower()}.json").write_text(json.dumps(fixture, indent=2))


class TestRawCaptureDirParser:
    def test_default_is_none(self) -> None:
        from samantha_server.scenarios.replay import _build_replay_parser

        parser = _build_replay_parser()
        args = parser.parse_args([str(Path("some_dir"))])

        assert args.raw_capture_dir is None

    def test_accepts_flag_as_path(self, tmp_path: Path) -> None:
        from samantha_server.scenarios.replay import _build_replay_parser

        parser = _build_replay_parser()
        args = parser.parse_args([str(tmp_path), f"--raw-capture-dir={tmp_path / 'raw'}"])

        assert args.raw_capture_dir == tmp_path / "raw"


class TestRawCaptureDirMain:
    def test_flag_passes_raw_capture_client_override_with_expected_path_layout(
        self, tmp_path: Path
    ) -> None:
        import samantha_server.config as cfg
        import samantha_server.scenarios.replay as replay_module
        from samantha_server.scenarios.raw_capture import RawCaptureClient

        _write_deterministic_scenario(tmp_path)
        raw_capture_dir = tmp_path / "raw_capture_out"

        fake_llm = _make_inner_stub()
        build = MagicMock(return_value=fake_llm)
        captured_kwargs: list[dict] = []  # type: ignore[type-arg]

        def fake_replay(*args: object, **kwargs: object) -> object:
            captured_kwargs.append(kwargs)  # type: ignore[arg-type]
            return _make_zero_scenario_report()

        with (
            patch.object(cfg, "LANGFUSE_ENABLED", False),
            patch.object(cfg, "LLM_MODEL_NAME", "my-model"),
            patch.object(replay_module, "_build_llm_client_for_replay", build),
            patch.object(replay_module, "replay", fake_replay),
        ):
            exit_code = replay_module.main(
                [
                    str(tmp_path),
                    f"--raw-capture-dir={raw_capture_dir}",
                    "--no-warm-up",
                ]
            )
            # A deterministic-only run makes no LLM call, so the flag must
            # not build a client (that would need a live LLM config).
            build.assert_not_called()
            override = captured_kwargs[0]["_llm_client_override"]
            assert isinstance(override, RawCaptureClient)
            assert override.model_id == fake_llm.model_id
            build.assert_called_once_with()

        assert exit_code == 0
        assert len(captured_kwargs) == 1
        expected_parent = raw_capture_dir
        assert override._path.parent.parent == expected_parent  # type: ignore[attr-defined]
        assert override._path.name == "my-model-sweep1.jsonl"  # type: ignore[attr-defined]

    def test_flag_shares_one_stamp_dir_across_sweeps_and_models(self, tmp_path: Path) -> None:
        # Pins the raw_capture_run_stamp computed once in main() (replay.py
        # ~line 2350): every (sweep, model) cell in a --n-sweeps/--models run
        # must land under the same stamp directory, one file per cell.
        import samantha_server.config as cfg
        import samantha_server.scenarios.replay as replay_module

        _write_deterministic_scenario(tmp_path)
        raw_capture_dir = tmp_path / "raw_capture_out"

        captured_kwargs: list[dict] = []  # type: ignore[type-arg]

        def fake_replay(*args: object, **kwargs: object) -> object:
            captured_kwargs.append(kwargs)  # type: ignore[arg-type]
            return _make_zero_scenario_report()

        with (
            patch.object(cfg, "LANGFUSE_ENABLED", False),
            patch.object(replay_module, "replay", fake_replay),
        ):
            exit_code = replay_module.main(
                [
                    str(tmp_path),
                    f"--raw-capture-dir={raw_capture_dir}",
                    "--models=a,b",
                    "--n-sweeps=2",
                    "--no-warm-up",
                ]
            )

        assert exit_code == 0
        assert len(captured_kwargs) == 4
        overrides = [kw["_llm_client_override"] for kw in captured_kwargs]
        assert all(isinstance(o, RawCaptureClient) for o in overrides)
        parents = {o._path.parent for o in overrides}  # type: ignore[attr-defined]
        assert len(parents) == 1
        assert next(iter(parents)).parent == raw_capture_dir
        names = sorted(o._path.name for o in overrides)  # type: ignore[attr-defined]
        assert names == ["a-sweep1.jsonl", "a-sweep2.jsonl", "b-sweep1.jsonl", "b-sweep2.jsonl"]

    def test_without_flag_passes_no_override(self, tmp_path: Path) -> None:
        import samantha_server.config as cfg
        import samantha_server.scenarios.replay as replay_module

        _write_deterministic_scenario(tmp_path)

        captured_kwargs: list[dict] = []  # type: ignore[type-arg]

        def fake_replay(*args: object, **kwargs: object) -> object:
            captured_kwargs.append(kwargs)  # type: ignore[arg-type]
            return _make_zero_scenario_report()

        with (
            patch.object(cfg, "LANGFUSE_ENABLED", False),
            patch.object(replay_module, "replay", fake_replay),
        ):
            exit_code = replay_module.main([str(tmp_path), "--no-warm-up"])

        assert exit_code == 0
        assert len(captured_kwargs) == 1
        assert captured_kwargs[0]["_llm_client_override"] is None


def _make_zero_scenario_report() -> object:
    from samantha_server.scenarios.replay import AccuracyReport

    return AccuracyReport(
        included_accuracy=1.0,
        overall_accuracy=1.0,
        included_total=0,
        overall_total=0,
        included_pass=0,
        overall_pass=0,
        scenario_verdicts=(),
        p99_latency_us=None,
        p99_latency_us_llm=None,
    )
