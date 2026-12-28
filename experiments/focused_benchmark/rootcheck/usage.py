"""Whether a stored category is used as a category on the way to the answer (Step 5).
P0 §4 condition 4. A comparison or membership test must read its text, and the outcome
must decide the submitted content. Storing, printing, counting or display is no use.
"""

import ast
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from .bindings import Scope, is_empty
from .candidates import ResultRow
from .dependence import GROUPINGS, Part, Slice, Spread
from .flow import (
    COPIES,
    NOWHERE,
    WHOLE,
    Flow,
    Places,
    Step,
    bound_places,
    elements,
    under,
    whole_if,
)
from .lineage import InputKind, Source
from .names import Catalogue

# Only these tests clearly read the category's text.
TESTS = (ast.Eq, ast.NotEq, ast.In, ast.NotIn)
MEMBERSHIP = (ast.In, ast.NotIn)
# The text survives these calls.
KEEP_ITEMS = COPIES | {"builtins.frozenset", "builtins.set", "builtins.sorted"}
# These turn categories into a number or truth value.
REDUCING = {f"builtins.{name}" for name in ("all", "any", "bool", "int", "sum")}
# Text methods whose result still holds the category.
KEEP_TEXT = {"capitalize", "casefold", "join", "lower", "lstrip", "rstrip", "strip", "upper"}
KEEPING_FORMS = (ast.Attribute, ast.FormattedValue, ast.NamedExpr, ast.Set, ast.Starred)
Lookup = Callable[[str], Places]


@dataclass
class Uses:
    """Uses found while following the category's text."""

    tests: set[ast.expr] = field(default_factory=set)  # comparisons that read the text
    unclear: set[ast.expr] = field(default_factory=set)  # it decides in an unreadable way
    unread: set[tuple[Source, int]] = field(default_factory=set)  # parts without an expression


@dataclass(frozen=True)
class CategoryUse:
    """The result of condition 4 for one row."""

    established: bool
    possible: bool  # when not established, whether some use cannot be excluded
    positions: tuple[tuple[int, int], ...]  # (block, source position) of the deciding statements
    evidence_ids: tuple[str, ...]


def shows_nothing(node: ast.expr) -> bool:
    """A comparison with an empty value only asks whether there is anything."""
    return is_empty(node) or (isinstance(node, ast.Constant) and node.value in ("", None))


class TextFlow(Flow):
    """Follows category text through expressions and notes tests that read it."""

    def __init__(self, catalogue: Catalogue, scope: Scope, uses: Uses):
        super().__init__(catalogue, scope)
        self.uses = uses

    def places(self, node: ast.AST | None, lookup: Lookup) -> Places:
        match node:
            case ast.Compare():
                self.compare(node, lookup)
                return NOWHERE
            case ast.JoinedStr():  # a choice made inside a text is only a display
                quiet = TextFlow(self.catalogue, self.scope, Uses())
                return whole_if(NOWHERE.union(*(quiet.places(p, lookup) for p in node.values)))
            case ast.IfExp():
                self.decides(node.test, lookup)
                return self.places(node.body, lookup) | self.places(node.orelse, lookup)
            case ast.BoolOp():
                for part in node.values[:-1]:
                    self.decides(part, lookup)
                return NOWHERE.union(*(self.places(part, lookup) for part in node.values))
            case ast.UnaryOp():
                self.decides(node.operand, lookup)
                return NOWHERE
            case ast.Subscript():
                if self.places(node.slice, lookup):  # looked up by the category
                    self.uses.unclear.add(node)
                if isinstance(node.slice, ast.Slice):
                    return whole_if(self.places(node.value, lookup))
        return super().places(node, lookup)

    def decides(self, node: ast.expr, lookup: Lookup) -> None:
        if self.places(node, lookup):
            self.uses.unclear.add(node)

    def compare(self, node: ast.Compare, lookup: Lookup) -> None:
        """A test that reads category text is a use; other comparisons are unclear."""
        operands = [node.left, *node.comparators]
        for left, operator, right in zip(operands, node.ops, operands[1:], strict=False):
            first, second = self.places(left, lookup), self.places(right, lookup)
            text = first | (elements(second) if isinstance(operator, MEMBERSHIP) else second)
            if text and not (shows_nothing(left) or shows_nothing(right)):
                used = self.uses.tests if isinstance(operator, TESTS) else self.uses.unclear
                used.add(node)

    def any_part(self, node: ast.AST, lookup: Lookup) -> Places:
        """Other forms. Only those that keep the text as it is are followed."""
        found = super().any_part(node, lookup)
        joined = isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add)
        if joined or isinstance(node, KEEPING_FORMS) or not isinstance(node, ast.expr):
            return found
        if found:
            self.uses.unclear.add(node)
        return NOWHERE

    def call(self, node: ast.Call, lookup: Lookup) -> Places:
        name = self.callee(node)
        method = node.func.attr if isinstance(node.func, ast.Attribute) else None
        if len(node.args) == 1 and not node.keywords:
            given = self.places(node.args[0], lookup)
            if name in KEEP_ITEMS:
                return (given & WHOLE) | under(elements(given - WHOLE), Step.ITEM)
            if name == "builtins.len":
                if given == WHOLE:  # not known to be a plain collection of categories
                    self.uses.unclear.add(node)
                return NOWHERE
            if name in REDUCING:
                if given:
                    self.uses.unclear.add(node)
                return NOWHERE
        if name == "builtins.str" or method in KEEP_TEXT:
            return whole_if(Flow.any_part(self, node, lookup))
        if method == "get" and node.args and self.places(node.args[0], lookup):
            self.uses.unclear.add(node)
        return super().call(node, lookup)

    def comprehension(self, node: ast.ListComp | ast.GeneratorExp, lookup: Lookup) -> Places:
        local: dict[str, Places] = {}

        def inner(name: str) -> Places:
            return local[name] if name in local else lookup(name)

        for generator in node.generators:
            local |= bound_places(generator.target, elements(self.places(generator.iter, inner)))
            for test in generator.ifs:
                self.decides(test, inner)
        return under(self.places(node.elt, inner), Step.ITEM)


class Text(Spread):
    """Traces the category's text along the dependency path."""

    def __init__(self, behind: Slice, row: ResultRow, settled_only: bool):
        self.uses = Uses()
        self.text_flows = {
            block_id: TextFlow(behind.program.catalogue, scope, self.uses)
            for block_id, scope in behind.program.blocks.items()
        }
        super().__init__(behind, row, settled_only)

    def flow(self, block_id: str) -> Flow:
        return self.text_flows[block_id]

    def passed(self, source: Source, index: int, part: Part, only: str | None) -> Places:
        """Treat a category that only controls or keys a value as unclear."""
        found = super().passed(source, index, part, only)
        if part.node is None:
            if found:
                self.uses.unread.add((source, index))
            return NOWHERE
        key = source.site.operation in GROUPINGS and part.kind is InputKind.DATA and index > 0
        if part.kind is not InputKind.CONTROL and not key:
            return found
        if found:
            self.uses.unclear.add(part.node)
        return NOWHERE


class DecisionFlow(Flow):
    """Follows which values the category's tests decide."""

    def __init__(self, catalogue: Catalogue, scope: Scope, deciding: set[ast.expr]):
        super().__init__(catalogue, scope)
        self.deciding = deciding

    def places(self, node: ast.AST | None, lookup: Lookup) -> Places:
        return WHOLE if node in self.deciding else super().places(node, lookup)


class Decisions(Spread):
    """Traces whether those decisions reach the submitted content."""

    def __init__(self, behind: Slice, row: ResultRow, settled_only: bool, uses: Uses):
        self.unread = uses.unread
        self.deciding = uses.tests | uses.unclear
        self.decision_flows = {
            block_id: DecisionFlow(behind.program.catalogue, scope, self.deciding)
            for block_id, scope in behind.program.blocks.items()
        }
        super().__init__(behind, row, settled_only)

    def starting_places(self, row: ResultRow) -> Places:
        return NOWHERE  # carrying the category decides nothing by itself

    def flow(self, block_id: str) -> Flow:
        return self.decision_flows[block_id]

    def passed(self, source: Source, index: int, part: Part, only: str | None) -> Places:
        if (source, index) in self.unread:
            return part.place(WHOLE)
        return super().passed(source, index, part, only)

    def deciding_sources(self) -> Iterable[Source]:
        """Statements on the path to the content that contain one of the uses."""
        statements, _ = self.path()
        for source in statements:
            nodes = [part.node for part in self.slice.parts(source) if part.node is not None]
            if any(child in self.deciding for node in nodes for child in ast.walk(node)):
                yield source


def category_use(behind: Slice, row: ResultRow) -> CategoryUse:
    """P0 §4 condition 4 for the attributed revision of one result."""
    # Settled evidence can establish a use; then ask what stays possible.
    settled = Text(behind, row, settled_only=True)
    tests = Uses(tests=settled.uses.tests)
    decided = Decisions(behind, row, settled_only=True, uses=tests)
    if decided.contribution(behind.submission):
        sources = sorted(decided.deciding_sources(), key=lambda source: source.order)
        evidence = {event_id for source in sources for event_id in source.block.evidence_ids}
        positions = tuple(source.order for source in sources)
        return CategoryUse(True, True, positions, tuple(sorted(evidence)))
    uses = Text(behind, row, settled_only=False).uses
    possible = Decisions(behind, row, settled_only=False, uses=uses)
    _, doubts = behind.behind()
    open_use = bool(possible.contribution(behind.submission)) or bool(doubts)
    return CategoryUse(False, open_use, (), ())
