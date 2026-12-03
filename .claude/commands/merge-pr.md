---
description: Merge a PR, clean up branches, reconcile the todo queue, and suggest the next queued issue
allowed-tools: Bash(.claude/scripts/run:*),Bash(gh pr merge:*),Bash(git add:*),Bash(git commit:*),Bash(git push:*),AskUserQuestion
---

Merge PR $ARGUMENTS. Before the merge, `docs/todo.md` is reconciled against GitHub **on the PR branch**, so the queue update lands in the same merge commit as the code; after it, the report ends with a `Next:` line naming the first eligible row of the queue (plus a line saying whether its `/issue` command reached the clipboard), and stops. This command is the last step of one issue's chain; nothing starts the next issue but the owner.

**The plumbing is two scripts; this file is the part a script must not do.** `merge.premerge` resolves the PR, checks out its branch, runs the queue reconciliation, and commits and pushes the queue edit. `merge.postmerge` confirms the merge, cleans up, and computes the `Next:` line. Both print one JSON object whose `report` field is the text to show, already worded to the rules below, and both take the arguments exactly as given (`269 auto` is fine: they parse the number themselves and ignore `auto`). What stays here is the merge itself, because `gh pr merge` must be a command *you* issue, bare, so the auto-mode classifier sees it (Step 2), and the one question that needs the owner (the already-merged path). The rules the scripts implement live in `.claude/scripts/merge/` and `.claude/scripts/todo/`, tested under `tests/harness/`; read those, not this file, for *why* a queue row moved.

There is no cross-issue chain. A `full` flag used to start the next issue in the same session and was retired on 2026-09-21; each issue gets its own session, started by hand from the `Next:` line. A constraint that outlives the merged issue is a `gh issue comment` on the issue it constrains, never a note in the queue (`CLAUDE.md` § "The filing bar").

## Step 1: Prepare

```bash
.claude/scripts/run merge.premerge "$ARGUMENTS"
```

Act on `outcome`. Exit 2 with no JSON means there was no PR number in the arguments: print the usage line and stop. The same holds for `merge.postmerge` in Step 3.

- **`ready`**: the branch is checked out and the queue commit, if any, is pushed. Go to Step 2.
- **`stop`** (exit 1): print `reason` and any `report` lines, then **stop before the merge**. Nothing irreversible has happened, and the remedy is in `reason`: a dirty `docs/todo.md` to commit or stash, a push the pre-push gate rejected (`CLAUDE.md` § "Local CI gate"), a PR that is closed, unpushed commits that touch more than the queue file (never reviewed, so never pushed here), or a remote branch that moved and conflicts with the queue commit (the rebase is aborted; the reason gives the reset). Once the remedy in `reason` is applied, a re-run of `/merge-pr` resumes cleanly. The script's own `git commit` never reaches the Claude pre-commit hook, which watches only commands issued here; the pre-push gate runs `tests/harness/test_todo_file.py` on the push, so a malformed queue still cannot reach the PR.
- **`already-merged`**: the PR was merged by hand or on an earlier run, so the reconciliation ran on `main` and was **not** committed. If `queueCommit` is `"none needed"`, skip to Step 3. Otherwise ask with `AskUserQuestion`, naming what the `report` lines say changed: commit and push on `main`, or leave `docs/todo.md` edited for the owner to route through a branch. Only on the first answer run `git add docs/todo.md`, then `git commit -m "docs: reconcile the queue after GH-<N> merged"`, then `git push origin main`, each as its own call. A commit on `main` is the exception, not the design; say which happened in Step 4. Then go to Step 3.

## Step 2: Merge

Print one line: `Merge: gh pr merge <N> --merge --delete-branch — interrupt to stop.` It is the last prompt before the one irreversible action in the chain. `<N>` is the `pr` field from Step 1.

**Issue `gh pr merge <N> --merge --delete-branch` as the entire Bash command.** No `cd` before it, no `| tail`, no `; echo $?`, no `&&`, no `2>&1`. `Bash(gh pr merge:*)` is a prefix allow rule, resolved before the auto-mode classifier only when the whole command matches it; any appendage makes the call compound, and the classifier, seeing an irreversible merge, may refuse it.

Whatever its exit code, go to Step 3 **unless it was a permission denial**. A non-zero exit can mean the merge landed and only `--delete-branch` failed, or that someone merged by hand meanwhile; `merge.postmerge` checks the PR's state on GitHub and stops on its own if it is not `MERGED`.

**A permission denial is not a command failure.** Its text names the classifier:

> Permission for this action was denied by the Claude Code auto mode classifier.

The PR is still open and the queue commit waits on the branch. If the denied command was anything other than the bare string, say so, quote it, and re-issue **exactly** the bare string once. A denial of the bare command, on the first try or that one retry, is reported as **declined, not attempted-and-failed**; there is no third attempt and no variation. Give the owner two routes:

- Run `! gh pr merge <N> --merge --delete-branch` themselves, then re-run `/merge-pr <N>`, which resumes through the already-merged path.
- Add a `gh pr merge` line to `autoMode.allow` in their user settings. It is a global setting, so **offer it, never make it.**

**Never route around a denial**: not with `gh api`, not by pushing a merge commit to `main`, not by having a script run the merge. The halt is only worth anything because it is trustworthy.

## Step 3: Clean up and pick next

```bash
.claude/scripts/run merge.postmerge "$ARGUMENTS"
```

- **`done`**: go to Step 4.
- **`stop`** (exit 1): print `reason` and stop. Either the PR is not merged (the merge failed for a reason other than a denial; say so with Step 2's stderr), or a cleanup command failed and the local repo is half-updated (the reason names the command, so the owner can finish by hand).

## Step 4: Report

Print, verbatim and in order: the Step 1 `report` lines, then the Step 3 `report` lines. Add one line saying where the queue commit went if Step 1 took the already-merged path and the owner answered. Add nothing else; the scripts already distinguish "already accurate" from "unverified", say every added row is unordered and where it landed, and end with the `Next:` line, its clipboard line, and any warnings.

**The `Next:` line is a suggestion, never an action: this command never invokes `/issue`.** The owner starts the next issue by hand, in a fresh session. When an issue is selected, `merge.postmerge` copies `/issue <N> auto` to the clipboard (macOS `pbcopy`, on the machine running Claude Code) so that start is a paste; its report says whether the copy worked.
