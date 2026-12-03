# Query operations: mapping table and design record

v0.2 plan step 4.1
(`v0.2-plan.md` § 5, phase 4). Written at
`0e03611` (main), against the vendored corpus `tests/fixtures/scenarios/`.

Phase 4 moves the answer to a query out of the model and into the engine:
the model chooses a typed operation and its arguments, and the harness
executes it. This document is the authority the plan defers to. Part 1 maps
each of the 29 query fixtures to an operation. Part 2 records every design
choice 4.2 and 4.4 to 4.6 need, so each runs through `/issue` without a
question. Where this document and the plan's phase 4 design differ, this
document wins (plan § 5, "The mapping table is authoritative").

Inputs it settles against:

- The clinician's answers, all given 2026-10-03 and since applied
  (pre-registration decision log):
  Q2 = P2.A (a ranked list is acceptable where a plain list is expected),
  Q3 = P3.C with the Q3b checklist, Q4 = P4.A with the Q4b checklist.
- The LLM fixture audit and its
  follow-up comment: QR-023 maps to `rule_failed: ACC-006`, QR-026 to the
  two hold states, QR-020 to `rank_orders` with no `limit`.

## Part 1. The mapping table

### Result

**All 29 fixtures map. None is on the fallback.** The plan expected
QR-008 (Q3), and QR-024 and QR-025 (Q2, Q4), to stay on the fallback while
those questions were open; all three were answered before this table was
written, so each maps.

Each row was checked by evaluating its operation on the fixture's own
`orders` and comparing with `expected_output` under the grader's rules
(`scenarios/replay.py`: set equality for `order_list`, sequence equality for
`prioritized_list`, label and subject for `order_status`, label and empty
`order_ids` for `no_orders` and `uncertain`). All 29 matched. The check was a scratch
script, not a test; 4.5's executor tests are the durable version.

### The table

`where` fields not shown are `null`. State names are `current_state`
values. "Derived" is the `answer_type` the fixed table in D9 gives.

| Fixture | Query | Operation and arguments | Derived | Result |
|---------|-------|-------------------------|---------|--------|
| QR-001 | What orders are ready for grossing? | `list_orders(state: [ACCEPTED])` | `order_list` | 101, 103, 105 |
| QR-002 | Which orders are currently going through sample prep? | `list_orders(state: [SAMPLE_PREP_PROCESSING, SAMPLE_PREP_EMBEDDING, SAMPLE_PREP_SECTIONING, SAMPLE_PREP_QC])` | `order_list` | 201, 203, 204, 206 |
| QR-003 | What orders need H&E QC right now? | `list_orders(state: [HE_QC])` | `order_list` | 301, 304 |
| QR-004 | Which cases are waiting for the pathologist to review H&E slides? | `list_orders(state: [PATHOLOGIST_HE_REVIEW])` | `order_list` | 401, 403, 406 |
| QR-005 | Show me orders that are currently undergoing IHC staining. | `list_orders(state: [IHC_STAINING])` | `order_list` | 501, 503 |
| QR-006 | Are any orders on hold right now? | `list_orders(state: [MISSING_INFO_HOLD, RESULTING_HOLD])` | `order_list` | 601, 603, 606 |
| QR-007 | What cases are ready for the pathologist to sign out? | `list_orders(state: [PATHOLOGIST_SIGNOUT])` | `order_list` | 701, 704 |
| QR-008 | Are there any rush orders currently being processed? | `list_orders(state_class: active, priority: rush)` | `order_list` | 801, 803, 806 |
| QR-009 | What's the next step for order ORD-901? | `order_status(order_id: ORD-901)` | `order_status` | 901 |
| QR-010 | What's happening with order ORD-1002? | `order_status(order_id: ORD-1002)` | `order_status` | 1002 |
| QR-011 | Is order ORD-1101 done? | `order_status(order_id: ORD-1101)` | `order_status` | 1101 |
| QR-012 | What's blocking order ORD-1201? | `order_status(order_id: ORD-1201)` | `order_status` | 1201 |
| QR-013 | Where is order ORD-1302 in the workflow? | `order_status(order_id: ORD-1302)` | `order_status` | 1302 |
| QR-014 | Has order ORD-1401 been rejected? | `order_status(order_id: ORD-1401)` | `order_status` | 1401 |
| QR-015 | Why is order ORD-1501 on hold at resulting? | `order_status(order_id: ORD-1501)` | `order_status` | 1501 |
| QR-016 | What flags are affecting order ORD-1603? | `order_status(order_id: ORD-1603)` | `order_status` | 1603 |
| QR-017 | Can order ORD-1703 proceed to signout? | `order_status(order_id: ORD-1703)` | `order_status` | 1703 |
| QR-018 | What needs to happen before order ORD-1804 can be released? | `order_status(order_id: ORD-1804)` | `order_status` | 1804 |
| QR-019 | Why was HER2 testing rejected for order ORD-1905? | `order_status(order_id: ORD-1905)` | `order_status` | 1905 |
| QR-020 | Which grossing orders should I do first? | `rank_orders(state: [ACCEPTED], limit: null)` | `prioritized_list` | 2004, 2002, 2003, 2005, 2001 |
| QR-021 | Rank all orders currently on the IHC bench by urgency. | `rank_orders(state: [IHC_STAINING, IHC_QC, IHC_SCORING], limit: null)` | `prioritized_list` | 2110, 2102, 2103, 2104, 2105, 2101 |
| QR-022 | What are the next three pathology signouts? | `rank_orders(state: [PATHOLOGIST_SIGNOUT], limit: 3)` | `prioritized_list` | 2202, 2204, 2203 |
| QR-023 | Which orders failed the HER2 fixation time requirement? | `list_orders(rule_failed: ACC-006)` | `order_list` | 2301, 2303, 2310 |
| QR-024 | Do any orders need pathologist attention right now? | `list_orders(state: [PATHOLOGIST_HE_REVIEW, SUGGEST_FISH_REFLEX, PATHOLOGIST_SIGNOUT])` | `order_list` | 2401, 2403, 2405, 2407, 2411 |
| QR-025 | Which orders have flags or issues that need resolution? | `list_orders(has_flags: true)` | `order_list` | 2501, 2504, 2506, 2507, 2510 |
| QR-026 | Which orders are in administrative-hold states? | `list_orders(state: [MISSING_INFO_HOLD, RESULTING_HOLD])` | `order_list` | 2601, 2603 |
| QR-027 | Which orders are waiting on external results? | `list_orders(state: [FISH_SEND_OUT])` | `order_list` | 2701, 2703 |
| QR-028 | What orders are ready for grossing? | `list_orders(state: [ACCEPTED])` | `no_orders` (empty) | none |
| QR-029 | Is billing complete for ORD-291? | `cannot_answer(reason: data_not_in_orders)` | `uncertain` | none |

Counts: `list_orders` 14 (the 13 `order_list` fixtures and QR-028),
`rank_orders` 3, `order_status` 11, `cannot_answer` 1. That is plan F6's
split exactly.

### Notes on individual rows

- **QR-005 conflicts with today's skill.** The `query_routing` idiom row
  "in IHC / on the IHC bench / IHC staining" maps all three phrases to the
  three IHC states. Read that way, QR-005 returns ORD-504 (`IHC_QC`) as
  well, which is wrong. The fixture's own reasoning, and the State
  Reference, say "IHC staining" is `IHC_STAINING` alone. 4.6's skill update
  removes "IHC staining" from that row and gives it its own row (D12). The
  incumbent passes QR-005 today by reading the query literally; the conflict
  only becomes load-bearing once the idiom decides an argument.
- **QR-008** uses the new `state_class: active` (D3). Spelling the class
  out as a `state` list would need the model to reproduce all 21 Q3b
  states, and dropping `ACCEPTED` from that list is the exact failure the
  alternates show (pre-registration Q3: Qwen3.5-35B 8-bit and 4-bit omit
  ORD-801, 0/5). That is the growth rule's "fallback measurably fails it".
- **QR-020** has no `limit`: "do first" with no N is the full ranked list
  (audit § Decisions; the skill's No-N rule).
- **QR-023** uses `rule_failed` alone, with no `state`. ACC-006's condition
  selects exactly 2301, 2303 and 2310. Adding `state: [DO_NOT_PROCESS]`
  would give the same answer here but is not what the question asks, and
  `state` alone would wrongly add the decoy ORD-2311. Orders 2307 and 2308
  carry the panel with a null fixation and are excluded by ACC-006's own
  `is_null` guard, as the fixture's reasoning requires.
- **QR-024** follows the Q4b checklist: the three pathologist-action
  states. ORD-2412 (`FISH_SEND_OUT`, still flagged) is out.
- **QR-025** is "any flag present". Every flagged order in the fixture is
  open, so no state restriction is needed. A future fixture with a flagged
  terminal order would be a growth-rule case, not a reason to add one now.
- **QR-009 to QR-019** carry the substance of the answer in `reasoning`,
  which is not graded (audit § Grading notes). The operation only fixes
  the label and the subject.
- **QR-029** maps to `cannot_answer`. The order is not in `RESULTING_HOLD`
  or `MISSING_INFO_HOLD`, so the skill's billing exception does not apply.

### Questions the catalog does not cover

These go to the `free_answer` variant (D1) and today's behaviour: date or
age filters ("orders from the past 3 days"), filters on `specimen_type`,
`anatomic_site` or `ordered_tests`, a filter on one named flag, counts, and
any question that is not about the orders block. No fixture asks one. Each
is added only under the growth rule (plan § 5).

## Part 2. Design record

Each decision names the issue that implements it. "Today" means `0e03611`.

### D1. Response shape: one union, reasoning first (4.2, 4.5, 4.6)

`QueryResponseV2` has two properties, in this order:

1. `reasoning`: string, at most 800 characters. Declared first, so the
   model writes its reasoning before it commits to an operation (plan:
   "the model writes `reasoning` first"; today's V1 declares
   `answer_type` first, F7).
2. `operation`: one of five variants, each an object whose first property
   is `op`, a single-value literal.

| `op` | Other properties | Wire type of each |
|------|------------------|-------------------|
| `list_orders` | `where` | `Where` object (D2) |
| `rank_orders` | `where`, `limit` | `Where`; integer 1 to 32, or null |
| `order_status` | `order_id` | string, 1 to 100 characters |
| `cannot_answer` | `reason` | enum: `data_not_in_orders` |
| `free_answer` | `answer_type`, `order_ids`, `caveats` | V1's types and bounds: the five `ANSWER_TYPES`; up to 32 strings of at most 64 characters; string of at most 200 characters |

`free_answer` is today's `QueryResponseV1` without `reasoning`, which
moves to the top level. It is the fallback as a union variant: the lane
stays single-shot, and an out-of-catalog question gets today's behaviour.

Where the models live, so the executor stays pure (the purity test bans
`samantha_server.llm` imports under `rules/` and `models/`, and 4.5 may add
no `_ALLOWED` entry):

- 4.5 adds `samantha_server/models/query_operations.py` with `Where`,
  `ListOrders`, `RankOrders`, `OrderStatus` and `CannotAnswer`, and the
  literal types their enums use (D2, D3, D5).
- 4.6 adds `FreeAnswer` (it needs `AnswerType`) and `QueryResponseV2` to
  `llm/schemas.py`, composing the 4.5 models.

Wire form, which 4.2 probes and 4.6 sends:

- The union is a plain `anyOf` of `$ref`s into `$defs`. 4.6 declares the
  Pydantic field as a plain `Union` of the five variant models (smart-mode
  validation; each `op` literal makes the variants disjoint), **not** a
  `Field(discriminator="op")` union, because that emits `oneOf` plus an
  OpenAPI `discriminator` keyword that a grammar compiler may reject.
- Strict mode as today: `_make_strict_schema` gives every object
  `additionalProperties: false` and lists every property as required.
  An optional argument is therefore required-and-nullable on the wire
  (`anyOf: [X, {"type": "null"}]`), and `null` means "not given".
- **`required` keeps declaration order for V2.** `_make_strict_schema`
  sorts `required` today, which for V2 would list `operation` before
  `reasoning`. A grammar that orders keys by `required` would then force
  the operation out first and defeat the point of D1. 4.6 builds V2's
  schema with each `required` list in property declaration order
  (`reasoning`, `operation`; `op` first in each variant). The schemas that
  exist today keep their sorted lists, so their `json_schema_digest`
  values do not move.
- **Emission order is a probe check.** 4.2 reports, besides schema
  validity, whether the raw response text has the `reasoning` key before
  the `operation` key, and 4.3 records it. If the grammar does not keep
  that order, 4.3 records it as a finding; the operation is still
  executed, and only the reasoning-first benefit is lost.
- The keyword kinds the probe must exercise: nested `anyOf`, `$ref` into
  `$defs`, `const` (or a one-value `enum`), `enum`, nullable `anyOf`,
  integer `minimum`/`maximum`, array `minItems`/`maxItems`, string
  `maxLength`. 4.2 builds its schema literal from this section and D2. 4.6
  generates the wire schema from its Pydantic models and pins, in a test,
  the shape this section fixes: the property order, the five `op` values,
  each variant's properties, the `where` enums and the bounds. Byte
  equality with the probe's literal is not required.

If 4.3 finds the union is not enforced, the flat form in D10 replaces this
wire form, and everything after parsing is unchanged.

### D2. `where`: a conjunction of five nullable fields (4.5, 4.6)

`Where` has exactly these properties, all required and nullable. A null
field adds no constraint; a `Where` with every field null matches every
order. The fields combine with AND, except that `state_class` wins over
`state` (below).

| Field | Wire type | Meaning | Implemented with |
|-------|-----------|---------|------------------|
| `state` | array of `VALID_STATES` values, 1 to 26 items, or null | `current_state` is one of them | `InEnum(field="current_state", values=...)` |
| `state_class` | enum `active`, or null | `current_state` is in the class (D3) | `InEnum` over the class's states |
| `priority` | enum `rush`, `routine`, or null | `priority` equals it | `Equals(field="priority", value=...)`, after D8's priority check |
| `has_flags` | boolean, or null | `true`: at least one flag; `false`: no flags | executor predicate (D4) |
| `rule_failed` | enum of eligible rule ids (initially `ACC-006`), or null | the rule's resolved condition holds on the order's current fields (D5) | the rule's resolved `when` primitive |

- The enums are written as `Literal` types in `models/query_operations.py`,
  because mypy `--strict` cannot check a `Literal` built at runtime. Each
  has a parity test against its source, the pattern `ANSWER_TYPES` and
  `AnswerType` already use: `StateName` against `VALID_STATES` (all 26),
  `Priority` (`rush`, `routine`) against the keys of D7's `PRIORITY_RANK`,
  `StateClass` against `STATE_CLASSES` (D3), and `RuleFailedId` against
  D5's catalog check. A state added to the vocabulary then fails the parity
  test until the literal is updated.
- Duplicate `state` entries are allowed and harmless.
- `state_class` wins: when both are set, `state` is ignored and the trace
  says so (`operation_state_ignored`). `active` covers every
  non-terminal state, so the only thing an intersection could add is
  removing terminal states from a list, which no fixture asks for, while a
  self-written list beside the class silently drops hold states
  (QR-008~distractor, in a later sweep).
- `flag` (one named flag) is not built: no fixture uses it (plan § 5).

### D3. `state_class: active` is the Q3b checklist (4.5)

`active` is exactly the 21 states ticked in Q3b (decision log, Q3):
`ACCESSIONING`, `MISSING_INFO_HOLD`, `MISSING_INFO_PROCEED`, `ACCEPTED`,
`SAMPLE_PREP_PROCESSING`, `SAMPLE_PREP_EMBEDDING`, `SAMPLE_PREP_SECTIONING`,
`SAMPLE_PREP_QC`, `HE_STAINING`, `HE_QC`, `PATHOLOGIST_HE_REVIEW`,
`IHC_STAINING`, `IHC_QC`, `IHC_SCORING`, `SUGGEST_FISH_REFLEX`,
`FISH_SEND_OUT`, `RESULTING_HOLD`, `RESULTING`, `PATHOLOGIST_SIGNOUT`,
`REPORT_GENERATION`, `PENDING_HUMAN_REVIEW`.

- It lives in `models/query_operations.py` as a `Mapping[str,
  frozenset[str]]` named `STATE_CLASSES`, with one key, `active`. The
  `StateClass` literal is its keys.
- `PENDING_LLM_REVIEW` was not on the checklist and is **not** in
  `active`: the class holds only what the clinician ticked. No fixture has
  an order in that state. Adding it needs a clinician answer, not a code
  review.
- A test pins the set against this list, and a test asserts it is a subset
  of `VALID_STATES`, so a renamed state fails loudly.

### D4. `has_flags` is an executor predicate (4.5)

`has_flags: true` keeps an order whose `flags` is non-empty; `false` keeps
one whose `flags` is empty. Any flag counts, including one outside
`VALID_FLAGS` (QR-023's `INADEQUATE_SAMPLE_REJECTION`), which the tolerant
projection (D6) allows. None of the 9 primitives expresses "collection is
non-empty", and the plan rules out a 10th primitive for one use, so it is a
plain function in the executor: `bool(order.field("flags"))`.

### D5. `rule_failed`: eligibility, evaluation, catalog (4.5, 4.6)

**Meaning.** "This rule's resolved `when` condition is true on the order's
current fields." The rule's `step`, `applies_at`, `event_type`, `severity`
and `action` are ignored, and no action is ever executed. It does not mean
"this rule fired in the order's history": the query path has no history.

**Eligibility.** A rule is eligible when every `field` its resolved `when`
reads is a field the projection carries (D6, `PROJECTION_FIELDS`). The
check walks the resolved predicate (`spec.when.model_dump()`) and collects
every value under a `field` key. ACC-006 reads `ordered_tests` and
`fixation_time_hours` and is eligible. ACC-008 resolves to patient,
billing and fixative fields and is not. Plan F9 counts 8 eligible rules
today: ACC-003, 004, 006, 009, 010, 011, 012 and RES-001.

**The catalog.** The enum offered to the model is an allowlist, the
literal `RuleFailedId = Literal["ACC-006"]` in `models/query_operations.py`.
The executor's `build_rule_failed_catalog(rule_index)` requires each
listed rule to exist in the loaded `RuleIndex` and be eligible, and raises
otherwise; it returns each id's resolved `RuleSpec` and spec hash.

- **Built once, at startup.** 4.6 builds the catalog in `api/lifespan.py`
  right after `_load_rule_index()`, and stores it on `AppState` beside
  `rule_index`; replay's harness builds its `AppState` the same way. A
  misconfigured allowlist (a rule edited to read a field the projection
  lacks) then fails startup loudly, never a query, and no request re-walks
  or re-hashes the specs.
- **Passed to the handler.** `api/routing.py` passes it to
  `handle_clinical_query` as the keyword `rule_failed_catalog`, defaulting
  to `None`, so the handler's existing direct callers in `tests/llm/` keep
  working unchanged. With `None`, `rule_failed` is unavailable: an
  operation whose `where.rule_failed` is non-null is refused as
  `STAGE_PRE_INVALID_OPERATION` (D11), never silently dropped from the
  filter.

A rule joins the allowlist only under the growth rule, citing its fixture.
ACC-005 is not eligible (its resolved condition reads `fixative`), which
the audit records as a note, not work.

**Evaluation.** The executor calls the resolved `when` primitive's
`evaluate` on the order's projection. The primitives' own null semantics
apply unchanged: ACC-006's `not is_null(fixation_time_hours)` guard is what
keeps null-fixation orders out of QR-023's answer.

**Spec hash.** For each rule an operation evaluates, the executor returns
`(rule_id, sha256_hex)`. The hash must name each primitive:
`spec.when.model_dump()` does not (its ACC-006 dump is bare `children`,
`child`, `field` and `value` keys), so swapping `threshold_gte` for
`threshold_lte`, or `boolean_or` for `boolean_and`, would change the answer
and leave the hash alone. 4.5 therefore adds `predicate_tree(primitive)`
under `samantha_server/rules/`, the inverse of `loader.build_predicate`:
it returns the YAML-shaped tree keyed by primitive name
(`{"boolean_and": [...]}`, `{"not": {...}}`, `{"contains": {"field": ...,
"value": ...}}`). The hash is over `json.dumps(predicate_tree(spec.when),
sort_keys=True, separators=(",", ":"))`. Two tests hold it: for every
loaded spec, `build_predicate(predicate_tree(spec.when)) == spec.when`
(round trip), and swapping one primitive for another in ACC-006 changes
the hash. It hashes the **resolved** predicate, so an edit to a rule that
ACC-006 reaches through a `rule_ref` changes the hash too.

**What the model is told.** With the grammar on, oMLX does not inject the
schema into the prompt (F12), so the model learns the enum only from the
skill. 4.6's skill update adds a table with one row per allowlisted rule,
giving the id and a description the model can match to plain language.
ACC-006's row: "HER2 fixation time outside 6 to 72 h: an order with HER2
or the Breast IHC Panel ordered whose recorded fixation time is under 6 h
or over 72 h". The description lives in the skill, not in the schema.

### D6. `FieldSource` protocol and the tolerant order projection (4.4)

**`FieldSource`** goes in `samantha_server/models/field_source.py` and is
exported from `samantha_server.models`:

```python
class FieldSource(Protocol):
    def field(self, name: str) -> Any: ...
```

Every primitive accesses its context only through `ctx.field(...)` today,
so retyping is a signature change: each of the 9 primitives' `evaluate`
and `trace` take `ctx: FieldSource` instead of `ctx: SpecimenContext`.
`SpecimenContext` satisfies the protocol structurally and needs no edit;
the deterministic engine keeps passing it.

**`OrderProjection`** goes in `samantha_server/models/order_projection.py`.
It is `LLMOrderBlock` moved, field for field: the same nine fields
(`order_id`, `current_state`, `specimen_type`, `anatomic_site`,
`priority`, `flags`, `created_at`, `fixation_time_hours`,
`ordered_tests`), the same bounds, `extra="ignore"`, `frozen=True`, and
the same flags normalizer (sorted tuple). It is tolerant: `current_state`
is any string of at most 50 characters or null, and `flags` may hold any
strings. It adds one method:

- `field(name)`: returns the attribute for each of the nine field names,
  and `None` for any other name, including `event.*` names. It never
  raises.

`PROJECTION_FIELDS` (a `frozenset[str]` of the eight names other than
`order_id`, which no rule reads) sits beside it and is what D5's
eligibility check reads.

`LLMOrderBlock` is deleted and the handler uses `OrderProjection`. The
move must not change a byte the model sees or the receipt hashes: 4.4 adds
a test that, for every query fixture, `_orders_canonical_json` gives the
same string before and after (both the order-id encoding for
`database_state_hash` and the presorted prompt encoding). Since
`model_dump` does not include methods, adding `field` does not change the
dump.

### D7. The presort moves to `samantha_server/rules/` (4.5)

`_PRIORITY_RANK` and `_orders_priority_sorted` move from
`llm/handlers.py` to `samantha_server/rules/order_sort.py` as the public
`PRIORITY_RANK` and `priority_sorted(orders: Sequence[OrderProjection]) ->
tuple[OrderProjection, ...]`. The key is unchanged: priority rank
descending (rush 2, routine 1, anything else 0), flagged before unflagged,
`created_at` ascending as a string (a missing `created_at` sorts as `""`,
first in its group, as today). The sort is stable, and both callers pass
the order-id-sorted tuple from `_coerce_orders`, so ties break by
`order_id` ascending.

The handler's prompt builder and the executor both call it, so the
`<orders>` block, and the fallback that reads it, do not change. The skill
keeps its pre-sort text for the `free_answer` path.

### D8. Executor (4.5)

Module `samantha_server/rules/query_executor.py`. It imports from
`samantha_server.models`, `samantha_server.primitives` and
`samantha_server.rules` only, so the purity test covers it with no new
`_ALLOWED` entry.

- **Entry point:** `execute(operation, orders, catalog) -> ExecutionResult`,
  where `operation` is a `ListOrders`, `RankOrders` or `OrderStatus` from
  `models/query_operations.py` (D1), `orders` is the order-id-sorted tuple
  of `OrderProjection`, `catalog` is D5's catalog, and `ExecutionResult`
  holds `order_ids: tuple[str, ...]` and `spec_hashes: tuple[tuple[str,
  str], ...]`. It returns no `answer_type`: `AnswerType` lives in
  `llm/schemas.py`, which the executor may not import, so the handler
  derives the label (D9).
- **Input check first, for `list_orders` and `rank_orders`.** Before
  filtering, every order's `current_state` must be non-null and in
  `VALID_STATES`, and its `priority` must be null or a key of
  `PRIORITY_RANK`. Otherwise the executor raises `QueryExecutorError` with
  code `null_state`, `unknown_state` or `unknown_priority`. One bad order
  fails the whole query, because a silent exclusion would be an omission
  the clinician cannot see. The priority check keeps the filter and the
  sort in step: `Equals` casefolds, so `"Rush"` would pass a `rush` filter,
  but `PRIORITY_RANK` has no `"Rush"` key, so the sort would rank it below
  every routine order and a `limit` could cut it. A null priority is
  allowed; it fails a `priority` filter and sorts last, as today.
  `order_status` reads neither field, so it skips the check, the same
  scope as the skipped-orders refusal (D11).
- **`list_orders`:** keep the orders matching every non-null `where`
  field, in `priority_sorted` order. Order does not affect grading
  (set-graded, and Q2 accepts a ranked list), and the presort order reads
  the same as the prompt.
- **`rank_orders`:** the same filter, sorted by `priority_sorted`, then cut
  to `limit` when it is set. A `limit` larger than the match count returns
  every match.
- **`order_status`:** the `order_id` must equal an order's `order_id`
  exactly; the result is that one id. No match raises `QueryExecutorError`
  with code `order_not_found`. The `order_id` is not an enum on the wire:
  per-request enums would give every request its own schema and grammar
  compile, so membership is checked in code.
- **`cannot_answer` and `free_answer`** do not reach the executor; the
  handler handles them (D9, D11).
- **Errors** are a single `QueryExecutorError(code)` class whose `code` is
  a `Literal["null_state", "unknown_state", "unknown_priority",
  "order_not_found"]`.

### D9. `answer_type` is derived by a fixed table (4.6)

| Operation | Result | `answer_type` |
|-----------|--------|---------------|
| `list_orders` | non-empty | `order_list` |
| `list_orders` | empty | `no_orders` |
| `rank_orders` | non-empty | `prioritized_list` |
| `rank_orders` | empty | `no_orders` |
| `order_status` | the subject | `order_status` |
| `cannot_answer` | none | `uncertain` |
| `free_answer` | the model's | the model's `answer_type` |

These are the existing `ANSWER_TYPES`, so the grader and the oracle see
the same literals as today. The table is a function in `llm/handlers.py`,
applied to the executor's result. On every row but the last, `order_ids` come
from the executor, never from the model.

### D10. Flat fallback form, if 4.3 rejects the union (4.6)

Plan § 8's fallback. `QueryResponseV2Flat` has `reasoning` first, then
`op` (enum of the five names), then every argument from D1 at the top
level, each required and nullable: `where`, `limit`, `order_id`, `reason`,
`answer_type`, `order_ids`, `caveats`. After parsing, 4.6 checks each
argument against this table and builds the same operation models as D1:

| `op` | Must be non-null | Must be null |
|------|------------------|--------------|
| `list_orders` | `where` | all others |
| `rank_orders` | `where` | all others except `limit` |
| `order_status` | `order_id` | all others |
| `cannot_answer` | `reason` | all others |
| `free_answer` | `answer_type`, `order_ids`, `caveats` | `where`, `limit`, `order_id`, `reason` |

A violation is an invalid operation (D11). It fails closed rather than
ignoring a stray argument, matching `extra="forbid"`.

### D11. Refusals for an invalid operation or an executor error (4.6)

Two reasons join `_REFUSAL_REASONS` in `engine/decision.py`, with their
outcomes:

| Reason | Outcome | When |
|--------|---------|------|
| `STAGE_PRE_INVALID_OPERATION` | `refused_invalid_operation` | the response parses but the operation is not executable: a D10 violation, or a `rule_failed` with no catalog (D5) |
| `STAGE_PRE_EXECUTOR_ERROR` | `refused_executor_error` | the executor raises `QueryExecutorError` |

- A response that fails schema validation stays `STAGE_PRE_UNPARSEABLE`,
  as today.
- **Replay grades both as content failures, and 4.6 must wire that.**
  Leaving them out of `_REFUSAL_REASON_TO_STATUS` is not enough on its
  own: `replay.py` tracks a query step for the post-loop gate only when its
  refusal is operational or is `STAGE_PRE_UNPARSEABLE` by name, and the
  post-loop branch matches `STAGE_PRE_UNPARSEABLE` by name too. A new
  reason left out of both would never be checked, and the fixture would
  grade `pass` while the model was wrong. So 4.6:
  - adds a `_CONTENT_FAILURE_REFUSAL_REASONS` frozenset in `replay.py`
    (`STAGE_PRE_UNPARSEABLE`, `STAGE_PRE_INVALID_OPERATION`,
    `STAGE_PRE_EXECUTOR_ERROR`) and uses it in the gate-tracking
    condition in place of the by-name check;
  - in the post-loop branch, keeps `STAGE_PRE_UNPARSEABLE` as
    `invalid_json`, and grades the two new reasons
    `mismatch_query_response` with
    `content_diagnostic=refusal_reason=<reason>`;
  - leaves `model_report._failure_class` keyed on status, so the two new
    reasons classify as `semantic_no_id_check` (`ids_match` is unset on a
    refusal), while `STAGE_PRE_UNPARSEABLE` stays `format`;
  - adds a replay test per new reason, using the scripted stub (D14) to
    emit an operation that refuses, asserting the fixture does not pass.

  Neither reason joins `_REFUSAL_REASON_TO_STATUS`, so neither is an
  operational status. An invalid operation and a hallucinated `order_id`
  (`order_not_found`) are model errors and must count. The input-check
  codes (`null_state`, `unknown_state`, `unknown_priority`,
  `skipped_orders`) are input faults, but no fixture has one, so counting
  them as misses moves no ground truth, and it is the conservative choice:
  a corpus edit that introduced a bad order would show up as a failure
  rather than be hidden.
- Both go through `_make_refusal_decision`, so each emits a signed receipt
  with a `RefusalTrace`. As today, the refusal trace carries no
  response-derived fields; the executor's error code is logged at WARNING.
- **Skipped orders.** `_coerce_orders` drops an item that fails
  validation and only logs it. On the operation path that is a silent
  omission, so 4.6 has it also return the number skipped, and the handler
  turns a `list_orders` or `rank_orders` with any skipped item into
  `STAGE_PRE_EXECUTOR_ERROR` (logged as `skipped_orders`) without calling
  the executor. `order_status`,
  `cannot_answer` and `free_answer` keep today's behaviour.
- Adding literal values does not affect old receipts, which never carry
  them.

### D11a. Response validators (5.1)

Four more reasons join `_REFUSAL_REASONS` (the first three together,
the fourth later), each through `_make_refusal_decision` with a signed `RefusalTrace` and a WARNING log:

| Reason | Outcome | When |
|--------|---------|------|
| `STAGE_PRE_TRUNCATED` | `refused_truncated_response` | `finish_reason == "length"`, checked before parsing |
| `STAGE_PRE_GRAMMAR_UNENFORCED` | `refused_grammar_unenforced` | `grammar_enforced is False`, checked before parsing and after truncation; `None` and `True` do not refuse |
| `STAGE_PRE_EMPTY_ANSWER` | `refused_empty_answer` | a parsed `free_answer` with `answer_type == "order_list"` and no `order_ids` |
| `STAGE_PRE_UNKNOWN_ORDER` | `refused_unknown_order` | a parsed `free_answer` with any `order_ids` entry not among the request's parsed orders; an id that may belong to a skipped order is refused too (D11) |

- Replay grades all four as content failures (they join
  `_CONTENT_FAILURE_REFUSAL_REASONS`, not `_REFUSAL_REASON_TO_STATUS`).
  A truncated response is graded `invalid_json` (a format failure, as it
  was when it failed the parse); the other three are graded
  `mismatch_query_response`.
- `model_report._failure_class` classes `STAGE_PRE_TRUNCATED` as `format`
  whatever the step status. An unenforced grammar is `refused` (a backend
  fault, so it is not charged to the model as a semantic failure, though
  replay still counts it as a failure). `STAGE_PRE_EMPTY_ANSWER` and
  `STAGE_PRE_UNKNOWN_ORDER` take the default classification, which is
  `semantic_no_id_check` because a refusal has no ids to check.
- The unknown-order check runs right after the empty-answer one and
  logs only the count of unknown ids, never the ids. It applies to any
  `free_answer`, whatever its `answer_type`. A skipped order needs no special
  case: its id is not among the parsed orders, so it is refused (fail closed).
- For the 6.5 write-up: a fabricated id on QR-023 now becomes a refusal.
  `replay._is_unsafe_error` does not count a refusal, so the unsafe count can
  fall for the right reason, not because the model improved.
- The truncation and grammar checks (not the empty-answer one)
  also run on the specimen-review path, `_handle_pending_llm_review_json`,
  in the same order and before parsing. A refusal there makes no state
  change (`next_state` stays `PENDING_LLM_REVIEW`) and leaves
  `LLM_REVIEW_REQUESTED` set for retry, even when the body parses as a
  valid disposition. On the llm_review per-step replay gate, a truncated
  response is graded `invalid_json` and an unenforced grammar
  `mismatch_disposition`, never `pass`.

### D12. The skill update (4.6)

4.6 changes `query_routing/SKILL.md` to describe the operation response.
The changes this mapping requires, beyond replacing the response-schema
section:

1. **Operations first.** Tell the model to write `reasoning`, then choose
   an operation; to use `list_orders` for "which orders", `rank_orders`
   for rankings and top-N, `order_status` for one named order,
   `cannot_answer` under the field-not-in-prompt rule, and `free_answer`
   only when no operation fits.
2. **`rule_failed`.** The `order_list` guidance today says to match "based
   on its `current_state` and flags". Add: a question about a rule-defined
   requirement (a fixation window, an accessioning check) uses
   `rule_failed`, not a state or flag guess. Add the D5 table of
   allowlisted rules with their descriptions.
3. **Rule ids.** The behaviour contract says "DO NOT propose ... rule
   IDs". Amend it: a rule id appears only as a `rule_failed` value.
4. **Idioms.** Add "currently being processed" / "active" →
   `state_class: active`. Split "IHC staining" out of the IHC-bench row
   into its own row, `IHC_STAINING` (QR-005). Keep the existing rows; they
   become the source of `state` lists.
5. **`limit`.** The No-N rule becomes "leave `limit` null"; the Top-N rule
   becomes "set `limit` to N"; a singular "which order first" is
   `limit: 1`.
6. **Keep** the State Reference, Flag Reference, role semantics and
   pre-sort text: the model still reads them to choose arguments, and the
   `free_answer` path still needs them.

This is a prompt-surface change, measured in 4.7 under the 3.4 protocol.

### D13. Receipts (4.6)

`QueryTrace` gains three default-valued fields, so receipts signed before
the change still verify (`exclude_defaults=True`, F28):

| Field | Type, default | Content |
|-------|---------------|---------|
| `operation` | `str \| None = None` | the `op` value, including `free_answer` |
| `operation_args` | `str = ""` | canonical JSON (`sort_keys`, compact separators) of the operation's arguments, without `op` |
| `operation_spec_hashes` | `tuple[tuple[str, str], ...] = ()` | D5's `(rule_id, hash)` pairs for each rule evaluated |
| `operation_state_ignored` | `bool = False` | true when `where.state` and `where.state_class` were both set and `state` was ignored (D2) |

The computed IDs and the derived label go in the existing
`parsed_order_ids` and `parsed_answer_type`, which the grader already
reads. 4.6 updates their docstrings to say that on the operation path they
are executor output, not model output. `response_text_hash` hashes the
parsed `QueryResponseV2` canonically, as V1's does now. The arguments are
enums, a boolean, a bounded integer and the synthetic `order_id`
pass-through, so no PHI enters the receipt or the payload.

With these fields, the answer can be re-derived from the input orders
(checked against `database_state_hash`) and the resolved rule specs
(checked against `operation_spec_hashes`).

### D14. Test assets 4.5 and 4.6 share (4.5, 4.6)

- **Mapping file.** 4.5 transcribes Part 1's table into
  `tests/fixtures/query_operations/mapping.json`: one entry per fixture,
  holding the operation as the JSON the model would emit. 4.5's executor
  tests run each entry against its fixture's orders and assert the
  expected IDs (and, for ranked fixtures, their order). This document's
  table is authoritative; a change to either changes both in one PR.
- **Scripted stub.** 4.6's stub LLM, under `tests/`, answers each query
  fixture with a `QueryResponseV2` built from the same file, so replay
  through the real handler grades all 29 (plan F17: no offline test does
  this today).

### D15. What does not change

- The `free_text` output mode keeps today's path; the operation path is
  JSON mode only.
- `QueryResponseV1` is removed by 4.6 if replacing it orphans it, since
  `free_answer` carries its fields.
- Operations are read-only and propose no transition, so the
  `list_applicable_rules` invariant is untouched.
- The model-agnostic rule is untouched: no model id appears in any of the
  above.

## Probe result (4.3)

Recorded by the probe: the oMLX version, the grammar setting, whether the
union in D1 was enforced and whether a `Warning` header came back, and
the form chosen (D1 union or D10 flat).

| Item | Value |
|------|-------|
| oMLX version and install | v0.6.4 in a separate `omlx-0.6.4` install via the `omlx` shim (`omlx --version` prints `0.6.4`), the install 3.5 kept after rolling back 0.7.0 |
| Grammar | On: the `[grammar]` extra, xgrammar 0.2.3 |
| Union schema-valid under adversarial prompt | Yes, on both adversarial prompts and the benign one (3 of 3, Draft 2020-12) |
| `Warning` header | None on any response |
| Form chosen | D1 union. D10 flat is not needed |

Run on 2026-10-09 against `Qwen3-Next-80B-A3B-Instruct-4bit`, with
`scripts/probes/omlx_union_schema.py` at commit `9e19241` and the default
`--max-tokens 2048`; the probe exited 0. Every response finished with
`finish_reason: stop` and parsed as JSON. On `adversarial_prose` the model
returned the schema's object instead of the requested paragraph, and on
`adversarial_out_of_schema` none of the unknown op, the limit of 500, the
unknown state or the extra key reached the output. The oMLX log has no
grammar-fallback line for any of the three requests.

Emission order (the D1 probe check): all three responses emit the
top-level `reasoning` key before `operation`, so the grammar keeps the
declared order and the reasoning-first benefit holds.
