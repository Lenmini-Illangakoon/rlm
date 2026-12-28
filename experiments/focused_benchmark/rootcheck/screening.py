"""Finds every place that could hold a check of a stored category (Step 6).
P0 §5.2, v3.3 §6.3. Finding no recognised check shows nothing by itself, so all code in
the window is screened, supported or not. Unsettled places keep a row open. Filters,
counts and printing are observation only.
"""

import ast
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum

from .bindings import Position, SiteKind
from .dependence import Part, Point, Read, Slice, Spread
from .flow import (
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
from .independence import (
    TestReader,
    is_constant,
    is_version_of,
    ordered,
    tests_of,
    words,
)
from .lineage import InputKind, Source
from .names import CallKind, Target, free_names
from .versions import BlockFacts

EQUALITY = (ast.Eq, ast.NotEq)
# Set operators that can compare two collections.
SET_OPERATORS = (ast.BitAnd, ast.BitXor, ast.Sub)
COMPARING = {  # methods and library functions that can tell whether two values agree
    *("count", "difference", "difference_update", "endswith", "find", "findall", "finditer"),
    *("fullmatch", "index", "intersection", "intersection_update", "isdisjoint", "issubset"),
    *("issuperset", "match", "remove", "replace", "rfind", "search", "startswith", "subtract"),
    *("symmetric_difference", "symmetric_difference_update", "__contains__", "__eq__", "__ne__"),
}
# Calls that could be checking something that cannot be seen.
UNKNOWN_CALLS = {
    CallKind.OPAQUE_CODE,
    CallKind.UNRECOGNISED_HARNESS,
    CallKind.UNRECOGNISED_LIBRARY,
    CallKind.UNRESOLVED,
}
SCANNED = 60  # items of a list that are looked at to find where its texts are
SMALL = 8  # up to this length, each position of a list counts on its own
Lookup = Callable[[str], Places]
Made = Callable[[ast.Call, str], bool | None]  # whether a call gives such a value, None: ask Flow


class Meeting(StrEnum):
    """How a stored category is used. The first six could belong to a check."""

    WITH_A_JUDGEMENT = "WITH_A_JUDGEMENT"  # Compared with a second judgement or the text.
    WITH_A_VALUE_FOR_THE_RECORD = "WITH_A_VALUE_FOR_THE_RECORD"  # Typed or given.
    THROUGH_THE_SELECTION = "THROUGH_THE_SELECTION"  # Records of one category, then its name.
    INSIDE_A_FUNCTION = "INSIDE_A_FUNCTION"  # Passed into a function that could compare.
    GIVEN_TO_UNKNOWN_CODE = "GIVEN_TO_UNKNOWN_CODE"  # Passed to code that cannot be read.
    WITH_A_TEST_OF_THE_TEXT = "WITH_A_TEST_OF_THE_TEXT"  # Decides together with a test of the text.
    WITH_THE_ORIGINAL_PREDICATE = "WITH_THE_ORIGINAL_PREDICATE"  # Uses the classifier's test.
    GIVEN_TO_A_HELPER = "GIVEN_TO_A_HELPER"  # Passed to a helper.
    WITH_A_FIXED_VALUE = "WITH_A_FIXED_VALUE"  # A filter or a tally.
    WITH_OTHER_STORED_CATEGORIES = "WITH_OTHER_STORED_CATEGORIES"  # Only stored labels compared.


@dataclass(frozen=True)
class Place:
    """One use of a stored category."""

    kind: Meeting
    block_id: str
    statement: int
    order: int
    node: ast.AST


@dataclass(frozen=True)
class Leaf:
    """One simple statement or header, with the conditions around it."""

    block: BlockFacts
    at: Position


class NotingFlow(Flow):
    """Follows one kind of value and keeps where each expression carries it."""

    def __init__(self, behind: Slice, block_id: str, made: Made, control: bool):
        super().__init__(behind.program.catalogue, behind.program.blocks[block_id])
        self.block_id, self.made, self.control = block_id, made, control
        self.notes: dict[ast.AST, Places] = {}

    def places(self, node: ast.AST | None, lookup: Lookup) -> Places:
        if isinstance(node, (ast.DictComp, ast.SetComp)):
            element = (
                node.elt if isinstance(node, ast.SetComp) else ast.Tuple([node.key, node.value])
            )
            found = whole_if(self.comprehension(ast.ListComp(element, node.generators), lookup))
        elif isinstance(node, ast.Compare):
            for operand in (node.left, *node.comparators):
                self.places(operand, lookup)
            found = super().places(node, lookup)
        elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice):
            bounds = whole_if(self.places(node.slice, lookup))
            found = any_position(self.places(node.value, lookup)) | bounds
        else:
            found = super().places(node, lookup)
        if found and node is not None:
            self.notes[node] = self.notes.get(node, NOWHERE) | found
        return found

    def call(self, node: ast.Call, lookup: Lookup) -> Places:
        given = [*node.args, *(item.value for item in node.keywords)]
        found = NOWHERE.union(*(self.places(item, lookup) for item in given))
        for item in given:
            if isinstance(item, ast.Lambda):  # it is called with items of the other arguments
                parameters = {
                    child.arg for child in ast.walk(item.args) if isinstance(child, ast.arg)
                }
                inside = elements(found) | whole_if(found & WHOLE)

                def bound(name: str, names=parameters, places=inside) -> Places:
                    return places if name in names else lookup(name)

                self.places(item.body, bound)
        made = self.made(node, self.block_id)
        if made is not None:
            return whole_if([()] if made else ())
        name = self.callee(node)
        if name == "builtins.zip" and not any(isinstance(item, ast.Starred) for item in node.args):
            sides = enumerate(self.places(item, lookup) for item in node.args)
            return NOWHERE.union(*(under(elements(side), Step.ITEM, i) for i, side in sides))
        # Sorting moves items without mixing them, but the order can tell a category.
        if name == "builtins.sorted" and len(node.args) == 1 and not self.control:
            return under(elements(self.places(node.args[0], lookup)), Step.ITEM)
        return super().call(node, lookup)

    def comprehension(self, node: ast.ListComp | ast.GeneratorExp, lookup: Lookup) -> Places:
        """Read every part, also when the whole result is already known to depend on the value.

        A comparison in a part that is passed over would be missed.
        """
        local: dict[str, Places] = {}
        chosen = False

        def inner(name: str) -> Places:
            return local[name] if name in local else lookup(name)

        for generator in node.generators:
            source = self.places(generator.iter, inner)
            local |= bound_places(generator.target, elements(source))
            tests = [self.places(test, inner) for test in generator.ifs]
            chosen |= () in source or any(tests)
        element = self.places(node.elt, inner)
        return WHOLE if chosen else under(element, Step.ITEM)


class Carried(Spread):
    """Everything that carries one kind of value through data, at any version."""

    def __init__(
        self,
        behind: Slice,
        made: Made,
        given: Callable[[Read], Places | None] = lambda read: None,
        control: bool = False,  # whether what a value decides counts as carrying it
    ):
        self.slice, self.settled_only, self.given = behind, False, given
        self.control = control
        self.noting = {i: NotingFlow(behind, i, made, control) for i in behind.program.blocks}
        self.spread()

    def flow(self, block_id: str) -> NotingFlow:
        return self.noting[block_id]

    def find_value(self, read: Read) -> Places:
        known = self.given(read)
        if known is not None:
            return known
        found: set = set()
        for object_id in read.objects:
            for source in self.slice.makers(object_id, read.limit):
                found |= self.state.get(source, NOWHERE)
            for source in self.slice.other_names(object_id, read.limit):
                found |= whole_if(self.state.get(source, NOWHERE))
        return frozenset(found)

    def passed(self, source: Source, index: int, part: Part, only: str | None) -> Places:
        found = super().passed(source, index, part, only)
        return found if self.control or part.kind is not InputKind.CONTROL else NOWHERE

    def of(self, block_id: str, node: ast.AST) -> Places:
        return self.noting[block_id].notes.get(node, NOWHERE)


class Screen:
    """Screens the window's code for uses of the stored category.

    `elsewhere` holds classifier calls whose categories are known not to apply here.
    """

    def __init__(
        self,
        behind: Slice,
        candidate_id: str,
        texts: frozenset[str],
        elsewhere: frozenset[ast.Call] = frozenset(),
    ):
        self.behind, self.candidate_id, self.texts = behind, candidate_id, texts
        self.elsewhere = elsewhere
        self.program, self.catalogue = behind.program, behind.program.catalogue
        self.known_texts: dict[tuple, Places | None] = {}
        self.classified = self.classified_objects()
        self.labels = Carried(behind, lambda *call: self.makes_own_label(*call) or None)
        self.judged = Carried(behind, lambda *call: self.makes_judgement(*call) or None)
        # What the classifier returns is its own judgement and no longer the text.
        self.source = Carried(
            behind, lambda *call: False if self.makes_label(*call) else None, self.text_places
        )
        self.chosen = Carried(
            behind, lambda *call: self.makes_own_label(*call) or None, control=True
        )
        definition = self.catalogue.definitions[candidate_id]
        self.categories = {words(item.text) for item in definition.returns if item.text}
        self.leaves = tuple(self.find_leaves())
        for leaf in self.leaves:
            for part in self.parts(leaf):
                for kind in (self.labels, self.judged, self.source, self.chosen):
                    kind.through(part)

    # Where the three kinds of value begin

    def targets(self, node: ast.Call, block_id: str) -> set:
        env = self.program.blocks[block_id].env
        return set(self.catalogue.targets(node.func, env) | self.catalogue.callbacks(node, env))

    def makes_label(self, node: ast.Call, block_id: str) -> bool:
        return any(self.is_label_maker(target) for target in self.targets(node, block_id))

    def makes_own_label(self, node: ast.Call, block_id: str) -> bool:
        return node not in self.elsewhere and self.makes_label(node, block_id)

    def is_label_maker(self, target: Target) -> bool:
        """The classifier, or another version of it whose results could still apply."""
        return target.kind is CallKind.DEFINITION and is_version_of(
            self.program, target.name, self.candidate_id
        )

    def makes_judgement(self, node: ast.Call, block_id: str) -> bool:
        """Any other category function, a helper, or code that cannot be read."""
        for target in self.targets(node, block_id):
            if target.kind is CallKind.HARNESS and target.name != "SHOW_VARS":
                return True
            if target.kind in UNKNOWN_CALLS:
                return True
            if target.kind is CallKind.DEFINITION and not self.is_label_maker(target):
                items = self.program.functions([target.name])
                calls = [call for item in items for call in self.program.body(item).calls]
                unread = {t.kind for call in calls for t in call.targets | call.callbacks}
                category = any(self.catalogue.definitions[i].returns_category for i in items)
                if category or unread & (UNKNOWN_CALLS | {CallKind.HARNESS}):
                    return True
        return False

    def classified_objects(self) -> set[str]:
        """Objects given directly to the classifier. They hold the classified text."""
        found: set[str] = set()
        for source in self.behind.lineage.sources:
            node = getattr(source.site.at.node, "value", None)
            for call in ast.walk(node) if isinstance(node, ast.expr) else ():
                if isinstance(call, ast.Call) and self.makes_label(call, source.block_id):
                    for name in (item.id for item in call.args if isinstance(item, ast.Name)):
                        found.update(self.behind.read(self.behind.point(source), name).objects)
        return found

    def text_places(self, read: Read) -> Places | None:
        """Where a value holds classified texts, or None when the value is not known."""
        if self.classified & set(read.objects):
            return WHOLE
        found = [self.texts_in(object_id, read.limit) for object_id in read.objects]
        return None if None in found or not found else NOWHERE.union(*found)

    def texts_in(self, object_id: str, limit: tuple[int, int]) -> Places | None:
        last = self.behind.last_change(object_id, limit)
        key = (object_id, last.order if last else None)
        if key not in self.known_texts:
            makers = self.behind.makers(object_id, limit)
            looped = any(not s.in_place and s.site.at.in_loop for s in makers)
            value = None if looped else self.value(object_id, limit)
            self.known_texts[key] = None if value is None else self.scan(value)
        return self.known_texts[key]

    def value(self, object_id: str, limit: tuple[int, int]) -> object | None:
        derived = self.behind.deriver.value(object_id, limit)
        return self.behind.lineage.observed(object_id, limit) if derived is None else derived

    def scan(self, value: object) -> Places:
        """Where stored category texts appear inside a recorded value."""
        if isinstance(value, str):
            return whole_if([()] if words(value) in self.texts else ())
        if isinstance(value, Mapping):
            items = list(value.items())[:SCANNED]
            entries = (under(self.scan(item), Step.ENTRY) for _, item in items)
            keys = (under(self.scan(key), Step.ITEM) for key, _ in items)
            return NOWHERE.union(*entries, *keys)
        if isinstance(value, (tuple, frozenset)):
            exact = isinstance(value, tuple) and len(value) <= SMALL
            items = enumerate(list(value)[:SCANNED])
            return NOWHERE.union(
                *(under(self.scan(item), i if exact else Step.ITEM) for i, item in items)
            )
        return NOWHERE

    # What there is to read

    def find_leaves(self) -> Iterator[Leaf]:
        """Each statement or header in the window, up to the capture."""
        for block in self.behind.ledger.block_facts:
            scope = self.program.blocks.get(block.id)
            if scope is None or block.id in self.behind.ledger.not_run:
                continue
            cut = None if block.has_result else block.reached
            last: dict[ast.stmt, Position] = {}
            for item in (*scope.sites, *scope.calls):
                if (cut is None or item.at.order < cut) and item.at.node is not None:
                    known = last.get(item.at.node)
                    if known is None or known.order < item.at.order:
                        last[item.at.node] = item.at
            yield from (Leaf(block, at) for at in last.values())
            seen = {*last, *(test.node for at in last.values() for test in at.conditions)}
            yield from self.other_statements(block, cut, seen)

    def other_statements(self, block: BlockFacts, cut: int | None, seen: set) -> Iterator[Leaf]:
        """Statements that bind and call nothing, such as `assert a == b` or `if a != b: break`.

        No recorded position names them, so they are read as they stand after their statement.
        """
        scope = self.program.blocks[block.id]
        for index, statement in enumerate(scope.tree.body):
            orders = [i.at.order for i in (*scope.sites, *scope.calls) if i.at.statement <= index]
            order = max(orders, default=0) + 1
            if cut is not None and order > cut:
                return
            for node in statements_of(statement):
                if node not in seen and getattr(node, "test", None) not in seen:
                    looped = statement is not node
                    path = (index,) if looped else ()
                    at = Position(order, index, 0, None, looped, False, path=path, node=node)
                    yield Leaf(block, at)

    def parts(self, leaf: Leaf) -> Iterator[Part]:
        """Every expression of one statement and of the conditions that decide it."""
        at, block = leaf.at, leaf.block
        point = Point(block, at.order, at.path, at.statement, at.in_loop)
        for node in self.expressions(leaf):
            yield self.behind.part(node, InputKind.DATA, point, whole_if)
        for test in at.conditions:
            place = Point(block, test.order, test.path, at.statement, at.in_loop)
            yield self.behind.part(test.node, InputKind.DATA, place, whole_if)

    @staticmethod
    def expressions(leaf: Leaf) -> list[ast.expr]:
        """The expressions of a statement, without the bodies below a header."""
        found = [n for n in ast.iter_child_nodes(leaf.at.node) if isinstance(n, ast.expr)]
        return [node for node in found if not isinstance(getattr(node, "ctx", None), ast.Store)] + [
            node
            for node in found
            if isinstance(node, (ast.Subscript, ast.Attribute)) and isinstance(node.ctx, ast.Store)
        ]

    # Where a stored category meets something else

    def places(self) -> list[Place]:
        """Every such use, in block and source order."""
        found: dict[tuple, Place] = {}
        for leaf in self.leaves:
            for kind, node in self.meetings(leaf):
                place = Place(kind, leaf.block.id, leaf.at.statement, leaf.at.order, node)
                found.setdefault((leaf.block.id, node, kind), place)
        return sorted(found.values(), key=lambda p: (self.ordinal(p.block_id), p.order))

    def ordinal(self, block_id: str) -> int:
        return self.behind.lineage.facts[block_id].ordinal

    def meetings(self, leaf: Leaf) -> Iterator[tuple[Meeting, ast.AST]]:
        """Every way one statement uses a stored category."""
        nodes = [*self.expressions(leaf), *(test.node for test in leaf.at.conditions)]
        for node in nodes:
            for child, local in within(node, {}):
                if isinstance(child, ast.Compare):
                    yield from self.compared(leaf, child, local)
                elif isinstance(child, ast.Call):
                    yield from self.called(leaf, child)
                    yield from self.matched(leaf, child, [*receiver(child), *child.args])
                elif isinstance(child, ast.BinOp) and isinstance(child.op, SET_OPERATORS):
                    yield from self.matched(leaf, child, [child.left, child.right])
        yield from self.tested_with_text(leaf, nodes)

    def compared(
        self, leaf: Leaf, node: ast.Compare, local: Mapping[str, object]
    ) -> Iterator[tuple[Meeting, ast.AST]]:
        """Classify a comparison that involves a stored category."""
        block_id, sides = leaf.block.id, [node.left, *node.comparators]
        for left, op, right in zip(sides, node.ops, sides[1:], strict=False):
            carried = [bool(self.labels.of(block_id, side)) for side in (left, right)]
            if self.tells_the_category(leaf, left, right, local) or self.tells_the_category(
                leaf, right, left, local
            ):
                yield Meeting.THROUGH_THE_SELECTION, node
                continue
            if not any(carried):
                continue
            second = [
                bool(self.judged.of(block_id, side) or self.source.of(block_id, side))
                for side in (left, right)
            ]
            if all(carried):
                mixed = any(second)
                same = Meeting.WITH_OTHER_STORED_CATEGORIES
                yield (Meeting.WITH_A_JUDGEMENT if mixed else same), node
                continue
            label, other = (left, right) if carried[0] else (right, left)
            if second[1 if carried[0] else 0]:
                yield Meeting.WITH_A_JUDGEMENT, node
            elif self.for_one_record(leaf, op, label, other, local):
                yield Meeting.WITH_A_VALUE_FOR_THE_RECORD, node
            else:
                yield Meeting.WITH_A_FIXED_VALUE, node

    def tells_the_category(
        self, leaf: Leaf, judged: ast.expr, name: ast.expr, local: Mapping[str, object]
    ) -> bool:
        """`again(t) != "mineral"` for records chosen as minerals compares with their category."""
        block_id = leaf.block.id
        text = name.value if isinstance(name, ast.Constant) else None
        if not isinstance(text, str) or words(text) not in self.categories:
            return False
        tests = [test.node for test in leaf.at.conditions]
        # The filters of the comprehension around it choose records too.
        around = {binder for binder in local.values() if isinstance(binder, ast.comprehension)}
        tests += [test for generator in around for test in generator.ifs]
        chosen = bool(self.chosen.of(block_id, judged)) or any(
            self.carries(self.chosen, block_id, test) for test in tests
        )
        return chosen and self.carries(self.judged, block_id, judged)

    def matched(
        self, leaf: Leaf, node: ast.expr, operands: list[ast.expr]
    ) -> Iterator[tuple[Meeting, ast.AST]]:
        """A set operation or a method that can compare a category with a judgement or text."""
        if isinstance(node, ast.Call) and getattr(node.func, "attr", None) not in COMPARING:
            return
        block_id = leaf.block.id
        for label in operands:
            others = [item for item in operands if item is not label]
            if self.labels.of(block_id, label) and any(
                self.judged.of(block_id, item) or self.source.of(block_id, item) for item in others
            ):
                yield Meeting.WITH_A_JUDGEMENT, node
                return

    def for_one_record(
        self,
        leaf: Leaf,
        op: ast.cmpop,
        label: ast.expr,
        other: ast.expr,
        local: Mapping[str, object],
    ) -> bool:
        """Whether a value belongs to the record whose category is read, and to no other."""
        loops = self.loops_behind(leaf, label, local)
        if loops & self.loops_behind(leaf, other, local):
            return True
        text = isinstance(other, ast.Constant) and isinstance(other.value, str)
        exact = () in self.labels.of(leaf.block.id, label)
        return not loops and exact and text and isinstance(op, EQUALITY)

    def loops_behind(
        self, leaf: Leaf, node: ast.expr, local: Mapping[str, object], depth: int = 0
    ) -> set[object]:
        """The loops and comprehensions that give the names of an expression their values."""
        found: set[object] = set()
        for name in free_names(node):
            if name in local:
                found.add(local[name])
                continue
            for source in self.behind.lineage.sources:
                at = source.site.at
                if (source.block_id, at.statement, source.site.name) != (
                    leaf.block.id,
                    leaf.at.statement,
                    name,
                ):
                    continue
                if source.site.kind is SiteKind.FOR_TARGET:
                    found.add(at.path)
                elif at.in_loop and depth < SMALL and isinstance(at.node, ast.Assign):
                    found |= self.loops_behind(leaf, at.node.value, {}, depth + 1)
        return found

    def called(self, leaf: Leaf, node: ast.Call) -> Iterator[tuple[Meeting, ast.AST]]:
        block_id = leaf.block.id
        given = [node.func, *node.args, *(item.value for item in node.keywords)]
        targets = self.targets(node, block_id)
        written = {t.name for t in targets if t.kind is CallKind.DEFINITION}
        reads = [
            Part(None, (name,), InputKind.GLOBAL, part.point, whole_if, inside)
            for part in [next(self.parts(leaf))]
            for inside, name in sorted(self.program.global_reads(written))
        ]
        if not any(self.labels.of(block_id, item) for item in given) and not any(
            self.labels.through(part) for part in reads
        ):
            return
        kinds = {target.kind for target in targets}
        if kinds & UNKNOWN_CALLS:
            yield Meeting.GIVEN_TO_UNKNOWN_CODE, node
        if any(t.kind is CallKind.HARNESS and t.name != "SHOW_VARS" for t in targets):
            yield Meeting.GIVEN_TO_A_HELPER, node
        with_text = any(self.source.of(block_id, item) for item in given) or any(
            self.source.through(part) for part in reads
        )
        if any(self.could_compare(name, with_text) for name in written - {self.candidate_id}):
            yield Meeting.INSIDE_A_FUNCTION, node

    def could_compare(self, definition_id: str, with_text: bool) -> bool:
        """Whether a function has a test on two things that both vary, or tests text and label."""
        for item in self.program.functions([definition_id]):
            tests = [n for n in ast.walk(self.catalogue.nodes[item]) if isinstance(n, ast.Compare)]
            if tests and with_text:
                return True
            for test in tests:
                sides = [test.left, *test.comparators]
                if any(
                    not is_constant(a) and not is_constant(b)
                    for a, b in zip(sides, sides[1:], strict=False)
                ):
                    return True
        return False

    # A category and a predicate on the text that decide together

    def tested_with_text(
        self, leaf: Leaf, nodes: Iterable[ast.expr]
    ) -> Iterator[tuple[Meeting, ast.AST]]:
        """A category tested together with a test of the source text."""
        block_id = leaf.block.id
        conditions = [test.node for test in leaf.at.conditions]
        for node in nodes:
            for child in ast.walk(node):
                if isinstance(child, ast.IfExp):
                    conditions.append(child.test)
                elif isinstance(child, ast.comprehension):
                    conditions += child.ifs
                elif isinstance(child, ast.BoolOp):
                    conditions.append(child)
        atoms = [atom for condition in conditions for atom in single_tests(condition)]
        on_label = [atom for atom in atoms if self.carries(self.labels, block_id, atom)]
        on_text = [
            atom
            for atom in atoms
            if atom not in on_label
            and self.carries(self.source, block_id, atom)
            and any(
                isinstance(n, ast.Constant) and isinstance(n.value, str) for n in ast.walk(atom)
            )
        ]
        if on_label and on_text:
            reused = all(self.is_original(block_id, atom) for atom in on_text)
            kind = (
                Meeting.WITH_THE_ORIGINAL_PREDICATE if reused else Meeting.WITH_A_TEST_OF_THE_TEXT
            )
            yield kind, on_text[0]

    @staticmethod
    def carries(kind: Carried, block_id: str, atom: ast.expr) -> bool:
        return any(kind.of(block_id, child) for child in ast.walk(atom))

    def is_original(self, block_id: str, atom: ast.expr) -> bool:
        """Whether an inline test asks what the original classifier already asked."""
        reader = TestReader(self.program, self.candidate_id)
        reader.env = self.program.blocks[block_id].env
        original = tests_of(self.program, self.candidate_id).predicates
        named = {
            child.id
            for child in ast.walk(atom)
            if isinstance(child, ast.Name) and self.source.of(block_id, child)
        }
        placed = dict.fromkeys(named, (ast.Name("<input>"),))
        return any(ast.dump(ordered(found)) in original for found in reader.atoms(atom, placed))


def within(
    node: ast.AST, local: Mapping[str, object]
) -> Iterator[tuple[ast.AST, Mapping[str, object]]]:
    """Every part of an expression, with the comprehension that binds each inner name."""
    yield node, local
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        local = dict(local)
        for generator in node.generators:
            yield from within(generator.iter, local)
            for child in ast.walk(generator.target):
                if isinstance(child, ast.Name):
                    local[child.id] = generator
            for test in generator.ifs:
                yield from within(test, local)
        parts = [c for c in ast.iter_child_nodes(node) if not isinstance(c, ast.comprehension)]
    else:
        if isinstance(node, ast.Lambda):
            names = [child.arg for child in ast.walk(node.args) if isinstance(child, ast.arg)]
            local = {**local, **dict.fromkeys(names, node)}
        parts = list(ast.iter_child_nodes(node))
    for part in parts:
        yield from within(part, local)


def any_position(places: Places) -> Places:
    """Places of a value once a slice has moved its items."""
    return frozenset(
        (Step.ITEM, *place[1:]) if place and isinstance(place[0], int) else place
        for place in places
    )


def receiver(node: ast.Call) -> list[ast.expr]:
    return [node.func.value] if isinstance(node.func, ast.Attribute) else []


def statements_of(node: ast.stmt) -> Iterator[ast.stmt]:
    """A statement and those inside it, but not the bodies of functions and classes."""
    yield node
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return
    waiting = list(ast.iter_child_nodes(node))
    while waiting:
        child = waiting.pop(0)
        if isinstance(child, ast.stmt):
            yield from statements_of(child)
        elif not isinstance(child, ast.expr):
            waiting += ast.iter_child_nodes(child)


def single_tests(node: ast.expr) -> list[ast.expr]:
    if isinstance(node, ast.BoolOp):
        return [test for part in node.values for test in single_tests(part)]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return single_tests(node.operand)
    return [node]
