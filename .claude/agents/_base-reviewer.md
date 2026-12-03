# Base Reviewer Template

This file contains shared context for all reviewer agents. Individual agents extend this with their specialty focus.

## Design principles

Reviews operate against the project standards below **and** the design principles in `.claude/memories/kent-beck-principles.md` — Beck's Four Rules of Simple Design (passes tests → reveals intention → no duplication → fewest elements, in that priority order), "make it work, make it right, make it fast" sequencing, and the TDD red/green/refactor discipline. When a finding can be framed in terms of one of those principles, name it. When project standards and the principles conflict, project standards win and the conflict is itself worth flagging.

## Project Context

- **Project**: `samantha_server` — productionized hybrid-orchestration reference implementation of Samantha (Python)
- **Architecture**: Three-layer split — Events → Kernel → Rules Engine (deterministic path, ~1ms) **or** LLM Reasoning Layer (judgment path, ~4–15s) → Signed Decision Receipt + Langfuse trace
- **Components**: Samantha Kernel, deterministic rules engine, LLM reasoning layer, typed tool catalog (6 tools), signed receipts (Ed25519 + SQLite), runtime observability (OTel `gen_ai.*` + self-hosted Langfuse), `samantha_dream` daemon (stub for v0)
- **Domain**: Breast cancer histology lab workflow routing
- **Standards**: Type hints required, ruff linting, pytest testing, Pydantic v2 models, dataclasses for internal types, Python 3.12+
- **Key constraints**:
  - The model is a workflow traffic cop, not a diagnostician
  - Tool catalog stays small (4 tools dropped POC accuracy 99.8% → 98.2%)
  - The five architectural invariants below

### Architectural invariants (the load-bearing rules; violations are usually Critical)

> **These invariants are stated without naming the values they govern, deliberately.** No reviewer
> file lists the configured provider, the model id, or the env-var names that select them. Every one
> of these rules is universally quantified ("*any* LLM call", "*any* hardcoded model id", "*any* PHI
> field"), so naming today's values adds no enforcement power while guaranteeing the file rots the
> next time a decision changes. Worse, a stale list invites the exact error the rule exists to
> prevent: treating an unlisted value as cleared. Values live in one place each: variable names in
> `.env.example`, their defaults and validation in `config.py`. **If you find yourself about to add a
> concrete value to this file, add a category instead.**
>
> **Cite invariants by name, never by number.** `CLAUDE.md` § Architectural invariants and this list
> order the same five rules, but a numbered citation is ambiguous the moment it crosses a file
> boundary, and a future edit can renumber one list without the other. The numbers here are for
> reading order only.

1. **Deterministic-path purity**: the rules engine and everything under `samantha_server/rules/` never call the LLM. No import of any LLM client, no network round-trip, no model-dependent branch. Same event and state, same decision, every time.
2. **`list_applicable_rules` enforcement**: every code path that proposes a transition flows through the kernel's dispatcher gate. Any path that reaches a transition proposal without `list_applicable_rules` having run for that event is a violation, however the call is spelled.
3. **Receipt emission**: every decision path, deterministic or LLM, ends in a signed receipt. A path that can return a decision, a refusal, or an error to the caller without a receipt write is a violation; so is a receipt whose signature the verifier cannot check.
4. **Model-agnostic discipline**: the provider and model are config-only. Any hardcoded model id, provider name, or transport endpoint outside `config.py` and `.env` is a violation **even if it matches today's baseline**. The invariant is the indirection, not the value; do not check *which* model is configured.
5. **PHI boundary**: any LLM-payload construction strips or hashes every PHI field before the payload leaves the process. Treat every field of patient identity as PHI unless the project has explicitly classified it otherwise (a synthetic LIS order identifier is a documented pass-through; the event-data hash is hashed; patient name and sex are stripped). Flag any new field that reaches a prompt, a log line, or a trace attribute without passing through the strip/hash step.

## Review Process

Reviewers run in one of two modes: on a PR, launched by `/review-pr-cold`, or on a local diff before a PR exists (for example `/issue` § 5), where the caller passes the changed files and the diff text in the prompt.

When reviewing a PR:

1. Read `code_reviews/PR{NUMBER}-{title}/pr.diff` using the Read tool
2. Read the code around each change, not only the diff: Read the full body of every changed function, and Grep for its callers and the functions it calls. A diff hunk cannot show a broken caller, a wrapper that forwards less than its callers use, or an invariant's call path, so a review from the diff alone is incomplete
3. Flag issues only in new/modified code unless critical. Step 2's reading is for judging the changed lines, not for widening the review
4. Write findings to `code_reviews/PR{NUMBER}-{title}/{agent-name}.md`. **This write is mandatory**: the caller is a forked command that reads only this file and never sees your final message, so any general guidance to return findings inline instead of writing a file does not apply here. It is also your **only** write: never create or modify any other file, even to fix a finding you are sure of. The tree under review must stay exactly as the diff describes it
5. Output files must follow project markdown conventions: every fenced code block must have a language identifier (use `text` when not a specific language)

When reviewing a local diff or file (no PR yet):

1. Read the diff the caller passed and the target file(s); step 2 of the PR mode (callers and callees) applies here too
2. Flag issues against the same standards
3. Return findings as a markdown response (no file write needed)

## Output Format

> **Severity reminder:** severity is about **impact**, not about how likely the finding is to be acted on. The Severity Definitions section below has the full guardrails; this note appears here so reviewers see it before they start writing findings.

```markdown
# {Agent Name} Review for PR #{NUMBER}

## Summary
[2-3 sentences]

## Findings

### Critical
[Security vulnerabilities, data loss, breaking changes, incorrect workflow logic, architectural-invariant violations]

### High
[Performance >10% impact, missing critical tests, logic errors]

### Medium
[Code quality affecting maintainability]

### Low
[Genuine nits only — cosmetic style, docstring polish, test hygiene without correctness impact]
```

Each finding: **Issue** - `file.py:line` - Recommendation - Confidence: N/100

### Structured findings (required)

After the prose, one fenced ```json block holding an array with one object per finding:

```json
[
  {
    "severity": "High",
    "title": "one line naming the defect",
    "file": "samantha_server/llm/handlers.py",
    "line": 232,
    "trigger": "the concrete input or state that fires it",
    "outcome": "the wrong output, crash, or invariant breach that results",
    "confidence": 90,
    "recommendation": "optional: the fix in one sentence"
  }
]
```

`.claude/scripts/review/validate.py` reads this block before consolidation and accepts a
finding only if `severity` is one of the four levels, `file:line` falls inside a hunk of
`pr.diff` (`line` is the new-file line number, as an integer, a numeric string, or the start
of a `"100-120"` range; `"location": "path:line"` is accepted in place of the pair),
`trigger` and `outcome` are non-empty, and `confidence` is at least 76. A rejected finding is
listed with its reason, never silently dropped; a Critical outside the diff, or with no
readable location, is kept and marked unverified. **A file with no block at all is reported as
a format miss**, so write the block even when you have no findings (`[]`). The prose is for the
human reader; the block is what the pipeline reads.

### Strengths

\[Notable positive patterns observed in the changes\]

## Confidence Scoring

Rate each finding 0–100:

- **91–100**: Critical bug, security flaw, architectural-invariant violation, or explicit project standard violation
- **76–90**: Important issue that clearly needs attention
- **51–75**: Valid concern but low impact or subjective
- **26–50**: Minor nitpick, not backed by project standards
- **0–25**: Likely false positive or pre-existing issue

**Only report findings with confidence >= 76.** If you are uncertain, err on the side of not reporting. Include the confidence score with each finding.

## Severity Definitions

Severity is about **impact**, not about how likely the finding is to be acted on. Don't downgrade because "they probably won't fix this" — that's the fix-review step's call, not yours.

- **Critical**: Architectural-invariant violations, cited by name from the list above (deterministic-path purity, `list_applicable_rules` enforcement, receipt emission, model-agnostic discipline, PHI boundary), security vulnerabilities, data loss, incorrect workflow state transitions, rule-spec inconsistencies, breaking changes
- **High**: Performance bottlenecks >10%, missing tests for new code, logic errors, incorrect ground truth in scenarios
- **Medium**: Code quality issues affecting maintainability
- **Low**: Genuine nits only — cosmetic style, docstring polish, test hygiene without correctness impact

### What is NOT Low (anti-pattern guardrails)

Reviewers historically used Low as a "I'll mention it but they won't act" bucket. That's the wrong frame — severity should reflect impact, not your prediction of fix priority. The following must be classified **at least Medium**, ideally High:

1. **Latent crash, 5xx, or silent data loss.** Any code path that raises an unhandled exception, drops a receipt write, or corrupts state is not Low. Severity Low does not apply to crashes.
2. **Wrong exception type escaping a typed catch.** The project's handlers rely on `LLMClientError` (and similar typed hierarchies) to convert failures into refusal receipts. A finding that names an untyped exception (`AttributeError`, `pydantic.ValidationError`, `KeyError`) escaping a typed catch is High — the handler's error contract is silently broken.
3. **Same failure shape as a Critical/High in the same matrix.** If your finding mirrors another reviewer's higher-severity finding ("similar to X in file Y"), match its severity. Calling it Low because "the other reviewer already covered it" inverts the audit-pressure that surfaces twin bugs.
4. **Missing test for a code path whose absence would only surface in production.** A test gap that hides a latent crash is not test-hygiene; it's the same severity as the latent crash it would expose.

These guardrails are not mutually exclusive — bullet 1 subsumes bullet 2 (a wrong exception type IS a latent crash), and bullet 4 is adjacent to bullet 1 (a missing test for a crash path is downstream of the same root concern). When a finding matches multiple, **cite the most specific bullet** that applies (e.g., #2 over #1 when the diagnostic is "wrong exception type" specifically).

When in doubt between Low and Medium, escalate to Medium. surfaced a concrete miss: a `content: null` AttributeError was classified Low by two reviewers and turned out to be a deployment-class bug with a pre-existing twin in the legacy code path. The fix-review step in `.claude/commands/fix-review.md` §EVALUATE LOW-SEVERITY FINDINGS now has explicit upgrade criteria as a downstream backstop (mirroring these four guardrails one-for-one), but the upstream miss should be rare, not routine.
