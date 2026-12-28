"""Which source records a value was read from (v3.3 §3.5; Step 6 record identity).
Equal texts do not show that two values belong to one record. A record is named by the
object holding it and its place there. What cannot be followed stays unknown.
"""

import ast
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from .evaluator import CONTAINERS, Evaluator, Frame, Function, Library, Unresolved
from .marks import bare

Record = tuple[Any, Any]  # the holder, and the place in it. None stands for all of it
Records = frozenset[Record]
Place = Callable[[int], Records | None]
# These keep each item at the same position.
SAME_ORDER = {Library(f"builtins.{name}") for name in ("enumerate", "list", "tuple")}
ZIP = Library("builtins.zip")
# Records are not followed through these forms.
NOT_FOLLOWED = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.Lambda)


@dataclass
class Scoped(Frame):
    """The names of a comprehension, with the records behind them."""

    sources: dict[str, Records | None] = field(default_factory=dict)


def joined(found: Iterable[Records | None]) -> Records | None:
    """The union of the records, or None if any part is unknown."""
    parts = list(found)
    return None if None in parts else frozenset().union(*parts)


def same_record(first: Records | None, second: Records | None) -> bool | None:
    """Whether two values were read from one record. None when that is not shown."""
    if first is None or second is None:
        return None
    if first == second:
        return True
    left, right = first - second, second - first
    if len(left) == len(right) == 1:
        ((holder, _),), ((other, _),) = left, right
        if holder == other:
            return False  # two places in one object
    return None


def target_names(node: ast.expr) -> list[str]:
    return [child.id for child in ast.walk(node) if isinstance(child, ast.Name)]


class SourceRecords:
    """Follows records through the names and lists of a restricted evaluator."""

    def __init__(self, evaluator: Evaluator):
        self.evaluator = evaluator
        self.names: dict[str, tuple[Any, Records]] = {}  # with the value they were noted for
        self.holders: dict[int, tuple[Any, Any]] = {}  # objects are kept, so ids stay unique
        self.filled: dict[int, list[Records | None]] = {}  # lists that started empty, by item
        self.revisions = 0  # changes to lists that did not start empty

    def forget(self) -> None:
        """Drop name links after a statement could not be evaluated."""
        self.names.clear()

    # What the evaluator does

    def bound(self, targets: list[ast.expr], node: ast.expr, found: Records | None) -> None:
        """Note the records behind newly bound names."""
        for target in targets:
            for name in target_names(target):
                self.names.pop(name, None)
            if not isinstance(target, ast.Name):
                continue
            value = self.evaluator.names[target.id]
            if isinstance(value, list) and id(value) not in self.holders:
                if isinstance(node, ast.List) and not node.elts:
                    self.filled[id(value)] = []
                elif not isinstance(node, ast.Subscript):
                    self.holder(value, self.key(node, None))
            if found is not None and (
                not isinstance(value, CONTAINERS) or isinstance(node, (ast.Name, ast.Subscript))
            ):
                self.names[target.id] = (value, found)

    def entered(self, target: ast.expr, found: Records | None) -> None:
        """One iteration of a loop has bound its targets."""
        for name in target_names(target):
            self.names.pop(name, None)
            if found is not None:
                self.names[name] = (self.evaluator.names[name], found)

    def added(self, changed: Any, node: ast.expr, frame: Frame | None = None) -> None:
        items = self.filled.get(id(changed))
        if items is None:
            self.revisions += 1
        else:
            items.append(self.of(node, frame))

    # Objects

    def holder(self, value: Any, key: Any = None) -> Any:
        """The name of one object. Lists given by one expression on the same objects share it."""
        if id(value) not in self.holders:
            self.holders[id(value)] = (value, key or ("object", len(self.holders)))
        return self.holders[id(value)][1]

    def tracked(self, name: str, frame: Frame | None) -> Records | None:
        while frame is not None:
            if name in frame.names:
                return getattr(frame, "sources", {}).get(name)
            frame = frame.outer
        value, found = self.names.get(name, (None, None))
        return found if name in self.names and self.evaluator.names.get(name) is value else None

    def key(self, node: ast.expr, frame: Frame | None) -> Any:
        """The same expression on the same objects gives the same items. None when not shown."""
        read, on_objects = [], False
        for child in ast.walk(node):
            if isinstance(child, NOT_FOLLOWED):
                return None
            if not isinstance(child, ast.Name):
                continue
            value = bare(self.evaluator.lookup(child.id, frame))
            found = self.tracked(child.id, frame)
            if isinstance(value, Function):
                read.append(value.definition_id)
            elif found:
                read.append(found)
                on_objects = True
            elif isinstance(value, CONTAINERS):
                size = len(value) if id(value) in self.filled else self.revisions
                read.append((self.holder(value), size))
                on_objects = True
            elif isinstance(value, str) and len(value) > 1:  # shorter ones share an object
                read.append(self.holder(value))
                on_objects = True
            elif isinstance(value, (str, int, float, type(None))):
                read.append(("value", value))
            elif not isinstance(value, Library):
                return None
        place = None if on_objects else (self.evaluator.block_id, node.lineno, node.col_offset)
        return (ast.dump(node), tuple(read), place)

    def items(self, node: ast.expr, frame: Frame | None) -> Place:
        """The records behind each item of a sequence."""
        try:
            return self.sequence(node, frame)
        except Unresolved:
            return lambda place: None

    def sequence(self, node: ast.expr, frame: Frame | None) -> Place:
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.args:
            function = self.evaluator.lookup(node.func.id, frame)
            if function in SAME_ORDER:
                return self.items(node.args[0], frame)
            if function == ZIP:
                parts = [self.items(part, frame) for part in node.args]
                return lambda place: joined(part(place) for part in parts)
        if isinstance(node, ast.Name) and not self.tracked(node.id, frame):
            value = bare(self.evaluator.lookup(node.id, frame))
            if isinstance(value, CONTAINERS) or (isinstance(value, str) and len(value) > 1):
                return lambda place: self.item(value, place)
        key = self.key(node, frame)
        return lambda place: None if key is None else frozenset({(key, place)})

    def item(self, value: Any, place: Any) -> Records:
        filled = self.filled.get(id(value), ())
        behind = filled[place] if isinstance(place, int) and 0 <= place < len(filled) else None
        return behind or frozenset({(self.holder(value), place)})

    # Expressions

    def of(self, node: ast.expr, frame: Frame | None) -> Records | None:
        """The records that an expression reads. Empty when it reads none."""
        try:
            return self.read(node, frame)
        except Unresolved:
            return None

    def read(self, node: ast.expr, frame: Frame | None) -> Records | None:
        if isinstance(node, NOT_FOLLOWED):
            return None
        if isinstance(node, ast.Name):
            found = self.tracked(node.id, frame)
            if found is not None:
                return found
            value = bare(self.evaluator.lookup(node.id, frame))
            if isinstance(value, CONTAINERS):
                return frozenset({(self.holder(value), None)})
            known = isinstance(value, (Library, Function, int, float, type(None)))
            return frozenset() if known else None
        if isinstance(node, ast.Subscript):
            return self.part(node, frame)
        inner = [
            child.value if isinstance(child, ast.keyword) else child
            for child in ast.iter_child_nodes(node)
            if isinstance(child, (ast.expr, ast.keyword))
        ]
        return joined(self.read(child, frame) for child in inner)

    def part(self, node: ast.Subscript, frame: Frame | None) -> Records | None:
        """`rows[i][1]` reads the record at `i`."""
        first = node
        while isinstance(first.value, ast.Subscript):
            first = first.value
        base = first.value
        if not isinstance(base, ast.Name) or self.tracked(base.id, frame):
            return self.read(base, frame)
        value = bare(self.evaluator.lookup(base.id, frame))
        simple = (ast.Constant, ast.Name, ast.BinOp, ast.UnaryOp, ast.operator, ast.expr_context)
        if not isinstance(value, CONTAINERS) or not all(
            isinstance(child, (*simple, ast.unaryop)) for child in ast.walk(first.slice)
        ):
            return None
        place = bare(self.evaluator.index(first.slice, frame))
        if isinstance(place, int) and not isinstance(value, dict):
            place %= len(value)
        return self.item(value, place)
