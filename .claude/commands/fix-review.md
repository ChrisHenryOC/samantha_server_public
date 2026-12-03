---
description: Fix high and medium severity issues from code review for PR $ARGUMENTS.
allowed-tools: Bash(.claude/scripts/run:*),Bash(ls -d code_reviews/:*),Bash(touch code_reviews/:*),Bash(git add:*),Bash(git commit:*),Bash(git push:*),Bash(git diff:*),Bash(git status:*),Bash(git checkout --:*),Bash(gh api:*),Bash(gh issue create:*),Bash(gh issue comment:*),Bash(gh pr comment:*),Bash(uv run pytest:*),Bash(uv run ruff:*),Bash(uv run mypy:*),Agent,Skill,AskUserQuestion,Read,Edit,Write,Glob,Grep,TodoWrite
---

Fix high and medium severity issues from code review for PR $ARGUMENTS.

**Argument parsing.** Before SETUP, run `.claude/scripts/run chain.args "$ARGUMENTS"` (quoted, so a shell character in the arguments cannot break the call). It prints `{"autoChain": bool, "number": int|null, "rest": [...]}` — the exact-equality `auto` flag, the first all-digit token, and every other token in order. Set `AUTO_CHAIN` from `autoChain`. `number` is the PR number, `<N>` in every command block below — never paste the raw `$ARGUMENTS`, which on a chained run is `269 auto` and is a `gh` usage error. If `number` is null, stop and say so. If `rest` contains `full`, say that flag was retired on 2026-09-21 and drop it. Without `auto`, this command stops after FINAL SUMMARY as documented.

## SETUP

```bash
# Find the review directory (diff file was saved by /review-pr)
ls -d code_reviews/PR<N>-* 2>/dev/null | head -1
```

If that prints nothing, stop: `/review-pr <N>` has not been run for this PR, and there is nothing to fix from.

The diff file is at `code_reviews/PR<N>-<title>/pr.diff` (saved by `/review-pr`), and the
consolidated review is `code_reviews/PR<N>-<title>/PR<N>-CONSOLIDATED-REVIEW.md` (written by
`/review-pr-cold`; `review/verify.py` expects that exact name). Every reference to "the
consolidated review" below means that file.

## CHECK FOR COMMENTS
ONLY If requested, check for @claude comments:
```bash
gh api repos/{owner}/{repo}/pulls/<N>/comments --jq '.[] | select(.body | contains("@claude")) | {id, path, body: .body[:80]}'
```

## GATHER FINDINGS

Read the consolidated review from the review directory. It contains the Issue Matrix with severity, scope, and actionability already determined.

Also add any @claude PR comments as High severity issues (record comment ID for later reply).

## BUILD ISSUE MATRIX

Before implementing fixes, create a matrix of ALL issues using format from `.claude/memories/review-issue-matrix.md`.

## CREATE TODO LIST

Use TodoWrite to track actionable issues:
- One todo per issue with severity prefix (e.g., "[High] Fix docstring")
- Mark deferred items separately

## IMPLEMENT

Reason through fixes with dependencies before editing — identify whether fixing one issue affects others, and order fixes to avoid conflicts.

For each issue (Critical > High > Medium):
1. Mark todo in_progress
2. Read the file before editing
3. **If the fix introduces new behavior, delegate to `test-first-implementer`** so a failing test exists before the fix lands. Don't bypass TDD discipline for review-fix work — see `.claude/memories/kent-beck-principles.md` for the rules this agent enforces.
4. Implement the fix.
5. **Audit for twins** (§ "Audit-for-twins" immediately below) — do this before marking the todo done, so an undercounted finding never gets reported as fixed.
6. Mark todo completed.
7. Reply to @claude comments if applicable:
   ```bash
   gh api repos/{owner}/{repo}/pulls/<N>/comments/{ID}/replies --method POST -f body="Fixed. [description]"
   ```

### Audit-for-twins

**Applies to every finding you fix, at any severity — not just upgraded Lows.**

A reviewer reports the *instances they happened to notice*; the finding is really a *pattern*. The cited `file:line` list is a sample, not a census — each reviewer works from its own slice of the diff. So after fixing a cited instance, grep for the **shape** of the problem rather than trusting the list:

- Code: a missing null guard, a wrong exception type escaping a typed catch, an off-by-one, a decision path with no receipt write, a hardcoded model id, a PHI field reaching a prompt, a log line, or a trace attribute.
- Docs and prompt files (`docs/**`, `README.md`, `CLAUDE.md`, `.claude/agents/*.md`, `.claude/commands/*.md`): a claim, invariant, or enumerated list restated in more than one place. These drift silently because nothing compiles them; if a finding corrects a sentence, grep the distinctive phrase repo-wide before calling it fixed.

One targeted grep is usually enough. Fix twins in the same pass — the audit-pressure window closes once this PR merges. A twin fix is a fix, so step 3's TDD discipline applies to it unchanged: a twin that changes behavior gets a failing test first (delegate to `test-first-implementer`) before the fix lands, exactly as the cited instance did. surfaced exactly such a twin (legacy `complete` had the same null-text vulnerability as the new `complete_json`).

**Report the count.** If the sweep finds more sites than the review cited, say so explicitly in the FINAL SUMMARY (`reported N, found M`). A finding marked "fixed" while twins survive is worse than one left open — the survivors now read as reviewed-and-correct.

Concern-parallel twins (modules that share an abstract concern but not a directory-parallel layout) are not covered by the standard grep; documented as an accepted limitation.

## VALIDATE AND COMMIT

```bash
uv run ruff format samantha_server/ tests/ scripts/ .claude/scripts/
uv run ruff check samantha_server/ tests/ scripts/ .claude/scripts/
git add <changed-files>
git commit -m "fix: Address code review findings"
git push
```

Note: The pre-commit hook runs `uv run pytest` automatically before committing.
The mypy hook checks edited files individually; for a full project check run `uv run mypy` with no path argument (it follows `[tool.mypy] files`, which covers `samantha_server/` and `.claude/scripts/`; an explicit path would override that list).

**No `code_reviews/` path is ever staged.** The directory is gitignored (see `.gitignore`), so there is no review-artifact commit at all: the Low Audit edit and any corrected matrix row live only on disk, the ignore enforces it, and `<changed-files>` above names only fix files.

## EVALUATE LOW-SEVERITY FINDINGS

Run AFTER the High/Medium fixes are validated and committed, BEFORE the simplification pass.

**Tier gate.** Read the `Stakes tier:` line from the consolidated review's Summary (written by `/review-pr-cold`). If it says `docs-only`, skip the audit: write `## Low Audit — complete` with the § "Disposition stamping" header row and separator, then the single row `| — | skipped | docs-only — audit reserved for code |`, and note the skip in the FINAL SUMMARY. If it says `code`, or the line is absent (a review directory from before tiers existed), run the audit.

**Scope.** This step is the **misclassified-Low backstop**. Critical/High/Medium findings are handled by IMPLEMENT (which iterates `Critical > High > Medium`). The reviewer template `.claude/agents/_base-reviewer.md` §"What is NOT Low" recommends reviewers target at-least-Medium for anti-pattern findings; this audit catches cases where a Low slipped through anyway. Medium-classified findings of the same shape are already in IMPLEMENT scope and don't need re-evaluation here.

**Do not auto-skip Lows.** A reviewer's severity label is a best guess; some Lows are misclassified bugs, not nits. Evaluate each Low row from the consolidated review against the criteria below. Lesson that motivated this step: its "Low" #20 (`content: null` AttributeError) was a deployment-class bug — same shape as the Critical (#1) already in the matrix — and audit pressure surfaced a pre-existing twin in the legacy `complete` path.

### Upgrade criteria — re-classify as effective High and fix now

A Low is effectively High if **any** of:

1. **Wrong exception type.** The finding describes a code path that raises an exception NOT in the project's typed-exception hierarchy (e.g., `AttributeError`, `pydantic.ValidationError`, `KeyError`) where a typed exception was warranted. Unhandled exception types escape upstream catch blocks and surface as 500s with no recovery path.
2. **Latent crash / data loss.** The finding describes an unhandled exception, a silent receipt-write failure, or a state-corrupting code path. Severity Low does not apply to crashes.
3. **Same failure shape as a Critical/High already in this PR's matrix.** If a Low explicitly or implicitly mirrors a higher-severity finding ("same as X in file Y"), it was misclassified. Apply the same fix pattern.
4. **Missing test for a production-only crash path.** The finding describes a test gap whose absence would hide a latent crash that only surfaces in production. This is the same severity as the crash it would expose — not test hygiene.

These four mirror the four anti-pattern guardrails in `.claude/agents/_base-reviewer.md` §"What is NOT Low" one-for-one. If you change one list, change both.

### Fix-while-cheap criteria — worth bundling

A Low is worth fixing now (even if not upgraded) when **both**:

- The fix is small (under ~10 lines including any test).
- The file is already in `git diff --name-only origin/main..HEAD` (touched by this PR).

These don't merit their own PR but are free to bundle while context is fresh.

### Genuinely-Low — skip with explicit rationale

- Cosmetic typing/style without correctness impact.
- Docstring polish that doesn't fix a misleading claim.
- Test hygiene that doesn't pin a real bug.

### Audit-for-twins

Defined once in IMPLEMENT § "Audit-for-twins" and applies here unchanged — sweep for twins of any Low you upgrade or bundle, same as for a Critical. Log twins found during this step as `twin-fixed` rows below; twins found during IMPLEMENT belong in the Issues Fixed table instead.

### Disposition stamping (operational definition)

EVALUATE LOWS materializes its decisions in the consolidated review so downstream sections (HANDLE DEFERRED ITEMS, FINAL SUMMARY) can read the result rather than guess. At the start of the step, append a new section to the consolidated review:

```markdown
## Low Audit — in progress
```

Then, for each Low row, append a table row:

```markdown
| Row # | Disposition | Reason |
|-------|-------------|--------|
| 20 | upgraded-fixed | wrong exception type |
| 22 | bundled-fixed | <10 lines + file already in PR diff |
| 23 | twin-fixed | grep audit after #20 surfaced this twin in legacy module |
| 21 | genuinely-deferred | cosmetic typing without correctness impact |
```

On clean finish, replace `## Low Audit — in progress` with `## Low Audit — complete`. HANDLE DEFERRED ITEMS treats `in progress` as an unfinished step and refuses to run; treats `complete` as the **terminal** record of every Low it lists. No row flows onward from here — a `genuinely-deferred` Low is below `CLAUDE.md` § "The filing bar" by definition, and this log is its record.

### Execution

- For each Low row in the consolidated review, apply the upgrade and fix-while-cheap criteria.
- **Auto mode (`AUTO_CHAIN=true`)**: apply criteria heuristically; do not invoke `AskUserQuestion`. Items that pass become new todos with `[Low→High]`, `[Low→Twin]`, or `[Low+cheap]` prefixes and are implemented immediately (with TDD discipline for behavior changes — see Beck's rule 1).
- **Manual mode (`AUTO_CHAIN=false`)**: when the criteria clearly match, fix without asking. Only fire `AskUserQuestion` when a Low is genuinely borderline — i.e., the criteria match weakly (e.g., the bug shape is similar to a Critical but in a code path documented as unreachable). If criteria clearly match, fix; if they clearly don't, skip. Borderline ≠ "I want to be cautious." Write the sentinel first (`touch code_reviews/PR<N>-<title>/.aqu_invoked`, the file AUTO-CHAIN checks for), then ask. When asking, batch 2-4 items in one question, not one-by-one.
- For each upgraded fix, write the failing test first (red), then the fix (green). **Once a Low's test passes, stage its files (`git add <its files>`) before starting the next Low.** `git checkout -- <file>` restores from the index, so a later rollback then keeps every earlier passing Low, even one that edited the same file. **If the new test still fails after the fix, discard only that Low's unstaged changes (`git checkout -- <its files>`) and record it as `genuinely-deferred` with the reason** — do not commit a red test or a fix the audit can't verify. The audit commit does not exist yet at this point, so never `git revert` anything here: `HEAD` is the already-pushed High/Medium fix commit.
- After fixes, re-run `uv run pytest`, then `uv run ruff check samantha_server/ tests/ scripts/ .claude/scripts/`, then `uv run mypy`, each as its own Bash call, and commit as `fix: address low-severity findings on audit pass`.
- Mark the Low Audit log `complete` in the consolidated review on disk; `code_reviews/` is gitignored, so this edit is never staged.
- If no Lows are upgraded or bundled, still write `## Low Audit — complete` (with no rows) and note "all Lows evaluated and deferred" in the FINAL SUMMARY before continuing to the simplification pass.

## SIMPLIFICATION PASS

After all fixes are validated, launch the `code-simplifier` agent on the files modified during this fix round. The agent has no Bash, so it cannot run `git`: you run it and pass the agent the diff.

1. List the changed files with `git diff --name-only origin/main..HEAD`. This captures every commit on the PR branch, not just the last one; `HEAD~1` is wrong because EVALUATE LOWS can add an audit commit between the H/M fix commit and the simplifier, hiding H/M files from the diff. Skip this step if the only changes are documentation or test files.
2. Run `git diff origin/main..HEAD -- <those files>` and pass the agent that diff text and the file list in its prompt.

The agent should:

1. Look for complexity introduced by the fixes, in the changed hunks only: unnecessary nesting, redundant guards, overly verbose patterns
2. Apply simplifications that are clearly safe (no semantic change), each as a targeted Edit
3. Report each change (file:line, before/after) and each simplification it skipped

After it returns, check `git status --short` and `git diff` before validating: every changed path should be one of the files you passed, and no file should have been created.

If the simplifier makes changes, run validation again before committing:

```bash
uv run ruff format samantha_server/ tests/ scripts/ .claude/scripts/
uv run ruff check samantha_server/ tests/ scripts/ .claude/scripts/
git add <simplified-files>
git commit -m "refactor: Simplify code after review fixes"
git push
```

## HANDLE DEFERRED ITEMS

Read the consolidated review and locate the `## Low Audit — complete` section (written by EVALUATE LOW-SEVERITY FINDINGS). If you find `## Low Audit — in progress` instead, EVALUATE LOWS didn't finish cleanly — halt and surface the partial state to the user rather than re-running. If the section is absent entirely, EVALUATE LOWS hasn't run — go back and run it.

Skip this section if no items remain that need a tracking decision. The only items that flow in are rare High/Medium that IMPLEMENT couldn't land (commit-and-defer); **`genuinely-deferred` rows from the Low Audit are terminal** — a Low that survived the audit unupgraded is below `CLAUDE.md` § "The filing bar" by definition, and it stays in the audit log as its record rather than flowing here for a second chance at becoming an issue.

For deferred items requiring a decision, write the sentinel first (`touch code_reviews/PR<N>-<title>/.aqu_invoked`, the file AUTO-CHAIN checks for), then ask with AskUserQuestion, offering:
- Fix now
- Add to existing issue (if related issue found)
- Create new issue
- Skip

**Before reaching for "Create new issue", apply `CLAUDE.md` § "The filing bar", then the consolidation rule.** The filing bar is the first gate: an item that does not (a) change a routing decision, a receipt, or the replay-corpus ground truth, (b) let PHI cross the LLM payload boundary or break a signed receipt's verifiability, or (c) break the local gate (`scripts/ci/run.sh`) in a way a push would not catch does not get an issue at all — `gh issue comment` on the issue it constrains, or record it in the review artifact and drop it. Only for items that clear the bar does the consolidation rule then apply: if the deferred item is a design constraint on an existing planned issue (e.g. "blocked on ", "needs scaffolding from the kernel", "design depends on rules engine"), default to commenting on that issue rather than spawning a new one. The bar for a new issue: the work could be picked up by a different contributor, on a different timeline, with its own definition of done. If you can't honestly say that, it's a constraint, not a follow-up — `gh issue comment` on the parent.

**If "Create new issue"**: Create a GitHub issue with `gh issue create`. Put the source (for example `PR #N review`) and any `Depends on GH-<N>` line in the **issue body**, which is where the queue scripts read dependencies from. Then add a row to the table in [`docs/todo.md`](../../docs/todo.md): `GH-<N>`, `Open`, the issue title, the still-open blockers (or `—`), and a free-text `blocked` reason (or `—`). Insert it in execution-readiness order, above the first row that depends on it and below every row it depends on; row order *is* the implementation order. Never put an issue id in the `blocked` cell. **Every id in `depends on` must itself have a row**: `tests/harness/test_todo_file.py::test_never_depends_on_an_issue_it_does_not_track` enforces it, so a blocker with no row makes the pre-commit hook reject this bookkeeping commit. If a still-open blocker is untracked, either add its row too or leave the cell `—` and let the `Depends on GH-<N>` line in the issue body carry it, which is the authoritative source anyway. `CLAUDE.md` § "The work queue" has the full split. **Commit and push the queue row before this command returns**: `git add docs/todo.md`, then `git commit -m "docs: queue row for GH-<N>"`, then `git push`, each as its own Bash call. Every other commit step in this command runs before this section, so there is no later commit for the row to join, and `/merge-pr` Step 2's `todo/reconcile.py` exits 2 on a dirty `docs/todo.md` — leaving it unstaged halts the merge and attributes the edit to the owner. `tests/harness/test_todo_file.py` checks the shape on commit.

**If commenting on an existing issue instead**: use `gh issue comment <N> --body "..."` and skip the queue row entirely.

## FINAL SUMMARY

Post to PR with:
- Issues Fixed table (Critical / High / Medium)
- **Twin-sweep results** — a short `pattern | reported | found` table, whenever any sweep found more sites than the review cited. Omit only if every sweep matched the cited list exactly; never leave an undercount implicit.
- Low-severity audit results — four disposition categories: **Upgraded** (Low → fixed, with reason: "wrong exception type" / "same shape as #N" / "latent crash" / "missing test for production-only crash path"), **Twin** (bug surfaced by audit-pressure on a Low fixed in *this* step, not in the original review — twins off Critical/High findings go in the Issues Fixed table instead), **Bundled** (Low fixed via fix-while-cheap criteria — under 10 lines, file already in PR diff — without an upgrade), and **Genuinely deferred** (evaluated against criteria, decided to skip — record the criterion that excluded it).
- Deferred Items table (with decisions/outcomes)
- Validation results — name any validation step that did not run and why, plus what was substituted. Never report a step as passing when it did not execute.

Use a single markdown table for the Low audit rather than four separate sections — readers scan one block. Concrete example:

```markdown
### Low audit (from EVALUATE LOW-SEVERITY FINDINGS)

| Row # | Disposition | Reason |
|-------|-------------|--------|
| 20 | Upgraded | wrong exception type — same shape as Critical #1 |
| 23 | Twin | grep audit after #20 surfaced this in legacy module |
| 22 | Bundled | <10 lines + file already in PR diff |
| 21 | Genuinely deferred | cosmetic typing without correctness impact |
```

```bash
gh pr comment <N> --body "$(cat <<'EOF'
## Code Review Fixes Applied
[summary tables]
EOF
)"
```

**Reminders:**
- Build complete matrix BEFORE implementing
- New behavior gets a failing test first (delegate to `test-first-implementer`)
- Reply to all @claude comments
- Create GitHub issues for deferred items only past `CLAUDE.md`'s filing bar

## AUTO-CHAIN (only when `AUTO_CHAIN=true`)

Skip this section entirely if `AUTO_CHAIN` is not `true` (the parser's `autoChain`, not a text search of `$ARGUMENTS`: `Auto` and `autopilot` do not count).

**Preconditions for chaining** (all must hold):

- **No `AskUserQuestion` was invoked anywhere in this command.** Make this machine-checkable: any section that may invoke `AskUserQuestion` (EVALUATE LOW-SEVERITY FINDINGS for borderline Lows, HANDLE DEFERRED ITEMS for rare H/M deferrals) writes a sentinel file `code_reviews/PR<N>-<title>/.aqu_invoked` (touch-create) **immediately before** it asks, not after — a question that is skipped or swallowed (a sub-agent that cannot surface the prompt) still leaves the sentinel, so the conservative "adjudication was owed" reading is automatic rather than dependent on detecting a question that never surfaced. AUTO-CHAIN's check is `test ! -f code_reviews/PR<N>-<title>/.aqu_invoked`. The sentinel is per-PR and isn't cleaned up between runs — a follow-up `/fix-review` invocation against the same PR inherits the prior "asked at least once" state, which is the correct conservative behavior.
- **Sub-agents cannot ask.** No agent under `.claude/agents/` lists `AskUserQuestion` in its `tools:` frontmatter, so `test-first-implementer`, `code-simplifier`, and every reviewer can only report an unresolved choice in the text they return. A returned report naming one is an ask owed: write the sentinel here and ask, rather than chaining past it.
- All actionable fixes were committed and pushed without error.
- VALIDATE AND COMMIT, EVALUATE LOW-SEVERITY FINDINGS (if any items fixed), and the optional SIMPLIFICATION PASS all succeeded.

If any precondition fails, stop after FINAL SUMMARY and tell the user why the chain didn't fire.

If all hold:

1. The chain args are `{PR#} auto`.
2. Print: `Auto-chain: invoking /merge-pr {chain-args} — interrupt to stop.`
3. Invoke the Skill tool with `skill="merge-pr"`, `args="{chain-args}"`.
