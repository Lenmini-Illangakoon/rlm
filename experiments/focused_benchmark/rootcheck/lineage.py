"""What each recorded statement read, at the revision it read (P0 §2.5, v3.3 §3.5).
Shared by Steps 3 to 6. Readings follow source order inside a block, never the current
value. A function reads its defining block's globals. Doubt about an input carries on.
"""

import ast
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cached_property
from typing import Any

from .bindings import Call, Scope, Site, SiteKind
from .ledger import Ledger
from .names import CallKind
from .versions import (
    Binding,
    BlockFacts,
    BlockStatus,
    ChangeReason,
    Resolution,
    SkippedChange,
    Version,
    name_persists,
)


class InputKind(StrEnum):
    DATA = "DATA"  # A value the statement uses.
    CONTROL = "CONTROL"  # Read by a condition deciding whether it runs.
    GLOBAL = "GLOBAL"  # Read by a called function in its defining block.


@dataclass(frozen=True)
class Source:
    """One statement that binds or changes something, with the objects it could affect."""

    block: BlockFacts = field(repr=False, compare=False)
    block_id: str
    order: tuple[int, int]
    site: Site = field(repr=False, compare=False)
    object_ids: tuple[str, ...]
    version: Version | None  # None when its execution is not evidenced
    skipped: SkippedChange | None  # set when it is shown not to have run

    @property
    def in_place(self) -> bool:
        return self.site.kind is SiteKind.IN_PLACE


@dataclass(frozen=True)
class Reading:
    """The objects a name stood for at one point, and the point itself."""

    name: str
    kind: InputKind
    object_ids: tuple[str, ...]
    limit: tuple[int, int]  # only what came before this could be read
    reasons: tuple[ChangeReason, ...]


@dataclass(frozen=True)
class Trace:
    """Everything found behind a set of readings."""

    sources: frozenset[Source]
    object_ids: frozenset[str]
    reasons: tuple[ChangeReason, ...]


def supplied(object_id: str) -> str | None:
    """The name behind an object that no root statement made, such as the loaded context."""
    name, _, revision = object_id.rpartition("#")
    return name if revision == "0" else None


def is_plain_print(node: ast.stmt, call: Call) -> bool:
    """A statement that is one `print` and always ends its line."""
    return (
        {target.name for target in call.targets} == {"builtins.print"}
        and isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and all(
            keyword.arg not in ("end", "file", None)
            for keyword in ast.walk(node)
            if isinstance(keyword, ast.keyword)
        )
    )


class Lineage:
    """Statements indexed by the objects they affect, for backward tracing."""

    def __init__(self, ledger: Ledger):
        self.ledger = ledger
        self.facts = {block.id: block for block in ledger.block_facts}
        self.ends: dict[tuple[str, int], int] = {}
        self.sources: list[Source] = []
        for block in ledger.block_facts:
            self.read_block(block)
        self.by_object: dict[str, list[Source]] = {}
        for source in self.sources:
            for object_id in source.object_ids:
                self.by_object.setdefault(object_id, []).append(source)

    def read_block(self, block: BlockFacts) -> None:
        scope = self.ledger.program.blocks.get(block.id)
        if scope is None:
            return
        cut = None if block.has_result else block.reached
        versions = {v.order: v for v in self.ledger.versions if v.id.event == block.id}
        skipped = {s.order: s for s in self.ledger.skipped if s.block_id == block.id}
        for item in (*scope.sites, *scope.calls):
            if cut is None or item.at.order <= cut:
                key = (block.id, item.at.statement)
                self.ends[key] = max(self.ends.get(key, 0), item.at.order)
        for site in scope.sites:
            # A statement after the capture is not evidence.
            if site.name is None or (cut is not None and site.at.order > cut):
                continue
            order = (block.ordinal, site.at.order)
            self.sources.append(
                Source(
                    block=block,
                    block_id=block.id,
                    order=order,
                    site=site,
                    object_ids=self.affected(block, site),
                    version=versions.get(order),
                    skipped=skipped.get(order),
                )
            )

    def affected(self, block: BlockFacts, site: Site) -> tuple[str, ...]:
        if site.kind is SiteKind.IN_PLACE:
            binding = self.ledger.binding_at(site.name, block.id, block.id, site.at.order)
            return binding.object_ids if binding and binding.object_ids else (f"{site.name}#0",)
        made = self.ledger.binding_at(site.name, block.id, block.id, site.at.order + 1)
        return made.object_ids[-1:] if made else ()  # the newest object, or the aliased one

    # Readings

    def read(self, source: Source, name: str, kind: InputKind) -> Reading:
        """What a statement's name stood for when it ran."""
        site, block = source.site, source.block
        first = self.read_at(block, name, block.id, site.at.order, kind)
        once = site.kind is SiteKind.FOR_TARGET and len(site.at.path) == 1
        if not site.at.in_loop or once or self.set_earlier_in_loop(source, name):
            return first
        # A later line of the loop can decide what the next iteration reads.
        end = self.ends[(block.id, site.at.statement)] + 1
        last = self.read_at(block, name, block.id, end, kind)
        return Reading(
            name=name,
            kind=kind,
            object_ids=tuple(dict.fromkeys((*first.object_ids, *last.object_ids))),
            limit=last.limit,
            reasons=tuple(sorted({*first.reasons, *last.reasons})),
        )

    def set_earlier_in_loop(self, source: Source, name: str) -> bool:
        """Whether every iteration binds the name before this statement reads it."""
        return any(
            other.site.name == name
            and not other.in_place
            and other.site.at.in_loop
            and other.site.at.statement == source.site.at.statement
            and other.order < source.order
            and source.site.at.path[: len(other.site.at.path)] == other.site.at.path
            for other in self.sources
            if other.block_id == source.block_id
        )

    def read_at(
        self, block: BlockFacts, name: str, inside: str, position: int, kind: InputKind
    ) -> Reading:
        """The objects behind a name at one source position, with doubts."""
        limit = (block.ordinal, position)
        binding = self.ledger.binding_at(name, inside, block.id, position)
        known = binding is None and name in (self.facts[inside].names_before or {})
        if known:
            binding = Binding((f"{name}#0",))
        found = self.ledger.resolve_before(name, binding, limit)
        reasons = set(found.reasons) - ({ChangeReason.NO_ROOT_PRODUCER} if known else set())
        return Reading(
            name, kind, binding.object_ids if binding else (), limit, tuple(sorted(reasons))
        )

    def inputs(self, source: Source) -> list[Reading]:
        """Everything a statement read, except the container that it changes."""
        site = source.site
        own = site.name if source.in_place else None
        found = [self.read(source, name, InputKind.DATA) for name in site.reads if name != own]
        found += [self.read(source, name, InputKind.CONTROL) for name in site.at.controls]
        skip = site.at.skip
        if skip is not None:  # whether an earlier line raised decides if this runs
            found += [self.read(source, name, InputKind.CONTROL) for name in skip.reads]
        called = (*site.called, *site.at.control_calls, *(skip.called if skip else ()))
        for block_id, name in sorted(self.ledger.program.global_reads(called)):
            found.append(self.read_global(source, block_id, name))
        return found

    def read_global(self, source: Source, inside: str, name: str) -> Reading:
        """A function looks a global up when it is called (local_repl.py:577)."""
        kind, at = InputKind.GLOBAL, source.site.at
        if inside == source.block_id:
            return self.read(source, name, kind)
        return self.read_at(source.block, name, inside, at.order, kind)

    def shown(self) -> list[tuple[tuple[str, int], Reading]]:
        """What each call that could write to the output was given, with the call's place."""
        found = []
        for block, call in self.shown_calls:
            at, targets = call.at, call.targets | call.callbacks
            called = {t.name for t in targets if t.kind is CallKind.DEFINITION}
            names = {(block.id, name) for name in (*call.arguments, *at.controls)}
            names |= self.ledger.program.global_reads((*called, *at.control_calls))
            ends = [at.order]
            if at.in_loop:  # a later line can decide what the next iteration shows
                ends.append(self.ends[(block.id, at.statement)] + 1)
            found += [
                ((block.id, at.order), self.read_at(block, name, inside, end, InputKind.DATA))
                for inside, name in sorted(names)
                for end in ends
            ]
        return found

    @cached_property
    def shown_calls(self) -> list[tuple[BlockFacts, Call]]:
        """Calls that could have written to a block's recorded output.

        A failed block returns what it printed before the exception (local_repl.py:591).
        """
        found = []
        for block in self.ledger.block_facts:
            scope = self.ledger.program.blocks.get(block.id)
            if scope is None:
                continue
            shown = [
                call
                for call in sorted(scope.calls, key=lambda call: call.at.order)
                if self.ledger.program.can_show(call)
                and (block.has_result or block.reached is None or call.at.order <= block.reached)
            ]
            if block.status is BlockStatus.FAILED:
                shown = self.before_exception(block, scope, shown)
            found += [(block, call) for call in shown]
        return found

    def before_exception(self, block: BlockFacts, scope: Scope, calls: list[Call]) -> list[Call]:
        """Leave out calls that the recorded output shows were never reached.

        Each plain `print` writes at least one line break, so an output with too few of them
        ends before a later call. Everything else stays possible.
        """
        result = next((e for e in self.ledger.events if e.id in block.evidence_ids[1:]), None)
        output = result.raw.get("stdout") if result else None
        if not isinstance(output, str):
            return calls
        if not output:
            return []
        if "stdout" in scope.attributes:  # the block may have redirected its output
            return calls
        found, earlier = [], set()  # plain prints that must have run before a call
        for call in calls:
            node = call.at.node
            line = node in scope.tree.body and is_plain_print(node, call)
            if output.count("\n") >= len(earlier | ({node} if line else set())):
                found.append(call)
            if line:
                earlier.add(node)
        return found

    def makers(self, reading: Reading) -> list[Source]:
        """Statements behind the objects of a reading, up to the revision that was read."""
        return [
            source
            for object_id in reading.object_ids
            for source in self.by_object.get(object_id, ())
            if source.order < reading.limit and source.site.kind is not SiteKind.OTHER
        ]

    def trace(self, readings: Iterable[Reading]) -> Trace:
        """Every earlier statement behind these readings, with all doubt met on the way."""
        waiting = list(readings)
        sources: set[Source] = set()
        objects: set[str] = set()
        reasons: set[ChangeReason] = set()
        while waiting:
            reading = waiting.pop()
            objects.update(reading.object_ids)
            reasons.update(reading.reasons)
            for source in self.makers(reading):
                if source not in sources:
                    sources.add(source)
                    waiting += self.inputs(source)
        return Trace(frozenset(sources), frozenset(objects), tuple(sorted(reasons)))

    # Observed values

    def latest(self, object_id: str, limit: tuple[int, int]) -> Version | None:
        """The newest evidenced version before a point."""
        found = [v for v in self.ledger.versions if v.object_id == object_id and v.order < limit]
        return max(found, key=lambda version: version.order, default=None)

    def resolution(self, reading: Reading, object_id: str) -> Resolution:
        return self.ledger.resolve_before(reading.name, Binding((object_id,)), reading.limit)

    def observed(self, object_id: str, limit: tuple[int, int]) -> Any | None:
        """The recorded value of an object at one revision, or None when no snapshot shows it."""
        value = self.snapshot(object_id, limit)
        marked = isinstance(value, Mapping) and set(value) == {"unobserved"}
        return None if marked else value

    def snapshot(self, object_id: str, limit: tuple[int, int]) -> Any | None:
        """The first later snapshot that shows this version unchanged."""
        name = supplied(object_id)
        if name is not None:
            block = self.facts_by_ordinal[limit[0]]
            return (block.names_before or {}).get(name)
        version = self.latest(object_id, limit)
        if version is None:
            return None
        for block in self.ledger.block_facts[version.order[0] :]:
            end = (block.ordinal + 1, 0)
            if self.latest(object_id, end) != version or any(
                version.order < change.order < end
                and (object_id in change.object_ids or not (change.object_ids or change.binding))
                for change in self.ledger.changes
            ):
                return None  # changed again, or possibly, before any snapshot
            if block.status is not BlockStatus.COMPLETED or not block.has_result:
                continue
            for name, binding in self.ledger.namespaces[block.id].items():
                kept = name_persists(name, block.names_after)
                if binding == Binding((object_id,)) and kept and name in (block.names_after or {}):
                    return block.names_after[name]
        return None

    @cached_property
    def facts_by_ordinal(self) -> Mapping[int, BlockFacts]:
        return {block.ordinal: block for block in self.ledger.block_facts}
