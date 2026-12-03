"""Which reviewer agents a PR gets -- ``/review-pr`` Step 2, as code.

    .claude/scripts/run review.select <N> [aspect keywords...]

Prints ``{tier, docsOnly, agents, matched, ...}``. ``matched`` names, per
rule, the changed paths that tripped it, so a surprising launch set can be
read off the output rather than re-derived.

**The lists below are the owner's review policy**. Two tiers:

- **docs-only** -- every changed path is Markdown or under ``docs/``, and
  none is code-bearing. One reviewer: documentation-accuracy.
- **code** -- everything else. A fixed base of four (code-quality,
  silent-failure, workflow-logic, test-coverage), plus security when the
  signing keys, receipts, the LLM/PHI boundary, or access control changed.

Performance, type-design, and documentation-accuracy on a code PR run only
by keyword.

Editing a list here *is* changing review depth: keep such a change in its
own commit.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from typing import Literal, TypedDict

from review.globs import matches_any

Tier = Literal["docs-only", "code"]

KEYWORD_AGENTS: dict[str, str] = {
    "quality": "code-quality-reviewer",
    "perf": "performance-reviewer",
    "performance": "performance-reviewer",
    "tests": "test-coverage-reviewer",
    "testing": "test-coverage-reviewer",
    "docs": "documentation-accuracy-reviewer",
    "documentation": "documentation-accuracy-reviewer",
    "security": "security-code-reviewer",
    "sec": "security-code-reviewer",
    "workflow": "workflow-logic-reviewer",
    "logic": "workflow-logic-reviewer",
    "invariant": "workflow-logic-reviewer",
    "invariants": "workflow-logic-reviewer",
    "errors": "silent-failure-hunter",
    "failures": "silent-failure-hunter",
    "types": "type-design-reviewer",
}

#: Docs-only condition (a): every changed path is one of these.
DOCS_PATHS = ("**/*.md", "docs/**")

#: Docs-only condition (b): none of these -- they carry behaviour even when
#: Markdown-shaped.
CODE_BEARING_PATHS = (
    ".githooks/**",
    ".claude/**",
    "samantha_server/**",
    "tests/**",
    "scripts/**",
    "charts/**",
    "pyproject.toml",
    "uv.lock",
    ".markdownlint*",
    ".gitleaksignore",
    ".github/CODEOWNERS",
)

#: Every code PR gets these, in this order.
BASE_AGENTS = (
    "code-quality-reviewer",
    "silent-failure-hunter",
    "workflow-logic-reviewer",
    "test-coverage-reviewer",
)

#: The conditional reviewers, layered on the base set when their paths are touched.
CONDITIONAL_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "security-code-reviewer",
        (
            "samantha_server/config.py",  # env-var / signing-key configuration
            "samantha_server/receipts/**",  # Ed25519 signing, receipt store, audit
            "samantha_server/llm/**",  # the PHI boundary: every LLM payload is built here
            "samantha_server/api/rbac.py",  # access control
            ".env.example",
            ".github/CODEOWNERS",
        ),
    ),
)


class Selection(TypedDict):
    tier: Tier
    docsOnly: bool
    agents: list[str]
    #: Per rule name, the changed paths that tripped it.
    matched: dict[str, list[str]]
    keywordsUsed: list[str]
    unknownKeywords: list[str]


def select_reviewers(changed_paths: list[str], keywords: list[str] | None = None) -> Selection:
    matched: dict[str, list[str]] = {}

    def hits(name: str, patterns: Sequence[str]) -> bool:
        paths = [path for path in changed_paths if matches_any(path, patterns) is not None]
        if paths:
            matched[name] = paths
        return bool(paths)

    all_docs = all(matches_any(path, DOCS_PATHS) is not None for path in changed_paths)
    any_code_bearing = hits("code-bearing", CODE_BEARING_PATHS)
    docs_only = bool(changed_paths) and all_docs and not any_code_bearing
    tier: Tier = "docs-only" if docs_only else "code"

    keywords_used: list[str] = []
    unknown_keywords: list[str] = []
    from_keywords: dict[str, None] = {}
    for keyword in keywords or []:
        agent = KEYWORD_AGENTS.get(keyword.lower())
        if agent is None:
            unknown_keywords.append(keyword)
        else:
            from_keywords[agent] = None
            keywords_used.append(keyword)

    if from_keywords:
        # Explicit aspect keywords always override the tier.
        agents = list(from_keywords)
    elif docs_only:
        agents = ["documentation-accuracy-reviewer"]
    else:
        agents = list(BASE_AGENTS)
        agents.extend(agent for agent, paths in CONDITIONAL_RULES if hits(agent, paths))

    return {
        "tier": tier,
        "docsOnly": docs_only,
        "agents": agents,
        "matched": matched,
        "keywordsUsed": keywords_used,
        "unknownKeywords": unknown_keywords,
    }


_PR_NUMBER_RE = re.compile(r"^\d+$")


def run_gh(args: list[str]) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def main(argv: list[str] | None = None, *, gh: Callable[[list[str]], str] = run_gh) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv or not _PR_NUMBER_RE.match(argv[0]):
        print("usage: select.py <PR number> [aspect keywords...]", file=sys.stderr)
        return 2
    pr, *keywords = argv
    try:
        output = gh(["pr", "diff", pr, "--name-only"])
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or "").strip()
        print(f"error: gh pr diff {pr} failed: {stderr}", file=sys.stderr)
        return 1
    lines = output.split("\n")
    changed = [path for line in lines if (path := line.strip())]
    selection = select_reviewers(changed, keywords)
    print(json.dumps({"pr": int(pr), "changedPaths": len(changed), **selection}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
