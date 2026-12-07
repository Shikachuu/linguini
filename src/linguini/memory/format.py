"""The household profile as the Markdown file the model reads and edits, and the parser for its edits."""

from __future__ import annotations

import re
from collections.abc import Sequence

from pydantic import ValidationError

from linguini.memory.service import EVERYONE, MemoryIn
from linguini.models import HouseholdMemory, MemoryKind

HEADER = (
    "# Household profile\n"
    "One fact per line: - [kind] who: value (detail)\n"
    "kind is allergy, intolerance, diet, like, dislike, equipment or note; "
    'who is a name or "everyone"; (detail) is optional.'
)
_HEADER_LINES = frozenset(line.strip() for line in HEADER.splitlines())
SECTIONS: tuple[tuple[str, frozenset[MemoryKind]], ...] = (
    ("Allergies, intolerances and diets", frozenset({MemoryKind.ALLERGY, MemoryKind.INTOLERANCE, MemoryKind.DIET})),
    ("Likes and dislikes", frozenset({MemoryKind.LIKE, MemoryKind.DISLIKE})),
    ("Kitchen and habits", frozenset({MemoryKind.EQUIPMENT, MemoryKind.NOTE})),
)
_LINE = re.compile(
    r"^[-*]\s*\[(?P<kind>[^\]]*)\]\s*(?P<who>[^:]*?)\s*:\s*(?P<value>[^()]*?)\s*(?:\((?P<detail>[^()]*)\))?$"
)
MAX_ERRORS = 5


def render_line(row: HouseholdMemory) -> str:
    """One fact as a line of the file.

    Returns:
        The line.
    """
    detail = f" ({row.detail})" if row.detail else ""
    return f"- [{row.kind.value}] {row.person or EVERYONE}: {row.value}{detail}"


def render(rows: Sequence[HouseholdMemory]) -> str:
    """The whole file for the household's current memories, in file order.

    Returns:
        The Markdown, or an empty string when there are no memories.
    """
    if not rows:
        return ""
    blocks = [HEADER]
    for title, kinds in SECTIONS:
        lines = [render_line(r) for r in rows if r.kind in kinds]
        if lines:
            blocks.append("\n".join([f"## {title}", *lines]))
    return "\n\n".join(blocks) + "\n"


class FormatError(ValueError):
    """Lines of an edited file that are not facts in the expected format."""

    def __init__(self, problems: list[str]) -> None:
        """Keep the problems for the model's retry message."""
        super().__init__("; ".join(problems))
        self.problems = problems

    def retry_message(self) -> str:
        """Tell the model which lines to fix and how.

        Returns:
            The message.
        """
        shown = "\n".join(self.problems[:MAX_ERRORS])
        more = f"\n(and {len(self.problems) - MAX_ERRORS} more)" if len(self.problems) > MAX_ERRORS else ""
        return (
            f"MEMORY.md was not changed. Every fact must be one line like "
            f"'- [allergy] Anna: peanuts (severe)'. Fix these lines:\n{shown}{more}"
        )


def parse(content: str) -> list[MemoryIn]:
    """Read the facts out of an edited file; headings, the header text and blank lines are skipped.

    Returns:
        The facts in file order.

    Raises:
        FormatError: when a line is not a fact in the expected format.
    """
    facts: list[MemoryIn] = []
    problems: list[str] = []
    for number, raw in enumerate(content.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#") or line in _HEADER_LINES:
            continue
        match = _LINE.match(line)
        if match is None:
            problems.append(f"line {number}: {line[:120]!r} is not '- [kind] who: value (detail)'")
            continue
        kind = match["kind"].strip().lower()
        if kind not in MemoryKind:
            choices = ", ".join(k.value for k in MemoryKind)
            problems.append(f"line {number}: unknown kind {kind!r}; use one of {choices}")
            continue
        try:
            facts.append(
                MemoryIn(kind=MemoryKind(kind), person=match["who"], value=match["value"], detail=match["detail"])
            )
        except ValidationError as exc:
            reasons = "; ".join(str(e["msg"]).removeprefix("Value error, ") for e in exc.errors())
            problems.append(f"line {number}: {reasons}")
    if problems:
        raise FormatError(problems)
    return facts
