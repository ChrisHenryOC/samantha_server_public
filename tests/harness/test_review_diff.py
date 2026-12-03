"""Unit tests for ``review/diff.py`` beyond the cases already exercised via
``test_review_validate.py``'s ``parse_diff`` fixture.
"""

from __future__ import annotations

from review.diff import parse_diff


def test_parse_diff_records_no_hunk_for_a_deletion_only_hunk() -> None:
    """``@@ -12,3 +14,0 @@`` deletes three old lines and adds nothing at the
    new-file side. ``count == 0`` makes ``hunk_end = line - 1``, one less than
    ``hunk_start``, so ``close_hunk``'s ``hunk_end >= hunk_start`` guard drops
    it: an empty hunk is not recorded as covering any new-file line."""
    diff = "\n".join(
        [
            "diff --git a/lib/a.ts b/lib/a.ts",
            "--- a/lib/a.ts",
            "+++ b/lib/a.ts",
            "@@ -12,3 +14,0 @@",
            "-one",
            "-two",
            "-three",
        ]
    )

    coverage = parse_diff(diff)

    assert "lib/a.ts" not in coverage.hunks
    assert "lib/a.ts" not in coverage.added
