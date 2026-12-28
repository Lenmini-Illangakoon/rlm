"""Whether a step meant to give one output per source record did so (P0 §2.3).
Step 3: unexplained or unclear loss keeps fallback attribution INDETERMINATE.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class AlignmentStatus(StrEnum):
    ALIGNED = "ALIGNED"  # One output for every record.
    FILTER = "FILTER"  # an explicit condition drops records on purpose, so counts may differ
    LOSS = "LOSS"  # records are missing and nothing explains it
    UNRESOLVED = "UNRESOLVED"  # Records cannot be matched.
    SKIPPED = "SKIPPED"  # exceptions dropped records, and each one is identified
    PENDING = "PENDING"  # needs a value the observer did not record (P0 §2.4)


@dataclass(frozen=True)
class Alignment:
    """The outcome of one record-to-output check."""

    status: AlignmentStatus
    records: int | None = None
    outputs: int | None = None
    set_aside: int = 0  # headers, instructions and blank lines
    skipped: tuple[int, ...] = ()  # positions of the records an exception dropped


def field_texts(item: Any) -> list[str]:
    """Text and whole numbers inside a stored item. They must come from its source line."""
    if isinstance(item, (tuple, list)):
        return [text for part in item for text in field_texts(part)]
    if isinstance(item, Mapping):
        return [text for part in item.values() for text in field_texts(part)]
    if isinstance(item, str) or type(item) is int:
        return [str(item)] if str(item).strip() else []
    return []


def align_lines(lines: Sequence[str], items: Sequence[Any]) -> Alignment:
    """Match parsed items to text lines in order, then explain each leftover line.
    Words found in every matched line form a template. A leftover with none of them is a
    header, one with all of them is a lost record, and anything between is unresolved.
    """
    unresolved = Alignment(AlignmentStatus.UNRESOLVED, None, len(items))
    matched: list[int] = []
    position = 0
    for item in items:
        fields = field_texts(item)
        while position < len(lines) and not all(text in lines[position] for text in fields):
            position += 1
        if not fields or position == len(lines):
            return unresolved
        matched.append(position)
        position += 1
    if not matched:
        return unresolved

    rows = [lines[index] for index in matched]
    template = set.intersection(*(set(row.split()) for row in rows))
    numbered = all(any(c.isdigit() for c in row) for row in rows)
    left = [i for i, line in enumerate(lines) if line.strip() and i not in set(matched)]
    records, worst = len(matched), AlignmentStatus.ALIGNED
    for index in left:
        shared = template & set(lines[index].split())
        # A column header sits above the rows, shares only their separators and holds no value.
        header = (
            index < matched[0]
            and numbered
            and not any(c.isdigit() for c in lines[index])
            and not any(c.isalnum() for token in shared for c in token)
        )
        if header or (template and not shared):
            continue
        records += 1
        lost = shared == template and bool(template)
        if lost or worst is AlignmentStatus.LOSS:
            worst = AlignmentStatus.LOSS
        else:
            worst = AlignmentStatus.UNRESOLVED
    return Alignment(worst, records, len(items), len(lines) - records)


def part_of(value: Any, path: Sequence[int | str]) -> Any:
    """The value at a path. Raise LookupError or TypeError when the shape does not have it."""
    for key in path:
        if isinstance(value, str):
            raise TypeError("a text has no parts")
        value = value[key]
    return value


def align_items(
    records: Sequence[Any],
    items: Sequence[Any],
    carried: Sequence[tuple[Sequence[int | str], Sequence[int | str]]],
    filtered: bool,
) -> Alignment:
    """Match items to records in order by the values carried over unchanged, then compare counts."""

    def same(record: Any, item: Any) -> bool:
        try:
            return all(part_of(record, a) == part_of(item, b) for a, b in carried)
        except (LookupError, TypeError):
            return False

    counts, waiting = (len(records), len(items)), iter(records)
    if not all(any(same(record, item) for record in waiting) for item in items):
        return Alignment(AlignmentStatus.UNRESOLVED, *counts)  # not the records in their order
    if counts[0] == counts[1]:
        return Alignment(AlignmentStatus.ALIGNED, *counts)
    return Alignment(AlignmentStatus.FILTER if filtered else AlignmentStatus.LOSS, *counts)
