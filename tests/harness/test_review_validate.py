"""Unit tests for the findings gate.

Ports ``chenry_research``'s ``tests/review/validate.test.ts`` -- both the
``parseDiff`` cases (``review/diff.py`` here) and the ``extractFindings`` /
``validateFinding`` / ``validateAll`` cases.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from review.diff import in_hunk, is_added, parse_diff
from review.validate import extract_findings, validate_all, validate_finding
from review.validate import main as validate_main

DIFF = "\n".join(
    [
        "diff --git a/lib/a.ts b/lib/a.ts",
        "--- a/lib/a.ts",
        "+++ b/lib/a.ts",
        "@@ -1,4 +1,5 @@",
        " const one = 1;",
        "-const two = 2;",
        "+const two = 22;",
        "+const three = 3;",
        " export { one };",
        " // end",
        "@@ -20,2 +21,2 @@ function f() {",
        " a();",
        "-b();",
        "+c();",
        "diff --git a/lib/new.ts b/lib/new.ts",
        "--- /dev/null",
        "+++ b/lib/new.ts",
        "@@ -0,0 +1,2 @@",
        "+export const x = 1;",
        "+export const y = 2;",
        "\\ No newline at end of file",
        "diff --git a/lib/gone.ts b/lib/gone.ts",
        "--- a/lib/gone.ts",
        "+++ /dev/null",
        "@@ -1,2 +0,0 @@",
        "-old",
        "-older",
    ]
)


def test_parse_diff_records_hunk_ranges_and_added_lines_in_new_file_numbering() -> None:
    coverage = parse_diff(DIFF)

    assert coverage.hunks["lib/a.ts"] == [(1, 5), (21, 22)]
    assert sorted(coverage.added["lib/a.ts"]) == [2, 3, 22]
    assert coverage.hunks["lib/new.ts"] == [(1, 2)]
    assert "lib/gone.ts" not in coverage.hunks
    assert in_hunk(coverage, "lib/a.ts", 4) is True
    assert in_hunk(coverage, "lib/a.ts", 10) is False
    assert is_added(coverage, "lib/a.ts", 4) is False
    assert is_added(coverage, "lib/new.ts", 2) is True


def test_extract_findings_reads_every_json_block_flattening_arrays() -> None:
    markdown = (
        'text\n```json\n[{"a":1},{"b":2}]\n```\nmore\n```json\n{"c":3}\n```\n'
        "```json\nnot json\n```\n"
    )

    findings, blocks = extract_findings(markdown)

    assert blocks == 3
    assert findings == [{"a": 1}, {"b": 2}, {"c": 3}, {"__unparseable": "not json"}]


def test_extract_findings_reports_no_blocks_for_a_file_without_one() -> None:
    assert extract_findings("# just prose\n") == ([], 0)


COVERAGE = parse_diff(DIFF)
GOOD: dict[str, object] = {
    "severity": "High",
    "title": "two is wrong",
    "file": "lib/a.ts",
    "line": 2,
    "trigger": "any call",
    "outcome": "returns 22",
    "confidence": 90,
}


def finding(**overrides: object) -> dict[str, object]:
    return {**GOOD, **overrides}


def without(*keys: str, **overrides: object) -> dict[str, object]:
    return {k: v for k, v in finding(**overrides).items() if k not in keys}


def test_validate_finding_accepts_a_complete_finding_inside_a_hunk() -> None:
    result = validate_finding("agent", GOOD, COVERAGE)

    assert result == {
        "agent": "agent",
        "severity": "High",
        "title": "two is wrong",
        "file": "lib/a.ts",
        "line": 2,
        "trigger": "any call",
        "outcome": "returns 22",
        "confidence": 90,
        "unverified": False,
        "onAddedLine": True,
    }


def test_validate_finding_accepts_a_context_line_inside_a_hunk_marking_it_not_added() -> None:
    result = validate_finding("agent", finding(line=4), COVERAGE)

    assert result["onAddedLine"] is False
    assert result["unverified"] is False


def test_validate_finding_accepts_location_as_path_colon_line() -> None:
    result = validate_finding("agent", without("file", "line", location="lib/a.ts:22"), COVERAGE)

    assert result["file"] == "lib/a.ts"
    assert result["line"] == 22


def test_validate_finding_keeps_a_non_empty_recommendation_and_drops_an_empty_one() -> None:
    assert (
        validate_finding("a", finding(recommendation="  fix it  "), COVERAGE)["recommendation"]
        == "fix it"
    )
    assert "recommendation" not in validate_finding("a", finding(recommendation=" "), COVERAGE)


def test_validate_finding_rejects_a_location_outside_every_hunk_or_an_untouched_file() -> None:
    assert validate_finding("a", finding(line=10), COVERAGE)["reason"] == (
        "lib/a.ts:10 is outside every hunk of pr.diff"
    )
    assert validate_finding("a", finding(file="lib/other.ts"), COVERAGE)["reason"] == (
        "lib/other.ts is not in pr.diff"
    )


def test_validate_finding_keeps_a_critical_outside_the_diff_as_unverified() -> None:
    result = validate_finding("a", finding(severity="Critical", file="lib/other.ts"), COVERAGE)

    assert result["unverified"] is True
    assert result["severity"] == "Critical"


def test_validate_finding_reads_line_written_as_a_numeric_string_or_a_range() -> None:
    assert validate_finding("a", finding(line="2"), COVERAGE)["line"] == 2
    assert validate_finding("a", finding(line=" 21 - 22 "), COVERAGE)["line"] == 21
    assert "`line`" in str(validate_finding("a", finding(line="two"), COVERAGE)["reason"])
    assert "`line`" in str(validate_finding("a", finding(line=True), COVERAGE)["reason"])


def test_validate_finding_keeps_an_unlocated_critical_but_rejects_an_unlocated_high() -> None:
    unlocated = without("file", "line")

    assert validate_finding("a", {**unlocated, "severity": "Critical"}, COVERAGE) == {
        "agent": "a",
        "severity": "Critical",
        "title": "two is wrong",
        "file": "(no location)",
        "line": 0,
        "trigger": "any call",
        "outcome": "returns 22",
        "confidence": 90,
        "unverified": True,
        "onAddedLine": False,
    }
    with_file = validate_finding(
        "a", {**unlocated, "severity": "Critical", "file": "lib/a.ts"}, COVERAGE
    )
    assert (with_file["file"], with_file["line"], with_file["unverified"]) == ("lib/a.ts", 0, True)
    with_location = validate_finding(
        "a", {**unlocated, "severity": "Critical", "location": "lib/a.ts somewhere"}, COVERAGE
    )
    assert with_location["file"] == "lib/a.ts somewhere"
    assert "needs `file`" in str(
        validate_finding("a", {**unlocated, "severity": "High"}, COVERAGE)["reason"]
    )


def test_validate_finding_titles_an_untitled_finding_with_its_location() -> None:
    assert validate_finding("a", without("title"), COVERAGE)["title"] == "lib/a.ts:2"


def test_validate_finding_accepts_confidence_exactly_at_the_threshold() -> None:
    result = validate_finding("a", finding(confidence=76), COVERAGE)

    assert "reason" not in result
    assert result["confidence"] == 76


def test_validate_finding_rejects_confidence_one_below_the_threshold() -> None:
    assert validate_finding("a", finding(confidence=75), COVERAGE)["reason"] == (
        "confidence 75 is below 76"
    )


def test_validate_finding_rejects_a_missing_trigger_outcome_confidence_or_severity() -> None:
    assert "trigger" in str(validate_finding("a", finding(trigger=" "), COVERAGE)["reason"])
    assert "outcome" in str(validate_finding("a", finding(outcome=""), COVERAGE)["reason"])
    assert validate_finding("a", finding(confidence=60), COVERAGE)["reason"] == (
        "confidence 60 is below 76"
    )
    assert validate_finding("a", finding(confidence="90"), COVERAGE)["reason"] == (
        "`confidence` must be a number"
    )
    assert validate_finding("a", finding(confidence=True), COVERAGE)["reason"] == (
        "`confidence` must be a number"
    )
    assert validate_finding("a", finding(confidence=float("nan")), COVERAGE)["reason"] == (
        "`confidence` must be a number"
    )
    assert validate_finding("a", finding(severity="Blocker"), COVERAGE)["reason"] == (
        "severity must be one of Critical, High, Medium, Low"
    )
    assert validate_finding("a", finding(severity=7), COVERAGE)["reason"] == (
        "severity must be one of Critical, High, Medium, Low"
    )
    assert validate_finding("a", "nope", COVERAGE)["reason"] == "not a JSON object"
    assert validate_finding("a", [GOOD], COVERAGE)["reason"] == "not a JSON object"
    assert validate_finding("a", {"__unparseable": "x"}, COVERAGE)["reason"] == (
        "```json block did not parse"
    )


def test_validate_finding_keeps_the_offending_finding_on_a_rejection() -> None:
    rejected = validate_finding("a", finding(confidence=60), COVERAGE)

    assert rejected == {
        "agent": "a",
        "finding": finding(confidence=60),
        "reason": rejected["reason"],
    }


def test_validate_all_reports_agents_without_a_block_and_splits_accepted_from_rejected() -> None:
    with_block = (
        "# R\n```json\n"
        '[{"severity":"Low","file":"lib/a.ts","line":3,"trigger":"t","outcome":"o",'
        '"confidence":80},'
        '{"severity":"Low","file":"lib/a.ts","line":99,"trigger":"t","outcome":"o",'
        '"confidence":80}]\n```\n'
    )

    result = validate_all(
        [("one", with_block), ("two", "# no block here\n"), ("three", None)], DIFF
    )

    assert [f["line"] for f in result["accepted"]] == [3]
    assert [f["agent"] for f in result["rejected"]] == ["one"]
    assert result["agentsWithoutBlock"] == ["two"]
    assert result["agentsWithoutFile"] == ["three"]


def _review_dir(tmp_path: Path) -> Path:
    """A review directory as `/review-pr` Step 2 leaves it: three launched
    agents, one with findings, one with no ```json block, one with no file."""
    review = tmp_path / "code_reviews" / "PR9-x"
    review.mkdir(parents=True)
    (review / "agents-launched.txt").write_text("one\n\n  two  \nthree\n")
    (review / "pr.diff").write_text(DIFF)
    (review / "one.md").write_text(
        "# one\n```json\n"
        + json.dumps(
            [
                finding(severity="Low", line=3),
                finding(severity="Low", line=99),
                finding(severity="Critical", file="lib/other.ts"),
            ]
        )
        + "\n```\n"
    )
    (review / "two.md").write_text("# two, prose only\n")
    return review


def test_validate_main_writes_the_findings_file_and_prints_the_summary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    review = _review_dir(tmp_path)

    assert validate_main([str(review)]) == 0

    written = (review / "validated-findings.json").read_text()
    result = json.loads(written)
    assert written.endswith("\n")
    assert written == json.dumps(result, indent=2) + "\n"
    assert [f["line"] for f in result["accepted"]] == [3, 2]
    assert result["agentsWithoutBlock"] == ["two"]
    assert result["agentsWithoutFile"] == ["three"]
    assert json.loads(capsys.readouterr().out) == {
        "dir": str(review),
        "accepted": 2,
        "rejected": 1,
        "unverifiedCriticals": 1,
        "agentsWithoutBlock": ["two"],
        "agentsWithoutFile": ["three"],
        "rejectedReasons": ["one: lib/a.ts:99 is outside every hunk of pr.diff"],
        "output": str(review / "validated-findings.json"),
    }


def test_validate_main_reads_sys_argv_when_argv_is_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    review = _review_dir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["review.validate", str(review)])

    assert validate_main() == 0
    assert json.loads(capsys.readouterr().out)["dir"] == str(review)


def test_validate_main_without_an_existing_directory_prints_usage_and_returns_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert validate_main([]) == 2
    assert validate_main([str(tmp_path / "absent")]) == 2
    assert capsys.readouterr().err.splitlines() == [
        "usage: validate.py code_reviews/PR<N>-<title>",
        "usage: validate.py code_reviews/PR<N>-<title>",
    ]


def test_validate_main_with_a_directory_missing_agents_launched_txt_prints_usage_and_returns_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    review = tmp_path / "code_reviews" / "PR9-x"
    review.mkdir(parents=True)
    (review / "pr.diff").write_text(DIFF)

    assert validate_main([str(review)]) == 2
    assert capsys.readouterr().err.strip() == (
        "usage: validate.py code_reviews/PR<N>-<title> -- missing agents-launched.txt"
    )


def test_validate_main_with_a_directory_missing_pr_diff_prints_usage_and_returns_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    review = tmp_path / "code_reviews" / "PR9-x"
    review.mkdir(parents=True)
    (review / "agents-launched.txt").write_text("one\n")

    assert validate_main([str(review)]) == 2
    assert capsys.readouterr().err.strip() == (
        "usage: validate.py code_reviews/PR<N>-<title> -- missing pr.diff"
    )
