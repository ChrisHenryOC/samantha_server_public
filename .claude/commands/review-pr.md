---
allowed-tools: Bash(.claude/scripts/run:*),Bash(gh pr view:*)
description: Review a pull request
---

Review PR $ARGUMENTS (auto-detect from current branch if empty).

**This command runs inline; the review itself runs in a fork.** Step 1 invokes `/review-pr-cold`, a `context: fork` command that fans out the reviewers, runs the validation and verification gates, writes the consolidated review, and posts the PR comment in an empty context, so no finding is verified by the context that implemented the PR. Everything after that is this command's, in the invoking session: reading the result off disk, the fix-or-merge count, and the `/fix-review` and `/merge-pr` hops. Keeping those inline is what lets a halt or an `AskUserQuestion` inside `/fix-review` or `/merge-pr` reach the terminal: this session is never a fork. Each command's `allowed-tools` governs its own steps, including a command invoked from here via the Skill tool, so `/review-pr-cold` runs `mkdir`, `gh pr diff`, and `gh pr comment` under its own frontmatter, not this one.

**Argument parsing.** Before Step 1, run `.claude/scripts/run chain.args "$ARGUMENTS"` (quoted, so an apostrophe or other shell character in the arguments cannot break the call). It prints `{"autoChain": bool, "number": int|null, "rest": [...]}`: the exact-equality `auto` flag, the first all-digit token, and every other token in order. Set `AUTO_CHAIN` from `autoChain`. `number` is the PR number, `<N>` in every command block below; never paste the raw `$ARGUMENTS`, which on a chained run is `269 auto` and is a `gh` usage error. If `number` is null, auto-detect it from the current branch with `gh pr view --json number -q .number`; if that fails too, stop and say so. Every non-digit token in `rest` is an aspect keyword (e.g., `tests`, `security`) passed through to Step 1; a `full` token was retired on 2026-09-21, so say so and drop it. Without `auto`, this command stops after Step 4 as documented.

## Step 1: Run the cold review

Print one line: `Review: forking /review-pr-cold {PR#} {aspect keywords}. Runs to completion, cannot be interrupted between its steps.`

Invoke the Skill tool with `skill="review-pr-cold"`, `args="{PR#} {aspect keywords}"`: the PR number and any aspect keywords, **never** `auto`. The fork strips and ignores it, but passing it would misstate whose job the chain is.

The result is the fork's Step 5 report: review dir, head SHA, stakes tier, agents launched and any that did not return, whether the consolidated review was written, the validation counts, the all-findings counts, and whether the comment posted.

## Step 2: Verify from disk and GitHub

The fork's report is a pointer, not the evidence. Check it against disk and GitHub:

```bash
.claude/scripts/run review.verify <N>
```

It prints `{ partial, reasons, dir, tier, head, actionable, bySeverity, rows }`. **`partial:
true` means the run must not chain**, and `reasons` says why: disk and GitHub win over the
report in every case. What it checks: exactly one `code_reviews/PR<N>-*/` directory (zero, or
more than one after a retitle, is partial); every agent in `agents-launched.txt` wrote a
non-empty findings file (`MISSING: <agent>` otherwise; an honestly reported timeout is still
a partial fan-out); the consolidated review exists with a `Stakes tier:` and a `Head:` line;
the `Head:` equals the PR's `headRefOid`, or differs from it only by the queue file that
`/merge-pr` Step 2 commits (`code_reviews/` is gitignored, so review artifacts never move the
head; any other path means the files are from an earlier run against code that no longer
exists); and at least one PR comment starts with `## Code Review — PR #<N>` (otherwise the
review is not published, whatever the report said).

**Expect `partial: true` with a stale-head reason on any re-run after a fix round.** The
fix commits moved the head with code changes, so the artifacts are for an older SHA and
the script says so. That is the check working, not a defect: `/merge-pr` never calls this
script, so it cannot block a merge, and a fresh `/review-pr` produces new artifacts for the
new head.

**If `review.verify` itself fails** -- it exits non-zero, or prints anything that is not the
JSON object above -- treat the run as partial, with the reason `review.verify did not
produce a readable result`, quoting its stderr or first output line. Skip Step 3 and fall
through to Step 4's **Did not continue** bullet. Do not fall back to the fork's Step 5
report: this step exists because that report is a pointer and not evidence, so a check that
cannot be read is an unverified run, never a passing one.

`actionable` is Step 3's count, already taken at the tier's threshold; `bySeverity` is the
all-findings count for Step 4. If the fork's result was not a Step 5 report at all (an
error, an empty message, a fragment), say so as well; the script's `reasons` tell you which
of its products exist anyway.

On partial, record `reasons` and skip Step 3.

## Step 3: Auto-chain (only when `AUTO_CHAIN=true`)

Skip this section entirely if `AUTO_CHAIN` is not `true` (the parser's `autoChain`, not a text search of `$ARGUMENTS`: `Auto` and `autopilot` do not count).

**Do not chain if Step 2 found the run partial.** That covers the missing comment (a merge with no published review is the outcome that comment exists to prevent), the stale head, and the incomplete fan-out. Record the reason and **fall through to Step 4**, using its **Did not continue** bullet. "Do not chain" means skip the rest of this section, not end the command.

Otherwise, take `actionable` from Step 2's output: the Issue Matrix rows where **In PR Scope = Yes AND Actionable = Yes AND Severity ∈ {Critical, High, Medium}** on a code PR, or **Severity ∈ {Critical, High}** on a docs-only PR. On a docs-only PR, Mediums stay in the consolidated review and the PR comment rather than triggering a fix round; the merge can still pick them up cheaply if the author wants.

The chain args are `{PR#} auto`.

- **If that count is zero**: print `Auto-chain: no actionable issues at the tier's threshold. Invoking /merge-pr {chain-args} — interrupt to stop.` Then invoke the Skill tool with `skill="merge-pr"`, `args="{chain-args}"`.
- **Otherwise**: print `Auto-chain: invoking /fix-review {chain-args} — interrupt to stop.` Then invoke the Skill tool with `skill="fix-review"`, `args="{chain-args}"`.

Both hops run inline in this session. Each prints its interrupt-to-stop line before it starts, `/merge-pr` prints one more immediately before `gh pr merge`, and any `AskUserQuestion` from `/fix-review` reaches the terminal directly. A halt inside `/fix-review` or `/merge-pr` halts *that* command and returns here; never end this command before Step 4.

## Step 4: Report

**Step 4 always runs**: plain review, auto-chained run, or halt, and no earlier step may end
the command before it. One block, every hop that ran:

- **Review**: stakes tier; agents launched and any that did not return findings; the
  validation counts (accepted, rejected, `unverifiedCriticals`, `agentsWithoutBlock`,
  `agentsWithoutFile`); the Issue Matrix row count (`rows`); the all-findings count by
  severity and, separately, the actionable count at the tier threshold;
  whether the fork's comment posted; and the path
  `code_reviews/PR<N>-{title}/PR<N>-CONSOLIDATED-REVIEW.md`.
- **Fix** (if `/fix-review` ran): fixes applied, deferred items, and any validation step that
  could not run.
- **Merge** (if `/merge-pr` ran): merged or not, and the queue update result.
- **Did not continue** (halted *or* declined by precondition): which hop and why, verbatim.
