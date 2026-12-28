"""Exposure for Question A: how many members behind the answer used fallback records.
Step 4b, P0 §3 and v3.3 §6.1 step 4. One pattern is supported: a filtered list whose
members are then paired, found by code structure, never by names. Else there is no unit.
"""

import ast
from collections.abc import Hashable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from .alignment import part_of
from .bindings import Container, Operation, SiteKind
from .evaluator import PLAIN, LoopRun
from .models import Threshold

if TYPE_CHECKING:
    from .dependence import Point, Read, Spread
    from .lineage import Source

# Reported with F and U, so the numbers keep their meaning.
UNIT = "distinct members of the filtered list that enters pair construction"
KNOWN_LIMIT = "members that the filter excluded earlier are not counted"
# Copies that keep every distinct member.
KEEP_MEMBERS = {
    f"builtins.{name}" for name in ("frozenset", "list", "reversed", "set", "sorted", "tuple")
}
GROUPINGS = {Container.GROUPED_LISTS, Container.GROUPED_SETS}
Decisions = dict[Hashable, set[int]]  # member -> attributed items whose category was read


@dataclass(frozen=True)
class Exposure:
    """F of U distinct members. A count that is not established is None, never zero."""

    exposed: int | None  # F
    members: int | None  # U
    unit: str | None
    cutoff: Threshold
    unknown: str | None = None  # why a count is missing
    known_limit: str = KNOWN_LIMIT


class NoUnit(Exception):
    """The code does not follow the supported pattern, so no unit is defined."""


class NotEstablished(Exception):
    """The unit is defined, but the evidence does not settle a count."""


def measure(
    spread: "Spread",
    statements: Iterable["Source"],
    possible: Iterable["Source"],
    fallback: tuple[int, ...] | None,
) -> Exposure:
    """F of U for the path found. Raise NoUnit when the pattern does not fit."""
    return Measure(spread).result(set(statements), set(possible), fallback)


class Measure:
    """Finds the paired list and which records decided each member."""

    def __init__(self, spread: "Spread"):
        self.spread, self.slice = spread, spread.slice
        self.catalogue = self.slice.program.catalogue
        self.cutoff = self.slice.ledger.policy.exposure_threshold
        self.groupings: dict[tuple, Decisions] = {}
        self.decisions: dict[tuple, Decisions] = {}

    def result(
        self, statements: set["Source"], possible: set["Source"], fallback: tuple[int, ...] | None
    ) -> Exposure:
        found = {source: self.paired(source) for source in statements | possible}
        pairs = {source: read for source, read in found.items() if read is not None}
        if len(pairs) != 1 or not pairs.keys() <= statements:
            raise NoUnit("no single pair construction leads to the answer")
        (read,) = pairs.values()
        if not self.spread.value(read):
            raise NoUnit("the result does not decide which members are paired")
        members = None
        try:
            members = {self.member(value) for value in self.items(read)}
            decided = self.decided(read)
            if not any(decided.values()) and members:
                raise NoUnit("the result does not decide which members are paired")
            if not members <= decided.keys():
                raise NotEstablished("a paired member has no recorded decision")
        except NotEstablished as error:
            count = None if members is None else len(members)
            return Exposure(None, count, UNIT, self.cutoff, str(error))
        if fallback is None:
            reason = "the attributed items are not established"
            return Exposure(None, len(members), UNIT, self.cutoff, reason)
        # Each member counts once, however many fallback records it had.
        exposed = [member for member in members if decided[member] & set(fallback)]
        return Exposure(len(exposed), len(members), UNIT, self.cutoff)

    # Pair construction

    def paired(self, source: "Source") -> "Read | None":
        """The list whose members one statement pairs, or None when it is no pairing."""
        site, loops = source.site, self.slice.loops(source)
        value = site.at.node.value if isinstance(site.at.node, ast.Expr) else None
        if site.operation is not Operation.LIST_APPEND or not isinstance(value, ast.Call):
            return None
        pair = value.args[0]
        if len(loops) != 2 or not isinstance(pair, ast.Tuple) or len(pair.elts) != 2:
            return None
        lists = [self.gone_through(loop, loops[:index]) for index, loop in enumerate(loops)]
        if None in lists or lists[0].objects != lists[1].objects:
            return None
        used = [self.taken_from(part, source, lists[0]) for part in pair.elts]
        return lists[0] if set(used) == set(loops) else None

    def gone_through(self, loop: "Source", outer: list["Source"]) -> "Read | None":
        """The list a loop covers: `x`, `range(len(x))`, or the rest after an outer position."""
        node = loop.site.at.node.iter
        if isinstance(node, ast.Call) and self.callee(node, loop) == "builtins.range":
            *start, end = node.args or [None]
            starts = {n.id for part in start for n in ast.walk(part) if isinstance(n, ast.Name)}
            from_zero = [getattr(part, "value", None) for part in start] == [0]
            after_outer = bool(outer) and starts == {item.site.name for item in outer}
            if len(start) > 1 or (start and not from_zero and not after_outer):
                return None
            counted = isinstance(end, ast.Call) and self.callee(end, loop) == "builtins.len"
            node = end.args[0] if counted and len(end.args) == 1 else None
        if not isinstance(node, ast.Name):
            return None
        read = self.slice.read(self.slice.header(loop), node.id)
        return read if read.settled else None

    def taken_from(self, node: ast.expr, source: "Source", members: "Read") -> "Source | None":
        """The loop that picks one side of the pair, as `x[i]` or as the member itself."""
        name = node
        if isinstance(node, ast.Subscript):
            if not isinstance(node.value, ast.Name) or not isinstance(node.slice, ast.Name):
                return None
            base = self.slice.read(self.slice.point(source), node.value.id)
            if base.objects != members.objects:
                return None
            name = node.slice
        if not isinstance(name, ast.Name):
            return None
        target = self.binder(name.id, self.slice.point(source))
        if target is None or target.site.kind is not SiteKind.FOR_TARGET or target.site.index:
            return None
        whole = isinstance(target.site.at.node.iter, ast.Name)
        return target if whole is not isinstance(node, ast.Subscript) else None

    # Who decided each member

    def decided(self, read: "Read") -> Decisions:
        """For each value a list or grouping offered, the items whose category decided on it."""
        key = (read.objects, read.limit)
        if key not in self.decisions:
            self.decisions[key] = self.decide(read) if self.spread.value(read) else {}
        return self.decisions[key]

    def decide(self, read: "Read") -> Decisions:
        """Which records decided each member: a filtered list or a grouping."""
        makers = self.slice.makers(read.objects[0], read.limit)
        created = [source for source in makers if not source.in_place]
        stores = [source for source in makers if source.in_place]
        if len(created) != 1 or created[0].site.kind is not SiteKind.ASSIGN:
            raise NoUnit("the membership is not built by one supported statement")
        if not stores:
            return self.decided(self.unwrapped(created[0]))
        if stores[0].site.operation is not Operation.LIST_APPEND:
            return self.grouped(read, contents=False)
        if len(stores) != 1 or not created[0].site.empty:
            raise NoUnit("the membership is not decided by one filter")
        return self.filtered(stores[0])

    def unwrapped(self, source: "Source") -> "Read":
        """The list behind copies that keep every distinct member, such as `sorted(set(x))`."""
        node = source.site.at.node.value
        while isinstance(node, ast.Call) and self.callee(node, source) in KEEP_MEMBERS:
            if len(node.args) != 1 or node.keywords:
                break
            node = node.args[0]
        if not isinstance(node, ast.Name):
            raise NoUnit("the membership is not decided by one filter")
        return self.settled(self.slice.read(self.slice.point(source), node.id))

    def filtered(self, store: "Source") -> Decisions:
        """A loop that offers one member at a time and keeps those that pass its conditions."""
        loop, run = self.single_loop(store)
        offered = self.settled(self.slice.read(self.slice.header(loop), loop.site.at.node.iter.id))
        place = self.place_in_item(store.site.at.node.value.args[0], self.slice.point(store), loop)
        from_result = self.spread.is_origin(offered)
        earlier = {} if from_result else self.decided(offered)
        if earlier and place:
            raise NoUnit("the filter does not keep the members it goes through")
        found: Decisions = {}
        for turn, value in enumerate(self.records(offered, run)):
            member = self.member(part_of(value, place))
            reads = Reads(self, loop, run, turn, from_result, member, place)
            items = found.setdefault(member, set())
            items |= earlier.get(member, set())
            for test in store.site.at.conditions:
                items |= reads.inside(test.node, self.test_point(store, test))
        return found

    def grouped(self, read: "Read", contents: bool) -> Decisions:
        """For each key, the items read to build its entry, or only to create the key."""
        key = (read.objects, read.limit, contents)
        if key not in self.groupings:
            self.groupings[key] = self.group(read, contents)
        return self.groupings[key]

    def group(self, read: "Read", contents: bool) -> Decisions:
        makers = self.slice.makers(read.objects[0], read.limit)
        if {s.site.container for s in makers if not s.in_place} - GROUPINGS:
            raise NoUnit("the result is not read through a supported grouping")
        found: Decisions = {}
        for store in makers:
            if not store.in_place or not self.spread.state.get(store):
                continue
            if store.site.operation not in (Operation.GROUP_ADD, Operation.GROUP_APPEND):
                raise NoUnit("the grouping is not supported")
            loop, run = self.single_loop(store)
            header = self.slice.header(loop)
            offered = self.settled(self.slice.read(header, loop.site.at.node.iter.id))
            if not self.spread.is_origin(offered):
                raise NoUnit("the grouping does not go through the attributed result")
            call, point = store.site.at.node.value, self.slice.point(store)
            place = self.place_in_item(call.func.value.slice, point, loop)
            for turn, value in enumerate(self.records(offered, run)):
                member = self.member(part_of(value, place))
                reads = Reads(self, loop, run, turn, True, member, place)
                items = found.setdefault(member, set())
                if contents:
                    items |= reads.inside(call.args[0], point)
                for test in store.site.at.conditions:
                    items |= reads.inside(test.node, self.test_point(store, test))
        return found

    # Shared parts

    def callee(self, node: ast.Call, source: "Source") -> str | None:
        return self.slice.flows[source.block_id].callee(node)

    def settled(self, read: "Read") -> "Read":
        """A read that exposure may rely on."""
        if not read.settled:
            raise NotEstablished("a value behind the membership is not settled")
        return read

    def test_point(self, store: "Source", test: Any) -> "Point":
        return replace(self.slice.point(store), order=test.order, path=test.path)

    def single_loop(self, store: "Source") -> tuple["Source", LoopRun]:
        """The only loop around a store, with what Step 4a found for each of its records."""
        loops, at = self.slice.loops(store), store.site.at
        plain = len(loops) == 1 and isinstance(loops[0].site.at.node.iter, ast.Name)
        path = self.slice.deriver.paths.get((store.block_id, at.statement))
        if not plain:
            raise NoUnit("the loop does not go through one list or grouping")
        if path is None or path.loop is None:
            raise NotEstablished("the conditions of a loop could not be evaluated")
        if at.skip is not None and any(
            self.spread.value(self.slice.read(self.slice.point(store), name))
            for name in at.skip.reads
        ):
            raise NoUnit("an exception on the category could decide the membership")
        return loops[0], path.loop

    def items(self, read: "Read") -> tuple[Any, ...]:
        """What a loop over this version goes through. A recorded dictionary may lack keys."""
        derived = self.slice.deriver.value(read.objects[0], read.limit)
        value = derived
        if derived is None:
            value = self.slice.lineage.observed(read.objects[0], read.limit)
        if isinstance(value, tuple):
            return value
        if isinstance(derived, Mapping):
            return tuple(derived)
        raise NotEstablished("the members are not shown or derived")

    def records(self, read: "Read", run: LoopRun) -> tuple[Any, ...]:
        found = self.items(read)
        if len(found) != run.records:
            raise NotEstablished("the loop and its list have different lengths")
        return found

    def member(self, value: Any) -> Hashable:
        parts = value if isinstance(value, tuple) else (value,)
        if not all(isinstance(part, PLAIN) for part in parts):
            raise NotEstablished("a member has no visible value")
        return value

    def binder(self, name: str, point: "Point") -> "Source | None":
        """The one statement of the same iteration that binds a name."""
        read = self.slice.read(point, name)
        makers = [
            source
            for object_id in read.objects
            for source in self.slice.makers(object_id, read.limit)
            if source.site.name == name
            and source.block_id == point.block.id
            and source.site.at.statement == point.statement
        ]
        if len(makers) != 1 or len(read.objects) != 1:
            return None
        # A loop without records binds nothing, which is known and leaves the structure clear.
        clear = read.settled or self.slice.executed(makers[0]) is False
        return makers[0] if clear else None

    def place_in_item(
        self, node: ast.expr, point: "Point", loop: "Source"
    ) -> tuple[int | str, ...]:
        """Where in a record the loop finds a value, such as an unpacked name or `record[0]`."""
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
            return (*self.place_in_item(node.value, point, loop), node.slice.value)
        source = self.binder(node.id, point) if isinstance(node, ast.Name) else None
        if source is not None and source.site.at.node is loop.site.at.node:
            return source.site.index
        if source is not None and source.site.kind is SiteKind.ASSIGN:
            return self.place_in_item(source.site.at.node.value, self.slice.point(source), loop)
        raise NoUnit("the member is not a plain part of the record")


@dataclass(frozen=True)
class Reads:
    """Attributed items whose category one record's evaluation of a condition read."""

    measure: Measure
    loop: "Source"
    run: LoopRun
    turn: int  # position of the record
    from_result: bool  # the loop goes through the attributed items themselves
    member: Hashable
    place: tuple[int | str, ...]  # of the member inside the record

    def evaluated(self, node: ast.expr) -> bool:
        return self.turn in self.run.seen.get(node, ())

    def inside(
        self, node: ast.AST, point: "Point", local: frozenset[str] = frozenset()
    ) -> set[int]:
        measure = self.measure
        match node:
            case ast.Name() if node.id not in local:
                return self.name(node, point) if self.evaluated(node) else set()
            case ast.Subscript(value=ast.Name(id=name)) if self.carries(name, point, local):
                if not self.evaluated(node):
                    return set()
                source = measure.binder(name, point)
                if source is None or source.site.at.node is not self.loop.site.at.node:
                    return self.entry(name, node.slice, point)
                places = measure.slice.flows[point.block.id].places(node, self.lookup(point))
                return {self.turn} if places else set()
            case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="get")) if (
                node.args and self.carries(name, point, local)
            ):
                if not self.evaluated(node):
                    return set()
                found = [self.inside(part, point, local) for part in node.args[1:]]
                return self.entry(name, node.args[0], point).union(*found)
            case ast.Compare(ops=[ast.In() | ast.NotIn()], comparators=[ast.Name(id=name)]) if (
                self.carries(name, point, local)
            ):
                if not self.evaluated(node):
                    return set()
                if measure.binder(name, point) is not None:  # a value of this iteration
                    left = self.inside(node.left, point, local)
                    return left | self.inside(node.comparators[0], point, local)
                read = measure.settled(measure.slice.read(point, name))
                self.check_key(node.left, point)
                return set(measure.decided(read).get(self.member, set()))
            case ast.ListComp() | ast.GeneratorExp():
                stored = {
                    child.id
                    for generator in node.generators
                    for child in ast.walk(generator.target)
                    if isinstance(child, ast.Name)
                }
                local |= stored
        called = measure.slice.program.global_reads(self.definitions(node, point))
        if any(measure.spread.value(measure.slice.read(point, n, b)) for b, n in called):
            raise NoUnit("a function reads the result as a whole")
        parts = [self.inside(child, point, local) for child in ast.iter_child_nodes(node)]
        return set().union(*parts)

    def definitions(self, node: ast.AST, point: "Point") -> list[str]:
        if not isinstance(node, ast.Call):
            return []
        catalogue = self.measure.catalogue
        env = self.measure.slice.program.blocks[point.block.id].env
        targets = catalogue.targets(node.func, env)
        return [target.name for target in targets if target.name in catalogue.definitions]

    def lookup(self, point: "Point"):
        behind = self.measure.slice

        def places(name: str):
            known = behind.is_data(point.block.id, name)
            return self.measure.spread.value(behind.read(point, name)) if known else frozenset()

        return places

    def carries(self, name: str, point: "Point", local: frozenset[str]) -> bool:
        return name not in local and bool(self.lookup(point)(name))

    def name(self, node: ast.Name, point: "Point") -> set[int]:
        """A plain name: a field of the record, or a value worked out in this iteration."""
        if not self.lookup(point)(node.id):
            return set()
        source = self.measure.binder(node.id, point)
        if source is not None and source.site.at.node is self.loop.site.at.node:
            return {self.turn} if self.from_result else set()
        if source is not None and source.site.kind is SiteKind.ASSIGN:
            return self.inside(source.site.at.node.value, self.measure.slice.point(source))
        raise NoUnit("a condition reads the result as a whole")

    def entry(self, name: str, key: ast.expr, point: "Point") -> set[int]:
        """The items grouped under this member."""
        read = self.measure.settled(self.measure.slice.read(point, name))
        self.check_key(key, point)
        return set(self.measure.grouped(read, contents=True).get(self.member, set()))

    def check_key(self, key: ast.expr, point: "Point") -> None:
        """Only an entry under the member itself can be counted for that member."""
        if self.measure.place_in_item(key, point, self.loop) != self.place:
            raise NoUnit("a condition reads the entry of another member")
