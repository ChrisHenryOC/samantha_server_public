# Project conventions for `samantha_server`

Operational pointers for any Claude Code session working in this repo.
See [`README.md`](README.md) for an architecture overview and quickstart.

## Where to author rules and skills

- **Deterministic rules** live in
  [`samantha_server/rules/specs/`](samantha_server/rules/specs/) as one
  YAML per rule (`<RULE_ID>.yaml`). The 9-primitive vocabulary is
  locked in
  [`docs/rule-breakdown/decision-gate.md`](docs/rule-breakdown/decision-gate.md).
  Outcome prefixes and field-naming conventions:
  [`docs/rules/conventions.md`](docs/rules/conventions.md).

- **LLM-consultable skills** live in
  [`samantha_server/skills/specs/<skill_name>/SKILL.md`](samantha_server/skills/specs/)
  in the agentskills.io format (YAML frontmatter + prose body). The
  decision boundary between a rule and a skill is documented in
  [`docs/rule-breakdown/rules-vs-skills.md`](docs/rule-breakdown/rules-vs-skills.md).

- **The operational guide** for adding either is
  [`docs/rule-authoring-methodology.md`](docs/rule-authoring-methodology.md)
  — read it before authoring a new rule or skill, extending the
  primitive set, or touching the action-handler boundary.

## Architectural invariants

Verify before pushing any change that touches the engine:

- **Deterministic-path purity** — code in `samantha_server/engine/` and
  `samantha_server/rules/` must not import the LLM client. The full
  deterministic set is `_REQUIRED_PATHS` in
  `tests/architectural/test_deterministic_purity.py`, and the imports
  it sanctions (each with its authorizing issue) are `_ALLOWED` there.
- **`list_applicable_rules` enforcement** — every code path proposing
  a transition flows through the kernel's dispatcher gate.
- **Receipt emission** — every decision path emits a signed receipt.
- **Model-agnostic discipline** — no hardcoded model IDs outside
  `config.py` / `.env`.
- **PHI boundary** — any LLM-payload construction strips or hashes PHI
  fields. Exception: `order_id` is deliberately a pass-through.
  It is a synthetic LIS identifier (not a HIPAA Safe Harbor element) and
  the model runs on oMLX inside the local trust boundary. `patient_name`
  and `patient_sex` remain STRIPPED; `event_data_hash` remains HASHED.

## The work queue

[`docs/todo.md`](docs/todo.md) is the queue. **Row order is the order
to implement**: read it top to bottom; the first row that is not
blocked is next.

Order lives there rather than in GitHub because issue numbers encode
*filing time*, not priority. Review-born follow-ups get high numbers,
so ordering by number buries them behind every planned issue
permanently.

| Owned by | What |
|----------|------|
| GitHub | issue state, title, body, and dependencies. A `Depends on GH-N` line in the body is authoritative |
| `docs/todo.md` | **order**, and **why** something is blocked |

Two consequences of that split are worth holding onto:

- **The queue is a working file, not a record.** A finished issue's row
  is **deleted**, never marked; "done" is expressed by absence. That
  keeps it short enough to re-read cheaply, and it is why the file holds
  only the table: `tests/harness/test_todo_file.py` rejects any section
  after `## Queue`. Completion reports never go in it; the PR body and
  `git log` hold what landed. A constraint that outlives the merged
  issue is a `gh issue comment` on the issue it constrains.
- **`status` deliberately mirrors GitHub** so the file reads without an
  API call, and that mirror is why the reconciliation in `/merge-pr` is
  not optional. `Open` means not started; `In review` means a PR exists
  and is unmerged, a state GitHub's *issue* status cannot express, since
  the issue stays open throughout.

The `depends on` column lists only the still-open blockers, as a reading
aid, and every id in it must itself have a row: a blocker the table does
not track cannot be ordered against, so `test_todo_file.py` rejects it
and the pre-commit hook rejects the commit. The issue body remains the
source of truth for dependencies, and the ids in both places are this
repo's `GH-N` form. `blocked` carries
free text (`—` when empty) and must never encode an ordering constraint:
row order already says "do this after GH-N", and a `blocked` cell is
never cleared automatically, so an issue reference there outlives the
issue it names and strands the row for good.

The reconciliation and the next-issue suggestion are scripts,
[`.claude/scripts/todo/reconcile.py`](.claude/scripts/todo/reconcile.py)
and [`.claude/scripts/todo/next.py`](.claude/scripts/todo/next.py), run
by `/merge-pr` **on the PR branch before the merge** so the queue update
lands in the same merge commit as the code. `/merge-pr` reaches them
through [`.claude/scripts/merge/`](.claude/scripts/merge/), whose
`premerge` and `postmerge` scripts bracket the one step the model runs
itself, the bare `gh pr merge`;
[`.claude/commands/merge-pr.md`](.claude/commands/merge-pr.md) says what
to do with their reports.

Scripts that exist only to serve a slash command live under
`.claude/scripts/`, beside the commands and hooks, not under `scripts/`:
they are harness tooling, not the product. Three settings make that tree
a real code tree rather than a dot-directory the tools skip, all in
`pyproject.toml` and `scripts/ci/run.sh`: pytest's `pythonpath` lists
`.claude/scripts` so tests import `todo.parse` as a top-level package,
mypy's `files` lists it so `--strict` covers it, and `scripts/ci/run.sh`
passes it to `ruff format --check` and `ruff check`. Coverage's
`include` adds `.claude/scripts/**/*` to the authoritative
`fail_under = 100` gate. Their tests live under `tests/harness/` like
everyone else's, and `tests/harness/test_todo_file.py` enforces the
queue file's shape wherever the suite runs.

## The filing bar

A finding becomes a **new GitHub issue** only if it clears an impact test — it:

- **(a)** changes a routing decision, a receipt, or the replay-corpus ground
  truth,
- **(b)** lets PHI cross the LLM payload boundary or breaks a signed
  receipt's verifiability, or
- **(c)** breaks the local gate (`scripts/ci/run.sh`) in a way a push would
  not catch.

Everything below the bar is handled where it was found: fixed in the current
PR, or added as a `gh issue comment` on the existing issue it constrains.
Failing both, it is **dropped** — the review artifact that names it is under
`code_reviews/`, which is gitignored, so the note survives only as long as
the working tree does. That is the intended cost, not an oversight: a
finding nobody is willing to fix now and nobody can attach to an existing
issue is one the queue should not carry.

Severity is not the test — severity measures a finding against the code, the
bar measures it against a proof-of-concept whose remaining path is short. A
finding can be real and still below the bar; the bar exists precisely to keep
a real-but-small finding from becoming a permanent row in the queue.

The bar binds **every** filing path, which is why it lives here rather than
in the one command file that files. `/fix-review` § HANDLE DEFERRED ITEMS is
that path, and it restates the (a)/(b)/(c) test inline at the decision point;
this section is the source, and on any divergence between the two it wins.
`/merge-pr` cites the bar for the narrower call it has to make, whether a
constraint that outlives a merged issue becomes a comment or a queue note.
The bar also fronts the consolidation rule already in `/fix-review`: a
finding that is a design constraint on an existing issue gets a
`gh issue comment` on that issue rather than a new one, and that rule now
applies only *after* a finding has cleared the bar in the first place.

## Workflow

- Branch naming: `feature/issue-{n}-{desc}` or `fix/issue-{n}-{desc}`.
- Test-first via the `test-first-implementer` agent; never write
  production code without a failing test that requires it.
- Validation pass before push: run **`scripts/ci/run.sh`** — the single
  source of truth for the gate. It runs, in order: `uv lock --locked`,
  `uv sync --all-extras`, `ruff format --check`, `ruff check`, `mypy
  --strict`, `pytest --cov` (the `fail_under = 100` gate on
  `samantha_server/primitives/**/*` and `.claude/scripts/**/*` is
  authoritative — bare `pytest` skips it, since `addopts` intentionally
  omits `--cov`),
  `markdownlint-cli2`, and `gitleaks detect`. The `.githooks/pre-push`
  hook runs this same script automatically before every push.
- Commit check: `.claude/hooks/pre-commit-checks.sh` (a PreToolUse hook)
  runs `pytest` and then bare `uv run mypy` before every `git commit`
  Claude issues, and blocks the commit on either failure. The pytest half
  probes the live oMLX server, so the hook says so when an unreachable
  oMLX is the cause.
- Correctness pass before push: run `/code-review` on the working-tree
  diff. `/issue` § 6 owns the step; `/review-pr` is the authoritative gate
  once a PR exists.
- Command chain: `/issue <N> auto` → `/review-pr` → `/fix-review` →
  `/merge-pr`, one issue per session. `/merge-pr` ends with a `Next:`
  line naming the next queued issue; start that issue in a fresh session
  by hand.

## Local CI gate

There is no remote CI. The gate is enforced locally by the
`.githooks/pre-push` hook, which runs `scripts/ci/run.sh` before every
push. Enable it once per clone with
[`scripts/bootstrap/setup-local-ci.sh`](scripts/bootstrap/setup-local-ci.sh)
(sets `core.hooksPath=.githooks` and installs the non-Python gate tools
`gitleaks` and `markdownlint-cli2`).

**`uv lock --locked` failure.** Run `uv lock`, commit the updated
`uv.lock`, and re-run the gate. The failure means `pyproject.toml` and
`uv.lock` are out of sync.
