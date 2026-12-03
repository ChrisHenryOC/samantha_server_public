# Vendored raw LLM captures

Test data for the multi-model replay report. `results/raw_capture/`
is gitignored, so two records from an earlier capture are vendored here
byte-for-byte (one JSON object per line, as `RawCaptureClient` wrote them).

## `gemma-grammar-on-sweep1.jsonl`

- Source run: `results/raw_capture/gh461-step8-on/20260927T035637Z/gemma-4-26B-A4B-it-MLX-4bit-sweep1.jsonl`
  (lines 7 and 29 of 35).
- Model: `gemma-4-26B-A4B-it-MLX-4bit`, oMLX v0.6.4 with the grammar on. This
  is the "gemma / 0.6.4 / on / 150 / QR-023" row of
  `docs/eval/multi-model-diagnostics-2026-09-27.md`.
- `QR-001` step 1: a passing fixture (the right three order IDs).
- `QR-023` step 1: the failing fixture. The model returns `order_list` with
  an empty `order_ids`, while the fixture expects `ORD-2301`, `ORD-2303` and
  `ORD-2310`: a semantic failure with a wrong ID set. Since the response validators landed, the
  handler refuses that empty `order_list` (`STAGE_PRE_EMPTY_ANSWER`), so
  replay grades it a content failure with no ID comparison.

The capture predates the engine-version fields, so the records carry no engine or
`grammar_enforced` fields. Tests supply those values (`0.6.4`, `True`) from
the diagnostics document when they replay the records.
