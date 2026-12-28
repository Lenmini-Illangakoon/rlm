"""Question A: does the submitted answer depend on an attributed result? (Step 4b)
P0 §3, v3.3 §6.1. A category is followed through data and conditions to the content.
Every edge needs one settled version and a shown execution. Equal values, possible
reuse and fallback counts never create an edge.
"""

import ast
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import cached_property, partial

from .bindings import Operation, Position, Site, SiteKind
from .candidates import (
    AttributionReason,
    AttributionStatus,
    CandidateSet,
    Extraction,
    ResultRow,
)
from .derivation import SUBMISSION, Comparison, Deriver
from .exposure import Exposure, NoUnit, measure
from .flow import NOWHERE, WHOLE, Flow, Places, Step, elements, under, whole_if
from .flow import item as item_places
from .ledger import ProposalPrefix
from .lineage import InputKind, Lineage, Source, supplied
from .models import RelevanceState, ResultVersion, Threshold
from .names import OPAQUE, VALUE, CallKind, free_names
from .reuse import is_typed
from .versions import Binding, BlockFacts, ChangeReason, Version, resolve_binding

# Changes that add a value under a key of a grouping.
GROUPINGS = (Operation.GROUP_ADD, Operation.GROUP_APPEND)
# What the ledger alone could not read. An evaluated statement settles it.
SETTLED_BY_EVALUATION = {
    ChangeReason.HELPER_UNRESOLVED,
    ChangeReason.UNRESOLVED_CALL,
    ChangeReason.UNSUPPORTED_OPERATION,
}


class PathStatus(StrEnum):
    """Whether a dependency path reaches the submitted content."""

    SUPPORTED = "SUPPORTED"  # An evidenced path reaches the content.
    ABSENT = "ABSENT"  # Shown by a complete search.
    UNRESOLVED = "UNRESOLVED"  # A path can be neither shown nor excluded.


class RelevanceReason(StrEnum):
    """Why Question A has its state."""

    # No row to assess
    EMPTY_CANDIDATE_SET = "EMPTY_CANDIDATE_SET"  # A complete search found no candidate.
    SEARCH_INCOMPLETE = "SEARCH_INCOMPLETE"  # A classifier could be hidden (P0 §2.2).
    NO_CURRENT_RESULT = "NO_CURRENT_RESULT"  # Every result was settled and set aside.
    # The path
    VERSION_NOT_EVIDENCED = "VERSION_NOT_EVIDENCED"  # The row has no evidenced version.
    SUBMISSION_UNRESOLVED = "SUBMISSION_UNRESOLVED"  # The content write is not settled.
    DEFINITION_UNRESOLVED = "DEFINITION_UNRESOLVED"  # What a statement read is not settled.
    SHOWN_BEFORE_TYPED_ANSWER = "SHOWN_BEFORE_TYPED_ANSWER"  # A copy is not excluded (P0 §2.6).
    # The exposure
    NO_COMPARABLE_UNIT = "NO_COMPARABLE_UNIT"  # Path only, no unit (v3.3 §6.1 step 5).
    ATTRIBUTION_UNRESOLVED = "ATTRIBUTION_UNRESOLVED"  # Fallback records are not established.
    EXPOSURE_UNRESOLVED = "EXPOSURE_UNRESOLVED"  # The counts cannot be settled.
    NO_MEMBERS = "NO_MEMBERS"  # U is 0.


class Basis(StrEnum):
    """What supports the version that an edge reads. The link itself is the settled binding."""

    OBSERVED = "OBSERVED"  # a snapshot shows this version
    DERIVED_AGREES = "DERIVED_AGREES"  # a Step 4a derivation that a snapshot confirms
    EXECUTED_PATH = "EXECUTED_PATH"  # no snapshot shows it, but its execution is unambiguous


@dataclass(frozen=True)
class Edge:
    """One statement that read one version of a value carrying the category."""

    kind: InputKind
    operation: str  # of the reading statement
    producer: ResultVersion
    consumer: ResultVersion | None  # version of the object it affected
    producer_event: str
    consumer_event: str
    position: tuple[int, int]  # of the reading statement: (block, source position)
    basis: Basis
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class RelevanceRow:
    """Question A for one result version. `YES` shows possible relevance, never an error."""

    candidate_id: str
    version: ResultVersion | None
    state: RelevanceState
    path: PathStatus
    edges: tuple[Edge, ...]
    exposure: Exposure
    reasons: tuple[RelevanceReason, ...]
    doubts: tuple[str, ...]  # unsettled facts behind the reasons
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class Relevance:
    """Question A for one proposal."""

    proposal_id: str
    rows: tuple[RelevanceRow, ...]
    state: RelevanceState | None  # NOT_EVALUATED when there is no row, otherwise per row
    reason: RelevanceReason | None


@dataclass(frozen=True)
class Point:
    """Where a name is read."""

    block: BlockFacts
    order: int
    path: tuple[int, ...]
    statement: int
    in_loop: bool


@dataclass(frozen=True)
class Read:
    """What a name stood for at one point."""

    name: str
    objects: tuple[str, ...]
    limit: tuple[int, int]
    doubts: tuple[str, ...]
    not_taken: tuple[Source, ...]  # bindings that a condition prevented

    @property
    def settled(self) -> bool:
        return len(self.objects) == 1 and not self.doubts


@dataclass(frozen=True)
class Input:
    """One name read by one part of a statement."""

    kind: InputKind
    read: Read
    part: int  # position of the part among those of the statement


@dataclass(frozen=True)
class Part:
    """An expression that a statement reads, and what its result decides."""

    node: ast.expr | None
    names: tuple[str, ...]
    kind: InputKind
    point: Point
    place: Callable[[Places], Places]
    inside: str | None = None  # defining block, when a called function reads a global


@dataclass(frozen=True)
class Stored:
    """The value a supported statement stores, and where it lands."""

    value: ast.expr
    key: ast.expr | None  # of a grouping
    place: Callable[[Places], Places]


class Slice:
    """Every reading behind the submitted content, for one frozen proposal prefix."""

    def __init__(self, prefix: ProposalPrefix, deriver: Deriver):
        self.prefix, self.ledger, self.deriver = prefix, prefix.ledger, deriver
        self.lineage = Lineage(prefix.ledger)
        self.program = prefix.ledger.program
        self.by_order = {source.order: source for source in self.lineage.sources}
        self.statements = {
            (block_id, item.at.order): item.at.statement
            for block_id, scope in self.program.blocks.items()
            for item in (*scope.sites, *scope.calls)
        }
        self.flows = {
            block_id: Flow(self.program.catalogue, scope)
            for block_id, scope in self.program.blocks.items()
        }
        self.known_reads: dict[tuple, Read] = {}
        self.known_parts: dict[Source, tuple[Part, ...]] = {}

    @cached_property
    def submission(self) -> Source | None:
        """The last content write that ran before the capture."""
        end = (self.lineage.facts[self.prefix.block_id].ordinal + 1, 0)
        writes = [
            source
            for source in self.lineage.by_object.get(SUBMISSION, ())
            if source.order < end and source.site.key != "ready"
        ]
        last = max(writes, key=lambda source: source.order, default=None)
        if last is None or not self.executed(last) or not self.deriver.agrees(SUBMISSION):
            return None
        unread = last.site.unsupported or last.site.opaque
        doubted = unread or any(change.order == last.order for change in self.ledger.changes)
        return None if doubted and not self.evaluated(last.block_id, last.order[1]) else last

    # Execution

    def evaluated(self, block_id: str, order: int) -> bool:
        """Whether Step 4a evaluated the statement, so each of its conditions is decided."""
        return (block_id, self.statements.get((block_id, order), -1)) in self.deriver.paths

    def executed(self, source: Source) -> bool | None:
        """Whether a statement ran, or None when neither evidence nor derivation tells."""
        key = (source.block_id, source.site.at.statement)
        if key in self.deriver.paths:
            return source.site.at.node in self.deriver.paths[key].ran
        if source.version is not None:
            return True
        return False if source.skipped is not None else None

    # Reaching definitions

    def point(self, source: Source) -> Point:
        at = source.site.at
        return Point(source.block, at.order, at.path, at.statement, at.in_loop)

    def header(self, target: Source) -> Point:
        """Where a loop reads what it goes through, before its own target is bound."""
        at = target.site.at
        nested = len(self.loops(target)) > 1
        return Point(target.block, at.order, at.path[:-1], at.statement, nested)

    def loops(self, source: Source) -> list[Source]:
        """One target of each loop around a statement, outermost first."""
        found: dict[tuple[int, ...], Source] = {}
        path = source.site.at.path
        for other in self.lineage.sources:
            at = other.site.at
            if (
                other.site.kind is SiteKind.FOR_TARGET
                and (other.block_id, at.statement) == (source.block_id, source.site.at.statement)
                and path[: len(at.path)] == at.path
            ):
                found.setdefault(at.path, other)
        return [found[key] for key in sorted(found, key=len)]

    def is_data(self, block_id: str, name: str) -> bool:
        scope = self.program.blocks[block_id]
        return self.program.catalogue.lookup(name, scope.env) <= VALUE | OPAQUE

    def read(self, point: Point, name: str, inside: str | None = None) -> Read:
        """What a name stood for at a point, kept for reuse."""
        key = (point.block.id, point.order, point.path, name, inside)
        if key not in self.known_reads:
            local = None if inside not in (None, point.block.id) else self.same_loop(point, name)
            self.known_reads[key] = local or self.earlier(point, name, inside or point.block.id)
        return self.known_reads[key]

    def same_loop(self, point: Point, name: str) -> Read | None:
        """A binding that every iteration makes before this point hides all older ones."""
        if not point.in_loop:
            return None
        binders = [
            source
            for source in self.lineage.sources
            if source.block_id == point.block.id
            and source.site.name == name
            and source.site.at.statement == point.statement
            and source.site.at.in_loop
            and not source.in_place
            and source.site.at.order < point.order
        ]
        certain = [s for s in binders if point.path[: len(s.site.at.path)] == s.site.at.path]
        if not certain:
            return None
        last = certain[-1]
        between = [s for s in binders if s.order > last.order]
        possible = [s for s in between if self.executed(s) is not False]
        new = all(i.rpartition("#")[0] == name for i in last.object_ids)
        end = point.order if new else self.end_of(point)  # an older object may still change
        objects = tuple(dict.fromkeys(i for s in (last, *possible) for i in s.object_ids))
        return self.make_read(
            name,
            objects,
            (point.block.ordinal, end),
            {ChangeReason.EXECUTION_UNKNOWN} if possible else set(),
            tuple(s for s in between if s not in possible),
        )

    def end_of(self, point: Point) -> int:
        return self.lineage.ends[(point.block.id, point.statement)] + 1

    def earlier(self, point: Point, name: str, inside: str) -> Read:
        """What earlier statements left, or one iteration of the same loop left to the next."""
        ends = [point.order, self.end_of(point)] if point.in_loop else [point.order]
        found = [
            self.lineage.read_at(point.block, name, inside, end, InputKind.DATA) for end in ends
        ]
        objects = tuple(dict.fromkeys(i for reading in found for i in reading.object_ids))
        reasons = {reason for reading in found for reason in reading.reasons}
        doubts = reasons & {ChangeReason.UNSUPPORTED_BINDING}
        kept, not_taken = self.last_binding(point, name, objects, found[-1].limit)
        return self.make_read(name, kept, found[-1].limit, doubts, not_taken)

    def last_binding(
        self, point: Point, name: str, objects: tuple[str, ...], limit: tuple[int, int]
    ) -> tuple[tuple[str, ...], tuple[Source, ...]]:
        """Decide between several objects when it is known which of the bindings ran."""
        if len(objects) < 2:
            return objects, ()
        binders = [
            source
            for source in self.lineage.sources
            if source.site.name == name
            and not source.in_place
            and source.order < limit
            and set(source.object_ids) & set(objects)
        ]
        not_taken = tuple(source for source in binders if self.executed(source) is False)
        possible = [source for source in binders if source not in not_taken]
        last = max(possible, key=lambda source: source.order, default=None)
        if last is None or not self.executed(last):
            return objects, not_taken
        place = (last.block_id, last.site.at.statement)
        same = [s for s in possible if (s.block_id, s.site.at.statement) == place]
        if place == (point.block.id, point.statement) or (last.site.at.in_loop and len(same) > 1):
            return objects, not_taken  # the iterations differ
        return last.object_ids, not_taken

    def make_read(
        self,
        name: str,
        objects: tuple[str, ...],
        limit: tuple[int, int],
        doubts: Iterable[str],
        not_taken: tuple[Source, ...],
    ) -> Read:
        """Describe one reading; several or no objects leave it in doubt."""
        found = {str(item) for item in doubts}
        for object_id in objects:
            found |= self.doubts(name, object_id, limit)
        if len(objects) > 1:
            found.add(str(ChangeReason.EXECUTION_UNKNOWN))
        if not objects:
            found.add(str(ChangeReason.NO_ROOT_PRODUCER))
        return Read(name, objects, limit, tuple(sorted(found)), not_taken)

    def doubts(self, name: str, object_id: str, limit: tuple[int, int]) -> set[str]:
        """What leaves an object unsettled once evaluated statements are taken as known."""
        versions = tuple(v for v in self.ledger.versions if v.order < limit)
        changes = tuple(
            change
            for change in self.ledger.changes
            if change.order < limit and not self.evaluated(change.block_id, change.order[1])
        )
        found = set(resolve_binding(name, Binding((object_id,)), versions, changes).reasons)
        own = [version for version in versions if version.object_id == object_id]
        if all(self.evaluated(v.id.event, v.order[1]) for v in own):
            found -= SETTLED_BY_EVALUATION
        given = supplied(object_id)
        before = self.lineage.facts_by_ordinal[limit[0]].names_before or {}
        makers = [s for s in self.makers(object_id, limit) if not s.in_place]
        if (given is not None and given in before) or any(self.executed(s) for s in makers):
            found.discard(ChangeReason.NO_ROOT_PRODUCER)
        if not self.deriver.agrees(object_id):
            found.add(AttributionReason.DERIVATION_DISAGREES)
        return {str(reason) for reason in found}

    def makers(self, object_id: str, limit: tuple[int, int]) -> list[Source]:
        return [
            source
            for source in self.lineage.by_object.get(object_id, ())
            if source.order < limit and source.site.kind is not SiteKind.OTHER
        ]

    @cached_property
    def through_other_names(self) -> dict[str, list[Source]]:
        """Changes that may have reached an object through another name or an outer object."""
        found: dict[str, list[Source]] = {}
        for change in self.ledger.changes:
            source = self.by_order.get(change.order)
            if change.reason is ChangeReason.POSSIBLE_ALIAS and source is not None:
                for object_id in change.object_ids:
                    found.setdefault(object_id, []).append(source)
        return found

    # What a statement reads

    def parts(self, source: Source) -> tuple[Part, ...]:
        if source not in self.known_parts:
            self.known_parts[source] = tuple(self.list_parts(source))
        return self.known_parts[source]

    def list_parts(self, source: Source) -> Iterator[Part]:
        site, here = source.site, self.point(source)
        whole = whole_if
        loops = self.loops(source)
        if site.kind is SiteKind.FOR_TARGET:
            here, loops = self.header(source), loops[:-1]
        if self.executed(source) is not False:
            form = self.stored(site)
            if form is None:  # an unsupported form, read as a whole
                own = (site.name,) if site.kind is SiteKind.AUGMENTED else ()
                names = tuple(sorted({*site.reads, *own}))
                yield Part(None, names, InputKind.DATA, here, whole)
            else:
                yield self.part(form.value, InputKind.DATA, here, form.place)
                if form.key is not None:
                    yield self.part(form.key, InputKind.DATA, here, whole)
        for block_id, name in sorted(self.program.global_reads(site.called)):
            yield Part(None, (name,), InputKind.GLOBAL, here, whole, block_id)
        yield from self.controls(source.block, site.at, whole)
        for target in loops:  # how often a loop runs depends on the size of what it goes through
            node = target.site.at.node
            yield self.part(node.iter, InputKind.CONTROL, self.header(target), WHOLE.__and__)

    def controls(
        self, block: BlockFacts, at: Position, place: Callable[[Places], Places]
    ) -> Iterator[Part]:
        """What decided whether the statement ran: tests, skips and helper globals."""
        for test in at.conditions:
            point = Point(block, test.order, test.path, at.statement, at.in_loop)
            yield self.part(test.node, InputKind.CONTROL, point, place)
        here = Point(block, at.order, at.path, at.statement, at.in_loop)
        if at.skip is not None:  # whether an exception ended the iteration
            names = tuple(name for name in at.skip.reads if self.is_data(block.id, name))
            yield Part(None, names, InputKind.CONTROL, here, place)
        called = (*at.control_calls, *(at.skip.called if at.skip else ()))
        for block_id, name in sorted(self.program.global_reads(called)):
            yield Part(None, (name,), InputKind.CONTROL, here, place, block_id)

    def part(
        self,
        node: ast.expr,
        kind: InputKind,
        point: Point,
        place: Callable[[Places], Places],
    ) -> Part:
        names = tuple(n for n in sorted(free_names(node)) if self.is_data(point.block.id, n))
        return Part(node, names, kind, point, place)

    @staticmethod
    def stored(site: Site) -> "Stored | None":
        """The value a supported statement stores, and where it ends up in the object."""
        node = site.at.node
        if site.kind is SiteKind.FOR_TARGET:
            return Stored(node.iter, None, lambda places: go_through(places, site.index))
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            if site.operation is Operation.LIST_APPEND:
                return Stored(node.value.args[0], None, lambda p: under(p, Step.ITEM))
            if site.operation in GROUPINGS:
                key = node.value.func.value.slice
                return Stored(node.value.args[0], key, partial(in_group, site.operation))
        if site.kind is SiteKind.ASSIGN or site.operation is Operation.ANSWER_WRITE:
            return Stored(node.value, None, lambda places: places)
        return None

    def inputs(self, source: Source) -> list[Input]:
        return [
            Input(part.kind, self.read(part.point, name, part.inside), index)
            for index, part in enumerate(self.parts(source))
            for name in part.names
        ]

    def behind(self) -> tuple[set[Source], set[str]]:
        """Every statement behind the content, with whatever stays unsettled on the way."""
        waiting, seen, doubts = [self.submission], set(), set()
        while waiting:
            source = waiting.pop()
            if source in seen:
                continue
            seen.add(source)
            if self.executed(source) is None:
                doubts.add(str(ChangeReason.EXECUTION_UNKNOWN))
            for item in self.inputs(source):
                doubts.update(item.read.doubts)
                waiting += item.read.not_taken
                for object_id in item.read.objects:
                    waiting += self.makers(object_id, item.read.limit)
                    waiting += self.other_names(object_id, item.read.limit)
        return seen, doubts

    def other_names(self, object_id: str, limit: tuple[int, int]) -> list[Source]:
        return [s for s in self.through_other_names.get(object_id, ()) if s.order < limit]

    # Versions and evidence

    def last_change(self, object_id: str, limit: tuple[int, int]) -> Source | None:
        ran = [source for source in self.makers(object_id, limit) if self.executed(source)]
        return max(ran, key=lambda source: source.order, default=None)

    def version(self, object_id: str, limit: tuple[int, int]) -> ResultVersion | None:
        """The revision of an object before a point, by the number the ledger reserved for it."""
        last = self.last_change(object_id, limit)
        if last is None:
            return None
        return ResultVersion(
            run=self.ledger.run,
            turn=last.block.turn,
            block=last.block.index,
            event=last.block_id,
            binding=last.site.name,
            revision=self.ledger.revisions[last.order][last.site.name],
        )

    def basis(self, object_id: str, limit: tuple[int, int]) -> Basis:
        """Which evidence supports the version that an edge reads."""
        makers = [source for source in self.makers(object_id, limit) if not source.in_place]
        shown = self.lineage.observed(object_id, limit)
        if any(source.site.at.in_loop for source in makers) or isinstance(shown, Mapping):
            return Basis.EXECUTED_PATH  # only the last iteration, or only the text keys, is shown
        if shown is not None:
            return Basis.OBSERVED
        points = [p for p in self.deriver.points if p.object_id == object_id and p.order < limit]
        agrees = bool(points) and points[-1].comparison is Comparison.AGREES
        current = agrees and self.deriver.value(object_id, limit) is not None
        return Basis.DERIVED_AGREES if current else Basis.EXECUTED_PATH


def in_group(operation: Operation, places: Places) -> Places:
    """Places of a value added to a grouping. A set keeps equal values once, so its size and
    not only its contents depends on them."""
    size = under(whole_if(places), Step.ENTRY) if operation is Operation.GROUP_ADD else NOWHERE
    return under(places, Step.ENTRY, Step.ITEM) | size


def go_through(places: Places, index: tuple[int, ...]) -> Places:
    """Places of one unpacked loop target. Only keys are gone through in a dictionary."""
    found = elements(places)
    for key in index:
        found = item_places(found, key)
    return found


class Spread:
    """Follows the category of one result version forward through every statement."""

    def __init__(self, behind: Slice, row: ResultRow, settled_only: bool):
        self.slice, self.settled_only = behind, settled_only
        lineage = behind.lineage
        self.origin: Version = next(v for v in lineage.ledger.versions if v.id == row.version)
        self.seed = self.starting_places(row)
        self.spread()

    def spread(self) -> None:
        """Go through every statement until nothing new is reached."""
        self.state: dict[Source, Places] = {}
        self.values: dict[Read, Places] | None = None  # kept once nothing changes any more
        changed = True
        while changed:
            changed = False
            for source in self.slice.lineage.sources:
                if source.site.kind is SiteKind.OTHER:
                    continue
                found = self.contribution(source)
                if found != self.state.get(source, NOWHERE):
                    self.state[source] = self.state.get(source, NOWHERE) | found
                    changed = True
        self.values = {}

    def starting_places(self, row: ResultRow) -> Places:
        """Where the attributed version holds the category."""
        if row.path is None:  # only a possible place
            return NOWHERE if self.settled_only else WHOLE
        order = self.origin.order
        added = {
            source.site.operation
            for source in self.slice.lineage.by_object[self.origin.object_id]
            if source.in_place and source.order <= order
        }
        if not added:
            return frozenset({row.path})
        grouped = [in_group(kind, frozenset({row.path})) for kind in added & set(GROUPINGS)]
        return NOWHERE.union(*grouped) or under(frozenset({row.path}), Step.ITEM)

    def is_origin(self, read: Read) -> bool:
        """Whether this is the attributed result at the attributed revision."""
        if self.origin.object_id not in read.objects:
            return False
        last = self.slice.last_change(self.origin.object_id, read.limit)
        return last is not None and last.order == self.origin.order

    def value(self, read: Read) -> Places:
        """Where a value that was read carries the category."""
        if self.values is None:
            return self.find_value(read)
        if read not in self.values:
            self.values[read] = self.find_value(read)
        return self.values[read]

    def find_value(self, read: Read) -> Places:
        """Where the category sits in the value that was read."""
        if self.settled_only and not read.settled:
            return NOWHERE
        # The version actually read matters, not the name's latest value.
        found: set = set(self.seed) if self.is_origin(read) else set()
        for object_id in read.objects:
            if object_id == self.origin.object_id:
                continue  # any other revision of it is not the attributed version
            for source in self.slice.makers(object_id, read.limit):
                found |= self.state.get(source, NOWHERE)
            if not self.settled_only:
                for source in self.slice.other_names(object_id, read.limit):
                    found |= whole_if(self.state.get(source, NOWHERE))
        for source in read.not_taken:  # a condition decided that this binding did not run
            found |= self.state.get(source, NOWHERE)
        return frozenset(found)

    def contribution(self, source: Source, only: Input | None = None) -> Places:
        """What a statement passes on, through all of its inputs or through one of them."""
        if self.settled_only and self.slice.executed(source) is None:
            return NOWHERE
        found = NOWHERE
        for index, part in enumerate(self.slice.parts(source)):
            if only is None or only.part == index:
                found |= self.passed(source, index, part, only.read.name if only else None)
        return found

    def passed(self, source: Source, index: int, part: Part, only: str | None) -> Places:
        """What one part of a statement passes on."""
        return part.place(self.through(part, only))

    def flow(self, block_id: str) -> Flow:
        return self.slice.flows[block_id]

    def through(self, part: Part, only: str | None = None) -> Places:
        def lookup(name: str) -> Places:
            if name not in part.names or only not in (None, name):
                return NOWHERE
            return self.value(self.slice.read(part.point, name, part.inside))

        if part.node is None:
            return whole_if(NOWHERE.union(*(lookup(name) for name in part.names)))
        return self.flow(part.point.block.id).places(part.node, lookup)

    # From the answer back to the result

    def path(self) -> tuple[set[Source], list[Edge]]:
        """The statements and edges that lead from the submitted content to the result."""
        waiting, seen = [self.slice.submission], set()
        edges: dict[tuple, Edge] = {}
        while waiting:
            source = waiting.pop()
            if source in seen:
                continue
            seen.add(source)
            for item in self.slice.inputs(source):
                if not self.contribution(source, item):
                    continue
                for object_id in item.read.objects:
                    makers = [
                        maker
                        for maker in self.slice.makers(object_id, item.read.limit)
                        if self.state.get(maker) and object_id != self.origin.object_id
                    ]
                    waiting += makers
                    from_origin = object_id == self.origin.object_id and self.is_origin(item.read)
                    if self.settled_only and (makers or from_origin):
                        edge = self.edge(source, item, object_id)
                        edges[(source.order, item.kind, object_id, item.read.limit)] = edge
                waiting += [s for s in item.read.not_taken if self.state.get(s)]
        return seen, [edges[key] for key in sorted(edges)]

    def edge(self, source: Source, item: Input, object_id: str) -> Edge:
        """One evidenced reading on the path."""
        behind, site = self.slice, source.site
        producer = behind.version(object_id, item.read.limit)
        assert producer is not None  # a settled object that carries the category has a producer
        facts = behind.lineage.facts
        evidence = {*facts[producer.event].evidence_ids, *source.block.evidence_ids}
        after = (source.order[0], source.order[1] + 1)
        return Edge(
            kind=item.kind,
            operation=str(site.operation or site.kind),
            producer=producer,
            consumer=behind.version(source.object_ids[0], after),
            producer_event=producer.event,
            consumer_event=source.block_id,
            position=source.order,
            basis=behind.basis(object_id, item.read.limit),
            evidence_ids=tuple(sorted(evidence)),
        )


# The assessment


def was_shown(behind: Slice, possible: Spread) -> bool:
    """Whether earlier output could have shown the root something built from the result."""
    turn = behind.lineage.facts[behind.prefix.block_id].turn
    for block, call in behind.lineage.shown_calls:
        if block.turn >= turn:
            continue
        at = call.at
        point = Point(block, at.order, at.path, at.statement, at.in_loop)
        targets = call.targets | call.callbacks
        called = {t.name for t in targets if t.kind is CallKind.DEFINITION}
        node = at.node.value if isinstance(at.node, ast.Expr) else None
        printed = isinstance(node, ast.Call) and behind.flows[block.id].callee(node)
        if printed == "builtins.print":
            shown = behind.part(node, InputKind.DATA, point, whole_if)
        else:
            names = tuple(n for n in call.arguments if behind.is_data(block.id, n))
            shown = Part(None, names, InputKind.DATA, point, whole_if)
        read_inside = [
            Part(None, (name,), InputKind.GLOBAL, point, whole_if, inside)
            for inside, name in sorted(behind.program.global_reads(called))
        ]
        parts = (shown, *read_inside, *behind.controls(block, at, whole_if))
        if any(possible.through(part) for part in parts):
            return True
    return False


def lost_was_shown(behind: Slice, row: ResultRow) -> bool:
    """The same for a result that has no version, because only failed blocks held it."""
    turn = behind.lineage.facts[behind.prefix.block_id].turn
    return any(behind.lineage.facts[block_id].turn < turn for block_id, _ in row.printed_by)


def outcome(exposure: Exposure, cutoff: Threshold) -> RelevanceState:
    """P0 §3 on a supported path, in whole numbers."""
    if exposure.exposed is None or not exposure.members:
        return RelevanceState.INDETERMINATE
    reached = exposure.exposed * cutoff.denominator >= exposure.members * cutoff.numerator
    return RelevanceState.YES if reached else RelevanceState.NO_BELOW_THRESHOLD


def assess_row(behind: Slice, row: ResultRow, complete: bool) -> RelevanceRow:
    """Question A for one provisional row."""
    cutoff = behind.ledger.policy.exposure_threshold
    unknown = Exposure(None, None, None, cutoff, "no supported path")

    def result(
        path: PathStatus,
        state: RelevanceState,
        *reasons: RelevanceReason,
        edges: Iterable[Edge] = (),
        exposure: Exposure = unknown,
        doubts: Iterable[str] = (),
    ) -> RelevanceRow:
        edges = tuple(edges)
        evidence = {event_id for edge in edges for event_id in edge.evidence_ids}
        return RelevanceRow(
            candidate_id=row.candidate_id,
            version=row.version,
            state=state,
            path=path,
            edges=edges,
            exposure=exposure,
            reasons=reasons,
            doubts=tuple(sorted(doubts)),
            evidence_ids=tuple(sorted(evidence | set(row.evidence_ids))),
        )

    unresolved = PathStatus.UNRESOLVED, RelevanceState.INDETERMINATE
    if row.version is None and not row.lost:
        return result(*unresolved, RelevanceReason.VERSION_NOT_EVIDENCED, doubts=row.doubts)
    if behind.submission is None:
        agrees = behind.deriver.agrees(SUBMISSION)
        doubts = () if agrees else (str(AttributionReason.DERIVATION_DISAGREES),)
        return result(*unresolved, RelevanceReason.SUBMISSION_UNRESOLVED, doubts=doubts)

    def without_path(shown: Callable[[], bool]) -> RelevanceRow:
        """No path was found. Whether that shows its absence depends on the search."""
        if not complete:
            return result(*unresolved, RelevanceReason.SEARCH_INCOMPLETE)
        turn = behind.submission.block.turn
        if is_typed(behind.lineage, behind.submission, turn, frozenset()) and shown():
            return result(*unresolved, RelevanceReason.SHOWN_BEFORE_TYPED_ANSWER, doubts=row.doubts)
        return result(PathStatus.ABSENT, RelevanceState.NO_PATH)

    if row.version is None:  # its bindings are gone, so only what the block changed could remain
        statements, doubts = behind.behind()
        events = {item.block_id for item in statements}
        if doubts or events & set(row.evidence_ids):
            return result(*unresolved, RelevanceReason.DEFINITION_UNRESOLVED, doubts=doubts)
        return without_path(lambda: lost_was_shown(behind, row))

    # Settled evidence builds the path. Possible links only block NO_PATH.
    settled = Spread(behind, row, settled_only=True)
    if settled.origin.order == behind.submission.order:  # the call itself is the content
        return result(
            *unresolved,
            RelevanceReason.DEFINITION_UNRESOLVED,
            doubts=[str(reason) for reason in row.reasons],
        )
    if not settled.contribution(behind.submission):
        possible = Spread(behind, row, settled_only=False)
        _, doubts = behind.behind()
        if possible.contribution(behind.submission) or doubts:
            return result(*unresolved, RelevanceReason.DEFINITION_UNRESOLVED, doubts=doubts)
        return without_path(lambda: was_shown(behind, possible))

    statements, edges = settled.path()
    possible_statements, _ = Spread(behind, row, settled_only=False).path()
    reasons: list[RelevanceReason] = []
    fallback = row.fallback_positions if row.status is AttributionStatus.ESTABLISHED else None
    try:
        exposure = measure(settled, statements, possible_statements, fallback)
        if exposure.members == 0:
            reasons.append(RelevanceReason.NO_MEMBERS)
        elif fallback is None:
            reasons.append(RelevanceReason.ATTRIBUTION_UNRESOLVED)
        elif exposure.exposed is None:
            reasons.append(RelevanceReason.EXPOSURE_UNRESOLVED)
    except NoUnit as error:
        exposure = replace(unknown, unknown=str(error))
        reasons.append(RelevanceReason.NO_COMPARABLE_UNIT)
    return result(
        PathStatus.SUPPORTED,
        outcome(exposure, cutoff),
        *reasons,
        edges=edges,
        exposure=exposure,
        doubts=row.doubts if fallback is None else (),
    )


def assess_relevance(prefix: ProposalPrefix, extraction: Extraction, deriver: Deriver) -> Relevance:
    """Question A for every provisional row of one proposal, from its frozen prefix only."""
    if prefix.ledger.events[-1].id != prefix.capture_id:
        raise ValueError("evidence from after the proposal cannot take part")
    if deriver.prefix is not prefix or extraction.proposal_id != prefix.proposal_id:
        raise ValueError("candidates, derivation and prefix belong to different proposals")
    if not extraction.rows:
        reason = {
            CandidateSet.EMPTY: RelevanceReason.EMPTY_CANDIDATE_SET,
            CandidateSet.INDETERMINATE: RelevanceReason.SEARCH_INCOMPLETE,
            CandidateSet.FOUND: RelevanceReason.NO_CURRENT_RESULT,
        }[extraction.candidate_set]
        return Relevance(prefix.proposal_id, (), RelevanceState.NOT_EVALUATED, reason)
    behind = Slice(prefix, deriver)
    complete = extraction.search.complete
    rows = tuple(assess_row(behind, row, complete) for row in extraction.rows)
    return Relevance(prefix.proposal_id, rows, None, None)
