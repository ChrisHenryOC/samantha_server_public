# samantha_server

A reference architecture for **hybrid clinical-order automation**: a
deterministic rule engine that handles the cases it can prove, a local
LLM consulted only at a narrow chokepoint for the cases it cannot, and a
**signed receipt** emitted for every decision so the whole system is
auditable after the fact.

This repository is a sanitized public mirror of the working
`samantha_server` codebase. It accompanies the CONVEX 2026 and YOW 2026
talks and is meant to be read as an architecture, not run as a product.
The full scenario corpus, rule catalog, skill catalog, evaluation
harness, and charting pipeline are all included. The tree as it stood
for CONVEX 2026 (v0.1) is the
[`convex-2026`](https://github.com/ChrisHenryOC/samantha_server_public/tree/convex-2026)
tag.

## What's new in v0.2

v0.1 reached 151/151 on one model. v0.2 reaches it on four:
Qwen3-Next-80B-A3B-Instruct-4bit, gemma-4-31b-it-4bit,
Qwen3.8-27B-MLX-4bit, and Qwen3.6-35B-A3B-4bit.

The change that got there is **typed query operations, executed by the
rules engine**. On the query path the model no longer writes the answer.
It picks one of four operations (`list_orders`, `rank_orders`,
`order_status`, `cannot_answer`) and its arguments; the engine executes
it and computes the order list. The model never writes an answer label
or an order-ID list on that path. The design is in
[`docs/design/query-operations-design.md`](docs/design/query-operations-design.md).

v0.2 also adds a per-model profile registry, engine provenance (engine
version, grammar state, schema digest) in signed receipts, refusals with
a signed receipt for truncated or grammar-unenforced responses, and
variant replay (renamed IDs, distractor orders, paraphrases) outside the
151-scenario count.

**How to read the numbers.** They come from one frozen configuration:
oMLX v0.6.4 with the grammar on, five sweeps (N=5), temperature 0.
"151/151" means every fixture passed in all five sweeps, with zero
unsafe errors on the variants. The corpus is curated and the prompts
were tuned against it, so this is not a deployment failure rate.

## External references

The talk and this codebase draw on a set of external articles, standards,
and guides. The verified, organized list lives in
[`docs/references.md`](docs/references.md).

## Why hybrid

Pure-LLM pipelines are hard to audit and hard to make deterministic.
Pure rule engines cannot handle open-ended natural-language input. The
design here splits the problem:

- **Deterministic path.** Specimen-routing decisions that can be decided
  by rule flow through a rule engine built from a locked vocabulary of
  9 primitives. This path never imports the LLM client. Same input, same
  output, every time.
- **LLM chokepoint.** Only the inputs the deterministic path cannot
  decide (free-text queries, unknown input, hallucination checks) reach
  the LLM, and only through a single gated dispatcher. The LLM proposes;
  the engine still decides.
- **Signed receipts.** Every decision on either path emits a receipt
  signed with an Ed25519 key (libsodium via PyNaCl). A receipt records
  what was decided, by which path, against which rule, over what input
  hash, so any decision can be verified later without re-running it.

A strict **PHI boundary** sits in front of the LLM: patient identifiers
are stripped or hashed before any model payload is built.

## Repository layout

| Path | What lives there |
|------|------------------|
| `samantha_server/engine/` | The rule engine and the `list_applicable_rules` dispatcher gate every transition flows through. |
| `samantha_server/primitives/` | The 9 locked decision primitives (100% test-coverage gated). |
| `samantha_server/rules/specs/` | The rule catalog: one YAML per rule (44 rules). |
| `samantha_server/skills/specs/<name>/SKILL.md` | The LLM-consultable skill catalog (agentskills.io format). |
| `samantha_server/receipts/` | Receipt signing, storage, and audit (`signing.py`, `store.py`, `audit.py`, `schema.sql`). |
| `samantha_server/rules/query_executor.py` | The executor for the typed query operations (`samantha_server/models/query_operations.py`). |
| `samantha_server/llm/` | The LLM client, handlers, and per-model profile registry (local MLX-family models). |
| `samantha_server/scenarios/` | The replay harness that drives the corpus through the real engine. |
| `tests/fixtures/scenarios/` | The 151-scenario evaluation corpus (synthetic data only). |
| `charts/` | The matplotlib charting pipeline; rendered PNGs in `charts/output/`. |

### Where to start reading

- **The primitive vocabulary** (the 9 primitives and why the set is
  locked): [`docs/rule-breakdown/decision-gate.md`](docs/rule-breakdown/decision-gate.md).
- **Rule vs. skill boundary** (when a case is deterministic vs. when it
  goes to the LLM): [`docs/rule-breakdown/rules-vs-skills.md`](docs/rule-breakdown/rules-vs-skills.md).
- **Authoring conventions** for rules and skills:
  [`docs/rule-authoring-methodology.md`](docs/rule-authoring-methodology.md)
  and [`docs/rules/conventions.md`](docs/rules/conventions.md).
- **Worked examples** of the deterministic and LLM paths end to end:
  [`docs/methodology-transcripts/`](docs/methodology-transcripts/).

## Quickstart

This project uses [`uv`](https://docs.astral.sh/uv/). Python 3.12+.

```bash
uv sync --all-extras
cp .env.example .env          # then generate the required keys (see below)
```

For a full from-scratch walkthrough (prerequisites, generating the required
secrets, the deterministic replay, the oMLX LLM path, and the development gate),
see [`docs/INSTALL.md`](docs/INSTALL.md).

> Three secrets (`RECEIPT_SIGNING_KEY`, `PHI_HASH_SALT`, `RBAC_HMAC_KEY`) are
> validated at import, so they are required even for the no-LLM replay below;
> set `LANGFUSE_ENABLED="false"` to run without a Langfuse instance.
> [`docs/INSTALL.md`](docs/INSTALL.md) covers all of this.

### Run the replay harness

The replay harness drives the vendored corpus through the **real**
engine entry point and reports accuracy:

```bash
uv run python -m samantha_server.scenarios.replay tests/fixtures/scenarios/
```

The deterministic categories (`rule_coverage`, `multi_rule`,
`accumulated_state`) run with no LLM and are guaranteed reproducible. The
LLM-path categories (`query`, `unknown_input`, `hallucination`,
`llm_review`) require a local OpenAI-compatible MLX server (oMLX)
configured via `.env`; without one, run the deterministic categories
only. The harness exits non-zero on any regression below the accuracy
gate.

> Note: the gate hooks under `.githooks/` and the local CI script
> `scripts/ci/run.sh` document the maintainer's development gate; they
> are not a turnkey setup for external clones. The default test suite
> needs no oMLX server: tests that call a live model are marked
> (`live_llm`, `local_omlx`) and excluded unless selected with `-m`.

## How to read a receipt

Every decision emits a signed receipt. A receipt is a JSON object whose
core fields record the decision (`decision`, `outcome`, the rule that
fired, the routing path) plus an `event_data_hash` over the input and a
`signature`. The signing key id (`RECEIPT_SIGNING_KEY_ID`) lets a
verifier select the right key, and two-key rolling rotation is supported
so receipts remain verifiable across a key change.

To see real receipts in context, read the worked transcripts in
[`docs/methodology-transcripts/`](docs/methodology-transcripts/) (each
ends with the emitted receipt), and the signing and verification logic in
[`samantha_server/receipts/signing.py`](samantha_server/receipts/signing.py).

## License

[MIT](LICENSE).
