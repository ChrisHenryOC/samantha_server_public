"""Shape tests for the `.claude/` prompt files ported in harness-upgrade
phase 4.

**What this file can and cannot check.** Everything here is offline and
structural: string/regex assertions against Markdown prose. It cannot verify
that a command actually behaves as documented (that would require driving a
live session), and it cannot verify prose quality. What it *can* pin down is
the small set of machine-checkable claims the phase 4 issue makes: a retired
slash command leaves no reference, a hand-run tool invocation matches the
project's actual mypy/ruff configuration, a set of canonical strings is
spelled identically everywhere it is repeated, and a section is cited by name
rather than re-explained. Each test below corresponds to one verify criterion
in the phase 4 issue body.
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CLAUDE_DIR = _REPO_ROOT / ".claude"
_CLAUDE_MD = _REPO_ROOT / "CLAUDE.md"

#: `/tdd` not followed by a word character or hyphen, so it doesn't match the
#: substring inside a longer slug/URL such as
#: `.../p/tdd-ai-agents-and-coding-with-kent` in kent-beck-principles.md. The
#: issue's stated verify is a bare `grep -rn "/tdd" .claude/`, which can never
#: be empty while that newsletter URL exists in a memory file, so this test
#: checks the command-reference form (`/tdd` as a whole slash-command token)
#: instead of the bare substring.
_TDD_COMMAND_RE = re.compile(r"/tdd(?![\w-])")

#: A hand-run `uv run mypy` invocation that names a path. `[tool.mypy] files`
#: in pyproject.toml is the authoritative file list (`samantha_server/` and
#: `.claude/scripts/`); an explicit path argument overrides that list, so
#: `uv run mypy samantha_server/` silently skips `.claude/scripts/` and a type
#: error there would pass the hand-run check and only fail at push time via
#: `scripts/ci/run.sh`, which does run bare `mypy --strict`. Neither a shell
#: operator nor a flag is a path, so `uv run mypy && uv run pytest` and
#: `uv run mypy --strict` are not offenders.
_MYPY_WITH_PATH_RE = re.compile(r"uv run mypy\s+(?![&|;-])\S")

#: Any line invoking `ruff format` or `ruff check`.
_RUFF_INVOCATION_RE = re.compile(r"\bruff (?:format|check)\b")

#: `gh issue list`, in prose or an `allowed-tools` frontmatter entry.
_GH_ISSUE_LIST_RE = re.compile(r"gh issue list")

#: The AUTO-CHAIN sentinel and the two accepted spellings of its ordering
#: rule. `/fix-review` tells the reader to create `.aqu_invoked` at three
#: sites, and the no-adjudication precondition is conserved only if every one
#: of them says the write happens *before* the ask. A revert at a single site
#: would un-conserve it silently: nothing compiles prose, so neither pytest
#: nor markdownlint would notice.
_SENTINEL_FILE = ".aqu_invoked"
_SENTINEL_ASK_RE = re.compile(r"\bask", re.IGNORECASE)
_SENTINEL_ORDER_RE = re.compile(r"sentinel first\b|immediately before")
_SENTINEL_ASK_SITES = 3

#: The five architectural invariant names, spelled exactly as `CLAUDE.md` and
#: `.claude/agents/_base-reviewer.md` already spell them (note the hyphen in
#: the first name).
_INVARIANT_NAMES = (
    "Deterministic-path purity",
    "`list_applicable_rules` enforcement",
    "Receipt emission",
    "Model-agnostic discipline",
    "PHI boundary",
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _claude_markdown_files() -> list[Path]:
    return sorted(_CLAUDE_DIR.rglob("*.md"))


def _claude_prompt_and_script_files() -> list[Path]:
    """Markdown *and* the shell hooks. A hand-run invocation documented in a
    hook comment misleads exactly as much as one in a command file, and
    `.claude/hooks/run-mypy.sh` carried the `uv run mypy src/` defect for as
    long as the scan was `.md`-only."""
    return sorted([*_CLAUDE_DIR.rglob("*.md"), *_CLAUDE_DIR.rglob("*.sh")])


def test_no_stale_tdd_command_reference() -> None:
    """The `/tdd` slash command was retired in favor of `/issue`; no prompt
    file under `.claude/` may still tell a reader to invoke it."""
    offenders = []
    for path in _claude_markdown_files():
        for lineno, line in enumerate(_read(path).splitlines(), start=1):
            if _TDD_COMMAND_RE.search(line):
                offenders.append(f"{path.relative_to(_REPO_ROOT)}:{lineno}: {line.strip()}")

    assert offenders == [], (
        "found stale /tdd command references (retired in favor of /issue):\n" + "\n".join(offenders)
    )


def test_hand_run_mypy_never_takes_a_path_argument() -> None:
    """A hand-run `uv run mypy <path>` overrides `[tool.mypy] files`, which is
    the only thing that covers `.claude/scripts/` as well as
    `samantha_server/`. A path argument silently narrows the check."""
    offenders = []
    for path in _claude_prompt_and_script_files():
        for lineno, line in enumerate(_read(path).splitlines(), start=1):
            if _MYPY_WITH_PATH_RE.search(line):
                offenders.append(f"{path.relative_to(_REPO_ROOT)}:{lineno}: {line.strip()}")

    assert offenders == [], (
        "found `uv run mypy` invocations with a path argument (overrides "
        "[tool.mypy] files, which is how `.claude/scripts/` gets covered):\n" + "\n".join(offenders)
    )


def test_hand_run_ruff_covers_the_harness_tree() -> None:
    """Every hand-run `ruff format`/`ruff check` line that names either
    project tree (`samantha_server/` or `tests/`) must also name
    `.claude/scripts/`, or a lint error under the harness tree passes the
    hand-run check and only fails at push time."""
    offenders = []
    for path in _claude_markdown_files():
        for lineno, line in enumerate(_read(path).splitlines(), start=1):
            names_a_project_tree = "samantha_server/" in line or "tests/" in line
            if (
                _RUFF_INVOCATION_RE.search(line)
                and names_a_project_tree
                and ".claude/scripts/" not in line
            ):
                offenders.append(f"{path.relative_to(_REPO_ROOT)}:{lineno}: {line.strip()}")

    assert offenders == [], (
        "found a ruff invocation naming a project tree but not .claude/scripts/:\n"
        + "\n".join(offenders)
    )


def test_architectural_invariant_names_are_identical_strings() -> None:
    """The five architectural invariant names must appear as byte-identical
    strings in all four files that cite them, so a citation never drifts out
    of sync with the canonical list in `_base-reviewer.md`. `/issue` § 5 wrote
    "Deterministic path purity" without the hyphen until phase 4 — exactly the
    drift this test exists to catch."""
    files = {
        "CLAUDE.md": _CLAUDE_MD,
        ".claude/agents/_base-reviewer.md": _CLAUDE_DIR / "agents" / "_base-reviewer.md",
        ".claude/agents/code-quality-reviewer.md": _CLAUDE_DIR
        / "agents"
        / "code-quality-reviewer.md",
        ".claude/agents/workflow-logic-reviewer.md": _CLAUDE_DIR
        / "agents"
        / "workflow-logic-reviewer.md",
        ".claude/commands/issue.md": _CLAUDE_DIR / "commands" / "issue.md",
    }

    missing = []
    for label, path in files.items():
        text = _read(path)
        for name in _INVARIANT_NAMES:
            if name not in text:
                missing.append((label, name))

    assert missing == [], f"missing (file, invariant name) pairs: {missing}"


def test_filing_bar_is_cited_by_section_name() -> None:
    """`CLAUDE.md` must define "The filing bar", and both commands that defer
    to it must name the section. `/fix-review` also restates the impact test
    inline at the decision point; the citation is what keeps that restatement
    attached to its source, so the section can win on any divergence."""
    assert "## The filing bar" in _read(_CLAUDE_MD), (
        'CLAUDE.md is missing a "## The filing bar" heading'
    )

    citation = '§ "The filing bar"'
    for rel_path in ("commands/fix-review.md", "commands/merge-pr.md"):
        path = _CLAUDE_DIR / rel_path
        assert citation in _read(path), f"{rel_path} does not cite {citation}"


def test_issue_command_never_lists_open_issues() -> None:
    """`/issue` must never list open issues and let the model pick: the
    queue's row order in `docs/todo.md` decides what is next, and
    `/merge-pr`'s `Next:` line is the pointer to it. `gh issue list` in
    either prose or the `allowed-tools` frontmatter would reintroduce the
    list-and-pick path this command retired."""
    path = _CLAUDE_DIR / "commands" / "issue.md"
    offenders = [
        f"{path.relative_to(_REPO_ROOT)}:{lineno}: {line.strip()}"
        for lineno, line in enumerate(_read(path).splitlines(), start=1)
        if _GH_ISSUE_LIST_RE.search(line)
    ]

    assert offenders == [], "found gh issue list in /issue:\n" + "\n".join(offenders)


def test_sentinel_is_written_before_the_ask_at_every_site() -> None:
    """Every `/fix-review` site that names the `.aqu_invoked` sentinel in an
    ask context must also state that the write comes first. AUTO-CHAIN reads
    the sentinel as "adjudication was owed"; a site that writes it after the
    ask (or drops the ordering) lets a swallowed question chain straight
    through to `gh pr merge`. The count is pinned too, so deleting a site
    fails just as loudly as reordering one."""
    path = _CLAUDE_DIR / "commands" / "fix-review.md"
    sites = [
        (lineno, line.strip())
        for lineno, line in enumerate(_read(path).splitlines(), start=1)
        if _SENTINEL_FILE in line and _SENTINEL_ASK_RE.search(line)
    ]

    assert len(sites) == _SENTINEL_ASK_SITES, (
        f"expected {_SENTINEL_ASK_SITES} `{_SENTINEL_FILE}` ask-sites in "
        f"{path.relative_to(_REPO_ROOT)}, found {len(sites)} "
        f"at lines {[lineno for lineno, _ in sites]}"
    )

    unordered = [
        f"{path.relative_to(_REPO_ROOT)}:{lineno}: {text}"
        for lineno, text in sites
        if not _SENTINEL_ORDER_RE.search(text)
    ]

    assert unordered == [], (
        "found `.aqu_invoked` ask-sites that do not state the sentinel is "
        "written before the ask:\n" + "\n".join(unordered)
    )
