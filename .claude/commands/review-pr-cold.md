---
allowed-tools: Bash(.claude/scripts/run:*),Bash(gh pr comment:*),Bash(gh pr diff:*),Bash(gh pr view:*),Bash(mkdir:*),Bash(rm -f code_reviews/:*),Bash(cd code_reviews/:*),Agent,Read,Write
description: The forked half of /review-pr. Fan out the reviewers, validate and consolidate their findings, post the PR comment. Never fixes, merges, or chains.
context: fork
background: false
---

Review PR $ARGUMENTS in a cold context and leave the results on disk and on GitHub.

**This command runs in a forked, empty context.** `context: fork` gives it the same empty context a `/clear` would, so Step 3's verification gate is never run by the context that implemented the PR. `background: false` is load-bearing: a backgrounded fork loses the Agent tool that Step 2's fan-out needs. It is invoked by `/review-pr`, which runs inline and owns everything that happens after the review: the fix-or-merge decision, `/fix-review`, and `/merge-pr`. **This command does none of that.** Its product is the files under `code_reviews/PR{N}-{title}/` and the comment on the PR; its final message (Step 5) tells the caller where to look.

**Argument parsing.** Run `.claude/scripts/run chain.args "$ARGUMENTS"` (quoted, so a shell character in the arguments cannot break the call). It prints `{"autoChain": bool, "number": int|null, "rest": [...]}`. `number` is the PR number, `<N>` in every command block below; if it is null, stop and say so. Every non-digit token in `rest` is an aspect keyword for Step 2. If it reports `autoChain: true`, print `auto ignored: /review-pr-cold never chains; the caller does.` Chaining is the caller's job, and this command must never invoke another skill.

## Step 1: Setup

```bash
gh pr view <N> --json title,number,headRefOid -q '"\(.number) \(.title) \(.headRefOid)"'
mkdir -p code_reviews/PR<N>-<sanitized-title>
rm -f code_reviews/PR<N>-<sanitized-title>/agents-launched.txt code_reviews/PR<N>-<sanitized-title>/validated-findings.json
rm -f code_reviews/PR<N>-<sanitized-title>/*.md
gh pr diff <N> > code_reviews/PR<N>-<sanitized-title>/pr.diff
```

Run each line as its own Bash call with the literal path: no shell variables, no `&&`.
On a fresh directory the `*.md` line exits 1 with zsh's `no matches found`: nothing
matched, so there was nothing to delete. That is expected; carry on to the next line.

Directory name: PR number + lowercase title with non-alphanumeric replaced by hyphens.
The diff is saved to `code_reviews/PR{N}-{title}/pr.diff` for reuse by `/fix-review`. Keep
the `headRefOid`: Step 3 stamps it into the consolidated review so `/review-pr` can tell
this run's files from a previous run's.

The `rm -f` is what makes a re-run honest: the directory is reused across runs, so without it
a previous run's `{agent}.md` would satisfy Step 2's wait loop and Step 3's completeness check
before this run's agents had written anything, and the consolidated review would carry this
run's `Head:` over the last run's findings. `code_reviews/` is gitignored, so nothing here is
ever committed.

## Step 2: Select and Launch Agents

```bash
.claude/scripts/run review.select <N> <aspect keywords, if any>
```

It prints `{ tier, docsOnly, agents, matched, keywordsUsed, unknownKeywords }` from
`gh pr diff <N> --name-only`. **`agents` is the launch set**; `tier` is stamped into the
consolidated review; `matched` names, per rule, the changed paths that tripped it, so a
surprising tier can be read off the output. Print `unknownKeywords` if non-empty.

What the script encodes, so the output can be read without opening it (the path lists
themselves live only in `.claude/scripts/review/select.py`, and changing them *is* changing
review depth; keep such a change in its own commit):

- **Docs-only**: every changed path is `*.md` or under `docs/`, **and** none is code-bearing
  (hooks, the `.claude/` tree, the package, tests, scripts, charts, the project and lock
  files, lint and secret-scan config, `.github/CODEOWNERS`). A slash command is
  Markdown-shaped and code-bearing. Runs only documentation-accuracy-reviewer.
- **Code**: everything else. Always code-quality-reviewer, silent-failure-hunter,
  workflow-logic-reviewer and test-coverage-reviewer; plus security-code-reviewer when the
  config module, the receipts package (signing, store, audit), the LLM package (the PHI
  boundary), the RBAC module, `.env.example`, or `.github/CODEOWNERS` changed. Four or five
  reviewers.
- **Keyword-only**: performance-reviewer, type-design-reviewer, and
  documentation-accuracy-reviewer on a code PR run only when asked for. In the source
  harness those three produced about half of every finding refuted at consolidation and few
  of the Critical/High ones that survived; the base four produced almost everything that did.
- **Aspect keywords** (`quality`, `perf`/`performance`, `tests`/`testing`,
  `docs`/`documentation`, `security`/`sec`, `workflow`/`logic`, `invariant`/`invariants`,
  `errors`/`failures`, `types`) always override the tier: a human asking for
  `security` gets security-code-reviewer regardless.

### Launch

**Record the launch set first.** Before invoking the Agent tool, write the selected agents to `code_reviews/PR<N>-<title>/agents-launched.txt`, one name per line. The wait loop below, Step 3's completeness check, Step 5's report, and `/review-pr`'s own verification all read that file rather than a recollection of which agents were launched. A condition typed from memory that omits one agent exits early, and every later check then agrees with the omission; a recorded list cannot be forgotten twice.

Launch selected agents in parallel. Each agent reads `code_reviews/PR<N>-<title>/pr.diff` and saves findings to `code_reviews/PR<N>-<title>/{agent}.md`. Every launch prompt must give the literal paths of both files and must say: "First Read `.claude/agents/_base-reviewer.md` in full before reviewing; its Review Process is mandatory, including step 2 (read each changed function, its callers and its callees, not only the diff)." A prompt that points only at the Structured findings section gets a review of the diff alone: in one observed run, the reviewers launched that way read no file beyond it.

**Then block until every launched agent has completed. Do not end the turn while one is still running.** The Agent tool returns immediately, and a forked subagent that ends its turn has *returned*: its reviewers are orphaned to the invoking session, which then does Steps 3 and 4 in the context this fork exists to avoid. No task-wait tool exists in a subagent's tool list, so wait with a bounded foreground shell loop over the findings files:

```bash
cd code_reviews/PR{N}-{title} || exit 1
i=0
while missing=$(while read -r a; do [ -s "$a.md" ] || printf '%s ' "$a"; done < agents-launched.txt); [ -n "$missing" ]; do
  i=$((i+1)); [ $i -gt 45 ] && { echo "TIMED OUT after ~7.5min; missing: $missing"; exit 2; }
  sleep 10
done; echo "ALL PRESENT"
```

**Pass `timeout: 600000` on that Bash call.** The block is budgeted at roughly 7.5 minutes, which fits inside the tool's 10-minute ceiling but is well past its 2-minute default. Without an explicit timeout the call is killed mid-loop, Step 3 then consolidates from whatever files happen to exist, and `/review-pr` Step 2 reports a partial fan-out on a run that was not partial: the exact failure this wait exists to prevent.

The loop is driven by `agents-launched.txt`, so it has no per-agent placeholders to fill and the same text serves one agent (docs-only launches only documentation-accuracy-reviewer) or nine. Step 1 cleared the directory's `.md` files, so a findings file exists only when this run's agent wrote it. Run the block exactly as written apart from the directory name.

Read the exit code, not only the printed text. `0` with `ALL PRESENT` is the only signal that the fan-out completed. `2` with `TIMED OUT` means the budget ran out while agents were still working: re-issue the identical block, up to three issues in total (~22 minutes). `1` means the directory is missing, which is a Step 1 failure rather than a slow agent, so re-issuing will not help.

Only after the third `TIMED OUT` are the agents it names a **partial fan-out**: record them and proceed to Step 3 anyway.

## Step 3: Consolidate

**First, verify the fan-out completed.** For each agent named in `agents-launched.txt`, confirm its
`code_reviews/PR{N}-{title}/{agent}.md` exists and is non-empty. Any agent that did not return
findings is a **partial fan-out**: name it in the Step 4 comment and the Step 5 report,
and never let a partial review read as a complete one.

Then work the three sections below in the order they appear: the validation script, the
verification gate, and the dedup rules. Together they produce the accepted set, the
CONFIRMED/PLAUSIBLE marks and the two refuted appendices that the consolidated review is
made of. **Write `code_reviews/PR{N}-{title}/PR{N}-CONSOLIDATED-REVIEW.md` last**, from
their output, in the shape given under "Output Format". Creating the file first would turn
each of those sections into an optional later edit to a document already on disk.

### Validation (before the gate)

```bash
.claude/scripts/run review.validate code_reviews/PR<N>-<title>
```

Every reviewer writes a fenced ```json block of structured findings beside its prose
(`_base-reviewer.md` § "Structured findings"). The script accepts a finding only if it names
a severity, a `file:line` inside a hunk of `pr.diff`, a non-empty trigger and outcome, and a
confidence of at least 76; a Critical outside the diff, or with no readable location, is kept
and marked `unverified` rather than dropped. It writes `validated-findings.json` (accepted and
rejected, each rejection with its reason) and prints the counts, including
`agentsWithoutBlock`, an agent that wrote no block at all, which is a format miss to name in
Step 5, not a reason to guess, and `agentsWithoutFile`, a launched agent with no findings
file at all, which is the partial fan-out to name in Step 5. It also prints
`unverifiedCriticals`, the number of accepted Criticals kept with no diff line to point
at; Step 5 reports that count, so a human sees how much of the top severity could not be
located rather than having to infer it from the matrix.

**Consolidate the accepted findings.** Each accepted finding carries `onAddedLine`:
`false` means it sits on a context line inside a hunk, which is code this PR did not
itself change. Weigh that when setting the Issue Matrix's `In PR Scope?` column.
List every rejected one, with the script's reason, in
a "Refuted at validation" appendix, so a dropped finding is visible. The verification gate
below then runs over the accepted set only: it is the judgment half of a check whose
mechanical half just ran.

### Verification Gate (before dedup)

For each finding, confirm it names concrete triggering inputs/state and the resulting wrong output, crash, or invariant breach. Classify:

- CONFIRMED: triggering inputs and wrong outcome are nameable. Keep.
- PLAUSIBLE: mechanism is real but the trigger can't be pinned from the diff. Keep, but mark "(unverified)" in the Issue column.
- REFUTED: cannot ground a failure scenario. Drop, and list dropped findings in a "Refuted at consolidation" appendix so the signal isn't silently lost.

Critical-severity findings (per `_base-reviewer.md`: architectural-invariant violations, security vulnerabilities, data loss, incorrect workflow state transitions, rule-spec inconsistencies, breaking changes) are never REFUTED. If a Critical cannot be grounded to a concrete trigger from the diff, classify it PLAUSIBLE "(unverified)" and keep it; an invariant breach is reportable whether or not a runtime trigger is nameable. This prevents a top-severity finding from being silently dropped and from flipping `/review-pr`'s actionable count to zero.

When the same finding is raised by more than one agent with different labels, take the strongest: CONFIRMED over PLAUSIBLE, and never REFUTE a finding any agent grounds as CONFIRMED.

### Deduplication Rules

Before building the Issue Matrix:

1. **Merge duplicates**: If two or more agents flag the same issue (same file, same line, same root cause), merge them into a single row. List all reporting agents in the Reviewer(s) column.
2. **Severity conflicts**: When agents disagree on severity, use the highest level.
3. **Complementary findings**: If agents flag the same location for different reasons (e.g., security-code-reviewer flags PHI in a log line AND workflow-logic-reviewer flags the same line as a PHI-boundary breach), keep them as separate rows only if they require different fixes; otherwise merge.

### Output Format

```markdown
# Consolidated Review for PR #<N>

## Summary
[2-3 sentences]

Stakes tier: code | docs-only
Head: <headRefOid from Step 1>

## Issue Matrix
(Use format from `.claude/memories/review-issue-matrix.md`, with columns in the exact same order as in the template)

## Actionable Issues
[Issues where In PR Scope AND Actionable are Yes]

## Deferred Issues
[Issues where either is No, with reason]
```

## Step 4: Post Comment

Write the body (all findings, counted by severity) to
`code_reviews/PR<N>-<title>/comment.md` with the Write tool, then post that file:

```bash
gh pr comment <N> --body-file code_reviews/PR<N>-<title>/comment.md
```

Never pass the body inline with `--body "..."`: inside double quotes the shell runs every
backtick code span as a command substitution, so the posted review loses its file and symbol
names without any error.

The body's first line is exactly `## Code Review — PR #<N>`. `/review-pr` looks for that
heading on GitHub to confirm the review was published, so nothing precedes it.

This comment counts **all** findings by severity; `/review-pr` counts only the **actionable**
subset and reports both, labelled. If the `gh pr comment` call fails, record the failure:
`/review-pr` will not chain past it.

## Step 5: Report

**Step 5 always runs**; no earlier step may end the command before it. This final message is
the only thing `/review-pr` sees, and it reads the fields below to decide what to do next, so
give every one of them, in this order, even when the value is "none":

- **Review dir**: the exact path `code_reviews/PR{N}-{title}/`. The title is sanitized here and
  nowhere else, so the caller cannot derive it.
- **Head**: the `headRefOid` from Step 1, as stamped into the consolidated review.
- **Stakes tier**: code or docs-only.
- **Agents launched** (as recorded in `agents-launched.txt`), and **agents that did not
  return findings** (the partial fan-out list, or "none").
- **Consolidated review**: written or not, with the path.
- **Validation**: accepted, rejected, `unverifiedCriticals`, `agentsWithoutBlock` and
  `agentsWithoutFile` from Step 3's script.
- **All findings by severity**: the Step 4 counts.
- **Comment**: posted or failed, with the error text if it failed.

Nothing else. Do not invoke `/fix-review`, `/merge-pr`, or `/issue`; do not count the
actionable subset or recommend a decision. The caller counts from the file.

---

## Agent Instructions

Each agent:

1. Read `code_reviews/PR{NUMBER}-<title>/pr.diff` using the Read tool
2. Save findings to `code_reviews/PR{NUMBER}-<title>/{agent-name}.md` with:
   - Summary (2-3 sentences)
   - Findings by severity
   - File:line references
   - The structured ```json block from `_base-reviewer.md` § "Structured findings", even when empty
