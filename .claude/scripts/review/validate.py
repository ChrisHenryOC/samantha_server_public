"""The deterministic gate between the reviewer agents and consolidation.

    .claude/scripts/run review.validate code_reviews/PR<N>-<title>

Each reviewer writes, besides its markdown, a fenced ```json block holding an
array of structured findings (``_base-reviewer.md`` "Structured findings").
This script reads every launched agent's file, parses those blocks, and
accepts a finding only if it names a severity, a ``file:line`` inside a hunk
of ``pr.diff``, a non-empty trigger and outcome, and a confidence of at least
76. Everything else is rejected with a reason and kept in the output, so a
dropped finding is visible rather than silent.

A Critical finding is never dropped for its location: an invariant breach is
reportable whether or not a diff line can be pointed at, so it is accepted
and marked ``unverified`` instead.
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path
from typing import NotRequired, TypedDict, cast

from review.diff import DiffCoverage, in_hunk, is_added, parse_diff

_BLOCK_RE = re.compile(r"```json\s*\n(.*?)\n```", re.DOTALL)


def extract_findings(markdown: str) -> tuple[list[object], int]:
    """Every ```json fenced block in a findings file, parsed; arrays are flattened."""
    findings: list[object] = []
    blocks = 0
    for match in _BLOCK_RE.finditer(markdown):
        blocks += 1
        body = match.group(1)
        try:
            parsed: object = json.loads(body)
        except ValueError:
            findings.append({"__unparseable": body[:200]})
            continue
        if isinstance(parsed, list):
            findings.extend(parsed)
        else:
            findings.append(parsed)
    return findings, blocks


SEVERITIES = ("Critical", "High", "Medium", "Low")
MIN_CONFIDENCE = 76

_LINE_RE = re.compile(r"^\s*(\d+)(?:\s*-\s*\d+)?\s*$")
_LOCATION_RE = re.compile(r"^(.+?):(\d+)(?:-\d+)?$")


class AcceptedFinding(TypedDict):
    agent: str
    severity: str
    title: str
    file: str
    line: int
    trigger: str
    outcome: str
    confidence: float
    #: True when the location is not in the diff but the finding is Critical
    #: and kept anyway.
    unverified: bool
    onAddedLine: bool
    recommendation: NotRequired[str]


class RejectedFinding(TypedDict):
    agent: str
    finding: object
    reason: str


def _non_empty(value: object) -> str | None:
    """``value`` stripped, when it is a string with something in it."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _number(value: object) -> float | None:
    """A JSON number: not a bool, not NaN."""
    if isinstance(value, bool) or not isinstance(value, int | float) or math.isnan(value):
        return None
    return value


def _line_number(value: object) -> int | None:
    """``line`` as an integer, a numeric string (``"232"``), or the start of a
    range (``"100-120"``)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        match = _LINE_RE.match(value)
        if match:
            return int(match.group(1))
    return None


def _location(record: dict[str, object]) -> tuple[str, int] | None:
    """Accepts ``file`` + ``line``, or a single ``location`` of the form ``path:line``."""
    file = _non_empty(record.get("file"))
    line = _line_number(record.get("line"))
    if file is not None and line is not None:
        return file, line
    location = _non_empty(record.get("location"))
    if location is not None:
        match = _LOCATION_RE.match(location)
        if match:
            return match.group(1), int(match.group(2))
    return None


def _unlocated(record: dict[str, object]) -> tuple[str, int]:
    """Where a Critical with no readable location is filed, so it is kept
    rather than dropped."""
    named = _non_empty(record.get("file")) or _non_empty(record.get("location"))
    return named or "(no location)", 0


def validate_finding(
    agent: str, finding: object, coverage: DiffCoverage
) -> AcceptedFinding | RejectedFinding:
    def reject(reason: str) -> RejectedFinding:
        return {"agent": agent, "finding": finding, "reason": reason}

    if not isinstance(finding, dict):
        return reject("not a JSON object")
    record: dict[str, object] = finding
    if "__unparseable" in record:
        return reject("```json block did not parse")

    severity = record.get("severity")
    if not isinstance(severity, str) or severity not in SEVERITIES:
        return reject(f"severity must be one of {', '.join(SEVERITIES)}")
    location = _location(record)
    if location is None and severity != "Critical":
        return reject("needs `file` and `line` (or `location` as path:line)")
    trigger = _non_empty(record.get("trigger"))
    if trigger is None:
        return reject("empty `trigger` -- what input or state fires it")
    outcome = _non_empty(record.get("outcome"))
    if outcome is None:
        return reject("empty `outcome` -- the wrong output, crash, or breach")
    confidence = _number(record.get("confidence"))
    if confidence is None:
        return reject("`confidence` must be a number")
    if confidence < MIN_CONFIDENCE:
        return reject(f"confidence {confidence} is below {MIN_CONFIDENCE}")

    located = location is not None and in_hunk(coverage, location[0], location[1])
    if location is not None and not located and severity != "Critical":
        file, line = location
        return reject(
            f"{file}:{line} is outside every hunk of pr.diff"
            if file in coverage.hunks
            else f"{file} is not in pr.diff"
        )

    file, line = location if location is not None else _unlocated(record)
    accepted: AcceptedFinding = {
        "agent": agent,
        "severity": severity,
        "title": _non_empty(record.get("title")) or f"{file}:{line}",
        "file": file,
        "line": line,
        "trigger": trigger,
        "outcome": outcome,
        "confidence": confidence,
        "unverified": not located,
        "onAddedLine": located and is_added(coverage, file, line),
    }
    recommendation = _non_empty(record.get("recommendation"))
    if recommendation is not None:
        accepted["recommendation"] = recommendation
    return accepted


class ValidationResult(TypedDict):
    accepted: list[AcceptedFinding]
    rejected: list[RejectedFinding]
    #: Agents whose file carried no ```json block at all -- a format miss,
    #: reported not guessed.
    agentsWithoutBlock: list[str]
    #: Launched agents with no findings file at all -- a partial fan-out,
    #: reported not hidden.
    agentsWithoutFile: list[str]


def validate_all(files: list[tuple[str, str | None]], diff: str) -> ValidationResult:
    coverage = parse_diff(diff)
    result: ValidationResult = {
        "accepted": [],
        "rejected": [],
        "agentsWithoutBlock": [],
        "agentsWithoutFile": [],
    }
    for agent, markdown in files:
        if markdown is None:
            result["agentsWithoutFile"].append(agent)
            continue
        findings, blocks = extract_findings(markdown)
        if blocks == 0:
            result["agentsWithoutBlock"].append(agent)
        for finding in findings:
            outcome = validate_finding(agent, finding, coverage)
            if "reason" in outcome:
                # mypy narrows only the negative `in` branch of a TypedDict union.
                result["rejected"].append(cast(RejectedFinding, outcome))
            else:
                result["accepted"].append(outcome)
    return result


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    directory = Path(argv[0]) if argv else None
    if directory is None or not directory.exists():
        print("usage: validate.py code_reviews/PR<N>-<title>", file=sys.stderr)
        return 2

    for required in ("agents-launched.txt", "pr.diff"):
        if not (directory / required).exists():
            print(
                f"usage: validate.py code_reviews/PR<N>-<title> -- missing {required}",
                file=sys.stderr,
            )
            return 2

    launched = [
        agent
        for line in (directory / "agents-launched.txt").read_text().split("\n")
        if (agent := line.strip())
    ]
    diff = (directory / "pr.diff").read_text()
    files = [
        (agent, path.read_text() if (path := directory / f"{agent}.md").exists() else None)
        for agent in launched
    ]

    result = validate_all(files, diff)
    output = directory / "validated-findings.json"
    output.write_text(json.dumps(result, indent=2) + "\n")

    print(
        json.dumps(
            {
                "dir": argv[0],
                "accepted": len(result["accepted"]),
                "rejected": len(result["rejected"]),
                "unverifiedCriticals": sum(1 for f in result["accepted"] if f["unverified"]),
                "agentsWithoutBlock": result["agentsWithoutBlock"],
                "agentsWithoutFile": result["agentsWithoutFile"],
                "rejectedReasons": [f"{r['agent']}: {r['reason']}" for r in result["rejected"]],
                "output": str(output),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
