"""``/review-pr`` Step 2 and Step 3's count, as code: is the cold review's
product actually on disk and on GitHub, and how many findings are actionable
at this PR's tier?

    .claude/scripts/run review.verify <N>

Prints ``{partial, reasons, dir, tier, head, actionable, bySeverity}``.
``partial: true`` means the run must not chain, and ``reasons`` says why:
disk and GitHub win over whatever the fork's report claimed.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import NotRequired, TypedDict

# The files the queue commit stages, owned by the queue reconciler that
# writes them. Imported rather than restated so the paths
# ``/merge-pr`` Step 2 stages and the paths a moved head is forgiven
# for cannot drift apart.
from todo.reconcile import QUEUE_COMMIT_PATHS

from review.select import Tier

MATRIX_COLUMNS = ("Severity", "In PR Scope?", "Actionable?")

_SECTION_RE = re.compile(r"(?:^|\n)## Issue Matrix\b[^\n]*\n(.*?)(?=\n## |\Z)", re.DOTALL)
_CELL_SPLIT_RE = re.compile(r"(?<!\\)\|")
_SEPARATOR_RE = re.compile(r"^:?-+:?$")
_TIER_RE = re.compile(r"^Stakes tier:\s*(code|docs-only)\b", re.MULTILINE)
_HEAD_RE = re.compile(r"^Head:\s*([0-9a-f]{7,40})\b", re.MULTILINE)
_YES_RE = re.compile(r"^yes", re.IGNORECASE)
_PR_NUMBER_RE = re.compile(r"^\d+$")
_SEVERITY_EMPHASIS_RE = re.compile(r"[*`]+")
_SEVERITY_CANONICAL = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"}


@dataclass
class MatrixRow:
    severity: str
    inScope: bool
    actionable: bool


@dataclass
class ParsedMatrix:
    rows: list[MatrixRow] = field(default_factory=list)
    #: Why the matrix, or a row of it, could not be read. Each one is a
    #: reason not to chain.
    problems: list[str] = field(default_factory=list)


def _table_cells(line: str) -> list[str]:
    """A table line's cells; ``\\|`` inside a cell is a literal pipe, not a boundary."""
    return [cell.replace("\\|", "|").strip() for cell in _CELL_SPLIT_RE.split(line)]


def _normalize_severity(cell: str) -> str | None:
    """Strip markdown emphasis (``**``, ``*``, `` ` ``) and case-fold a Severity cell,
    mapping it to canonical capitalization; ``None`` if it names something other than
    Critical/High/Medium/Low. A cell an unrecognized reviewer wrote as ``**Critical**``
    or ``Critical (unverified)`` must not silently fail to match the threshold in
    ``count_actionable`` -- that is how a Critical stops counting as actionable."""
    stripped = _SEVERITY_EMPHASIS_RE.sub("", cell).strip()
    return _SEVERITY_CANONICAL.get(stripped.casefold())


def parse_matrix(markdown: str) -> ParsedMatrix:
    """Rows of the consolidated review's Issue Matrix, read by header name
    rather than column position, so a cell that holds a pipe cannot shift
    ``In PR Scope?`` onto the reviewer list and drop the row out of the count.
    A data row whose cell count differs from the header's, or a section with
    no table at all, is a ``problem``, never a silent zero."""
    section = _SECTION_RE.search(markdown)
    if section is None or not section.group(1):
        return ParsedMatrix(problems=["no `## Issue Matrix` section in the consolidated review"])
    lines = [line for line in section.group(1).split("\n") if line.strip()]
    table = [line for line in lines if line.strip().startswith("|")]
    header_at = next(
        (
            index
            for index, line in enumerate(table)
            if all(column in _table_cells(line) for column in MATRIX_COLUMNS)
        ),
        None,
    )
    if header_at is None:
        return ParsedMatrix(
            problems=[f"the Issue Matrix has no header row naming {', '.join(MATRIX_COLUMNS)}"]
        )
    header = _table_cells(table[header_at])

    parsed = ParsedMatrix()
    for line in table[header_at + 1 :]:
        cells = _table_cells(line)
        if all(cell == "" or _SEPARATOR_RE.match(cell) for cell in cells):
            continue
        if len(cells) != len(header):
            parsed.problems.append(
                f'Issue Matrix row "{cells[1] if len(cells) > 1 else ""}" '
                f"has {len(cells) - 2} cells, expected {len(header) - 2}"
            )
            continue
        severity_cell = cells[header.index("Severity")]
        severity = _normalize_severity(severity_cell)
        if severity is None:
            parsed.problems.append(
                f'Issue Matrix row "{cells[1] if len(cells) > 1 else ""}" '
                f'has an unrecognized Severity "{severity_cell}"'
            )
            continue
        parsed.rows.append(
            MatrixRow(
                severity=severity,
                inScope=bool(_YES_RE.match(cells[header.index("In PR Scope?")])),
                actionable=bool(_YES_RE.match(cells[header.index("Actionable?")])),
            )
        )
    # A matrix with a header and nothing else is a clean review. One with no
    # rows but other text is findings written in some shape this cannot read.
    if not parsed.rows and not parsed.problems and len(lines) > len(table):
        parsed.problems.append("the Issue Matrix has no table rows, but is not empty")
    return parsed


def read_tier(markdown: str) -> Tier | None:
    """``code`` or ``docs-only``. D3: the upstream ``high-stakes`` / ``routine``
    labels are not mapped -- no review in this repo ever carried them."""
    match = _TIER_RE.search(markdown)
    if match is None:
        return None
    return "code" if match.group(1) == "code" else "docs-only"


def read_head(markdown: str) -> str | None:
    match = _HEAD_RE.search(markdown)
    return match.group(1) if match else None


def count_actionable(rows: list[MatrixRow], tier: Tier) -> int:
    """Critical/High/Medium on a code PR; Critical/High on a docs-only one."""
    threshold = ("Critical", "High", "Medium") if tier == "code" else ("Critical", "High")
    return sum(1 for row in rows if row.inScope and row.actionable and row.severity in threshold)


def count_by_severity(rows: list[MatrixRow]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.severity] = counts.get(row.severity, 0) + 1
    return counts


def is_workflow_path(path: str) -> bool:
    """A path this workflow's own commits touch: the files ``/merge-pr`` Step 2
    stages for the queue commit. Review artifacts are gitignored here, so
    unlike upstream there is no ``code_reviews/`` prefix."""
    return path in QUEUE_COMMIT_PATHS


def head_is_current(changed_since_reviewed: list[str]) -> bool:
    """The only commits allowed to move the head past the reviewed SHA are
    this workflow's own."""
    return all(is_workflow_path(path) for path in changed_since_reviewed)


class VerifyInput(TypedDict):
    dirs: list[str]
    agentsLaunched: NotRequired[list[str]]
    findingsPresent: dict[str, bool]
    consolidated: NotRequired[str]
    headRefOid: str
    #: Paths changed between the stamped head and the PR head; absent when
    #: equal or unknowable.
    changedSinceHead: NotRequired[list[str]]
    headDiffFailed: NotRequired[bool]
    #: Captured stderr from the ``git`` call that set ``headDiffFailed``; absent when
    #: the failure carried no stderr.
    headDiffError: NotRequired[str]
    #: The stamped head is not an ancestor of the PR head -- a force-push, or a
    #: change-and-revert, can leave an empty net diff that would otherwise pass as
    #: current.
    headNotAncestor: NotRequired[bool]
    #: Why ``validated-findings.json`` could not be confirmed on disk; absent when
    #: it was read and parsed.
    validatedFindingsProblem: NotRequired[str]
    commentCount: int


class VerifyResult(TypedDict):
    partial: bool
    reasons: list[str]
    dir: NotRequired[str]
    tier: NotRequired[Tier]
    head: NotRequired[str]
    actionable: NotRequired[int]
    bySeverity: NotRequired[dict[str, int]]
    rows: NotRequired[int]


def verify_review(source: VerifyInput) -> VerifyResult:
    reasons: list[str] = []
    result: VerifyResult = {"partial": False, "reasons": reasons}

    dirs = source["dirs"]
    if len(dirs) != 1:
        reasons.append(
            "no code_reviews/PR<N>-* directory"
            if not dirs
            else f"more than one review directory: {', '.join(dirs)} "
            "(a retitled PR leaves the old one behind)"
        )
        result["partial"] = True
        return result
    result["dir"] = dirs[0]

    agents_launched = source.get("agentsLaunched")
    if agents_launched is None:
        reasons.append("agents-launched.txt is absent")
    elif not agents_launched:
        reasons.append("agents-launched.txt is empty")
    else:
        reasons.extend(
            f"MISSING: {agent} returned no findings"
            for agent in agents_launched
            if not source["findingsPresent"].get(agent)
        )

    validated_findings_problem = source.get("validatedFindingsProblem")
    if validated_findings_problem is not None:
        reasons.append(validated_findings_problem)

    consolidated = source.get("consolidated")
    if not consolidated:
        reasons.append("the consolidated review is absent or empty")
    else:
        tier = read_tier(consolidated)
        head = read_head(consolidated)
        if tier is not None:
            result["tier"] = tier
        else:
            reasons.append("no `Stakes tier:` line in the consolidated review")
        if head is not None:
            result["head"] = head
        else:
            reasons.append("no `Head:` line in the consolidated review")

        head_ref_oid = source["headRefOid"]
        if head is not None and head != head_ref_oid:
            changed = source.get("changedSinceHead")
            if source.get("headDiffFailed") or changed is None:
                detail = source.get("headDiffError")
                reasons.append(
                    f"Head: {head} differs from the PR head {head_ref_oid} "
                    "and the difference could not be read" + (f" -- {detail}" if detail else "")
                )
            elif source.get("headNotAncestor"):
                reasons.append(
                    f"Head: {head} is not an ancestor of the PR head {head_ref_oid} "
                    "(force-pushed or rewritten)"
                )
            elif not head_is_current(changed):
                moved = ", ".join(path for path in changed if not is_workflow_path(path))
                reasons.append(
                    f"Head: {head} is stale -- the PR head {head_ref_oid} changed {moved}"
                )

        parsed = parse_matrix(consolidated)
        reasons.extend(parsed.problems)
        result["rows"] = len(parsed.rows)
        result["bySeverity"] = count_by_severity(parsed.rows)
        if tier is not None:
            result["actionable"] = count_actionable(parsed.rows, tier)

    if source["commentCount"] < 1:
        reasons.append("the review comment is not on the PR")

    result["partial"] = bool(reasons)
    return result


def run_gh(args: list[str]) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout.strip()


def run_git(args: list[str]) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()


def _stderr_text(error: subprocess.CalledProcessError) -> str:
    """The captured stderr, stripped. ``CalledProcessError.__str__`` reports only the
    exit status, not the stderr the process wrote -- a bare reason built from ``str(error)``
    hides *why* ``gh``/``git`` failed."""
    return (error.stderr or "").strip()


def _is_ancestor(git: Callable[[list[str]], str], head: str, head_ref_oid: str) -> bool:
    """``git merge-base --is-ancestor`` exits 1 for "not an ancestor" -- that is the
    expected force-push signal, not a failure -- and anything else is a genuine git
    error the caller's own ``except`` should handle."""
    try:
        git(["merge-base", "--is-ancestor", head, head_ref_oid])
    except subprocess.CalledProcessError as error:
        if error.returncode == 1:
            return False
        raise
    return True


def _read_from_disk(
    source: VerifyInput, directory: Path, pr: str, git: Callable[[list[str]], str]
) -> None:
    """What the cold fork left in the review directory, folded into ``source``."""
    launched = directory / "agents-launched.txt"
    if launched.exists():
        agents = [name for line in launched.read_text().split("\n") if (name := line.strip())]
        source["agentsLaunched"] = agents
        for agent in agents:
            findings = directory / f"{agent}.md"
            source["findingsPresent"][agent] = findings.exists() and findings.stat().st_size > 0

    validated_findings = directory / "validated-findings.json"
    if not validated_findings.exists() or validated_findings.stat().st_size == 0:
        source["validatedFindingsProblem"] = "validated-findings.json is absent or empty"
    else:
        try:
            json.loads(validated_findings.read_text())
        except json.JSONDecodeError:
            source["validatedFindingsProblem"] = "validated-findings.json is not valid JSON"

    review = directory / f"PR{pr}-CONSOLIDATED-REVIEW.md"
    if not review.exists() or review.stat().st_size == 0:
        return
    consolidated = review.read_text()
    source["consolidated"] = consolidated
    head = read_head(consolidated)
    if head is None or head == source["headRefOid"]:
        return
    try:
        git(["fetch", "--quiet", "origin"])
        ancestor = _is_ancestor(git, head, source["headRefOid"])
        changed = git(["diff", "--name-only", f"{head}..{source['headRefOid']}"])
    except subprocess.CalledProcessError as error:
        source["headDiffFailed"] = True
        stderr = _stderr_text(error)
        if stderr:
            source["headDiffError"] = stderr
    else:
        source["changedSinceHead"] = [
            path for line in changed.split("\n") if (path := line.strip())
        ]
        if not ancestor:
            source["headNotAncestor"] = True


def main(
    argv: list[str] | None = None,
    *,
    gh: Callable[[list[str]], str] = run_gh,
    git: Callable[[list[str]], str] = run_git,
) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv or not _PR_NUMBER_RE.match(argv[0]):
        print("usage: verify.py <PR number>", file=sys.stderr)
        return 2
    pr = argv[0]

    try:
        head_ref_oid = gh(["pr", "view", pr, "--json", "headRefOid", "-q", ".headRefOid"])
        comments = gh(
            [
                "pr",
                "view",
                pr,
                "--json",
                "comments",
                "-q",
                f'[.comments[].body | select(startswith("## Code Review — PR #{pr}"))] | length',
            ]
        )
    except subprocess.CalledProcessError as error:
        stderr = _stderr_text(error)
        reason = f"gh pr view {pr} failed: {error}" + (f" -- {stderr}" if stderr else "")
        print(json.dumps({"partial": True, "reasons": [reason]}, indent=2))
        return 0

    source: VerifyInput = {
        "dirs": sorted(
            str(path) for path in Path("code_reviews").glob(f"PR{pr}-*") if path.is_dir()
        ),
        "findingsPresent": {},
        "headRefOid": head_ref_oid,
        "commentCount": int(comments or "0"),
    }

    if len(source["dirs"]) == 1:
        _read_from_disk(source, Path(source["dirs"][0]), pr, git)

    print(json.dumps(verify_review(source), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
