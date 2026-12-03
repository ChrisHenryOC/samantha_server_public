"""Tool-fit tests for `.claude/agents/` definitions.

A subagent gets only the tools its `tools:` frontmatter lists, so an agent
told to change code must be given a tool that changes code safely. On Claude
Sonnet 5.5 the `code-simplifier`, which had `Write` but no `Edit`, wrote a
one-line stub over a 631-line `samantha_server/config.py` after a partial
Read. These tests pin the frontmatter and the caller's hand-off so that shape
cannot come back silently: nothing compiles prose.
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_AGENTS_DIR = _REPO_ROOT / ".claude" / "agents"
_FIX_REVIEW = _REPO_ROOT / ".claude" / "commands" / "fix-review.md"

_TOOLS_RE = re.compile(r"^tools:\s*(.+)$", re.MULTILINE)


def _tools(agent: str) -> set[str]:
    text = (_AGENTS_DIR / f"{agent}.md").read_text(encoding="utf-8")
    match = _TOOLS_RE.search(text)
    assert match, f"{agent}.md has no tools: frontmatter line"
    return {tool.strip() for tool in match.group(1).split(",")}


def _section(text: str, heading: str) -> str:
    start = text.index(f"## {heading}\n")
    end = text.find("\n## ", start + 1)
    return text[start : end if end != -1 else len(text)]


def test_code_simplifier_edits_and_never_rewrites_whole_files() -> None:
    """The simplifier only modifies existing files, so it gets Edit, not Write."""
    tools = _tools("code-simplifier")
    assert "Edit" in tools
    assert "Write" not in tools


def test_fix_review_hands_the_simplifier_its_diff() -> None:
    """The simplifier has no Bash, so the caller runs git and passes the result.

    Telling it to run `git diff` itself makes it improvise from partial reads,
    which is how the Sonnet 5.5 clobber started.
    """
    section = _section(_FIX_REVIEW.read_text(encoding="utf-8"), "SIMPLIFICATION PASS")
    assert "git diff origin/main..HEAD" in section
    assert re.search(r"pass(?:es)? (?:it|them|the agent)\b.*\bdiff", section, re.IGNORECASE)
    assert "has no Bash" in section


def test_every_agent_the_review_fan_out_can_launch_is_a_reviewer() -> None:
    """A keyword-launched agent must follow the reviewer contract.

    `/review-pr <N> simplify` used to launch `code-simplifier`, which applies
    edits and never writes a findings file: it would change the tree under
    review, and its missing file would stall the wait loop into a partial run.
    """
    from review.select import KEYWORD_AGENTS

    for agent in sorted(set(KEYWORD_AGENTS.values())):
        body = (_AGENTS_DIR / f"{agent}.md").read_text(encoding="utf-8")
        assert "_base-reviewer.md" in body, f"{agent} is not a reviewer"


def test_reviewers_read_context_and_write_only_their_findings_file() -> None:
    """On Sonnet 5.5 reviewers read only the diff (0 other files in one observed review).

    The base contract has to ask for the surrounding code explicitly, and bound
    the one write the reviewers' Write tool exists for.
    """
    base = (_AGENTS_DIR / "_base-reviewer.md").read_text(encoding="utf-8")
    process = _section(base, "Review Process")
    assert "callers" in process
    assert "never create or modify any other file" in process


_INVOKE_AGENT_RE = re.compile(
    r"\b(?:invoke|launch|spawn|delegate to|hand off to) (?:the )?`([\w-]+)`", re.IGNORECASE
)


def test_no_agent_is_told_to_invoke_an_agent_it_cannot_launch() -> None:
    """Subagents get only their listed tools, and none lists Agent.

    `test-first-implementer` was told to invoke `code-simplifier`; on Sonnet 5
    it said it could not, on Sonnet 5.5 it dropped the step silently.
    """
    for path in sorted(_AGENTS_DIR.glob("*.md")):
        if path.name.startswith("_"):
            continue
        body = path.read_text(encoding="utf-8")
        if "Agent" in _tools(path.stem):
            continue
        assert not _INVOKE_AGENT_RE.search(body), f"{path.name} invokes an agent without Agent"


def test_test_first_implementer_edits_with_edit_and_leaves_git_to_the_caller() -> None:
    """On Sonnet 5.5 it edited mostly through Bash (`sed -i`, unguarded
    `str.replace`), and it has unrestricted Bash with no git rule."""
    body = (_AGENTS_DIR / "test-first-implementer.md").read_text(encoding="utf-8")
    assert "Change files with Edit" in body
    assert "the caller owns git" in body
    assert "timeout" in body


_COMMANDS_DIR = _REPO_ROOT / ".claude" / "commands"
_REPO_PATH_RE = re.compile(r"`((?:samantha_server|docs|tests|scripts|\.claude)/[^`\s]*)`")


def _prompt_files() -> list[Path]:
    return sorted([*_AGENTS_DIR.glob("*.md"), *_COMMANDS_DIR.glob("*.md")])


def _frontmatter(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{path.name} has no frontmatter"
    return text[4 : text.index("\n---\n", 4)]


def _repo_target(named: str) -> str:
    """The path a citation names, without a `::test`, `#anchor` or `:line` suffix."""
    target = named.rstrip(".,:").split("::")[0].split("#")[0]
    return re.sub(r":\d+$", "", target)


def test_every_repo_path_a_prompt_names_exists() -> None:
    """A literal model with Write creates a file at a wrong path rather than
    finding the real one (`rule-primitive-author` named two that do not exist).

    Placeholders (`{...}`, `<...>`, `$...`) and globs are skipped.
    """
    missing = []
    for path in _prompt_files():
        for match in _REPO_PATH_RE.finditer(path.read_text(encoding="utf-8")):
            named = match.group(1).rstrip(".,:")
            if any(char in named for char in "*{}<>$"):
                continue
            if not (_REPO_ROOT / _repo_target(named)).exists():
                missing.append(f"{path.name}: {named}")
    assert missing == []


def test_rule_primitive_author_can_run_the_tests_it_must_write_first() -> None:
    assert "Bash" in _tools("rule-primitive-author")
    body = (_AGENTS_DIR / "rule-primitive-author.md").read_text(encoding="utf-8")
    assert "the caller owns git" in body


def test_docs_only_reviewer_is_not_pinned_to_haiku() -> None:
    """documentation-accuracy-reviewer is the only reviewer on a docs-only PR."""
    frontmatter = _frontmatter(_AGENTS_DIR / "documentation-accuracy-reviewer.md")
    assert "model: haiku" not in frontmatter


def test_chained_commands_pre_approve_the_git_and_gh_calls_they_make() -> None:
    """Without `allowed-tools`, each step of an auto chain goes to the
    classifier, and a denial midway can leave fixes committed but unpushed."""
    fix_review = _frontmatter(_COMMANDS_DIR / "fix-review.md")
    for entry in ("Bash(git commit:*)", "Bash(git push:*)", "Bash(gh pr comment:*)", "Agent"):
        assert entry in fix_review
    issue = _frontmatter(_COMMANDS_DIR / "issue.md")
    for entry in ("Bash(git add:*)", "Bash(git commit:*)", "Bash(gh pr create:*)", "Agent"):
        assert entry in issue


_COMPOUND_COMMAND_RE = re.compile(r"`((?:uv run|git|gh) [^`]*&&[^`]*)`")


def test_prescribed_commands_are_never_chained() -> None:
    """One command per Bash call: a compound call misses every prefix allow rule."""
    chained = [
        f"{path.name}: {match.group(1)}"
        for path in sorted(_COMMANDS_DIR.glob("*.md"))
        for match in _COMPOUND_COMMAND_RE.finditer(path.read_text(encoding="utf-8"))
    ]
    assert chained == []


def test_replay_command_never_edits_the_skiplist() -> None:
    """Skiplisting a failing scenario hides a regression in the replay ground truth."""
    body = (_COMMANDS_DIR / "replay-scenarios.md").read_text(encoding="utf-8")
    skiplist = _section(body, "5. SKIPLIST")
    assert "never edits `tests/fixtures/scenarios/.skiplist.json`" in skiplist


_CODE_NAME_RE = re.compile(r"`([A-Z][a-z]+(?:[A-Z][A-Za-z0-9]*)+)`")
#: Claude Code tool names, which prompts cite but the product code never defines.
_TOOL_NAMES = frozenset({"AskUserQuestion", "TodoWrite"})


def test_every_code_name_a_prompt_cites_exists() -> None:
    """A literal model chases a stale type name or treats it as the checklist.

    Reviewer bodies named `WorkflowState`, `RuleMatch`, `DeterministicMatch`
    and `IsNotNull`, none of which exist in `samantha_server/`.
    """
    source = "\n".join(
        path.read_text(encoding="utf-8") for path in (_REPO_ROOT / "samantha_server").rglob("*.py")
    )
    stale = sorted(
        f"{path.relative_to(_REPO_ROOT)}: {name}"
        for path in (_REPO_ROOT / ".claude").rglob("*.md")
        for name in set(_CODE_NAME_RE.findall(path.read_text(encoding="utf-8")))
        if name not in _TOOL_NAMES and not re.search(rf"\b{name}\b", source)
    )
    assert stale == []


_PY_FILE_RE = re.compile(r"`[\w./-]*?([A-Za-z_]\w*\.py)`")


def test_every_python_file_a_prompt_names_exists() -> None:
    """`CLAUDE.md` and three prompts scoped deterministic-path purity to
    `rules_engine.py`, which no longer exists, so the invariant read as
    covering nothing but `rules/`."""
    existing = {path.name for path in _REPO_ROOT.rglob("*.py") if ".venv" not in path.parts}
    missing = sorted(
        f"{path.relative_to(_REPO_ROOT)}: {name}"
        for path in [_REPO_ROOT / "CLAUDE.md", *(_REPO_ROOT / ".claude").rglob("*.md")]
        for name in _PY_FILE_RE.findall(path.read_text(encoding="utf-8"))
        if name not in existing
    )
    assert missing == []


def test_invoke_agent_guard_catches_every_hand_off_verb() -> None:
    """The guard is only as wide as its verbs."""
    for phrase in (
        "Then invoke the `code-simplifier` agent",
        "launch the `code-simplifier` agent",
        "Delegate to `code-simplifier`",
        "hand off to `code-simplifier`",
        "spawn `code-simplifier`",
    ):
        assert _INVOKE_AGENT_RE.search(phrase), phrase
    assert not _INVOKE_AGENT_RE.search("you cannot hand this to `code-simplifier`")


def test_path_check_reads_a_line_suffix_as_a_citation() -> None:
    """`path.py:42` cites a line of an existing file, not a missing path."""
    assert _repo_target("samantha_server/config.py:42") == "samantha_server/config.py"
    assert _repo_target("tests/x.py::test_y") == "tests/x.py"
    assert _repo_target("docs/todo.md.") == "docs/todo.md"


_REVIEW_PR_COLD = _COMMANDS_DIR / "review-pr-cold.md"
_READ_BASE_FIRST = "First Read `.claude/agents/_base-reviewer.md` in full"


def test_every_reviewer_reads_the_base_contract_before_reviewing() -> None:
    """A subagent's system prompt is only its own body. In one review two Sonnet
    5.5 reviewers grepped `_base-reviewer.md` for "Structured findings" and
    never saw its Review Process, so they read 0 files beyond the diff."""
    from review.select import KEYWORD_AGENTS

    for agent in sorted(set(KEYWORD_AGENTS.values())):
        body = (_AGENTS_DIR / f"{agent}.md").read_text(encoding="utf-8")
        assert _READ_BASE_FIRST in body, agent
    launch = _section(
        _REVIEW_PR_COLD.read_text(encoding="utf-8"), "Step 2: Select and Launch Agents"
    )
    assert _READ_BASE_FIRST in launch
