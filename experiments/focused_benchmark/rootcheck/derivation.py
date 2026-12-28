"""Derives values the observer did not record, and checks them (P0 §2.4, Step 4a).
Blocks are read in order from visible values only. What cannot be evaluated becomes
unknown. Results are compared with later snapshots; one disagreement makes that object,
and all derived from it, unusable.
"""

import ast
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .bindings import Site, SiteKind, loaded_names
from .evaluator import (
    Disagrees,
    Evaluator,
    Function,
    Library,
    LoopRun,
    Recorded,
    Unknown,
    Unresolved,
    holds,
    is_marker,
    merge,
    plain,
    recorded,
)
from .ledger import ProposalPrefix
from .models import ResultVersion
from .names import CallKind
from .versions import BlockFacts, BlockStatus, name_persists

# The object behind `answer`, which holds the submitted content.
SUBMISSION = "answer#0"


class DerivationStatus(StrEnum):
    """Whether a value could be derived."""

    DERIVED = "DERIVED"  # The value was fully worked out.
    INDETERMINATE = "INDETERMINATE"  # The value is not settled.


class Comparison(StrEnum):
    """A derived value checked against a snapshot."""

    AGREES = "AGREES"  # A snapshot confirms the derived value.
    DISAGREES = "DISAGREES"  # A snapshot shows another value.
    NO_VISIBLE_VALUE = "NO_VISIBLE_VALUE"  # No snapshot value to compare with.


@dataclass(frozen=True)
class Derivation:
    """One value worked out from other evidence. It never proves use or correctness."""

    name: str
    object_id: str | None  # None when the name's object is not settled
    version: ResultVersion | None  # None when the ledger alone could not show the change
    block_id: str
    status: DerivationStatus
    comparison: Comparison
    reason: str | None  # why it is not settled
    inputs: tuple[str, ...]  # objects read, at the versions current at that statement
    evidence_ids: tuple[str, ...]
    value: Any = field(repr=False, compare=False)  # private trace content


@dataclass
class Point:
    """What one object held after one statement."""

    order: tuple[int, int]
    name: str
    object_id: str | None
    block: BlockFacts
    value: Any
    known: bool  # False when only a snapshot, not a derivation, gave the value
    reason: str | None
    inputs: tuple[str, ...]
    comparison: Comparison = Comparison.NO_VISIBLE_VALUE
    shown: bool = False  # the snapshot shows the whole value, so no derivation was needed


@dataclass(frozen=True)
class LoopResult:
    """Which source records one loop stored in one list, and which an exception ended."""

    records: int
    stored: tuple[int, ...]
    skipped: tuple[int, ...]


@dataclass(frozen=True)
class ExecutedPath:
    """What ran inside one top-level statement whose every condition could be evaluated."""

    ran: frozenset[ast.stmt]
    loop: LoopRun | None  # the statement itself, when it is a loop


@dataclass(frozen=True)
class Statement:
    """The recorded facts about one top-level statement."""

    node: ast.stmt
    index: int
    sites: tuple[Site, ...]
    start: int  # first and last source position, empty when start > end
    end: int


class Deriver:
    """Evaluates the supported statements of a prefix and keeps what objects held."""

    def __init__(self, prefix: ProposalPrefix):
        self.prefix, self.ledger = prefix, prefix.ledger
        self.program = prefix.ledger.program
        self.evaluator = self.new_evaluator()
        self.points: list[Point] = []
        self.disagreed: set[str] = set()
        self.depends: dict[str, set[str]] = {}
        self.loops: dict[tuple[str, int, str], LoopResult] = {}
        self.paths: dict[tuple[str, int], ExecutedPath] = {}
        self.recovered: dict[str, Any] = {}  # values taken from this block's snapshot, by object
        for facts in self.ledger.block_facts:
            self.read_block(facts)

    def new_evaluator(self) -> Evaluator:
        return Evaluator(self.program)

    @property
    def names(self) -> dict[str, Any]:
        return self.evaluator.names

    # Reading the blocks

    def read_block(self, facts: BlockFacts) -> None:
        """Evaluate one block, settle which names persist, then compare."""
        if facts.ordinal == 0:
            self.names.update({n: recorded(v) for n, v in (facts.names_before or {}).items()})
        if facts.id in self.ledger.not_run:
            return
        self.recovered = {}
        scope = self.program.blocks.get(facts.id)
        if scope is None or scope.tree is None:
            self.forget_everything()
            self.compare_all(facts, set())
            return
        self.evaluator.start_block(facts.id)
        before = dict(self.names)
        settled: set[str] = set()
        reached = self.reached_statement(facts)
        for statement in self.statements(scope):
            captured = reached is not None and statement.index >= reached
            if captured and not facts.has_result:
                return  # nothing after the capture belongs to the evidence
            completed = facts.status is BlockStatus.COMPLETED
            self.read_statement(
                facts, statement, completed or (reached is not None and not captured)
            )
            settled |= self.compare_settled(facts, statement)
        if facts.status is BlockStatus.COMPLETED:
            self.keep_names(facts, before)
        else:
            self.restore_names(facts, before)
        self.compare_all(facts, settled)

    def keep_names(self, facts: BlockFacts, before: dict[str, Any]) -> None:
        """Drop what the REPL drops after a completed block (local_repl.py:580-586)."""
        for name in [n for n in self.names if not name_persists(n, facts.names_after)]:
            del self.names[name]
            if name in before:
                self.names[name] = before[name]

    def restore_names(self, facts: BlockFacts, before: dict[str, Any]) -> None:
        """A failed block loses its bindings but keeps its changes to older objects."""
        self.names.clear()
        self.names.update(before)
        objects = self.touched(facts, 0, self.end_of(facts))
        if objects is None:
            self.forget_everything()
            return
        lost = self.names_behind(objects, facts, 1)
        lost |= {n for n, v in self.names.items() if isinstance(v, (defaultdict, Iterator))}
        if facts.status is not BlockStatus.FAILED:
            sites = self.program.blocks[facts.id].sites
            lost |= {site.name for site in sites if site.name is not None}
        for name in lost:
            self.names[name] = Unknown()

    def reached_statement(self, facts: BlockFacts) -> int | None:
        """The statement of the captured ready write. Everything before it has run."""
        if facts.reached is None:
            return None
        sites = self.program.blocks[facts.id].sites
        found = [site.at.statement for site in sites if site.at.order == facts.reached]
        return found[0] if found else len(self.program.blocks[facts.id].tree.body)

    @staticmethod
    def statements(scope: Any) -> Iterator[Statement]:
        items = (*scope.sites, *scope.calls)
        for index, node in enumerate(scope.tree.body):
            orders = [item.at.order for item in items if item.at.statement == index]
            sites = tuple(site for site in scope.sites if site.at.statement == index)
            yield Statement(node, index, sites, min(orders, default=1), max(orders, default=0))

    def read_statement(self, facts: BlockFacts, statement: Statement, done: bool) -> None:
        inputs = self.inputs(facts, statement)
        reason = None if done else "execution not shown"
        if done:
            try:
                self.evaluator.run(statement.node)
            except Unresolved as error:
                reason = f"{type(error).__name__}: {error}"
        if reason is not None:
            self.forget(facts, statement)
        else:
            self.forget_loose_aliases(facts, statement)
            self.note_loop(facts, statement)
            loop = self.evaluator.loops.get(statement.node)
            path = ExecutedPath(frozenset(self.evaluator.ran), loop)
            self.paths[(facts.id, statement.index)] = path
        if done:
            self.note_points(facts, statement, inputs, reason)

    # Facts from the ledger

    def object_of(self, name: str, facts: BlockFacts, position: int) -> str | None:
        """The one object behind a name, or None when that is not settled."""
        ids = self.objects_of(name, facts, position)
        return ids[0] if len(ids) == 1 else None

    def objects_of(self, name: str, facts: BlockFacts, position: int) -> tuple[str, ...]:
        binding = self.ledger.binding_at(name, facts.id, facts.id, position)
        return binding.object_ids if binding and binding.object_ids else (f"{name}#0",)

    def inputs(self, facts: BlockFacts, statement: Statement) -> tuple[str, ...]:
        found = {
            object_id
            for name in loaded_names(statement.node)
            if name in self.names and not isinstance(self.names[name], (Library, Function))
            for object_id in self.objects_of(name, facts, statement.start)
        }
        return tuple(sorted(found))

    def touched(
        self, facts: BlockFacts, start: int, end: int, aliases_only: bool = False
    ) -> set[str] | None:
        """Objects that the ledger says could have changed here, or None for any object."""
        found: set[str] = set()
        for change in self.ledger.changes:
            if change.block_id == facts.id and start <= change.order[1] <= end:
                if change.binding is None and not change.object_ids:
                    return None
                if not aliases_only or change.reason == "POSSIBLE_ALIAS":
                    found.update(change.object_ids)
        if not aliases_only:
            for item in (*self.ledger.versions, *self.ledger.skipped):
                if item.order[0] == facts.ordinal and start <= item.order[1] <= end:
                    found.add(item.object_id)
        return found

    def names_behind(self, objects: set[str], facts: BlockFacts, position: int) -> set[str]:
        return {n for n in self.names if objects & set(self.objects_of(n, facts, position))}

    # Forgetting

    def forget_everything(self) -> None:
        """Make every value unknown after code that could change anything."""
        self.evaluator.hidden = True
        for name in self.names:
            self.names[name] = Unknown()

    def forget(self, facts: BlockFacts, statement: Statement) -> None:
        """Make unknown whatever a statement that was not evaluated could have changed."""
        objects = self.touched(facts, statement.start, statement.end)
        bound = {site.name for site in statement.sites if site.kind is not SiteKind.IN_PLACE}
        if objects is None or None in bound:
            self.forget_everything()
            return
        lost = bound | self.names_behind(objects, facts, statement.end + 1)
        lost |= self.changed_by_reading(facts, statement)
        for name in lost:
            self.names[name] = Unknown()

    def changed_by_reading(self, facts: BlockFacts, statement: Statement) -> set[str]:
        """Reading `groups[k]` adds a key, and an iterator is used up. The ledger shows neither."""
        fragile = {n for n, v in self.names.items() if isinstance(v, (defaultdict, Iterator))}
        calls = [
            call
            for call in self.program.blocks[facts.id].calls
            if call.at.statement == statement.index
        ]
        written = {CallKind.DEFINITION, CallKind.UNRESOLVED}
        if any(t.kind in written for call in calls for t in call.targets | call.callbacks):
            return fragile
        return fragile & set(loaded_names(statement.node))

    def forget_loose_aliases(self, facts: BlockFacts, statement: Statement) -> None:
        """A value taken from a snapshot no longer shares its object with other names."""
        objects = self.touched(facts, statement.start, statement.end, aliases_only=True)
        if objects is None:
            self.forget_everything()
            return
        own = {site.name for site in statement.sites}
        others = self.names_behind(objects, facts, statement.end + 1) - own
        involved = [self.names[n] for n in own | others if n in self.names]
        if holds(involved, (Recorded, Unknown)):
            for name in others:
                self.names[name] = Unknown()

    # Results

    def note_points(
        self,
        facts: BlockFacts,
        statement: Statement,
        inputs: tuple[str, ...],
        reason: str | None,
    ) -> None:
        for site in statement.sites:
            if site.name == "answer":
                self.note_submission(facts, statement, site, inputs, reason)
        made = [site for site in statement.sites if site.kind is not SiteKind.OTHER]
        for name in sorted({site.name for site in made} & set(self.names) - {"answer"}):
            object_id = self.object_of(name, facts, statement.end + 1)
            if object_id is not None:
                self.depends.setdefault(object_id, set()).update(inputs)
            own = [site for site in made if site.name == name]
            if all(site.at.in_loop and site.kind is not SiteKind.IN_PLACE for site in own):
                continue  # a loop variable only shows its last value
            value = self.names[name]
            self.points.append(
                Point(
                    order=(facts.ordinal, statement.end),
                    name=name,
                    object_id=object_id,
                    block=facts,
                    value=plain(value) if self.can_keep(value) else Unknown(),
                    known=reason is None,
                    reason=reason,
                    inputs=inputs,
                )
            )

    @staticmethod
    def can_keep(value: Any) -> bool:
        return not isinstance(value, (Iterator, Library, Function))

    def note_submission(
        self,
        facts: BlockFacts,
        statement: Statement,
        site: Site,
        inputs: tuple[str, ...],
        reason: str | None,
    ) -> None:
        """Compare a derived answer text with the write that the observer recorded."""
        if site.key != "content":
            return
        sites = [
            other
            for other in self.program.blocks[facts.id].sites
            if other.name == "answer" and other.key == "content"
        ]
        block = next(item for item in self.ledger.blocks if item.id == facts.id)
        writes = [self.ledger.event(event_id).raw for event_id in block.write_ids]
        texts = [raw["value"] for raw in writes if raw["key"] == "content"]
        matched = len(texts) == len(sites) and all(other.at.needs == () for other in sites)
        value = self.evaluator.written.get("content") if reason is None else Unknown()
        point = Point(
            order=(facts.ordinal, statement.end),
            name="answer",
            object_id=SUBMISSION,
            block=facts,
            value=plain(value),
            known=reason is None,
            reason=reason,
            inputs=inputs,
        )
        self.depends.setdefault(SUBMISSION, set()).update(inputs)
        self.points.append(point)
        if matched and reason is None:
            _, point.comparison = self.compare(value, texts[sites.index(site)])
            if point.comparison is Comparison.DISAGREES:
                self.disagreed.add(SUBMISSION)

    def note_loop(self, facts: BlockFacts, statement: Statement) -> None:
        run = self.evaluator.loops.get(statement.node)
        if run is None:
            return
        for name in {site.name for site in statement.sites if site.kind is SiteKind.IN_PLACE}:
            value = self.names.get(name)
            stored = tuple(position for changed, position in run.stored if changed is value)
            key = (facts.id, statement.index, name)
            self.loops[key] = LoopResult(run.records, stored, tuple(run.skipped))

    # Comparing with snapshots

    @staticmethod
    def compare(value: Any, visible: Any) -> tuple[Any, Comparison]:
        """The value to use from here on, and whether the snapshot confirms the derived one."""
        if isinstance(value, Unknown) and not value.shown:
            return value.reveal(recorded(visible)), Comparison.NO_VISIBLE_VALUE
        try:
            merged = merge(value, visible)
        except Disagrees:
            return recorded(visible), Comparison.DISAGREES
        hidden = is_marker(visible)
        return merged, Comparison.NO_VISIBLE_VALUE if hidden else Comparison.AGREES

    def compare_settled(self, facts: BlockFacts, statement: Statement) -> set[str]:
        """Check names that nothing in the rest of the block changes, so later lines can use it."""
        shown = facts.names_after or {}
        if facts.status is not BlockStatus.COMPLETED:
            return set()
        sites = self.program.blocks[facts.id].sites
        later = {site.name for site in sites if site.at.statement > statement.index}
        touched = self.touched(facts, statement.end + 1, self.end_of(facts))
        if touched is None or None in later:
            return set()
        done = set()
        for name in {site.name for site in statement.sites} & set(self.names) & set(shown) - later:
            objects = self.objects_of(name, facts, statement.end + 1)
            if touched.isdisjoint(objects) and name_persists(name, shown):
                self.compare_name(name, facts, shown[name])
                done.add(name)
        return done

    def compare_all(self, facts: BlockFacts, settled: set[str]) -> None:
        """Check every name again, so a change that nothing explained cannot pass unseen."""
        for name, visible in (facts.names_after or {}).items():
            if name in settled or name == "answer":
                continue
            if name in self.names:
                self.compare_name(name, facts, visible)
            else:
                self.names[name] = recorded(visible)

    def compare_name(self, name: str, facts: BlockFacts, visible: Any) -> None:
        value = self.names[name]
        if not self.can_keep(value):
            self.names[name] = value if is_marker(visible) else recorded(visible)
            return
        derived = not isinstance(value, Unknown) or bool(value.shown)
        merged, outcome = self.compare(value, visible)
        object_id = self.object_of(name, facts, self.end_of(facts) + 1)
        if not derived and object_id is not None:  # names of one object keep sharing it
            merged = self.recovered.setdefault(object_id, merged)
        if outcome is Comparison.DISAGREES and object_id is not None:
            self.disagreed.add(object_id)
        self.names[name] = merged
        point = next(
            (p for p in reversed(self.points) if p.name == name and p.block is facts), None
        )
        if point is not None:
            point.comparison = outcome
            point.shown = not holds([merged], Unknown)

    def end_of(self, facts: BlockFacts) -> int:
        scope = self.program.blocks.get(facts.id)
        items = (*scope.sites, *scope.calls) if scope else ()
        return max((item.at.order for item in items), default=0)

    # Questions

    def behind(self, object_id: str) -> set[str]:
        """The object and everything it was derived from."""
        found: set[str] = set()
        waiting = [object_id]
        while waiting:
            current = waiting.pop()
            if current not in found:
                found.add(current)
                waiting += self.depends.get(current, ())
        return found

    def agrees(self, object_id: str) -> bool:
        """Whether no snapshot contradicts this object or anything behind it."""
        return self.disagreed.isdisjoint(self.behind(object_id))

    def value(self, object_id: str, limit: tuple[int, int]) -> Any | None:
        """The derived value of an object at one revision, or None. Parts may stay unknown."""
        points = [p for p in self.points if p.object_id == object_id and p.order < limit]
        if not points or not points[-1].known or not self.agrees(object_id):
            return None
        if self.changed_between(object_id, points[-1].order, limit):
            return None
        found = plain(points[-1].value)
        return None if isinstance(found, Unknown) else found

    def changed_between(self, object_id: str, start: tuple[int, int], end: tuple[int, int]) -> bool:
        """Whether the object may have changed between two points."""
        items = (*self.ledger.versions, *self.ledger.skipped)
        return any(i.object_id == object_id and start < i.order < end for i in items) or any(
            start < change.order < end
            and (
                object_id in change.object_ids or (change.binding is None and not change.object_ids)
            )
            for change in self.ledger.changes
        )

    def loop(self, block_id: str, statement: int, name: str) -> LoopResult | None:
        """Records stored and skipped by one loop, if it was evaluated."""
        return self.loops.get((block_id, statement, name))

    def version_of(self, point: Point) -> ResultVersion | None:
        """The ledger's version of this value, or None when only the derivation shows it."""
        end = (point.order[0], point.order[1] + 1)
        found = [v for v in self.ledger.versions if v.object_id == point.object_id]
        found = [version for version in found if version.order < end]
        last = max(found, key=lambda version: version.order, default=None)
        if last is None or self.changed_between(last.object_id, last.order, end):
            return None
        return last.id

    def derivations(self) -> tuple[Derivation, ...]:
        """Every value worked out or wanted. Values that a snapshot shows need no derivation."""
        return tuple(self.record(p) for p in self.points if p.known or not p.shown)

    def record(self, point: Point) -> Derivation:
        value, reason = plain(point.value), point.reason
        sources = self.behind(point.object_id) if point.object_id else set(point.inputs)
        if reason is None and holds([value], Unknown):
            reason = "part of the value is unknown"
        if reason is None and point.object_id is None:
            reason = "the object behind the name is not settled"
        if point.comparison is Comparison.DISAGREES or not self.disagreed.isdisjoint(sources):
            reason = "a snapshot shows another value"
        evidence = {
            event_id
            for other in self.points
            if other.order <= point.order and (other is point or other.object_id in sources)
            for event_id in other.block.evidence_ids
        }
        return Derivation(
            name=point.name,
            object_id=point.object_id,
            version=self.version_of(point),
            block_id=point.block.id,
            status=DerivationStatus.INDETERMINATE if reason else DerivationStatus.DERIVED,
            comparison=point.comparison,
            reason=reason,
            inputs=point.inputs,
            evidence_ids=tuple(sorted(evidence)),
            value=value,
        )


def derive_values(prefix: ProposalPrefix) -> Deriver:
    """Derive from the frozen proposal prefix only."""
    return Deriver(prefix)
