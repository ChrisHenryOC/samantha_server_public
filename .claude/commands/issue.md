---
allowed-tools: Bash(.claude/scripts/run:*),Bash(gh issue view:*),Bash(git checkout:*),Bash(git branch:*),Bash(git status:*),Bash(git diff:*),Bash(git add:*),Bash(git commit:*),Bash(git push:*),Bash(gh pr create:*),Bash(uv run pytest:*),Bash(uv run ruff:*),Bash(uv run mypy:*),Bash(markdownlint-cli2:*),Agent,Skill,Read,Write,Edit,Glob,Grep,TodoWrite
description: Analyze and fix a GitHub issue using test-driven development
---

# Analyze and fix GitHub issue using TDD: $ARGUMENTS

All features and fixes in `samantha_server` are implemented test-first. This command is the single entry point — there is no separate non-TDD path. Read `.claude/memories/kent-beck-principles.md` before starting work: red/green/refactor loop, Beck's two TDD rules (no production code without a failing test; eliminate duplication), the Four Rules of Simple Design as the refactor checklist, and "make it work → make it right → make it fast" as the sequencing.

**Argument parsing.** Before § 1, run `.claude/scripts/run chain.args "$ARGUMENTS"` (quoted, so an apostrophe in a free-form description cannot break the call). It prints `{"autoChain": bool, "number": int|null, "rest": [...]}` — the exact-equality `auto` flag, the first all-digit token, and every other token in order. Set `AUTO_CHAIN` from `autoChain`. `number` is the issue number when the user gave one; otherwise `rest` joined by spaces is the issue argument, a free-form description (`next` is no longer a recognised value — see § 1). § 1 branches on these parsed values, never on the raw `$ARGUMENTS`, which on a chained run is `413 auto` and is neither numeric nor a description. If `rest` contains `full`, say that flag was retired on 2026-09-21 and drop it. Without `auto`, this command stops after § 8 as documented.

> Note: the GitHub steps below activate once `samantha_server` has a GitHub remote. Until then, treat the issue argument as a free-form feature description, skip the `gh` invocations, and proceed from § 2 onward — branch creation and PR steps no-op gracefully without a remote.

## 1. IDENTIFY & APPROVE

**Required before ANY work** (skip if no GitHub remote yet):

1. Find issue:
   - **`number` is set and `rest` is `["<number>"]`**: run `gh issue view <number> --json number,title,state`. If the call succeeds and `state == "OPEN"`, the user has unambiguously chosen the work — **proceed directly to § 2 without invoking `AskUserQuestion`**. Briefly state which issue you're starting (number + title) so the user can interrupt if it's the wrong one. Note: this is about *which issue to start*, not the issue's resolution status — the GitHub issue itself is still open and untouched. (This command never selects the issue itself — see the next bullet.)
   - **No argument** (`rest` is empty), **or the retired literal `next`**: stop and ask for an issue number, saying `next` was retired on 2026-09-21 if that is what was passed. Do **not** list open issues and pick — the queue's row order in `docs/todo.md`, not the issue list, is the order to implement, and `/merge-pr`'s `Next:` line is the pointer to it. This bullet comes before the free-form one deliberately: without it `next` reads as a feature description and the command would confirm scope for a phantom feature named "next".
   - **Free-form text** (no GitHub remote, or `rest` is anything else, including a number embedded in a sentence): treat `rest` joined by spaces as a feature description. **Use `AskUserQuestion`** to confirm scope before proceeding.
2. If the issue lookup fails (404, closed issue, network error), surface the error and **use `AskUserQuestion`** to ask how to proceed (retry, treat as free-form, abort).
3. `AskUserQuestion` is the gate only when scope is ambiguous. A valid open issue number is unambiguous — trust the user's explicit choice and continue.

## 2. PLAN

Think through the approach before touching code — for a complex issue, reason explicitly about dependencies, affected files, and risks, and revise as you explore.

Steps:

1. `gh issue view <number>` for full details (or use the free-form description from § 1 directly if no remote yet).
2. Read the relevant existing code. Use `Glob` and `Grep` first; only `Read` files that look directly relevant.
3. For complex issues, launch the **Explore agent** (quick) to find similar patterns in source.
4. **Decompose into TDD slices.** Break the feature into the smallest possible behavior slices. Each slice = one red-green-refactor cycle = one new failing test driving one minimal implementation step. Record slices with `TodoWrite`.

## 3. BRANCH

1. Create branch: `feature/issue-{number}-{desc}` or `fix/issue-{number}-{desc}` (skip if no remote yet — work on the current branch).
2. All commits go to the feature branch — never commit to main. (`/merge-pr` reconciles `docs/todo.md` on the PR branch before merging, so even the queue bookkeeping rides in the PR.)

## 4. IMPLEMENT (delegate to `test-first-implementer`)

Launch the `test-first-implementer` agent with the feature description and the slice plan from § 2. The agent owns the loop:

- **Red**: write a failing test, run it, confirm it fails for the right reason (real assertion failure, not a typo or missing import).
- **Green**: minimum code to pass.
- **Refactor**: improve clarity, applying the Four Rules of Simple Design with targeted Edits. Re-run tests after each refactor pass.
- Repeat per slice until the feature is done.

The agent will run the full validation pass at the end (`ruff format`, `ruff check --fix`, `mypy`, full `pytest`).

**Constraints (non-negotiable):**

- Never write production code without a failing test that requires it. This includes "obvious" code, error handling, and edge cases. (Beck's TDD rule 1.)
- Never broaden a test to make it pass. Fix the implementation, not the assertion.
- Never skip the refactor pass when the implementation grew non-trivial.
- Never commit during the loop. Commits happen at slice boundaries or feature completion, after the full suite is green.
- Never abstract before you have multiple use cases. Speculative abstraction is a Beck anti-pattern — inline first, abstract on the second use.

## 5. ARCHITECTURAL INVARIANTS

Before pushing, verify the change doesn't violate any of the invariants introduced in `.claude/agents/_base-reviewer.md` § "Architectural invariants", by the same names:

- **Deterministic-path purity** — code in `samantha_server/engine/` and `samantha_server/rules/` doesn't import the LLM client.
- **`list_applicable_rules` enforcement** — any code path proposing a transition flows through the kernel's gate.
- **Receipt emission** — every decision path emits a signed receipt.
- **Model-agnostic discipline** — no hardcoded model IDs outside `config.py` / `.env`.
- **PHI boundary** — any LLM-payload construction strips/hashes PHI fields.

If any are at risk, launch the `workflow-logic-reviewer` agent on the changed files before pushing. It has no Bash, so run `git diff` yourself and pass it the file list and the diff text.

## 6. VALIDATION & CORRECTNESS PASS (after `test-first-implementer` reports done)

1. `uv run pytest` (also enforced by pre-commit hook on `git commit`).
2. `uv run ruff format samantha_server/ tests/ scripts/ .claude/scripts/`, then `uv run ruff check samantha_server/ tests/ scripts/ .claude/scripts/ --fix`, each as its own Bash call.
3. `markdownlint-cli2 --fix "**/*.md"`.
4. `uv run mypy` with no path argument (per-file mypy runs automatically on Edit/Write via hook; this is the full project pass, and it follows `[tool.mypy] files`, which covers `samantha_server/` and `.claude/scripts/`).
5. Confirm all functions have type annotations.
6. Run `/code-review` on the working-tree diff, or `/code-review --fix` to
   apply its findings. `--fix` corrects existing code; it does not relax the
   test-first rule for new feature code.

## 7. PUSH & PR

(Skip if no GitHub remote yet — stop here and report locally.)

1. Commit on the feature branch: `git add <changed files>`, then `git commit -m "{feat|fix}: description"`, each as its own Bash call. The pre-commit hook runs `pytest` and `mypy` and blocks the commit on a failure. `test-first-implementer` never commits, so this is the step that does.
2. Push: `git push -u origin {branch}`.
3. Create PR: `gh pr create` with title `{feat|fix}: description`, body includes `Closes #{github_issue_number}`.

Code review happens via `/review-pr` after PR creation.

## 8. REPORT

Summarize back to the user:

- Issue (or feature) implemented.
- Slices completed (test file → production file mapping).
- Number of tests added.
- Files changed.
- Any deferred follow-up (with rationale).
- PR URL (if pushed).

## 9. AUTO-CHAIN (only when `AUTO_CHAIN=true`)

Skip this section entirely if `AUTO_CHAIN` is not `true`.

**Preconditions for chaining** (all must hold):

- `AskUserQuestion` was **not** invoked at any point during § 1 through § 8 — covers § 1's scope-choice path AND any § 2 / § 4 / § 5 path that may surface a question (e.g., the `test-first-implementer` agent halting for guidance, or an architectural-invariant reviewer escalating). The chain only fires when the entire issue completed without human adjudication. **Sub-agents cannot ask.** No agent under `.claude/agents/` lists `AskUserQuestion` in its `tools:` frontmatter, so a `test-first-implementer` halting for guidance or a reviewer escalating can only say so in the report it returns. That report is what this precondition reads: a returned report naming an unresolved choice is an ask owed, and the chain must not fire until this session has asked it here, at which point the ask itself trips the precondition.
- § 7 successfully pushed a branch and created a PR (a PR number is known).
- No step in § 4–§ 6 reported a failure.

If any precondition fails, stop after § 8 and tell the user why the chain didn't fire.

If all preconditions hold:

1. The chain args are `{PR#} auto`.
2. Print one line: `Auto-chain: invoking /review-pr {chain-args} — interrupt to stop.`
3. Invoke the Skill tool with `skill="review-pr"`, `args="{chain-args}"`.
4. The result should be `/review-pr`'s Step 4 report. If it is anything else — an error or a fragment — say so explicitly, since `code_reviews/PR{N}-*/` on disk and the PR's comments on GitHub are the evidence of how far it got.

`/review-pr` runs inline in this session, and only the review fan-out (`/review-pr-cold`) is forked, so `/fix-review` and `/merge-pr` run here too, and the chain ends with `/merge-pr`'s `Next:` line. The `— interrupt to stop.` lines print before each hop and once more by `/merge-pr` immediately before `gh pr merge`. The one stretch you cannot interrupt is the forked review, which runs to completion and returns.
