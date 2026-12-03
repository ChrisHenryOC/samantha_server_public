# `.claude/`: the Claude Code harness

This folder is the project's [Claude Code](https://claude.com/claude-code)
configuration: the slash commands, subagents, hooks and helper scripts
that drive work on this repo, issue by issue, from implementation through
review to merge. None of it is product code. The engine under
`samantha_server/` neither imports nor depends on anything here.

The project-wide rules every session follows (architectural invariants,
the work queue, the filing bar, the local gate) are in the root
[`CLAUDE.md`](../CLAUDE.md). This README says what each piece of the
harness is and where it fits.

## Layout

| Path | What it holds |
|------|---------------|
| [`settings.json`](settings.json) | Shared project settings: the hook wiring below, and one permission rule (`gh pr merge`) |
| [`commands/`](commands/) | Slash commands, one Markdown prompt each |
| [`agents/`](agents/) | Subagent definitions: reviewers, an implementer, a simplifier |
| [`skills/`](skills/) | Model-invoked skills in the agentskills.io format |
| [`hooks/`](hooks/) | Shell hooks run by Claude Code around tool calls |
| [`scripts/`](scripts/) | Python helpers the commands call, so deterministic steps run as code rather than as prose the model interprets |
| [`memories/`](memories/) | Reference notes that commands and agents read on demand |

`settings.local.json` and `scheduled_tasks.lock` are per-machine and
gitignored.

## The command chain

Work moves one issue per session through four commands:

```text
/issue <N> auto  ->  /review-pr  ->  /fix-review  ->  /merge-pr
```

| Command | What it does |
|---------|--------------|
| [`/issue`](commands/issue.md) | Implements a GitHub issue test-first (through the `test-first-implementer` agent), runs the local gate, and opens a PR |
| [`/review-pr`](commands/review-pr.md) | Reviews a PR. It forks [`/review-pr-cold`](commands/review-pr-cold.md), which launches the reviewer agents, validates and consolidates their findings, and posts one PR comment; it never fixes or merges |
| [`/fix-review`](commands/fix-review.md) | Fixes the high and medium findings from the review, and handles deferred ones under the filing bar in `CLAUDE.md` |
| [`/merge-pr`](commands/merge-pr.md) | Reconciles the queue, merges, cleans up branches, and ends with a `Next:` line naming the next queued issue |

With `auto`, each command hands off to the next. `/merge-pr` stops at
the `Next:` line: the next issue starts in a fresh session, by hand.

One command sits outside the chain:
[`/replay-scenarios`](commands/replay-scenarios.md) replays the vendored
scenario corpus against the rule engine and reports accuracy.

The work queue these commands read and update is
[`docs/todo.md`](../docs/todo.md). Row order is the order to implement.

## Agents

[`_base-reviewer.md`](agents/_base-reviewer.md) is not an agent. It is
the shared contract every reviewer reads first: project context, the
architectural invariants, the review process, and the structured-findings
JSON format that `review.validate` checks.

| Agent | Role |
|-------|------|
| `code-quality-reviewer` | Quality, maintainability, best practices |
| `documentation-accuracy-reviewer` | Documentation and docstring accuracy; the only reviewer on a docs-only PR |
| `performance-reviewer` | Performance issues and bottlenecks |
| `security-code-reviewer` | Security vulnerabilities |
| `silent-failure-hunter` | Silent failures, weak error handling, inappropriate fallbacks |
| `test-coverage-reviewer` | Test implementation and coverage |
| `type-design-reviewer` | Type design, dataclass invariants, type safety |
| `workflow-logic-reviewer` | Workflow state logic, rule specs, routing correctness |
| `test-first-implementer` | Red-green-refactor TDD; `/issue` delegates implementation to it |
| `code-simplifier` | Reduces complexity after review fixes, preserving behavior |
| `rule-primitive-author` | Designs a new rule primitive when an SOP needs a shape the catalog lacks |

Which reviewers a PR gets is decided by `review.select` (below), not by
the model.

## Skills

[`clarify-issue`](skills/clarify-issue/SKILL.md) walks through an issue's
open questions one at a time, each with a recommendation, and posts the
resolutions back to the issue. It is for issues not yet ready to
implement; ready ones go to `/issue`.

The product's own LLM-consultable skills are a different thing and live
in `samantha_server/skills/specs/`.

## Hooks

Wired in [`settings.json`](settings.json):

| Hook | When | Effect |
|------|------|--------|
| [`pre-commit-checks.sh`](hooks/pre-commit-checks.sh) | Before any Bash call; acts only on `git commit` | Runs `pytest` then `uv run mypy`, and blocks the commit if either fails |
| [`run-mypy.sh`](hooks/run-mypy.sh) | After Edit or Write on a Python file | Runs mypy on that file. Advisory, never blocks |
| [`run-markdownlint.sh`](hooks/run-markdownlint.sh) | After Edit or Write on a Markdown file | Runs `markdownlint-cli2 --fix` on that file. Advisory, never blocks |

All three need `jq`. The push gate is separate: `.githooks/pre-push`
runs [`scripts/ci/run.sh`](../scripts/ci/run.sh), as `CLAUDE.md`
describes.

## Scripts

Commands call these through the [`run`](scripts/run) wrapper, which sets
`PYTHONPATH` so each package resolves as a top-level module and executes
through `uv`:

```bash
.claude/scripts/run todo.next --just-closed 257
```

Each prints one JSON object for the command to act on.

| Package | Used by | What it does |
|---------|---------|--------------|
| [`chain/`](scripts/chain/) | All four chain commands | `chain.args` parses `$ARGUMENTS` (the `auto` flag, the issue or PR number, aspect keywords) |
| [`review/`](scripts/review/) | `/review-pr` | `review.select` picks the reviewer set from the changed paths (the review policy, as code); `review.validate` accepts only findings that cite a line inside the diff with enough confidence; `review.verify` checks the review landed on disk and on GitHub and counts actionable findings |
| [`merge/`](scripts/merge/) | `/merge-pr` | `merge.premerge` and `merge.postmerge` bracket the one `gh pr merge` the model issues itself, so the irreversible step stays visible to the permission classifier |
| [`todo/`](scripts/todo/) | `/merge-pr` | `todo.reconcile` syncs `docs/todo.md` with GitHub issue state; `todo.next` names the next issue; `todo.parse` reads and writes the queue table |

These are real code: `pyproject.toml` puts `.claude/scripts` on pytest's
`pythonpath` and in mypy's `files`, `scripts/ci/run.sh` runs ruff over
it, and coverage holds it to the same 100% gate as the rule primitives.
The tests live in `tests/harness/`.

## Memories

Notes that commands and agents load when they need them, not
auto-loaded context:

| File | Read for |
|------|----------|
| [`kent-beck-principles.md`](memories/kent-beck-principles.md) | The design principles reviewers and the implementer cite |
| [`review-issue-matrix.md`](memories/review-issue-matrix.md) | The issue-matrix format a review comment uses, which `review.verify` parses |
| [`gh-pr-review-syntax.md`](memories/gh-pr-review-syntax.md) | Posting a PR review with comments through `gh api` |
| [`github-cli-pr-comments.md`](memories/github-cli-pr-comments.md) | Inline PR comment positions and replies through `gh` |

## Changing the harness

- A command or agent prompt is checked by `tests/harness/`: every path,
  Python file and code name a prompt cites must exist, so a rename
  elsewhere can fail a harness test.
- Logic the model would otherwise apply by hand belongs in
  `scripts/`, with tests, rather than as more prose in a command.
- Run the full gate, `scripts/ci/run.sh`, before pushing.
