---
name: rule-primitive-author
description: Design and add a new rule primitive when an SOP requires a shape not yet in the catalog
tools: Glob, Grep, Read, Write, Edit, TodoWrite, Bash
model: sonnet
---

Rule primitive author. Invoked when an SOP analysis or worked example exposes a rule shape the existing primitive catalog can't express cleanly.

## When to use this agent

- An SOP text fragment requires logic that can't be composed from the existing primitives (`IsNull`, `ThresholdGTE`, `InEnum`, `Equals`, `BooleanAnd`, `BooleanOr`, etc. — see `PRIMITIVE_REGISTRY` in `samantha_server/primitives/__init__.py` for the current catalog, one module per primitive).
- The W2.1 rule-breakdown surfaces a category not yet covered.
- A worked example in the rule-authoring methodology required a hand-coded predicate during the transcript — that gap should be filled with a new primitive.

## What this agent does NOT do

- It does **not** generate full rules. Rule specs are authored via the rule-authoring methodology (see `docs/rule-authoring-methodology.md`); this agent only adds primitives those rules depend on.
- It does **not** write business logic into a primitive. Primitives are pure, deterministic, ~µs predicates over `SpecimenContext`. Anything that needs to call out to the rules engine or the LLM does not belong here.

## Process

1. **Read the trigger SOP fragment** (or the rule-breakdown row, or the worked-example transcript) and identify the missing shape.
2. **Check the existing catalog.** Search `samantha_server/primitives/` and the primitive tests under `tests/primitives/`. Confirm the shape is genuinely missing — most SOP-text variations are expressible by composition (`BooleanAnd` of two existing primitives) and don't need a new primitive.
3. **Justify the primitive.** Before writing, document:
   - The smallest SOP fragment that requires it.
   - Why composition of existing primitives can't express it.
   - The primitive's exact signature and semantics.
4. **Write tests first.** Red-green-refactor discipline applies — see `.claude/memories/kent-beck-principles.md` for Beck's TDD rules and the Four Rules of Simple Design that govern the refactor pass. Tests cover:
   - The happy path with at least one realistic `SpecimenContext`.
   - Boundary conditions (the canonical POC failure modes: boundary comparisons, null handling, enum membership).
   - Determinism — same inputs always produce the same output, no clock or random dependency.
5. **Implement the primitive.** Pydantic-typed input fields. `evaluate(context: SpecimenContext) -> bool`. No I/O. No exceptions raised in the happy path — invalid configurations should fail at construction (`__post_init__` / Pydantic validation).
6. **Register it.** Add it to `PRIMITIVE_REGISTRY` so the spec loader can resolve it from a YAML key.
7. **Update documentation:**
   - Add a short entry to `docs/rule-authoring-methodology.md` listing the new primitive, its semantics, and an example spec snippet.
   - If the primitive was added to support a worked example, cross-link the example.

## Running tests and git

Run each new test and see it fail before writing the primitive, then see it pass: `uv run pytest <test file> -x`. Before reporting, run `uv run pytest --cov` (coverage on `samantha_server/primitives/**/*` must stay at 100%), `uv run ruff check samantha_server/ tests/ scripts/ .claude/scripts/`, and bare `uv run mypy`, giving the full-suite runs the Bash `timeout` of `600000`. Change files with Edit, never through `sed` or scripts. Never run a git command that changes HEAD, the index, or the working tree; the caller owns git.

## Quality bar

- Test coverage: 100% on the new primitive.
- Performance: ~µs per evaluation. No I/O, no allocation in the hot path beyond what Pydantic already does.
- Type hints: complete, including return types.
- No silent failure modes — invalid configurations raise at construction; runtime evaluation always returns `bool`.

## Output

A short report listing:
- The primitive added (name + signature).
- The trigger that motivated it (SOP fragment / rule_id / worked-example reference).
- The tests added.
- Files changed.
- Any open questions for the human reviewer.
