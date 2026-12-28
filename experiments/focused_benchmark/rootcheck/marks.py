"""Values that carry a note of where they came from (Step 6, Question C).
A mark is any hashable note. A marked value compares and sorts like the plain one,
so the restricted evaluator's lists, sets and dictionaries can hold both.
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

Marks = frozenset[Any]
NO_MARKS: Marks = frozenset()


class Marked:
    """One plain value with its marks. A container is never marked itself, only its contents."""

    __slots__ = ("marks", "value")

    def __init__(self, value: Any, marks: Iterable[Any]):
        self.value, self.marks = value, frozenset(marks)

    def __eq__(self, other: object) -> bool:
        return self.value == bare(other)

    def __ne__(self, other: object) -> bool:
        return self.value != bare(other)

    def __lt__(self, other: Any) -> bool:
        return self.value < bare(other)

    def __le__(self, other: Any) -> bool:
        return self.value <= bare(other)

    def __gt__(self, other: Any) -> bool:
        return self.value > bare(other)

    def __ge__(self, other: Any) -> bool:
        return self.value >= bare(other)

    def __hash__(self) -> int:
        return hash(self.value)

    def __bool__(self) -> bool:
        return bool(self.value)

    def __deepcopy__(self, memo: dict) -> "Marked":
        return self


def bare(value: Any) -> Any:
    """The value without its own marks. The contents of a container keep theirs."""
    return value.value if isinstance(value, Marked) else value


def leaves(value: Any) -> Iterator[Any]:
    """Every value inside containers, keys included."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            yield from leaves(key)
            yield from leaves(item)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from leaves(item)
    else:
        yield value


def rebuilt(value: Any, change: Any) -> Any:
    """A copy of a container with `change` applied to every value inside it."""
    if isinstance(value, defaultdict):
        items = {rebuilt(k, change): rebuilt(v, change) for k, v in value.items()}
        return defaultdict(value.default_factory, items)
    if isinstance(value, dict):
        return {rebuilt(k, change): rebuilt(v, change) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return type(value)(rebuilt(item, change) for item in value)
    return change(value)


def all_bare(value: Any) -> Any:
    """A copy with every mark removed."""
    return rebuilt(value, bare)
