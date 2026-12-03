# oMLX prefix-cache telemetry — what's reachable, what isn't

> **What this document is.** A focused investigation into what
> per-call prefix-cache telemetry oMLX exposes via its HTTP API. The
> question is load-bearing for the planned KV-cache prefix-hit rate
> improvement: an audit needs per-call hit/miss data to identify which prompt
> structures hurt caching.
>
> **Reproducing.**
>
> ```bash
> set -a && source .env && set +a
> uv run python scripts/probes/omlx_prefix_cache.py
> ```
>
> Run against a live local oMLX with the configured model already loaded
> (run once on a cold start to load the model, then the probe captures
> warm-state behavior).
>
> **Knowledge-base source.** The endpoint-dependent reliability story
> below was anchored by earlier research notes on cache-utilization
> instrumentation in oMLX and Langfuse.
> The probe runs in this doc validated those claims against our local
> oMLX and documented the gap.
>
> **Three-version structure.** This doc captures probe results from
> oMLX v0.3.5.dev1 (pre-upgrade — the version that was running when the
> investigation began), v0.3.8 (the version after the first upgrade and
> this investigation's verification target), and v0.3.9 (the stable release that
> shipped the upstream `/v1/responses` cached_tokens block — verified
> 2026-05-21). The Findings summary table below puts all three
> side-by-side; "Detailed observations" covers v0.3.5 mechanics in
> depth; "v0.3.8 broken-populator evidence" is the empirical v0.3.8
> finding that contradicts the wiki's claim about v0.3.8;
> "v0.3.9 stable empirical verification" documents the populator
> behavior on the v0.3.9 release.
>
> **v0.6.4 (2026-09-27).** A fourth column records the re-probe after the
> v0.6.4 upgrade, now the default install. See "v0.6.4
> verification" below.

## Findings summary

The investigation ran probes against v0.3.5.dev1 (pre-upgrade), v0.3.8 (post-upgrade), and v0.3.9 stable. The v0.3.8 measurements **invalidate the wiki's claim that v0.3.8's `/v1/messages` populator works correctly**. The v0.3.9 measurements **invalidate the v0.3.9 release notes' "Responses cached-tokens" framing** — the field shape from the upstream cached-tokens change ships but the populator is still stub-only.

| Surface | v0.3.5.dev1 (pre-upgrade) | v0.3.8 (post-upgrade) | v0.3.9 (stable) | v0.6.4 (2026-09-27) | Notes |
|---|---|---|---|---|---|
| `/v1/chat/completions` `usage.cached_tokens` | always null | **`prompt_tokens_details.cached_tokens: 0`** (OpenAI-spec block added; still always 0) | block still present; still always 0 | still always 0; **new: `model_load_duration` and `total_time` populated** | Spec-compliant structure added in v0.3.8; populator still broken on v0.3.9. |
| `/v1/messages` `cache_creation_input_tokens` / `cache_read_input_tokens` | always 0 | **`cache_creation_input_tokens` reports prompt-token count on every call (with or without `cache_control`); `cache_read_input_tokens` never fires** | not re-probed on v0.3.9 (the v0.3.8 finding makes this endpoint unviable regardless of populator state on v0.3.9) | `cache_creation_input_tokens` now 0 without `cache_control` (no longer the prompt size on every call); with `cache_control` it still reports the prompt size, and `cache_read_input_tokens` still never fires | **Wiki claim contradicted.** See "v0.3.8 broken-populator evidence" below. Fields are misnamed — they don't measure cache behavior. |
| `/v1/responses` `usage.input_tokens_details.cached_tokens` | block absent | block absent | **block present, `cached_tokens` always 0** even on demonstrably cached warm calls (4.1s → 0.8s = 5× speedup proves the cache works; the field doesn't see it) | block present, `cached_tokens` still 0 | The upstream cached-tokens change added the field shape but the populator wiring is stub-only on v0.3.9 stable. See "v0.3.9 stable empirical verification" below. |
| `/v1/chat/completions` response headers | none | none | none | none (`vary: Origin` and chunked transfer added; no cache headers) | Just `date`, `server: uvicorn`, `content-length`, `content-type`. |
| `/metrics`, `/stats`, `/v1/stats`, etc. | 404 | 404 | 404 (not re-probed; no upstream change to suggest a new endpoint) | 404 (14 paths re-probed; `/openapi.json` lists 113 endpoints) | No Prometheus-style endpoint. |
| `/admin/api/stats` | 401 (auth) | 401 (auth) | 401 (not re-probed) | 401 (auth) | Dashboard's data source for the 87% aggregate; behind admin login. |
| Per-call latency | bimodal cold/warm visible at long prompts | **same: bimodal, ~600ms gap on long prompts; ~10ms variance on short prompts** | **same: 4.1s → 0.8s on identical 700-token prompts (5× speedup) confirms the cache itself works** | **not demonstrated:** the probe's prompts are 15 tokens, and its cold-to-warm gap is 0.15 s, under its own 1 s signal threshold. No long-prompt warm/cold pair was run | Latency proxy works on v0.3.5 to v0.3.9 and was not exercised on v0.6.4; signal floor is prompt-length-dependent (~150ms noise on shared-prefix calls). |
| Langfuse observations / usageDetails | no cache fields | no cache fields | no cache fields | no cache fields (20 observations, 0 cache mentions) | Downstream of samantha_server's stamping; flow blocked at oMLX. |

**Bottom-line truth as of v0.6.4** (unchanged since v0.3.9): no working per-call cache telemetry on any OpenAI-shaped, Anthropic-shaped, or Responses-API-shaped endpoint. The `/admin/api/stats` aggregate (the dashboard's 87% number) remains the only authoritative cache data source, and it still requires reverse-engineering the admin auth flow.

## v0.6.4 verification

Re-probed 2026-09-27 on oMLX v0.6.4 (`/openapi.json` reports `0.6.4`), with
the `[grammar]` extra and Qwen3-Next-80B-A3B-Instruct-4bit, the day it became
the default install. All 7 probes ran.

- **Per-call cache telemetry: still absent, no regression.**
  - `prompt_tokens_details.cached_tokens` (chat completions) and
    `input_tokens_details.cached_tokens` (responses) are both 0.
  - On `/v1/messages`, `cache_read_input_tokens` stays 0 on the call where a
    hit is expected.
- **`/v1/messages` changed shape.** `cache_creation_input_tokens` is now 0
  on a request without `cache_control`; v0.3.8 reported the prompt size
  there. With `cache_control`, it still reports the prompt size (79) on both
  the first and the repeat call, so the field still measures prompt size,
  not cache creation.
- **New on `/v1/chat/completions`:** `usage` now carries
  `model_load_duration` and `total_time`. On the probe's first call they
  were 9.68 s and 21.55 s. That separates a model cold-load from prompt
  processing on a per-call basis, which the latency proxy could not do.
- **Cache hits were not demonstrated on v0.6.4.** Probes 3 and 4 use short
  prompts: a 0.15 s cold-to-warm gap, under the probe's own 1 s threshold.
  The first call took 31.5 s, of which 9.68 s was the model load above; the
  probe does not break down the rest. A long-prompt
  repeat pair, like the v0.3.9 700-token test, was not run, so this doc makes
  no claim about v0.6.4's prefix-cache effectiveness.

## v0.3.8 broken-populator evidence

Hard-stop empirical evidence captured on oMLX v0.3.8 (verified via `/openapi.json` → `info.version: "0.3.8"`):

```text
=== /v1/messages WITH cache_control: ephemeral, 5 back-to-back calls ===
  call 1: latency=1.116s  usage={"input_tokens": 0, "output_tokens": 30,
                                  "cache_creation_input_tokens": 241,
                                  "cache_read_input_tokens": 0}
  call 2: latency=0.454s  ... cache_creation_input_tokens": 241, ...read: 0
  call 3: latency=0.454s  ... cache_creation_input_tokens": 241, ...read: 0
  call 4: latency=0.459s  ... cache_creation_input_tokens": 241, ...read: 0
  call 5: latency=0.453s  ... cache_creation_input_tokens": 241, ...read: 0

=== /v1/messages WITHOUT cache_control, 2 control calls ===
  call 1: latency=0.457s  ... cache_creation_input_tokens": 241, ...read: 0
  call 2: latency=0.454s  ... cache_creation_input_tokens": 241, ...read: 0
```

Three things this proves:

1. **`cache_creation_input_tokens` is misnamed on v0.3.8.** It reports the same value (241) on every call, **including when `cache_control` is absent**. The field is measuring **prompt token count**, not cache-creation events.
2. **`cache_read_input_tokens` never fires** on v0.3.8 — stays at 0 even when there's a clear cache hit by latency (1.1s cold → 0.45s warm, -59%). The KV-prefix cache is working (the latency drop proves it); the field doesn't measure it.
3. **`input_tokens: 0` is consistently wrong** — should be the un-cached prompt token count; reporting 0 doesn't make sense regardless of cache state.

**Net**: the research notes said v0.3.8 added the populator on `/v1/messages`. Our empirical verification says the populator is hooked up to something that reports prompt size — not cache behavior. Field-availability is correct in the notes; populator-correctness is wrong as of v0.3.8 on our installation.

## v0.3.9 stable empirical verification

oMLX v0.3.9 stable shipped 2026-05-21. The release notes explicitly call out upstream oMLX pull request 1008 as "Responses cached-tokens" — implying the `/v1/responses` `usage.input_tokens_details.cached_tokens` block populator would land on stable. That pull request's merge commit subject ("add dummy value to Responses usage field (#1008)") hinted at stub-only behavior; this section verifies which it is.

**Probe shape.** Send the same prompt to `/v1/responses` twice back-to-back. If the populator works, call 1's `cached_tokens` should be 0 (or low) and call 2's should be non-zero ≈ the prompt prefix length.

**Short-prompt probe** (`"hello, world"`, 11 tokens):

```text
call 1: cached_tokens=0
call 2: cached_tokens=0
```

**Long-prompt probe** (700-token identical prompt repeated, large enough that warm-cache speedup is unambiguous):

```text
call 1: latency=4.1s,  cached_tokens=0
call 2: latency=0.8s,  cached_tokens=0
```

Three things this proves:

1. **The prefix cache itself works on v0.3.9.** The 4.1s → 0.8s drop (5× speedup) on identical input is exactly the bimodal cold/warm pattern documented for v0.3.5 and v0.3.8 above. The cache hit is real.
2. **The `cached_tokens` field is present but always 0.** Both probe shapes return the same field structure with `cached_tokens=0` regardless of warm-cache state. The field shape from that upstream change ships in stable; the populator wiring does not.
3. **The release notes' "Responses cached-tokens" framing overpromises.** A reader of the v0.3.9 release notes would reasonably conclude per-call cache visibility is now available on `/v1/responses`; empirically it is not.

**Net for v0.3.9**: same shape as v0.3.8 — field shape is spec-compliant, populator is stub-only or absent. The cache works; the telemetry doesn't reach the API surface.

**Bearer-token survival.** Worth noting alongside the cache finding: v0.3.8 → v0.3.9 source-install upgrade (`git fetch --tags` → `uv pip install -e .` per the oMLX checkout's `LOCAL_NOTES.md`) preserved `~/.omlx/settings.json` and the bearer token. The token-drop stumbling block documented earlier in this repo specifically affects the `.dmg` upgrade path, not the source-install path.

## Detailed observations

### Probe 1 — endpoint discovery

14 paths checked. `/health` (JSON status), `/admin` (HTML dashboard login), and `/openapi.json` (full API spec) return 200. **`/admin/api/stats` returns 401 — confirming the endpoint exists and is gated by admin auth**, and that this is the dashboard's data source for the 87% aggregate hit-rate display.

The conventional metrics/stats paths (`/metrics`, `/stats`, `/v1/stats`, `/api/metrics`, etc.) all 404.

**oMLX version: 0.3.5.dev1** (read from `/openapi.json`'s `info.version`). 85 endpoints documented in the spec.

### Probe 2 — `/v1/chat/completions` response shape

The schema reorganized between v0.3.5 and v0.3.8 but the populator stays broken on both versions.

**v0.3.5.dev1**: 13-field flat `usage` schema, 5 fields populated, 8 null:

```json
"usage": {
  "prompt_tokens": 9,
  "completion_tokens": 3,
  "total_tokens": 12,
  "input_tokens": 9,
  "output_tokens": 3,
  "cached_tokens": null,
  "model_load_duration": null,
  "time_to_first_token": null,
  "total_time": null,
  "prompt_eval_duration": null,
  "generation_duration": null,
  "prompt_tokens_per_second": null,
  "generation_tokens_per_second": null
}
```

**v0.3.8**: `cached_tokens` moved into a `prompt_tokens_details` wrapper block (OpenAI-spec compliant structure):

```json
"usage": {
  "prompt_tokens": 9,
  "completion_tokens": 3,
  "total_tokens": 12,
  "input_tokens": 9,
  "output_tokens": 3,
  "prompt_tokens_details": {
    "cached_tokens": 0,
    "audio_tokens": null
  },
  "model_load_duration": null,
  "time_to_first_token": null,
  "total_time": null,
  "prompt_eval_duration": null,
  "generation_duration": null,
  "prompt_tokens_per_second": null,
  "generation_tokens_per_second": null
}
```

Consistent with the wiki's claim that `cached_tokens` on `/v1/chat/completions` is a confirmed bug across versions through at least v0.3.9.dev2 — the field is reserved but never populated. **v0.3.8 added the spec-compliant structure but didn't add the populator** (the value is now `0` instead of `null` because the field is nested in a non-null object, but neither value is informative). Seven other useful timing fields share the same fate on both versions.

`stream_options.include_usage` was tested as a possible enabler — no effect (and that field is documented for SSE streaming, not relevant for our non-streaming call surface).

### Probe 3 — cold-vs-warm latency (short prompt)

Five consecutive identical short-prompt calls (model already loaded):

| Call | Latency |
|---|---|
| 1 | 0.272s |
| 2 | 0.274s |
| 3 | 0.266s |
| 4 | 0.262s |
| 5 | 0.262s |

Gap ≈ 0.01s. **For short prompts, there is no usable per-call cache signal in latency** — the prefill cost is too small relative to constant per-call overhead to surface a measurable cache benefit.

The earlier cold-start probe (separate session) captured 64.4s on first call (cold model load + first prefill) followed by ~7.9s and ~0.23s warm calls. That signal exists but conflates model-load with prefill.

### Probe 4 — shared vs distinct prefix (long prompt)

With a long shared system prompt (~80 tokens):

| Call | Latency | Note |
|---|---|---|
| A: long system + Q1 | 0.477s | cold prefix |
| B: same long system + Q2 | 0.355s | prefix hit on shared system |
| A-repeat: long system + Q1 | 0.485s | mixed — partial hit? |
| C: short system + same Q | 0.450s | no shared prefix |

B being ~122ms faster than A confirms prefix-cache reuse works. A-repeat being ~130ms slower than B is surprising — possibly LRU eviction of A's specific KV when B ran. **This is the realistic signal floor for the latency proxy on our typical prompt length: ~100–150ms of structural latency variance.** Useful in aggregate; not reliable per-call.

### Probe 5 — `/v1/messages` (Anthropic-compat) cache fields

Two calls to `/v1/messages` with explicit `cache_control: {"type": "ephemeral"}` on the system block:

```json
[cold]  usage: {"input_tokens": 241, "output_tokens": 33,
                "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
[warm]  usage: {"input_tokens": 241, "output_tokens": 33,
                "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
```

**Schema present, populator absent.** Both cache fields stay at 0 even with the explicit `cache_control` marker and a clear latency drop visible at the prefix-cache layer. Per the wiki, v0.3.8 added the populator on this endpoint — our v0.3.5.dev1 is on the wrong side of that boundary.

### Probe 6 — `/v1/responses` (OpenAI Responses API)

```json
usage: {
  "input_tokens": 9,
  "output_tokens": 3,
  "total_tokens": 12,
  "output_tokens_details": {"reasoning_tokens": 0}
}
```

**The `input_tokens_details` wrapper block is absent entirely**, not just empty. Per the wiki, v0.3.9.dev1's upstream cached-tokens change added that block (with `cached_tokens` inside). Our v0.3.5.dev1 predates the change.

### Probe 7 — Langfuse surface check

This probe is automated by `probe_langfuse_surface_check` in `scripts/probes/omlx_prefix_cache.py` (skips gracefully when `LANGFUSE_*` env vars aren't set). Even though our own stamping path doesn't emit cache fields, it was worth verifying Langfuse hadn't quietly inferred or normalized any cache data from the spans we send. Langfuse's `usageDetails` schema is freely keyed — it would happily render `cache_read_input_tokens` / `cache_creation_input_tokens` if we sent them.

Sampled 20 recent GENERATION observations:

```text
observations=20 cache_mentions=0
  meta.attr.gen_ai.request.{max_tokens, model, temperature}
  meta.attr.gen_ai.response.model
  meta.attr.gen_ai.system
  meta.attr.gen_ai.usage.{input_tokens, output_tokens}
  usageDetails.{input, output, total}
```

**Confirmed: Langfuse has no cache fields.** The flow is one-way blocked at the oMLX → samantha_server boundary — both because oMLX (v0.3.5.dev1) doesn't expose the data, and because samantha_server doesn't have the data to emit even if it wanted to.

## Strategy recommendations for the prefix-hit audit (post-v0.3.9 verification)

**Status as of 2026-05-21**: strategy (b) is **dead on v0.3.9 stable** for the same reason it was dead on v0.3.8 — the populator is missing or stub-only. Field shape from the upstream cached-tokens change ships on `/v1/responses`; the field doesn't carry real data. The prefix-hit audit stays on hold, but the gate flips from "wait for v0.3.9 stable" to "wait for an upstream populator fix" — there's no targeted upstream version to pin to.

The strategies as currently understood, for the record:

### (a) Latency proxy via `samantha.latency_us` (no instrumentation, available now)

- Use `samantha.latency_us` as a per-call signal. Bucket by `samantha.scenario_id` (already stamped). Derive skill identity from fixture category.
- **Limit**: ~100–150ms structural noise per call; need N=5 sweep aggregation for statistical confidence. **On short prompts the signal vanishes entirely** (~10ms variance over 5 identical calls in our probe).
- **Effort**: zero.
- **Status**: viable but coarse. Identifies worst-offender skills via aggregate distributions; doesn't pin per-call hit/miss decisions.

### (b) Upgrade oMLX and switch to a cache-emitting endpoint — **dead on v0.3.8 AND v0.3.9; pending upstream populator fix**

- v0.3.8's `/v1/messages` populator is **broken** (`cache_creation_input_tokens` reports prompt size always; `cache_read_input_tokens` never fires). See "v0.3.8 broken-populator evidence" above.
- v0.3.9 stable's `/v1/responses` `usage.input_tokens_details.cached_tokens` is **stub-only** — block present, value always 0 even on demonstrably cached warm calls (5× latency speedup). See "v0.3.9 stable empirical verification" above. The upstream change's framing was field-shape only; the populator hookup remains undone.
- **Reactivation path**: monitor `jundot/omlx` releases for any populator-related fix. No specific PR or upstream tracking issue exists yet (see § "Open upstream gap" below) — file one and watch the same channel for follow-up.

### (c) Scrape `/admin/api/stats` (aggregate only, behind admin login)

- Endpoint exists (401 on probe — auth required). Reverse-engineer `/admin/api/login` → session cookie → `/admin/api/stats` with cookie.
- **Limit**: aggregate only, not per-call. Tells you "the sweep averaged 87% hit rate" but not "which fixtures missed."
- **Effort**: ~half-day.
- **Status**: only authoritative cache data source currently available. Useful as cross-validation but not for per-skill diagnosis.

**Combined recommendation given current state**: strategy (b) is **exhausted on currently-released oMLX** (verified twice — once on v0.3.8, once on v0.3.9 stable). The prefix-hit audit cannot satisfy its current acceptance criteria ("per-skill baseline + at least one structural fix + sweep showing ≥93% hit rate consistently") via per-call data alone. Two paths forward:

1. **File an upstream oMLX bug** citing this doc's v0.3.8 and v0.3.9 evidence sections. The two empirical findings together (broken `/v1/messages` populator, stub-only `/v1/responses` populator) are a clean reproducible case. Track the fix as a new gate.
2. **Re-scope the prefix-hit audit's acceptance criteria** to be satisfiable with the data we *can* get: strategy (a) latency-proxy for per-fixture aggregation (identifies worst-offender skills) PLUS strategy (c) `/admin/api/stats` for the headline hit-rate number (confirms the structural fix moved the floor). The "per-skill baseline" can be expressed as per-fixture latency distributions; the "≥93% hit rate" check uses the dashboard aggregate measured before vs after the fix. This is a real acceptance-criteria change — not just a workaround — and should be recorded on the audit's issue with the new criteria spelled out before any audit work starts.

Strategy (a) alone is **not** sufficient against the original acceptance criteria as written; the criteria require per-skill hit-rate measurements, which the latency proxy can only approximate via aggregate distributions.

## Open upstream gap

As of 2026-05-21, **no open issue on `jundot/omlx`** tracks the `/v1/responses` populator gap. The closest match (oMLX #919, "cached_tokens missing from non-streaming chat/completion responses", closed 2026-04-23) addresses `/v1/chat/completions` and predates the upstream cached-tokens change. A new upstream issue documenting both endpoints' populator gaps is currently the only path to a fix.

## Sibling concerns from the wiki worth tracking

The cache-utilization-instrumentation page surfaces three issues that are tangential to the prefix-hit audit but worth noting:

1. **Qwen3.6 hybrid-attention cache-quality bug** ([oMLX Issue #825](https://github.com/jundot/omlx/issues/825)): prefix cache hits on Qwen3.6 (GatedDeltaNet) models silently corrupt recurrent state and degrade tool-calling. **The cache field reports a hit; the response is wrong.** Relevant to the earlier model survey results — Qwen3.6 was one of the candidates tested. If we ever revisit that candidate, output-quality eval should be gated on whether a cache read happened.
2. **Langfuse attribute-name divergence** ([Langfuse #12245](https://github.com/langfuse/langfuse/issues/12245)): if we ever do start emitting cache attributes on spans, Langfuse's ingestion code looks for `gen_ai.usage.cache_read_tokens` (no dot) while the OTel spec uses `gen_ai.usage.cache_read.input_tokens` (with dot). Spec-correct emitters get silently dropped. Plan ahead for the workaround.
3. **Cache-token double-counting** ([Langfuse #12306](https://github.com/langfuse/langfuse/issues/12306)): cache tokens are double-counted via the OTel path, producing a ~50% artificial cache hit rate. Affects only the OTel ingestion path, not direct API uploads.

These are documented here so a future implementer doesn't re-discover them mid-implementation.

## What was not probed

- **Streaming-mode usage events.** `samantha_server`'s `OMLXClient` is non-streaming; per-event usage on SSE streams is documented for the OpenAI streaming API but irrelevant to our call surface.
- **`/admin/api/stats` behind auth.** Confirmed 401 in the discovery probe; reverse-engineering the auth flow is the prefix-hit audit's strategy (c) investigation, not in scope here.
- **oMLX upgrade impact on the earlier model survey.** Would be the prefix-hit audit's strategy (b) pre-flight check.
- **Per-skill grouping via span attributes.** Skill identity isn't currently stamped on Langfuse spans; that's an instrumentation gap the prefix-hit audit would absorb regardless of which strategy it picks (`samantha.skill_doc_id` on the LLM-call span, derivable from the handler call site).

## References

- Earlier related finding: [`omlx-capabilities.md` § Verdict](omlx-capabilities.md#verdict)
- Probe script: [`scripts/probes/omlx_prefix_cache.py`](../../scripts/probes/omlx_prefix_cache.py)
- oMLX upstream: [pull request 1008](https://github.com/jundot/omlx/pull/1008) (cached_tokens on /v1/responses), [Issue #825](https://github.com/jundot/omlx/issues/825) (hybrid-attention cache bug)
