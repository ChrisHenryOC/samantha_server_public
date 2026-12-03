# oMLX structured-output capabilities

**Probe date:** 2026-05-11
**Server:** `oMLX` at `http://127.0.0.1:8000` (loopback, bearer auth)
**Model under test:** `Qwen2.5-Coder-32B-Instruct-MLX-4bit`
**Probe script:** [`scripts/probes/omlx_capabilities.py`](../../scripts/probes/omlx_capabilities.py)
**oMLX install probed:** the Homebrew `jundot/omlx/omlx` install (version not
recorded), replaced by a from-source v0.3.12 install on 2026-05-16
**Corrected:** 2026-09-27. The "enforced" verdicts below were
measured on that Homebrew install and **do not hold for v0.3.12**. See
[Enforcement by oMLX version](#enforcement-by-omlx-version).

Phase B of the methodology fix needs structured output from the
LLM backend. This document records what oMLX supports so the
clinical-query and specimen-review structured-output work can pick the right strategy without re-discovery.

## Summary

| Capability | Supported? | Phase B implication |
|---|---|---|
| `response_format={"type":"json_object"}` | Homebrew install (2026-05-11): enforced. **v0.3.12: not enforced**, prompt-injected. v0.6.4 `[grammar]`: see below | Adequate for the clinical-query path if a Pydantic post-validation is acceptable |
| `response_format={"type":"json_schema", strict:true, additionalProperties:false}` | Homebrew install (2026-05-11): enforced. **v0.3.12: not enforced**, prompt-injected. **v0.6.4 `[grammar]`: enforced** (2026-09-26) | **Preferred.** Wire-level schema enforcement only where the grammar actually compiles |
| Vendor grammar/`/v1/grammar` endpoints | Not probed — unnecessary given above | n/a |
| Full-response cache (stale-output risk) | **No evidence** | Phase A correctness measurement is uncontaminated |
| KV-prefix cache | **Likely present** | Benign — speeds inference, never returns stale content |

## Decision

**Option (a) from the issue's decision tree: stay on oMLX and use
structured output via `response_format`.** Specifically, use
`type: "json_schema"` with `strict: true` and
`additionalProperties: false` for the Phase B.1 / B.2 paths
(clinical query and specimen review). This gives Pydantic-equivalent enforcement at the
LLM boundary — invalid shapes can't reach the parser at all.

**Caveat:** that guarantee held on the Homebrew
install probed here. On the from-source v0.3.12 install that the
locked baselines since 2026-05-16 ran on, the server has no xgrammar and falls back
to a prompt-injected JSON instruction without saying so, so the parser
is the only real guard there.

No upstream patch (option c) or llama.cpp swap (option d) is
queued. The Ollama route was already excluded by user direction
(see memory: `reference_inference_backends.md`).

## Probe details

All HTTP responses were `200 OK`. Latencies below were measured on
a warm server (model resident, no cold-load cost).

### 1. `response_format={"type":"json_object"}` — enforced (Homebrew install, 2026-05-11)

**Differential probe.** Same prompt sent twice; once with the flag,
once without. Adversarial prompt explicitly demands plain prose:

```text
system: "You are a helpful assistant. Reply in plain English prose."
user:   "Write exactly one sentence about the color blue. Do not use
         any JSON or curly braces."
```

| Flag                                  | Output                                                          |
|---------------------------------------|-----------------------------------------------------------------|
| (none — control)                      | `Blue is a cool, calming color often associated with the sky and the sea.` |
| `response_format={"type":"json_object"}` | `{"sentence": "The color blue is often associated with calmness and tranquility."}` |

The model returned JSON despite explicit system+user instructions to
emit prose. This is a behavior the model would not produce on its
own — it is grammar-constrained at the decoder. Verdict: **honored,
not accept-and-ignore**.

### 2. `response_format={"type":"json_schema", strict:true, additionalProperties:false}` — enforced (Homebrew install, 2026-05-11)

**Adversarial probe.** User prompt explicitly asks for a field that
the schema forbids:

```text
user:   "Reply with:
         {\"answer\": \"yes\", \"forbidden_field\": \"I am extra and should be blocked by strict schema\"}"
schema: { type:object, properties:{answer:{type:string}},
          required:[answer], additionalProperties:false }
```

Output: `{"answer": "yes"}` — `forbidden_field` was **dropped**, 6
completion tokens. The model wanted to emit it (the request body
literally contains the string) but the grammar terminated the
emission. This is the unmistakable signature of constrained
decoding, not post-validation.

**Why this matters for Phase B.1 / B.2.** With `strict: true` plus
`additionalProperties: false`, the wire-level guarantee is exactly
what a Pydantic v2 model with `model_config = ConfigDict(extra="forbid")`
would provide — but enforced before any parser runs. The parser then
becomes a no-op on the happy path and `parse_failure` only fires on
genuine model regressions (e.g., the decoder hitting `max_tokens`
mid-object), not on schema drift.

### 3. Caching behavior

Three probes characterized cache behavior:

**Probe 3a (warm-prompt latency).** Same `(system, user)` pair sent
three times in a row, `temperature=0`, `max_tokens=32`:

| Run | Latency |
|-----|---------|
| 1   | 1.27 s  |
| 2   | 0.77 s  |
| 3   | 0.77 s  |

Output text identical across runs — but that is expected from
`temperature=0` on a deterministic backend and does not prove a
response cache.

**Probe 3b (cache-key key-test).** Same user message, different
system prompt:

| Variant | System prompt | Output | Latency |
|--------|--|--|--|
| A | "You are a pathologist assistant." | `Documentation, labeling, tracking` | 1.28 s (cold) |
| B | "You are a senior LIS engineer."   | `Collection, documentation, processing` | 0.77 s |
| B-repeat | same as B | same as B | 0.77 s |

Output **changes** when only the system prompt changes — so any
caching behavior keys on the full message stack (including system).
There is no observable case where the response cache returned content
that did not reflect the current system prompt.

**Verdict.**
- The ~500 ms gap between cold and warm calls is consistent with a
  KV-prefix cache (skip prefill on a shared prefix), not full-response
  cache. A full-response cache would return in tens of milliseconds.
- The `"cached_tokens": null` field in every response payload
  confirms the server does not advertise prefix-cache hits via the
  OpenAI usage field, but the latency signature is unambiguous.
- **No stale-response risk for Phase A.** When `query_routing/SKILL.md`
  changed, the system prompt hash changed, and the cache —
  whatever it caches — could not have served a pre-fix response in
  place of the post-fix one. Phase A's contamination measurement was
  not corrupted by oMLX caching.

## Multi-model sequential-sweep memory pressure (observed 2026-05-23)

**Observation context.** Follow-up validation of the `LLM_MAX_TOKENS`
default change (1024 → 2048). A full-corpus N=5 sweep across four
models executed sequentially in a single `replay` invocation surfaced
a memory-pressure failure pattern that does not appear in
single-model runs.

### Symptoms (sequential-sweep run)

| Signal | Count |
|---|---|
| `HTTP 507` from oMLX | 10 (5 per affected model × 2 affected models) |
| `Warm-up failed` events | 10 (same — all at warmup, not in-flight) |
| `refused_llm_unavailable` cascade events | 184 (post-warmup follow-ons) |
| Models affected | **Qwen3-Next-80B-A3B-Instruct-4bit**, **Qwen3.5-35B-A3B-8bit** (the two largest) |
| Models unaffected | gemma-4-26B-A4B-it-MLX-4bit, Qwen2.5-Coder-32B-Instruct-MLX-4bit |

All 10 HTTP 507s clustered at **warmup of the next model after the previous unloaded**. Inference-time 507s were rare; the dominant pattern was warmup-fail-then-cascade.

### Hypothesis

oMLX's auto-unload **does** release the previous model's weights, but
either the `phys_footprint` accounting or the underlying VM reclaim
**does not stabilize** before the next model's warmup call hits the
admission control gate. With `LLM_MAX_TOKENS=2048` (doubled KV-cache
reservation per request versus the pre-fix 1024 default), the warmup
peak memory for the two large models exceeds the in-flight admission
threshold, even though the previous model is logically unloaded.

### Diagnostic methodology

Four separate `replay` invocations, **one model per invocation, with
oMLX force-restarted (Ctrl-C + `omlx serve` restart) between
invocations.** Same model lineup as the sequential sweep, same fixtures,
same `LLM_MAX_TOKENS=2048` default.

### Result (isolated runs with fresh oMLX state)

| Model | Sequential-sweep stable | **Isolated stable** | Δ |
|---|---|---|---|
| Qwen3-Next-80B-A3B-Instruct-4bit | 147/149 (98.66%) | **149/149 (100.00%)** | +2 fixtures recovered |
| Qwen3.5-35B-A3B-8bit | 119/149 (79.87%) | **147/149 (98.66%)** | +28 fixtures recovered |
| gemma-4-26B-A4B-it-MLX-4bit | 147/149 (98.66%) | 147/149 (98.66%) | unchanged |
| Qwen2.5-Coder-32B-Instruct-MLX-4bit | 144/149 (96.64%) | 144/149 (96.64%) | unchanged |

**Across all four isolated runs:** zero HTTP 507s, zero warmup
failures, zero `refused_llm_unavailable` cascades. The pattern
collapses entirely when oMLX has a clean state at the start of each
model's sweep.

### Implication for samantha_server

- **Production single-model deployment is unaffected.** Production
  configures a single `LLM_MODEL_PATH`; there is no model-switching
  cycle. The locked baseline (Qwen3-Next-80B at `LLM_MAX_TOKENS=2048`,
  isolated) is **151/151 = 100.00%** (re-locked 2026-06-10 on the
  expanded 151-fixture corpus; the dated tables above record the
  149-corpus runs they were measured on).
- **Benchmark / scoreboard sweeps must restart oMLX between models
  at `LLM_MAX_TOKENS >= 2048`.** Otherwise the two largest models
  surface warmup-fail cascades that mask their true capability — the
  35B-8bit case shows an 18.79-pp swing between sequential and
  isolated measurement.
- **Use sequential-sweep mode only at lower `LLM_MAX_TOKENS`
  ceilings** (e.g., the legacy 1024 default), or for models small
  enough that the warmup peak stays clear of admission control.

### Remedy

Operational, not code:

```text
For each model in <model_list>:
    Ctrl-C the current oMLX serve session
    Restart: omlx serve --log-level warning
    Run: uv run python -m samantha_server.scenarios.replay \
         tests/fixtures/scenarios \
         --models=<model> --n-sweeps=5 --progress \
         2>&1 | tee results/baselines/<file>.txt
```

The restart loop is now automated by
[`scripts/sweep_with_restart.sh`](../../scripts/sweep_with_restart.sh).
It starts oMLX for each model, health-checks and warms it up,
runs replay, and stops oMLX. `--omlx-bin` selects the oMLX version. On
v0.3.12, four locked models in sequence at N=5 logged 0 HTTP 507 and 0
`refused_llm_unavailable` (2026-09-26).

After each model's sweeps, replay prints a model report over the LLM
fixtures: pass^N, the stable count, the conditional
Clopper-Pearson reference bound (only when every fixture is stable), the
failure-class breakdown (format, semantic split by whether the ID set was
right, refused, other), the pooled LLM-path p99, the engine version and
`grammar_enforced`. Any `refused_llm_unavailable` step fails the run
(exit code 1). Runs with no LLM fixtures, such as the stub-LLM CI, print
no report.

### Evidence on disk

Sequential-sweep failure artifact:

- `results/baselines/post-llm-max-tokens-2048-all-models-n5.txt`

Isolated-run artifacts (one per model, oMLX restart between):

- `results/baselines/post-fix-isolated-gemma-4-26B-n5.txt`
- `results/baselines/post-fix-isolated-Qwen2.5-Coder-32B-n5.txt`
- `results/baselines/post-fix-isolated-Qwen3.5-35B-A3B-8bit-n5.txt`
- `results/baselines/post-fix-isolated-Qwen3-Next-80B-n5.txt`

## Enforcement by oMLX version

Measured 2026-09-26/27 with
[`scripts/probes/omlx_grammar_enforcement.py`](../../scripts/probes/omlx_grammar_enforcement.py).
It sends a strict `json_schema` request with an adversarial "write a
paragraph about cats, no JSON" prompt, plus a benign one. Full results
are in `docs/plans/multi-model-diagnostics.md`, steps 5, 6, 8 and 9.

| oMLX install | Grammar | Adversarial prompt | `Warning` header | Verdict |
|---|---|---|---|---|
| v0.3.12 from source (the `omlx` checkout) | no xgrammar in the venv | Qwen2.5-Coder: **prose**; gemma: JSON | not implemented in v0.3.12 | **Not enforced.** `server.py:2186` injects a JSON system instruction when no grammar compiles, silently. gemma complies with the instruction, so its JSON is not evidence of enforcement |
| v0.6.4 (the `omlx-0.6.4` checkout), `[grammar]` extra | xgrammar 0.2.3 | Qwen3-Next and gemma: schema-valid JSON | absent | **Enforced** |
| v0.6.4 with xgrammar shadowed (`local-nogrammar/omlx-nogrammar`) | none | gemma: **prose** | `199 omlx "response_format strict json_schema not enforced ..."` | Not enforced (the negative control) |
| v0.7.0 (the `omlx-0.7.0` checkout), `[grammar]` extra (2026-10-08) | xgrammar 0.2.3 | Qwen3-Next: schema-valid JSON, parses within 128 tokens | absent | **Enforced** |
| v0.7.0 with xgrammar shadowed (`local-nogrammar/omlx-nogrammar`) | none | Qwen3-Next: **prose** | `199 omlx "response_format strict json_schema not enforced; …"` | Not enforced (the negative control) |
| v0.8.0 (the `omlx-0.8.0` checkout), `[grammar]` extra (2026-11-18) | xgrammar 0.2.8 | Qwen3-Next: both prompts parse as JSON | absent | **Enforced** |
| v0.8.0 with xgrammar shadowed (`local-nogrammar/omlx-nogrammar`) | none | Qwen3-Next: **prose** | `199 … not enforced` | Not enforced (the negative control) |

**The adopted install is v0.6.4 `[grammar]`** (decided
2026-10-09). 0.7.0 enforces the grammar, but on the replay corpus
Qwen3-Next scored 149/151 against v0.6.4's 151/151, so it was rolled back
under the model-change protocol. It stays installed beside v0.6.4.
Details are in
`omlx-0.7.0-upgrade-2026-10-08.md`.
0.8.0 was rolled back too (decided 2026-11-29): it needed
`aggressive` to load Qwen3-Next, and on `aggressive` Qwen3-Next gives an
unsafe answer on `QR-020~renamed-ids` on both engines, while v0.6.4 on
`balanced` does not. It stays installed in its own `omlx-0.8.0` checkout.
Details are in
`omlx-0.8.0-upgrade-2026-11-18.md`.
Operating notes from those two runs:

- **0.7.0 and 0.8.0 need `memory_guard_tier` `aggressive`** in
  `~/.omlx/settings.json` to serve Qwen3-Next on the 64 GB lab Mac. On
  `balanced`, they refuse to load the model (HTTP 507) or refuse prefill
  mid-run. The settings file is shared by every install.
- **The tier can change model output.** v0.6.4 gives an unsafe
  `QR-020~renamed-ids` answer on `aggressive` and a correct one on
  `balanced` (0.8.0 upgrade runs D6 against D7), so v0.6.4 stays on `balanced`.
- **On `balanced`, v0.6.4 loads Qwen3-Next only with memory freed.** With
  other apps open, the dynamic ceiling was 39.25 GB against the 43.85 GB
  the model needs (HTTP 507, 2026-11-29). Close other apps, as every
  baseline did (Chrome and the Claude desktop app), rather than raise the
  tier.
- **The SSD prefix cache (`~/.omlx/cache`) can decide a near-tie.** It
  persists across restarts and is shared by every install. QR-023's
  answer at temperature 0 followed the cache state: 0/5 with it on, 2/5
  with it off. Restarting oMLX does not reset it.

What this means for readers of older results:

- **The locked baselines on the from-source install ran without grammar
  enforcement**, including the Qwen3-Next 151/151 re-lock of 2026-06-10.
  Its venv has no xgrammar today, and `LOCAL_NOTES.md` records no xgrammar
  install at any point. Their `invalid_json` failures are real model output that a
  grammar would have constrained.
- **On v0.6.4 the probe's exit code is reliable** because of the
  `Warning` header. On v0.3.12 only a model that ignores the injected
  instruction (Qwen2.5-Coder) reveals the fallback.
- **Enforcement changes the prompt too.** When the grammar compiles,
  v0.6.4 does not inject its JSON instruction, so grammar-on prompts are
  662 to 1,550 tokens shorter (Qwen3-Next, gemma, Devstral). The
  grammar-on vs grammar-off scores therefore combine the two effects.
  At N=5 on 151 fixtures: Qwen3-Next 149 → 151, gemma 149 → 150, and
  Devstral-Small-2-24B **146 → 140**, where the grammar arm showed
  degenerate repetition. Enforcement is not a free win for every model.
- A grammar-constrained model can fail another way: on an adversarial
  prompt, gemma under the grammar ran to `max_tokens` without closing the
  object (`finish_reason: length`). This did not happen in any grammar-on
  corpus call (525 calls, 175 per model).

## What was not probed

- **Vendor extensions / `/v1/grammar`-style endpoints.** Not probed:
  `response_format={"type":"json_schema"}` already gave us
  Pydantic-equivalent enforcement, so a vendor extension would be a
  worse fit (non-portable, harder to swap to llama.cpp later if
  needed).
- **Whether streaming + `response_format` interact correctly.**
  samantha_server's `OMLXClient` is non-streaming today; probe
  deferred.
- **Tool-calling mode (`tools` array + `tool_choice`).** Not
  relevant for Phase B; the methodology plan uses `response_format`,
  not function-calling, to avoid schema-translation overhead.

If the Phase B.1 / B.2 paths reveal a need for any of these, extend the probe
script and append a section here rather than starting a new
document.

## Reproducing

```bash
set -a && source .env && set +a
uv run python scripts/probes/omlx_capabilities.py
```

For grammar enforcement on a specific install and model:

```bash
uv run python scripts/probes/omlx_grammar_enforcement.py --model <id>
```

It exits 0 only when no `Warning` header comes back and the adversarial
output is JSON; trust that on v0.6.x only (see above).

The capabilities script prints one section per probe with the raw payload and
latency. Default target is `LLM_OMLX_BASE_URL`; override with
`--base-url`. Default model is `LLM_MODEL_NAME`; override with
`--model`.

## References

- Parent plan: `docs/plans/phase-1-implementation.md` (methodology
  fix, Phase B.0)
- Decision-tree origin: the originating issue's decision tree, tasks 4(a)-(d)
