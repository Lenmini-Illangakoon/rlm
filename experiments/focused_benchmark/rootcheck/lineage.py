"""What each recorded statement read, at the revision it read (P0 §2.5, v3.3 §3.5).

Readings follow source order inside a block, never the current value. A function reads the
globals of its defining block. Doubt about an input stays with everything built from it.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cached_property
from typing import Any

from .bindings import Site, SiteKind
from .ledger import Ledger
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
    DATA = "DATA"
    CONTROL = "CONTROL"  # read by a condition that decides whether the statement runs
    GLOBAL = "GLOBAL"  # read by a called function in its defining block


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
    sources: frozenset[Source]
    object_ids: frozenset[str]
    reasons: tuple[ChangeReason, ...]


def supplied(object_id: str) -> str | None:
    """The name behind an object that no root statement made, such as the loaded context."""
    name, _, revision = object_id.rpartition("#")
    return name if revision == "0" else None


class Lineage:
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
