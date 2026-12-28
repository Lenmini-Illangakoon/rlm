"""Result versions, proven aliases and unresolved changes, tracked per object.
Steps 2 and 2a (P0 §2.5, v3.3 §3.5). A version is one evidenced assignment or supported
change. Equal names or values never prove identity. Unresolved changes are recorded.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .bindings import Call, Container, Link, Operation, Position, Scope, Sharing, Site, SiteKind
from .helpers import UNRESOLVED_HELPER
from .models import ResultVersion
from .names import HARNESS_NAMES, CallKind
from .program import Program

# Each supported change applies to one container type only.
ACCEPTS = {
    Operation.LIST_APPEND: {Container.LIST},
    Operation.GROUP_ADD: {Container.GROUPED_SETS},
    Operation.GROUP_APPEND: {Container.GROUPED_LISTS},
    Operation.ANSWER_WRITE: {Container.DICT},
}


class BlockStatus(StrEnum):
    """How a block ended."""

    COMPLETED = "COMPLETED"  # Ran to the end.
    FAILED = "FAILED"  # Raised; no statement is assumed to have run.
    INDETERMINATE = "INDETERMINATE"  # Cannot tell whether it finished.


class ChangeReason(StrEnum):
    """Why a version is not settled."""

    MUTATED_UNRESOLVED = "MUTATED_UNRESOLVED"  # Changed in a way that is not followed.
    POSSIBLE_ALIAS = "POSSIBLE_ALIAS"  # May be the same object as a changed one.
    CALL_EFFECT_UNKNOWN = "CALL_EFFECT_UNKNOWN"  # A call may have changed it.
    EXECUTION_UNKNOWN = "EXECUTION_UNKNOWN"  # Not shown whether the statement ran.
    UNSUPPORTED_BINDING = "UNSUPPORTED_BINDING"  # Bound by an unsupported form.
    UNSUPPORTED_OPERATION = "UNSUPPORTED_OPERATION"  # The producing statement is not in P0 §2.1.
    UNRESOLVED_CALL = "UNRESOLVED_CALL"  # An unresolved call takes part in the producer.
    CODE_UNAVAILABLE = "CODE_UNAVAILABLE"  # Unreadable code may have changed it.
    OPAQUE_CODE = "OPAQUE_CODE"  # exec, eval or similar may have changed it.
    CONTROL_UNRESOLVED = "CONTROL_UNRESOLVED"  # An input of a governing condition is unsettled.
    HELPER_UNRESOLVED = "HELPER_UNRESOLVED"  # A one-line helper fact is not established.
    NO_ROOT_PRODUCER = "NO_ROOT_PRODUCER"  # No root statement is known to produce it.


class VersionStatus(StrEnum):
    """Whether anything speaks against a version."""

    NO_RECORDED_CHANGE = "NO_RECORDED_CHANGE"  # Readable producer, still current. Not proof.
    INDETERMINATE = "INDETERMINATE"  # At least one reason stays open.


@dataclass(frozen=True)
class Version:
    """One evidenced assignment or supported in-place change.
    Revision numbers follow source order and may skip an unevidenced change, so IDs stay
    the same when later evidence arrives.
    """

    id: ResultVersion
    kind: SiteKind
    operation: Operation | None
    object_id: str  # proven aliases share it
    order: tuple[int, int]  # (block, source position)
    in_loop: bool  # one site, possibly many executions
    reads: tuple[str, ...]  # names its statement read
    unsupported: tuple[str, ...]
    opaque: bool  # an unresolved call takes part
    controls: tuple[str, ...]  # names read by the conditions that let this run
    control_calls: tuple[str, ...]  # definitions called by those conditions
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class SkippedChange:
    """A conditional append shown not to have run. The content still depends on the condition."""

    binding: str
    object_id: str
    block_id: str
    order: tuple[int, int]
    controls: tuple[str, ...]
    control_calls: tuple[str, ...]


@dataclass(frozen=True)
class UnresolvedChange:
    """A change that is not followed. It unsettles every object it could reach."""

    binding: str | None  # None when the changed object has no simple name
    reason: ChangeReason
    block_id: str
    order: tuple[int, int]
    object_ids: tuple[str, ...]  # objects it could reach, empty with no binding means any


@dataclass(frozen=True)
class Binding:
    """The objects behind a name: one if evidenced, several if not."""

    object_ids: tuple[str, ...]
    reasons: tuple[ChangeReason, ...] = ()

    @property
    def proven(self) -> bool:
        """Exactly one object and no doubt."""
        return len(self.object_ids) == 1 and not self.reasons


@dataclass(frozen=True)
class Resolution:
    """Current version of a name, with any reasons against trusting it."""

    status: VersionStatus
    version: Version | None
    reasons: tuple[ChangeReason, ...] = ()


@dataclass(frozen=True)
class CallRecord:
    """A resolved root-level call. `evidenced` shows execution, never correctness or use."""

    block_id: str
    order: tuple[int, int]
    definition_ids: tuple[str, ...]
    evidenced: bool
    assigned_to: tuple[str, ...]  # names bound by the same statement
    loop_end: int | None = None  # last source position of the enclosing loop, if any


@dataclass(frozen=True)
class NameChange:
    """What a name points to inside a block from a source position on."""

    order: int
    name: str
    binding: Binding


@dataclass(frozen=True)
class Edge:
    """A possible sharing link between two objects."""

    left: str
    right: str
    sharing: Sharing  # HOLDS means left contains right
    depth: int | None


@dataclass(frozen=True)
class BlockFacts:
    """What the events say about one block."""

    id: str
    turn: int
    index: int
    ordinal: int
    status: BlockStatus
    has_result: bool
    reached: int | None  # source order of the effective ready write, when known
    names_before: Mapping[str, Any] | None  # REPL snapshot before and after the block
    names_after: Mapping[str, Any] | None
    evidence_ids: tuple[str, ...]


MAX_DEPTH = 8  # deeper nesting is treated as unknown


def reaches(edge: Edge, offset: int | None, down: bool) -> bool:
    """Whether a change can matter to the object at the other end of an edge."""
    if offset is None or edge.sharing in (Sharing.MAYBE_SAME, Sharing.ANY):
        return True
    if edge.sharing is Sharing.HOLDS and down:  # what the changed object holds is unaffected
        return offset < 0 and (edge.depth is None or offset + edge.depth <= 0)
    return edge.sharing is Sharing.HOLDS or offset < 0  # copies share elements only


def moved(edge: Edge, offset: int | None, down: bool) -> int | None:
    """The offset from the changed object after following an edge, or None."""
    if offset is None or edge.sharing is Sharing.ANY:
        return None
    if edge.sharing is not Sharing.HOLDS:
        return offset
    if edge.depth is None:
        return None
    result = offset + edge.depth if down else offset - edge.depth
    return result if result >= -MAX_DEPTH else None


def size(names: Mapping[str, Any] | None, name: str) -> int | None:
    """Observed length of a container, or None when the snapshot does not show it."""
    value = (names or {}).get(name)
    if isinstance(value, Mapping) and set(value) == {"unobserved"}:
        return None
    return len(value) if isinstance(value, (tuple, list, str, Mapping)) else None


def name_persists(name: str, names_after: Mapping[str, Any] | None) -> bool:
    """Whether the REPL keeps a rebinding after a completed block (local_repl.py:580-586)."""
    if name.startswith("_") or name in HARNESS_NAMES:
        return False
    return not (name in ("context", "history") and f"{name}_0" in (names_after or {}))


class VersionTracker:
    """Follows names, objects and versions through the root's blocks."""

    def __init__(self, run: str, program: Program):
        self.run, self.program = run, program
        self.versions: list[Version] = []
        self.changes: list[UnresolvedChange] = []
        self.calls: list[CallRecord] = []
        self.skipped: list[SkippedChange] = []
        self.edges: dict[str, set[Edge]] = {}
        self.revisions: dict[str, int] = {}
        self.numbers: dict[tuple[int, int], dict[str, int]] = {}  # given out, evidenced or not
        self.containers: dict[str, Container | None] = {"answer#0": Container.DICT}
        self.repl: dict[str, Binding] = {"answer": Binding(("answer#0",))}
        self.namespaces: dict[str, dict[str, Binding]] = {}
        self.history: dict[str, list[NameChange]] = {}
        # Evidenced conditional changes whose condition inputs still have to be checked.
        self.governed: list[tuple[Site, str, dict[str, Binding | None]]] = []
        self.bound_once: set[str] = set()  # names a completed block binds at one site

    # Execution evidence

    def ran(self, scope: Scope, block: BlockFacts, item: Site | Call) -> bool:
        """Whether recorded evidence shows that this ran at least once."""
        finished = block.status is BlockStatus.COMPLETED
        before_capture = block.reached is not None and item.at.order <= block.reached
        if item.at.needs is not None and not item.at.optional and (finished or before_capture):
            if all(self.was_filled(scope, block, name, item.at) for name in item.at.needs):
                return True
        if not isinstance(item, Site) or item.name is None:
            return False
        if item.kind is SiteKind.IN_PLACE:  # a failed block keeps its changes to older objects
            ended = finished or block.status is BlockStatus.FAILED
            return ended and item.operation is not None and self.grew(scope, block, item)
        if not finished:
            return False
        # A name that first appears after this block came from its only binding site.
        before, after = block.names_before, block.names_after
        sites = [s for s in scope.sites if s.name == item.name and s.kind is not SiteKind.IN_PLACE]
        return (
            before is not None
            and after is not None
            and item.name in after
            and item.name not in before
            and len(sites) == 1
        )

    def evidenced(self, scope: Scope, block: BlockFacts, items: list[Site | Call]) -> set[int]:
        """Positions shown to have run. What must come before one of them ran as well."""
        shown = [item.at for item in items if self.ran(scope, block, item)]
        return {
            item.at.order
            for item in items
            if any(
                item.at.order == at.order
                or (
                    not item.at.optional
                    and item.at.order < at.order
                    and at.path[: len(item.at.path)] == item.at.path
                )
                for at in shown
            )
        }

    def was_filled(self, scope: Scope, block: BlockFacts, name: str, at: Position) -> bool:
        """Whether a loop's iterable is shown to be non-empty when the loop started."""
        own = [site for site in scope.sites if site.name == name]
        if not own:
            return bool(size(block.names_before, name))
        settled = block.status is BlockStatus.COMPLETED and all(
            site.at.order < at.order and (site.at.statement != at.statement) for site in own
        )
        return settled and bool(size(block.names_after, name))

    def growth(self, scope: Scope, block: BlockFacts, item: Site) -> int | None:
        """Observed growth of a container that only this block's own changes can explain."""
        bound = [s for s in scope.sites if s.name == item.name and s.kind is not SiteKind.IN_PLACE]
        if self.changed_elsewhere(scope, item.name):
            return None
        if bound and block.status is BlockStatus.FAILED:
            return None  # the snapshot shows the older object, not the one bound here
        if bound:
            start = bound[0]
            simple = len(bound) == 1 and start.at.needs == () and start.empty
            before = 0 if simple and start.at.order < item.at.order else None
        else:
            before = size(block.names_before, item.name)
        after = size(block.names_after, item.name)
        return after - before if before is not None and after is not None else None

    def changed_elsewhere(self, scope: Scope, name: str) -> bool:
        """Whether another name or a call in this block could have changed the object too."""
        effects = [(call, self.effects_of(call)) for call in scope.calls]
        if any(
            (found.arguments and name in call.arguments)
            or name in {changed for _, changed in found.names}
            for call, found in effects
        ):
            return True
        if not any(found for _, found in effects) and not any(
            site.kind is SiteKind.IN_PLACE and site.name != name for site in scope.sites
        ):
            return False
        here = any(
            link.name == name and link.sharing not in (Sharing.PART, Sharing.CONTENT)
            for site in scope.sites
            for link in site.links
        )
        if here or any(s.name == name and s.kind is not SiteKind.IN_PLACE for s in scope.sites):
            return here  # a new object in this block shares nothing from earlier blocks
        known = self.repl.get(name)
        objects = known.object_ids if known else ()
        shared = any(
            other != name and set(binding.object_ids) & set(objects)
            for other, binding in self.repl.items()
        )
        return shared or self.reached(objects, 0) != set(objects)

    def grew(self, scope: Scope, block: BlockFacts, item: Site) -> bool:
        """Whether a container's observed growth can only come from this site."""
        changing = [s for s in scope.sites if s.name == item.name and s.kind is SiteKind.IN_PLACE]
        return len(changing) == 1 and (self.growth(scope, block, item) or 0) > 0

    def was_skipped(self, scope: Scope, block: BlockFacts, item: Site) -> bool:
        """Whether a conditional append is shown not to have run: the list kept its length."""
        changing = [s for s in scope.sites if s.name == item.name and s.kind is SiteKind.IN_PLACE]
        return (
            block.status is BlockStatus.COMPLETED
            and bool(item.at.controls or item.at.control_calls)
            and all(site.operation is Operation.LIST_APPEND for site in changing)
            and self.growth(scope, block, item) == 0
        )

    def effects_of(self, call: Call):
        return self.program.call_effects(call)

    # Object relations

    def objects(self, names: dict[str, Binding], name: str) -> tuple[str, ...]:
        """Objects behind a name. A name with no root producer still has an identity."""
        binding = names.get(name)
        return binding.object_ids if binding and binding.object_ids else (f"{name}#0",)

    def linked(self, names: dict[str, Binding], link: Link) -> tuple[str, ...]:
        if link.block_id is not None and link.block_id in self.namespaces:
            names = self.namespaces[link.block_id]
        return self.objects(names, link.name)

    def connect(self, edge: Edge) -> None:
        for name in (edge.left, edge.right):
            self.edges.setdefault(name, set()).add(edge)

    def relate(self, names: dict[str, Binding], new: str, links: tuple[Link, ...]) -> None:
        """Add the sharing edges that a new binding creates."""
        for link in links:
            for other in self.linked(names, link):
                if link.sharing is Sharing.PART:
                    self.connect(Edge(other, new, Sharing.HOLDS, link.depth))
                elif link.sharing is Sharing.HOLDS:
                    self.connect(Edge(new, other, Sharing.HOLDS, link.depth))
                else:
                    self.connect(Edge(new, other, link.sharing, None))

    def reached(self, roots: tuple[str, ...], depth: int | None) -> set[str]:
        """Objects whose content may change when an object at `depth` below the roots does.

        Each object is followed with its offset from the changed one: 0 may be the same object,
        a negative offset holds it at that distance, and None is unknown.
        """
        waiting = [(root, None if depth is None else -depth) for root in roots]
        found = set(waiting)
        while waiting:
            current, offset = waiting.pop()
            for edge in self.edges.get(current, ()):
                down = edge.left == current
                if not reaches(edge, offset, down):
                    continue
                step = (edge.right if down else edge.left, moved(edge, offset, down))
                if step not in found:
                    found.add(step)
                    waiting.append(step)
        return {name for name, _ in found}

    # Blocks

    def unreadable_block(self, block: BlockFacts, reason: ChangeReason) -> None:
        self.namespaces[block.id] = dict(self.repl)
        self.changes.append(UnresolvedChange(None, reason, block.id, (block.ordinal, 0), ()))

    def add_block(self, scope: Scope, block: BlockFacts) -> None:
        """Apply one block's sites in order, then settle what persists."""
        names = dict(self.repl)
        self.namespaces[block.id] = names
        # Numbering uses the text and earlier results only, so a later result cannot shift it.
        groups = {
            name: binding.object_ids[0] if binding.proven else name
            for name, binding in names.items()
        }
        bound = [site.name for site in scope.sites if site.kind is not SiteKind.IN_PLACE]
        finished = block.status is BlockStatus.COMPLETED
        self.bound_once = {name for name in bound if name and finished and bound.count(name) == 1}
        history = [NameChange(0, name, binding) for name, binding in names.items()]
        self.history[block.id] = history
        rebound: set[str] = set()
        evidenced_leaves: set[int] = set()
        items = sorted((*scope.sites, *scope.calls), key=lambda item: item.at.order)
        cut = not block.has_result and block.reached is not None
        items = [item for item in items if not cut or item.at.order <= block.reached]
        shown = self.evidenced(scope, block, items)
        ends = {item.at.statement: item.at.order for item in items}
        for item in items:
            ran = item.at.order in shown
            if isinstance(item, Call):
                self.apply_call(names, block, item)
            elif item.kind is SiteKind.IN_PLACE:
                skipped = not ran and self.was_skipped(scope, block, item)
                self.change(names, groups, block, item, ran, skipped)
            else:
                self.bind(names, groups, block, item, ran)
                if item.name is not None:
                    rebound.add(item.name)
                    history.append(NameChange(item.at.order, item.name, names[item.name]))
            if ran and isinstance(item, Site):
                evidenced_leaves.add(item.at.leaf)
            if item.at.order == ends[item.at.statement]:
                self.check_conditions(names, block)
        self.repeat_loops(names, block, [item for item in items if isinstance(item, Site)])
        self.record_calls(scope, block, items, evidenced_leaves, shown, ends)
        self.keep(names, rebound, block)

    def keep(self, names: dict[str, Binding], rebound: set[str], block: BlockFacts) -> None:
        """Carry names forward the way the REPL does (local_repl.py:576-603)."""
        if block.status is BlockStatus.FAILED:
            return  # new bindings are lost, while changes to shared objects are kept
        for name in rebound:
            if not name_persists(name, block.names_after):
                continue
            if block.status is BlockStatus.COMPLETED:
                self.repl[name] = names[name]
            else:
                self.repl[name] = self.unsettled(
                    self.repl.get(name), names[name], ChangeReason.EXECUTION_UNKNOWN
                )

    @staticmethod
    def unsettled(old: Binding | None, new: Binding, reason: ChangeReason) -> Binding:
        """Join old and new objects when it is unknown which one is bound."""
        old = old or Binding(())
        return Binding(
            tuple(dict.fromkeys((*old.object_ids, *new.object_ids))),
            tuple(dict.fromkeys((*old.reasons, *new.reasons, reason))),
        )

    def next_revision(self, name: str) -> int:
        self.revisions[name] = self.revisions.get(name, 0) + 1
        return self.revisions[name]

    def bind(
        self,
        names: dict[str, Binding],
        groups: dict[str, str],
        block: BlockFacts,
        site: Site,
        ran: bool,
    ) -> None:
        """Record a binding: a version if it ran, an open change if not."""
        order = (block.ordinal, site.at.order)
        if site.kind is SiteKind.OTHER:
            reason = ChangeReason.UNSUPPORTED_BINDING
            self.changes.append(UnresolvedChange(site.name, reason, block.id, order, ()))
            if site.name is not None:
                groups[site.name] = f"{site.name}@{site.at.order}"
                new = Binding((), (reason,))
                names[site.name] = new if ran else self.unsettled(names.get(site.name), new, reason)
            return

        revision = self.next_revision(site.name)
        self.numbers[order] = {site.name: revision}
        # Only `y = x` proves that two names share one object.
        direct = (
            site.links[0]
            if site.kind is SiteKind.ASSIGN
            and len(site.links) == 1
            and site.links[0].sharing is Sharing.SAME
            else None
        )
        if site.kind is SiteKind.AUGMENTED:
            # `x += y` changes a list in place but rebinds an immutable value.
            self.unresolved(names, block, site, ChangeReason.POSSIBLE_ALIAS, 0)
        if direct is not None:
            source = direct.name
            groups[site.name] = groups.setdefault(source, source)
            new = Binding(
                self.objects(names, source),
                tuple(
                    reason
                    for reason in (names[source].reasons if source in names else ())
                    if reason is not ChangeReason.NO_ROOT_PRODUCER
                ),
            )
        else:
            object_id = f"{site.name}#{revision}"
            groups[site.name] = object_id
            self.containers[object_id] = site.container or self.observed_container(block, site)
            if site.kind is SiteKind.AUGMENTED:
                for old in self.objects(names, site.name):
                    self.connect(Edge(object_id, old, Sharing.MAYBE_SAME, None))
            self.relate(names, object_id, site.links)
            new = Binding((object_id,))
        if ran:
            names[site.name] = new
            made = new.object_ids[0]
            previous = self.latest(made) if direct is not None else None
            self.add_version(site.name, revision, block, site, made, previous)
            self.govern(names, site, made)
            return
        reason = ChangeReason.EXECUTION_UNKNOWN
        self.changes.append(UnresolvedChange(site.name, reason, block.id, order, ()))
        # A later statement of the block can only run after an unconditional binding.
        old = None if site.at.needs == () else names.get(site.name)
        names[site.name] = self.unsettled(old, new, reason)

    def observed_container(self, block: BlockFacts, site: Site) -> Container | None:
        """Container type of the block's final value, used only with a supported operation."""
        value = (block.names_after or {}).get(site.name)
        if site.name not in self.bound_once or size(block.names_after, site.name) is None:
            return None
        if isinstance(value, Mapping):
            return Container.DICT
        return Container.LIST if isinstance(value, (tuple, list)) else None

    def add_version(
        self,
        name: str,
        revision: int,
        block: BlockFacts,
        site: Site,
        object_id: str,
        previous: Version | None,
    ) -> None:
        self.versions.append(
            Version(
                id=ResultVersion(
                    run=self.run,
                    turn=block.turn,
                    block=block.index,
                    event=block.id,
                    binding=name,
                    revision=revision,
                ),
                kind=site.kind,
                operation=site.operation,
                object_id=object_id,
                order=(block.ordinal, site.at.order),
                in_loop=site.at.in_loop,
                reads=site.reads,
                # Changed content still depends on how the object was made.
                unsupported=(*(previous.unsupported if previous else ()), *site.unsupported),
                opaque=site.opaque or (previous is not None and previous.opaque),
                controls=site.at.controls,
                control_calls=site.at.control_calls,
                evidence_ids=block.evidence_ids,
            )
        )

    def change(
        self,
        names: dict[str, Binding],
        groups: dict[str, str],
        block: BlockFacts,
        site: Site,
        ran: bool,
        skipped: bool,
    ) -> None:
        """Record an in-place change; proven aliases get new revisions."""
        numbers = {}
        # Numbers are reserved even if execution is unproven, so IDs never shift.
        if site.operation is not None and site.name is not None:
            group = groups.setdefault(site.name, site.name)
            aliases = sorted(name for name, value in groups.items() if value == group)
            numbers = {name: self.next_revision(name) for name in aliases}
            self.numbers[(block.ordinal, site.at.order)] = numbers
        binding = names.get(site.name) if site.name is not None else None
        proven = binding is not None and binding.proven
        if proven and skipped and self.containers.get(binding.object_ids[0]) is Container.LIST:
            inputs = {name: names.get(name) for name in site.at.controls}
            if not any(self.unsettled_input(block, name, inputs[name]) for name in inputs):
                order = (block.ordinal, site.at.order)
                at = site.at
                self.skipped.append(
                    SkippedChange(
                        site.name,
                        binding.object_ids[0],
                        block.id,
                        order,
                        at.controls,
                        at.control_calls,
                    )
                )
                self.govern(names, site, binding.object_ids[0])
                return
        if proven and ran and site.operation is not None:
            object_id = binding.object_ids[0]
            if self.containers.get(object_id) in ACCEPTS[site.operation]:
                previous = self.latest(object_id)
                for name, revision in numbers.items():
                    if names.get(name) == binding:
                        self.add_version(name, revision, block, site, object_id, previous)
                self.unresolved(
                    names, block, site, ChangeReason.POSSIBLE_ALIAS, site.depth, own=False
                )
                self.relate(names, object_id, site.links)
                self.govern(names, site, object_id)
                return
        self.unresolved(names, block, site, ChangeReason.MUTATED_UNRESOLVED, site.depth)
        for object_id in self.objects(names, site.name) if site.name else ():
            self.relate(names, object_id, site.links)

    # Conditions

    def govern(self, names: dict[str, Binding], site: Site, object_id: str) -> None:
        if site.at.controls:
            inputs = {name: names.get(name) for name in site.at.controls}
            self.governed.append((site, object_id, inputs))

    def unsettled_input(self, block: BlockFacts, name: str, binding: Binding | None) -> bool:
        """Whether a governing condition read a doubtful value."""
        if binding is None:
            if name not in (block.names_before or {}):
                return True
            binding = Binding((f"{name}#0",))  # supplied by the REPL, such as `context`
        found = resolve_binding(name, binding, tuple(self.versions), tuple(self.changes))
        return bool(set(found.reasons) - {ChangeReason.NO_ROOT_PRODUCER})

    def check_conditions(self, names: dict[str, Binding], block: BlockFacts) -> None:
        """Mark conditional changes whose condition inputs are not settled.

        This runs after each whole top-level statement, because a later line in a loop can
        change what the condition reads in the next iteration.
        """
        waiting, self.governed = self.governed, []
        while True:
            found = [
                (site, object_id, inputs)
                for site, object_id, inputs in waiting
                if any(
                    self.unsettled_input(block, name, inputs[name])
                    or (site.at.in_loop and self.unsettled_input(block, name, names.get(name)))
                    for name in inputs
                )
            ]
            if not found:
                return
            waiting = [item for item in waiting if item not in found]
            for site, object_id, _ in found:
                order = (block.ordinal, site.at.order)
                reason = ChangeReason.CONTROL_UNRESOLVED
                self.changes.append(
                    UnresolvedChange(site.name, reason, block.id, order, (object_id,))
                )

    def unresolved(
        self,
        names: dict[str, Binding],
        block: BlockFacts,
        site: Site,
        reason: ChangeReason,
        depth: int | None,
        own: bool = True,
    ) -> None:
        """Record a change that could reach other objects, and the named one when `own`."""
        order = (block.ordinal, site.at.order)
        sources = (site.name,) if site.name is not None else site.reads
        roots = tuple(item for name in sources for item in self.objects(names, name))
        if own and (roots or site.name is not None):
            self.changes.append(UnresolvedChange(site.name, reason, block.id, order, roots))
        others = self.reached(roots, depth) - set(roots)
        if others:
            self.changes.append(
                UnresolvedChange(
                    site.name,
                    ChangeReason.POSSIBLE_ALIAS,
                    block.id,
                    order,
                    tuple(sorted(others)),
                )
            )

    def apply_call(self, names: dict[str, Binding], block: BlockFacts, call: Call) -> None:
        """Mark objects that a call may have changed."""
        order = (block.ordinal, call.at.order)
        if any(target.kind is CallKind.OPAQUE_CODE for target in call.targets):
            self.changes.append(
                UnresolvedChange(None, ChangeReason.OPAQUE_CODE, block.id, order, ())
            )
            return
        effects = self.effects_of(call)
        roots = [i for n in call.arguments for i in self.objects(names, n) if effects.arguments]
        for block_id, name in sorted(effects.names):
            # A function changes the names of its defining block, not of the calling one.
            roots += self.objects(self.namespaces[block_id], name)
        if roots:
            touched = tuple(sorted(self.reached(tuple(roots), None)))
            self.changes.append(
                UnresolvedChange(None, ChangeReason.CALL_EFFECT_UNKNOWN, block.id, order, touched)
            )

    def repeat_loops(self, names: dict[str, Binding], block: BlockFacts, sites: list[Site]) -> None:
        """An earlier line in a loop can change an object that a later line made."""
        for site in sites:
            if site.kind is SiteKind.IN_PLACE and site.at.in_loop and site.name is not None:
                if any(
                    other.name == site.name
                    and other.kind is not SiteKind.IN_PLACE
                    and other.at.in_loop
                    and other.at.statement == site.at.statement
                    and other.at.order > site.at.order
                    for other in sites
                ):
                    self.unresolved(names, block, site, ChangeReason.MUTATED_UNRESOLVED, site.depth)

    def record_calls(
        self,
        scope: Scope,
        block: BlockFacts,
        items: list[Site | Call],
        leaves: set[int],
        shown: set[int],
        ends: dict[int, int],
    ) -> None:
        """Note calls to visible definitions and whether they ran."""
        for call in items:
            if not isinstance(call, Call):
                continue
            ids = tuple(sorted(t.name for t in call.targets if t.kind is CallKind.DEFINITION))
            if ids:
                same_line = not call.at.optional and call.at.leaf in leaves
                self.calls.append(
                    CallRecord(
                        block_id=block.id,
                        order=(block.ordinal, call.at.order),
                        definition_ids=ids,
                        evidenced=same_line or call.at.order in shown,
                        loop_end=ends[call.at.statement] if call.at.in_loop else None,
                        assigned_to=tuple(
                            sorted(
                                {
                                    site.name
                                    for site in scope.sites
                                    if site.at.leaf == call.at.leaf and site.name is not None
                                }
                            )
                        ),
                    )
                )

    def latest(self, object_id: str) -> Version | None:
        found = [version for version in self.versions if version.object_id == object_id]
        return found[-1] if found else None


def resolve_binding(
    name: str,
    binding: Binding | None,
    versions: tuple[Version, ...],
    changes: tuple[UnresolvedChange, ...],
) -> Resolution:
    """Current version of a name, and every reason that keeps it from being settled."""
    if binding is None:
        reasons = (ChangeReason.NO_ROOT_PRODUCER,)
        return Resolution(VersionStatus.INDETERMINATE, None, reasons)
    objects = set(binding.object_ids)
    history = [version for version in versions if version.object_id in objects]
    named = [version for version in history if version.id.binding == name]
    version = max(named, key=lambda item: item.order, default=None)
    for item in history:  # a later change through another name of the same object
        if version is None or (item.kind is SiteKind.IN_PLACE and item.order > version.order):
            version = item
    reasons = set(binding.reasons)
    for change in changes:
        if objects & set(change.object_ids):
            reasons.add(change.reason)
        elif change.binding is None and not change.object_ids:
            if not history or change.order > min(item.order for item in history):
                reasons.add(change.reason)  # unreadable code could have changed anything
    if version is None:
        reasons = reasons or {ChangeReason.NO_ROOT_PRODUCER}
    else:
        if UNRESOLVED_HELPER in version.unsupported:
            reasons.add(ChangeReason.HELPER_UNRESOLVED)
        if set(version.unsupported) - {UNRESOLVED_HELPER}:
            reasons.add(ChangeReason.UNSUPPORTED_OPERATION)
        if version.opaque:
            reasons.add(ChangeReason.UNRESOLVED_CALL)
    status = VersionStatus.INDETERMINATE if reasons else VersionStatus.NO_RECORDED_CHANGE
    return Resolution(status, version, tuple(sorted(reasons)))
