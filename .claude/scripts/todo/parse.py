"""The parser for the queue's ``## Queue`` table, and its inverse.

Ported from ``chenry_research``'s ``.claude/scripts/todo/parse.ts`` (itself
lifted out of a shape test so the parser and the reconciler read the same
rows the test enforces -- one parser, not a test copy and a script copy that
drift).

**Divergence (decision D2a, ``docs/plans/harness-upgrade-plan.md`` § 2):**
the source parser requires the issue cell to read ``#N``; this repo writes
``GH-N`` everywhere else, so the issue cell and each ``depends on`` token
here match ``GH-<digits>`` instead.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

VALID_STATUSES = ("Open", "In review")

#: The literal the table uses for "nothing to say" in `depends on` and `blocked`.
EMPTY_CELL = "—"

_QUEUE_SECTION_RE = re.compile(r"\n## Queue\n(.*?)(?:\n## |$)", re.DOTALL)
_HEADER_ROW_RE = re.compile(r"^\|\s*issue\s*\|", re.IGNORECASE)
_SEPARATOR_ROW_RE = re.compile(r"^\|\s*-+")
_ISSUE_CELL_RE = re.compile(r"^GH-(\d+)$")


@dataclass
class TodoRow:
    issue: int
    status: str
    title: str
    depends_on: list[int]
    blocked: str


def _is_header_row(line: str) -> bool:
    return bool(_HEADER_ROW_RE.match(line.strip()))


def _is_separator_row(line: str) -> bool:
    return bool(_SEPARATOR_ROW_RE.match(line.strip()))


def _is_table_line(line: str) -> bool:
    return line.strip().startswith("|")


def queue_section(markdown: str) -> str:
    """The text under the ``## Queue`` heading. Scoped to that section on
    purpose -- a parser that grabbed every ``|`` row would silently treat a
    table in some later section as queue entries."""
    match = _QUEUE_SECTION_RE.search(markdown)
    if match is None or not match.group(1):
        raise ValueError("docs/todo.md: no `## Queue` section found")
    return match.group(1)


def parse_queue(markdown: str) -> list[TodoRow]:
    """Parses the queue table into rows. Raises on any malformed row, so a
    caller never sees a partially-read queue."""
    lines = queue_section(markdown).split("\n")
    data_lines = [
        line
        for line in lines
        if _is_table_line(line) and not _is_header_row(line) and not _is_separator_row(line)
    ]
    return [_parse_row(line) for line in data_lines]


def _parse_row(line: str) -> TodoRow:
    cells = [cell.strip() for cell in line.split("|")[1:-1]]
    if len(cells) != 5:
        raise ValueError(f"docs/todo.md: expected 5 columns, got {len(cells)} in: {line.strip()}")
    issue, status, title, depends_on, blocked = cells

    issue_match = _ISSUE_CELL_RE.match(issue)
    if issue_match is None:
        raise ValueError(f'docs/todo.md: issue cell must be "GH-<digits>", got "{issue}"')
    issue_number = issue_match.group(1)

    if depends_on == EMPTY_CELL:
        depends_on_numbers: list[int] = []
    else:
        depends_on_numbers = []
        for token in depends_on.split(","):
            match = _ISSUE_CELL_RE.match(token.strip())
            if match is None:
                raise ValueError(
                    f'docs/todo.md: GH-{issue_number}\'s "depends on" must be "—" or '
                    f'GH-<digits> comma-separated, got "{depends_on}"'
                )
            depends_on_numbers.append(int(match.group(1)))

    return TodoRow(
        issue=int(issue_number),
        status=status,
        title=title,
        depends_on=depends_on_numbers,
        blocked=blocked,
    )


def format_row(row: TodoRow) -> str:
    """One table line for a row, in the shape ``_parse_row`` accepts."""
    depends_on = EMPTY_CELL if not row.depends_on else ", ".join(f"GH-{n}" for n in row.depends_on)
    return f"| GH-{row.issue} | {row.status} | {row.title} | {depends_on} | {row.blocked} |"


def title_cell(title: str) -> str:
    """A GitHub title as a table cell. A pipe would add a column and fail the
    shape test; nothing else in a title can break the row."""
    return title.replace("|", "/").strip()


def replace_queue(markdown: str, rows: list[TodoRow]) -> str:
    """The same markdown with the queue's data rows replaced by ``rows``.
    Everything outside the data rows -- the file header, the ``## Queue``
    heading, the table header and separator -- is kept byte for byte, so a
    reconciliation that changes nothing produces an identical file."""
    match = _QUEUE_SECTION_RE.search(markdown)
    if match is None or not match.group(1):
        raise ValueError("docs/todo.md: no `## Queue` section found")
    body = match.group(1)
    body_start = match.start() + len("\n## Queue\n")
    lines = body.split("\n")

    separator_index = next((i for i, line in enumerate(lines) if _is_separator_row(line)), -1)
    if separator_index == -1 or not any(_is_header_row(line) for line in lines[:separator_index]):
        raise ValueError("docs/todo.md: queue table has no header and separator rows")

    last_data_index = separator_index
    i = separator_index + 1
    while i < len(lines) and _is_table_line(lines[i]):
        last_data_index = i
        i += 1

    rebuilt = "\n".join(
        [
            *lines[: separator_index + 1],
            *(format_row(row) for row in rows),
            *lines[last_data_index + 1 :],
        ]
    )

    return markdown[:body_start] + rebuilt + markdown[body_start + len(body) :]
