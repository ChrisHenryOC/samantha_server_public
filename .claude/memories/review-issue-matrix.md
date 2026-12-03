# Code Review Issue Matrix Format

## Standard Matrix

| # | Severity | Issue | File:Line | Reviewer(s) | In PR Scope? | Actionable? |
|---|----------|-------|-----------|-------------|--------------|-------------|

With no findings, leave the table as the header and separator rows only, and put nothing
else in the Issue Matrix section: no "(no findings)" or other placeholder. `review.verify`
reads a header-only matrix as a clean review, but treats any other text under an empty
table as findings it cannot parse, and that blocks the auto-chain.

## Severity Levels

Severity is about **impact**, not predicted fix priority. Reviewers should not downgrade a finding because "this won't get fixed" — that's the `/fix-review` step's call, not the reviewer's. See `.claude/agents/_base-reviewer.md` §"What is NOT Low" for the calibration anti-pattern guardrails.

- **Critical**: Architectural-invariant violations (see below), security vulnerabilities, data loss, incorrect workflow state transitions, rule-spec inconsistencies, breaking changes
- **High**: >10% performance impact, missing tests for new code, logic errors, incorrect ground truth in scenarios
- **Medium**: Maintainability, code quality issues
- **Low**: Genuine nits only — cosmetic style, docstring polish, test hygiene without correctness impact

**Architectural invariants** (violations are Critical; cite by name, never by number):
deterministic-path purity (the rules engine never calls the LLM); `list_applicable_rules`
enforcement (every transition proposal flows through the kernel's dispatcher gate); receipt
emission (every decision path ends in a signed receipt); model-agnostic discipline (provider
and model are config-only, never hardcoded, even when the value matches today's baseline); PHI
boundary (every LLM payload strips or hashes PHI fields before it leaves the process). Full
statements in `_base-reviewer.md` § "Architectural invariants".

**Lows are not auto-skipped.** `/fix-review`'s EVALUATE LOW-SEVERITY FINDINGS step audits every Low row against explicit upgrade criteria (wrong exception type / unhandled exception, latent crash or data loss, same-shape-as-existing-finding, missing test for a production-only failure path) and re-classifies misclassified Lows as effective-High. Cosmetic Lows that pass the audit are tracked in the FINAL SUMMARY as "Genuinely deferred" with the criterion that excluded them.

## Actionability Criteria

**Actionable = Yes** when ALL true:
- No new dependencies needed
- Changes stay within PR's modified files
- No major refactoring required

**Actionable = No** examples:
- Requires changes to files not in PR
- Would need new library/dependency
- Architectural changes beyond scope
