# Production-hardening recommendations

`samantha_server` is a proof of concept, and it will stay one. This
document records what a production release built from it should change,
and why the POC does not need those changes today. It is a set of
recommendations, not a work plan: no code changes are made under
this document or any
follow-up to it.

The input is the 2026-06-09 comprehensive code review (security pass),
plus two items later code reviews added. Code
locations name the file and symbol rather than a line number, because
line numbers drift.

This document complements
[`post-market-monitoring.md` § 5](post-market-monitoring.md#5-poc--production-gap-g14),
which lists the architectural gaps (multi-worker session state, RBAC
identity model, unscoped receipt enumeration). The items here are
narrower: each is a local hardening step on code that already exists.

---

## 1. Why the POC is safe without these changes

Every item below is mitigated today by the deployment topology, not by
code. The POC topology is:

- **Loopback LLM.** oMLX runs on the lab host, so LLM payloads never
  leave the machine.
- **Self-hosted Langfuse on the same host.** Spans, including the
  `gen_ai.prompt` attribute, are exported to an operator-controlled
  collector inside the trust boundary.
- **Single operator.** One person issues RBAC tokens, reads logs, and
  runs the engine. There is no second party to attribute actions to or
  to defend against.
- **Trusted lab boundary.** The API is reached from inside the lab, not
  from an untrusted network.

A recommendation becomes necessary when the topology assumption it
leans on stops holding. § 2 names those conditions; § 3 lists the
recommendations in leverage order.

---

## 2. When the recommendations become necessary

| Trigger | Assumption it breaks | Recommendations that become required |
|---|---|---|
| Deployment beyond the single lab host | Loopback LLM, trusted lab boundary | All of § 3 |
| A second operator or tenant | Single operator | R3, R6, R8, R9, R12 |
| Langfuse moves off-host | Self-hosted Langfuse on the same host | R1, R2, R5 |
| The API binds to a non-loopback interface | Trusted lab boundary | R6, R7, R8, R9 |

Any one trigger is enough. The rows are not exclusive: moving Langfuse
off-host usually happens as part of a wider deployment, which pulls in
everything.

---

## 3. Recommendations, in leverage order

Leverage means how much risk a small change removes. The PHI-boundary
items come first because a PHI leak is the one failure the project's
architectural invariants exist to prevent, and because each of them is
a short change.

| # | Area | Recommendation | Source |
|---|---|---|---|
| R1 | PHI boundary | Fail closed when prompts would leave the host | Review item 1 |
| R2 | PHI boundary | Record exception type names only on spans | Review item 3 |
| R3 | PHI boundary | Stop logging LLM response fragments at DEBUG | Review item 2 |
| R4 | PHI boundary | Scrub frame locals in any error aggregator | Later review |
| R5 | Secrets | Keep Langfuse credentials out of `os.environ` | Review item 7 |
| R6 | API surface | Authenticate the `/readyz` body | Review item 4 |
| R7 | API surface | Enforce the body cap by counting bytes | Review item 5 |
| R8 | API surface | Tighten RBAC token verification | Review item 6 |
| R9 | API surface | Compare dispatch session ids in constant time | Later review |
| R10 | Store | Assert the receipt-store pragmas took effect | Review item 8 |
| R11 | Store | Bound the signing-key caches | Review item 9 |
| R12 | Operations | Make `/version` report Langfuse configuration | Review item 10 |

### R1. Fail closed when prompts would leave the host

**Status.** Implemented. See
[`2026-10-03-offhost-content-export-opt-in.md`](2026-10-03-offhost-content-export-opt-in.md).

**Risk.** `gen_ai.prompt` and `gen_ai.completion` are
stamped on LLM child spans by default, and they carry the free-text
clinical query and the model output. The stamping happens in
`observability/otel.py`, in both LLM-call wrappers. Before this change the
only guard against exporting that text off-host was a WARNING that
carried on. The `SAMANTHA_STAMP_PROMPT` opt-out is default-on, so an
unset or mistyped variable leaves stamping enabled.

**Why the POC is safe.** The corpus is synthetic and Langfuse runs
inside the lab network. The PHI-boundary invariant in
[`CLAUDE.md`](../../CLAUDE.md) holds by topology plus an explicit opt-in.

**Resolution.** Every OTLP exporter (`configure_otel` and the replay
Langfuse exporter) validates the effective destination and raises
`MisconfiguredEnvironmentError` when it is not loopback and either
attribute is stamped, unless `SAMANTHA_ALLOW_OFFHOST_CONTENT` is set.
Disabling both stamps (`SAMANTHA_STAMP_PROMPT=0`,
`SAMANTHA_STAMP_COMPLETION=0`) also starts. The opt-in is logged at
every startup. The `order_id` pass-through is unchanged: it is a
synthetic LIS identifier, not PHI.

### R2. Record exception type names only on spans

**Risk.** Both LLM-call wrappers in `observability/otel.py` call
`span.record_exception(exc)`, which serializes the exception message,
stack trace, and cause chain into an exported span event. The
exporter-side helper `_summarize_exception` is careful about what it
logs, but `record_exception` bypasses it. A future `httpx` or client
change that puts a request header or payload excerpt into an exception
message would be exported verbatim, including a possible
`Authorization` header or prompt fragment.

**Why the POC is safe.** The spans stay on the lab host (R1), and the
current exception types do not carry payload or credential text.

**Recommendation.** Replace `span.record_exception(exc)` with an event
that carries only `type(exc).__name__`, matching the
`span.set_status(StatusCode.ERROR, type(exc).__name__)` call next to
it. Full tracebacks belong in the local log, not the exported trace.

### R3. Stop logging LLM response fragments at DEBUG

**Risk.** On a JSON parse failure, `llm/handlers.py` logs the first 120
characters of the model output at DEBUG, in two places (the raw body
fragment and the post-strip parsed fragment). Model output is derived
from PHI-bearing context, so a deployment that runs at DEBUG writes
PHI-adjacent text to disk, outside the payload boundary the invariant
protects.

**Why the POC is safe.** The POC runs at INFO, the logs stay on the lab
host, and the single operator is the only reader.

**Recommendation.** Log the fragment length and a salted hash (using
the existing `PHI_HASH_SALT`) instead of the text. If the text itself
is needed for debugging, gate it behind an explicit, separately named
debug-PHI variable that defaults off and that startup logs loudly when
it is on.

### R4. Scrub frame locals in any error aggregator

**Risk.** The shutdown drain loop in `api/lifespan.py` logs with
`exc_info=True` while a `_QueuePayload` is in frame scope, and that
payload's `ctx_dict` carries clinical context. The log message is
static and the exception carries no payload, so the standard logging
path is clean. An error aggregator that records frame locals (Sentry
and similar tools do this by default) would capture `ctx_dict`.

**Why the POC is safe.** No such aggregator is configured.

**Recommendation.** If a production release adds an error aggregator,
configure it to drop frame locals, or add a scrubber that removes any
local holding a `_QueuePayload` or event context. Treat this as a
deployment-configuration checklist item: no code change is needed until
an aggregator is added.

### R5. Keep Langfuse credentials out of `os.environ`

**Risk.** `_seed_langfuse_otlp_headers` in `api/lifespan.py` writes the
Langfuse Basic-auth credential into `OTEL_EXPORTER_OTLP_HEADERS` in the
process environment, because `OTLPSpanExporter()` reads it from there at
construction. Every subprocess the engine spawns inherits the
credential. `get_commit_sha` in `api/health.py` strips the variable
before running `git`, but that protects one call site, not the
process.

**Why the POC is safe.** The engine spawns almost nothing, and the
credential grants write access to a Langfuse instance the operator
already controls.

**Recommendation.** Build the header in memory and pass it to
`OTLPSpanExporter(headers=...)` in `configure_otel`. The comment above
the exporter construction in `observability/otel.py` already names
this as the intended fix. The env-stripping in `get_commit_sha` can
then go.

### R6. Authenticate the `/readyz` body

**Risk.** `/readyz` in `api/health.py` is unauthenticated, and its 200
body reports Langfuse enablement and reachability, whether a drift
webhook is configured, and the full operational counter snapshot. That
is useful reconnaissance for anyone who can reach the port.

**Why the POC is safe.** Only the operator can reach the API.

**Recommendation.** Split the endpoint. Keep `/healthz` open, since
orchestrator liveness probes need it without credentials. Have
`/readyz` return only its status code and a bare status field without a
token, and require `health:read` (the capability `/version` already
uses) for the `components` and `counters` blocks. Orchestrator
readiness probes read only the status code, so they keep working.

### R7. Enforce the body cap by counting bytes

**Risk.** `_BodyCapMiddleware` in `api/app.py` rejects chunked uploads
and oversized `Content-Length` values, but it trusts the declared
length. A client that declares a small length and then sends more can
stream past `MAX_REQUEST_BODY_BYTES` (1 MiB) into memory. The POC
acknowledges this as a concession.

**Why the POC is safe.** The only client is the operator's own tooling.

**Recommendation.** Wrap the ASGI `receive` callable so that it counts
the bytes actually delivered and fails with 413 once the running total
passes the cap, whatever the header said. Keep the header check as the
fast path.

### R8. Tighten RBAC token verification

**Risk.** `_verify_token` in `api/rbac.py` has three soft spots, none of
them exploitable on its own:

- The payload parse, `decoded.split("|")`, relies on the three-way
  unpack to reject extra separators. That fails closed today, but the
  intent is implicit.
- `issued_at` is parsed and then discarded, so a token issued in the
  future (clock skew, or a mis-set issuing host) is accepted.
- The capability value is only compared against the endpoint's
  required capability in `require_capability`. Nothing validates it
  against the set of known capabilities when the MAC is checked.

**Why the POC is safe.** The single operator issues every token with
`issue_token` on the same host, so the payloads are well formed and the
clocks agree.

**Recommendation.** Parse with `split("|", 2)` and validate each field
explicitly. Reject tokens whose `issued_at` is later than now plus a
small skew allowance. Validate the capability against an allowlist
inside `_verify_token`, beside the MAC check, so a malformed capability
is rejected at one point rather than per endpoint.

### R9. Compare dispatch session ids in constant time

**Risk.** `verify_dispatch` in `engine/dispatcher.py` compares
`session_id != dispatch.session_id` with a variable-time `!=` before it
reaches the constant-time `hmac.compare_digest` on the MAC. That is a
timing side channel (CWE-208): a caller can tell a session mismatch
from a MAC mismatch.

**Why the POC is safe.** The dispatch key is process-ephemeral, the
caller is inside the local trust boundary, and the operator
error messages already distinguish the two cases on purpose, so the
timing adds nothing an operator cannot already see.

**Recommendation.** Use
`hmac.compare_digest(session_id.encode(), dispatch.session_id.encode())`
for the session check. If the operator-facing messages still need to
tell the cases apart, keep them in the local log, not the API
response.

### R10. Assert the receipt-store pragmas took effect

**Risk.** In `receipts/store.py`, `_open_audit_conn` runs
`PRAGMA query_only=1` but does not read the value back, so if the pragma
were ever ignored the audit connection could write. It also relies on
the writer connection having already set WAL mode, rather than setting
it itself.

**Why the POC is safe.** SQLite honors both pragmas on the versions the
POC runs, and the writer always opens first.

**Recommendation.** After setting `query_only`, read it back and raise
if it is not `1`. Set `journal_mode=WAL` in `_open_audit_conn` too. The
pragma is idempotent, and setting it removes the dependency on
connection-open order.

### R11. Bound the signing-key caches

**Risk.** `receipts/signing.py` keeps `_signing_key_cache` and
`_verify_key_cache` as unbounded module-level dicts keyed by raw seed
bytes. They hold private key material for the process lifetime, and
nothing limits how many seeds accumulate.

**Why the POC is safe.** The two-key rotation scheme means at most two
or three seeds are ever seen by one process.

**Recommendation.** Construct the current and previous keys once at
startup and pass them where they are needed. If a cache is kept,
bound it (`functools.lru_cache(maxsize=4)`), which is enough for the
rotation window.

### R12. Make `/version` report Langfuse configuration

**Risk.** This is an operability gap, not an exposure. The `/version`
snapshot in `api/health.py` (`_build_config_snapshot`) reports
`LANGFUSE_ENABLED` but not `LANGFUSE_PUBLIC_KEY` or
`LANGFUSE_SECRET_KEY`, so an operator cannot confirm the credentials
are set without reading the environment. `LANGFUSE_BASE_URL` is left
out entirely, because `_looks_like_path` would redact any value
containing `/`, and `LLM_OMLX_BASE_URL` has the same problem.

**Why the POC is safe.** The operator can read the `.env` directly.

**Recommendation.** Add both Langfuse keys to the snapshot. They match
the `KEY` pattern in `_SECRET_PATTERNS`, so they are redacted and report
presence only. Exempt URL-shaped values (`scheme://`) from the path
heuristic so `LANGFUSE_BASE_URL` and `LLM_OMLX_BASE_URL` can be
reported, after stripping any embedded credentials from the URL.

---

## Cross-references

- [`CLAUDE.md`](../../CLAUDE.md) § "Architectural invariants": the
  PHI-boundary invariant, including the `order_id` pass-through,
  which remains intentional.
- [`post-market-monitoring.md`](post-market-monitoring.md) § 5: the
  architectural POC-to-production gap list.
