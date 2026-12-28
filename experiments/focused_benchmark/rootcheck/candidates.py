"""Classifier candidates, provisional result-risk rows and fallback attribution (Step 3).
Prepares Questions A and B: P0 §4 conditions 1, 2, 3 and 5, v3.3 §6.2. Attribution says
which records came from a function's final default. It follows structure and execution
evidence, never a label or a name.
"""

import ast
import sys
from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import cached_property
from typing import Any

from .alignment import Alignment, AlignmentStatus, align_items, align_lines, part_of
from .bindings import Container, IterationForm, SiteKind
from .derivation import SUBMISSION, Deriver
from .evaluator import Unknown, holds
from .ledger import ProposalPrefix
from .lineage import InputKind, Lineage, Reading, Source, Trace
from .models import ResultVersion
from .names import CallKind, Definition, DefinitionKind, Target, own_nodes
from .search import Search, search_window
from .versions import BlockStatus, ChangeReason

# Behind an answer, these could hide the use of any earlier result.
UNKNOWN_CODE = {
    ChangeReason.CODE_UNAVAILABLE,
    ChangeReason.OPAQUE_CODE,
    ChangeReason.UNRESOLVED_CALL,
}
PLAIN_DECORATORS = {"classmethod", "staticmethod"}  # they leave the returned value alone


class CandidateReason(StrEnum):
    """Why a function does not qualify, or is not settled."""

    NO_UNCONDITIONAL_DEFAULT = "NO_UNCONDITIONAL_DEFAULT"  # Condition 1: no final constant default.
    OTHER_RETURN_NOT_A_CATEGORY = "OTHER_RETURN_NOT_A_CATEGORY"  # Condition 2: non-text return.
    FEWER_THAN_TWO_OTHER_CATEGORIES = "FEWER_THAN_TWO_OTHER_CATEGORIES"  # Condition 2 fails.
    DEFAULT_RETURNED_ELSEWHERE = "DEFAULT_RETURNED_ELSEWHERE"  # Condition 3: default not unique.
    NOT_A_PLAIN_FUNCTION = "NOT_A_PLAIN_FUNCTION"  # Generator, coroutine or altered by decorator.
    NOT_EXECUTED = "NOT_EXECUTED"  # Nothing in the window calls it.
    EXECUTION_UNKNOWN = "EXECUTION_UNKNOWN"  # It may have run; not shown.


class CandidateStatus(StrEnum):
    """Whether a function is a fallback classifier that ran."""

    QUALIFIES = "QUALIFIES"  # Conditions 1 to 3 hold and it ran.
    REJECTED = "REJECTED"  # A condition fails, or it never ran.
    UNCERTAIN = "UNCERTAIN"  # The structure fits but execution is not shown.


class CandidateSet(StrEnum):
    """The outcome of the candidate search as a whole."""

    FOUND = "FOUND"  # At least one candidate is not rejected.
    EMPTY = "EMPTY"  # Complete search, none. Never "verified" (P0 §2.2).
    INDETERMINATE = "INDETERMINATE"  # Incomplete search or nothing to rule out.


class AttributionStatus(StrEnum):
    """Whether stored results can be traced to their producer."""

    ESTABLISHED = "ESTABLISHED"  # Stored items are traced to this producer.
    INDETERMINATE = "INDETERMINATE"  # Producer, version or items are not settled.


class AttributionReason(StrEnum):
    """Why attribution is not established."""

    PENDING_DERIVATION = "pending Step 4 derivation"  # Value unobserved, not derived yet (P0 §2.4).
    DERIVATION_UNRESOLVED = "DERIVATION_UNRESOLVED"  # Derivation ran and could not settle it.
    DERIVATION_DISAGREES = "DERIVATION_DISAGREES"  # A snapshot contradicts the derived value.
    UNSETTLED_VERSION = "UNSETTLED_VERSION"  # The result itself.
    UNSETTLED_INPUT = "UNSETTLED_INPUT"  # Something it was built from.
    SEVERAL_PRODUCERS = "SEVERAL_PRODUCERS"  # Items may come from another source.
    OUTPUT_NOT_STORED = "OUTPUT_NOT_STORED"  # No readable place in a stored item.
    VALUE_NOT_RETURNED = "VALUE_NOT_RETURNED"  # A stored value the function cannot return.
    ALIGNMENT_LOSS = "ALIGNMENT_LOSS"  # Source records are missing (P0 §2.3).
    ALIGNMENT_UNRESOLVED = "ALIGNMENT_UNRESOLVED"  # Records cannot be matched (P0 §2.3).


ALIGNMENT_REASONS = {
    AlignmentStatus.LOSS: AttributionReason.ALIGNMENT_LOSS,
    AlignmentStatus.UNRESOLVED: AttributionReason.ALIGNMENT_UNRESOLVED,
}


@dataclass(frozen=True)
class Candidate:
    """An executed or possibly executed root function that returns string constants."""

    definition_id: str
    status: CandidateStatus
    reasons: tuple[CandidateReason, ...]


@dataclass(frozen=True)
class ResultRow:
    """One result version linked to one candidate's fallback risk, before Questions A to D.
    Attribution says nothing about relevance, correctness or verification.
    """

    candidate_id: str
    version: ResultVersion | None  # the revision that was read, None when none is evidenced
    status: AttributionStatus
    reasons: tuple[AttributionReason, ...]
    doubts: tuple[ChangeReason, ...]  # unsettled versions behind the reasons
    path: tuple[int | str, ...] | None  # place of the category inside a stored item
    items: int | None  # number of stored items
    fallback_positions: tuple[int, ...] | None  # None unless attribution is established
    alignment: tuple[Alignment, ...]  # from the result back to its source
    read_by: tuple[tuple[str, int], ...]  # (block, source position) of each reader
    printed_by: tuple[tuple[str, int], ...]  # calls that could have shown something built from it
    lost: bool  # only failed blocks held it, so no name of it persists
    evidence_ids: tuple[str, ...]


class SetAsideReason(StrEnum):
    """Why a settled result is not a producer for this proposal."""

    OVERWRITTEN_BEFORE_USE = "OVERWRITTEN_BEFORE_USE"  # Replaced before anything read it.
    STALE = "STALE"  # An earlier attempt, not behind the answer.
    UNUSED = "UNUSED"  # Nothing recorded reads or prints it.


@dataclass(frozen=True)
class SetAside:
    """A settled result that is not a producer for this proposal (P0 §2.5).
    A row is kept if attribution is uncertain (v3.3 §6.1 step 1), or if the result was
    printed, even by a failed block: a typed answer could copy it.
    """

    candidate_id: str
    version: ResultVersion | None
    reason: SetAsideReason
    replaced_by: ResultVersion | None


@dataclass(frozen=True)
class Extraction:
    """The candidate search and provisional rows for one proposal."""

    proposal_id: str
    search: Search
    candidates: tuple[Candidate, ...]
    rows: tuple[ResultRow, ...]
    set_aside: tuple[SetAside, ...]

    @property
    def candidate_set(self) -> CandidateSet:
        """EMPTY needs a complete search; otherwise the set is unknown."""
        if any(item.status is not CandidateStatus.REJECTED for item in self.candidates):
            return CandidateSet.FOUND
        return CandidateSet.EMPTY if self.search.complete else CandidateSet.INDETERMINATE


@dataclass(frozen=True)
class Output:
    """Where one statement puts a candidate's result. `path` is None when that is unreadable."""

    path: tuple[int | str, ...] | None
    certain: bool = True


Reader = tuple[tuple[str, int], Reading]  # the reader's (block, source position)


def structure_problems(definition: Definition, node: ast.AST) -> list[CandidateReason]:
    """P0 §4 conditions 1 to 3 on the text of a function."""
    found = []
    final = node.body[-1]
    direct = [item for item in definition.returns if item.unconditional]
    texts = [item.text for item in definition.returns]
    ends = isinstance(final, ast.Return) and len(direct) == 1 and direct[0].text is not None
    if not ends:
        found.append(CandidateReason.NO_UNCONDITIONAL_DEFAULT)
    if None in texts:
        found.append(CandidateReason.OTHER_RETURN_NOT_A_CATEGORY)
    if ends:
        default = direct[0].text
        others = [text for text in texts if text is not None]
        others.remove(default)
        if default in others:
            found.append(CandidateReason.DEFAULT_RETURNED_ELSEWHERE)
        if len(set(others)) < 2:
            found.append(CandidateReason.FEWER_THAN_TWO_OTHER_CATEGORIES)
    decorated = any(getattr(d, "id", None) not in PLAIN_DECORATORS for d in node.decorator_list)
    yields = any(isinstance(child, (ast.Yield, ast.YieldFrom)) for child in own_nodes(node))
    if decorated or yields or isinstance(node, ast.AsyncFunctionDef):
        found.append(CandidateReason.NOT_A_PLAIN_FUNCTION)
    return found


class Extractor:
    """Finds candidates and follows their results within the frozen prefix."""

    def __init__(self, prefix: ProposalPrefix, deriver: Deriver | None = None):
        self.prefix, self.ledger, self.deriver = prefix, prefix.ledger, deriver
        self.lineage = Lineage(prefix.ledger)
        self.catalogue = self.ledger.program.catalogue
        self.search = search_window(self.ledger)
        self.reach: dict[tuple[str, ...], set[str]] = {}

    def extract(self) -> Extraction:
        candidates = self.candidates()
        rows: list[ResultRow] = []
        aside: list[SetAside] = []
        for item in candidates:
            if item.status is not CandidateStatus.REJECTED:
                found = CandidateResults(self, item.definition_id)
                rows += found.rows
                aside += found.set_aside
        return Extraction(
            self.prefix.proposal_id, self.search, candidates, tuple(rows), tuple(aside)
        )

    # Candidates

    def candidates(self) -> tuple[Candidate, ...]:
        """Judge each category-returning function on structure and execution."""
        found = []
        for definition in self.ledger.definitions:
            texts = [item.text for item in definition.returns if item.text is not None]
            if definition.kind is not DefinitionKind.FUNCTION or not texts:
                continue
            reasons = structure_problems(definition, self.catalogue.nodes[definition.id])
            status = CandidateStatus.REJECTED if reasons else CandidateStatus.QUALIFIES
            execution = self.execution(definition.id)
            if execution is not None:
                reasons.append(execution)
                if execution is CandidateReason.NOT_EXECUTED:
                    status = CandidateStatus.REJECTED
                elif status is CandidateStatus.QUALIFIES:
                    status = CandidateStatus.UNCERTAIN
            found.append(Candidate(definition.id, status, tuple(reasons)))
        return tuple(found)

    def execution(self, definition_id: str) -> CandidateReason | None:
        """None when a call is evidenced, else why execution is not shown."""
        if any(c.evidenced and c.definition_ids == (definition_id,) for c in self.ledger.calls):
            return None
        if definition_id in self.search.reachable_ids or not self.search.complete:
            return CandidateReason.EXECUTION_UNKNOWN
        return CandidateReason.NOT_EXECUTED

    def reaches(self, called: tuple[str, ...], candidate_id: str) -> bool:
        if called not in self.reach:
            self.reach[called] = set(self.ledger.program.reachable(called)) if called else set()
        return candidate_id in self.reach[called]

    @cached_property
    def answer(self) -> Trace | None:
        """Everything behind the submitted content, or None when that cannot be told."""
        end = (self.lineage.facts[self.prefix.block_id].ordinal + 1, 0)
        writes = [
            source
            for source in self.lineage.by_object.get("answer#0", ())
            if source.order < end and source.site.key != "ready"
        ]
        last = max(writes, key=lambda source: source.order, default=None)
        if last is None or last.version is None:
            return None
        trace = self.lineage.trace(self.lineage.inputs(last))
        return None if UNKNOWN_CODE & set(trace.reasons) else trace

    def known(self, object_id: str, limit: tuple[int, int]) -> Any | None:
        """The recorded value at one revision, or else the derived one."""
        found = self.lineage.observed(object_id, limit)
        if found is None and self.deriver is not None:
            return self.deriver.value(object_id, limit)
        return found

    @cached_property
    def shown(self) -> list[Reader]:
        return self.lineage.shown()

    @cached_property
    def objects_shown(self) -> dict[tuple[str, int], tuple[tuple[int, int], frozenset[str]]]:
        """For each call that could have printed: its limit, and every object behind its input."""
        given: dict[tuple[str, int], list[Reading]] = {}
        for place, reading in self.shown:
            given.setdefault(place, []).append(reading)
        return {
            place: (max(r.limit for r in found), self.lineage.trace(found).object_ids)
            for place, found in given.items()
        }

    def printed_by(self, object_id: str, first: tuple[int, int]) -> tuple[tuple[str, int], ...]:
        """Calls that could have shown the object, or something built from it, once it was filled."""
        return tuple(
            place
            for place, (limit, objects) in self.objects_shown.items()
            if object_id in objects and first < limit
        )

    @property
    def pending(self) -> AttributionReason:
        """Why a value is missing: derivation has not run yet, or it ran and failed."""
        waiting, failed = (
            AttributionReason.PENDING_DERIVATION,
            AttributionReason.DERIVATION_UNRESOLVED,
        )
        return waiting if self.deriver is None else failed

    def current(self, object_id: str) -> bool:
        """Whether a name still points to the object when the answer is captured."""
        names = self.ledger.namespaces[self.prefix.block_id].values()
        return any(object_id in binding.object_ids for binding in names)


class CandidateResults:
    """Follows one candidate's results from its calls to the code that reads them."""

    def __init__(self, extractor: Extractor, candidate_id: str):
        self.extractor, self.candidate_id = extractor, candidate_id
        self.lineage = extractor.lineage
        self.ledger = extractor.ledger
        definition = extractor.catalogue.definitions[candidate_id]
        self.texts = {item.text for item in definition.returns}
        self.default = next(item.text for item in definition.returns if item.unconditional)
        self.outputs: dict[Source, list[Output]] = {}
        for source in self.lineage.sources:
            if source.site.kind is not SiteKind.OTHER and source.skipped is None:
                found = self.locate(source, ())
                if found:
                    self.outputs[source] = found
        self.rows: list[ResultRow] = []
        self.set_aside: list[SetAside] = []
        for object_id in dict.fromkeys(i for source in self.outputs for i in source.object_ids):
            self.follow(object_id)
        self.keep_unstored()

    def locate(self, source: Source, seen: tuple[Source, ...]) -> list[Output]:
        """Every place where a statement stores this candidate's result."""
        site, found = source.site, []
        direct = [p for p in site.parts if p.definition_id is not None]
        for part in direct:
            if part.definition_id == self.candidate_id:
                found.append(Output(part.path))
        for part in site.parts:
            if part.name is not None:
                reading = self.lineage.read(source, part.name, InputKind.DATA)
                for maker in self.lineage.makers(reading):
                    if maker.in_place or maker in seen or maker is source:
                        continue
                    if maker.site.kind is not SiteKind.ASSIGN:
                        continue
                    for inner in self.locate(maker, (*seen, source)):
                        certain = inner.certain and len(reading.object_ids) == 1
                        path = None if inner.path is None else (*part.path, *inner.path)
                        found.append(Output(path, certain))
        if not found and self.extractor.reaches(
            (*site.called, *site.at.control_calls, *(site.at.skip.called if site.at.skip else ())),
            self.candidate_id,
        ):
            found.append(Output(None))
        return found

    # Following one object

    def creates(self, source: Source, object_id: str) -> bool:
        return not source.in_place and object_id.rpartition("#")[0] == source.site.name

    def follow(self, object_id: str) -> None:
        """Decide whether one stored result gets rows or is set aside."""
        makers = self.lineage.by_object[object_id]
        own = [source for source in makers if source in self.outputs]
        if not any(source.in_place or self.creates(source, object_id) for source in own):
            return  # another name for an object that is followed already
        first = min(source.order for source in own)
        readers: dict[tuple[int, int] | None, list[Reader]] = {}
        for source in self.lineage.sources:
            if source in makers:
                continue  # the result's own statements, or one more name for it
            for reading in self.lineage.inputs(source):
                if object_id in reading.object_ids and first < reading.limit:
                    if not self.passes_on(source, reading, object_id):
                        place = (source.block_id, source.site.at.order)
                        key = self.revision(object_id, reading)
                        readers.setdefault(key, []).append((place, reading))
        shown: dict[tuple[int, int] | None, list[Reader]] = {}  # revisions that were only printed
        for place, reading in self.extractor.shown:
            if object_id in reading.object_ids and first < reading.limit:
                key = self.revision(object_id, reading)
                if key not in readers:
                    shown.setdefault(key, []).append((place, reading))
        answer = self.extractor.answer
        behind = answer is None or object_id in answer.object_ids
        if not readers and self.stored_elsewhere(object_id) and (behind or not shown):
            return
        printed = self.extractor.printed_by(object_id, first)
        lost = all(source.block.status is BlockStatus.FAILED for source in makers)
        rows = [
            replace(self.row(object_id, found), printed_by=printed, lost=lost)
            for found in [*readers.values(), *shown.values()] or [[]]
        ]
        if lost:  # no version names the block that made it
            made = tuple(sorted({i for source in own for i in source.block.evidence_ids}))
            rows = [replace(row, evidence_ids=made) for row in rows]
        in_use = readers and (behind or self.extractor.current(object_id))
        if in_use or printed:  # a typed answer could copy what was printed
            self.rows += rows
            return
        uncertain = [row for row in rows if row.status is AttributionStatus.INDETERMINATE]
        if uncertain and not lost:  # setting it aside would hide a possible risk
            self.rows += uncertain
        else:
            self.put_aside(object_id, SetAsideReason.STALE if readers else None)

    def revision(self, object_id: str, reading: Reading) -> tuple[int, int] | None:
        version = self.lineage.latest(object_id, reading.limit)
        return version.order if version else None

    def keep_unstored(self) -> None:
        """Keep a row for calls whose result no statement stores, such as `print(f(x))`."""
        stored = {(source.block_id, source.site.at.statement) for source in self.outputs}
        calls = [
            (block, call)
            for block in self.ledger.block_facts
            if block.id in self.ledger.program.blocks
            for call in self.ledger.program.blocks[block.id].calls
            if (block.id, call.at.statement) not in stored
            and (block.has_result or block.reached is None or call.at.order <= block.reached)
            and self.extractor.reaches(
                tuple(sorted(t.name for t in call.targets | call.callbacks if self.written(t))),
                self.candidate_id,
            )
        ]
        shown = {(b.id, call.at.leaf): call.at.order for b, call in self.lineage.shown_calls}
        kept = [
            (block, call)
            for block, call in calls
            if block.status is not BlockStatus.FAILED or (block.id, call.at.leaf) in shown
        ]
        if not kept and (self.rows or self.set_aside or self.outputs):
            return
        found = kept or calls
        places = {(block.id, call.at.leaf) for block, call in found}
        self.rows.append(
            ResultRow(
                candidate_id=self.candidate_id,
                version=None,
                status=AttributionStatus.INDETERMINATE,
                reasons=(AttributionReason.OUTPUT_NOT_STORED,),
                doubts=(),
                path=None,
                items=None,
                fallback_positions=None,
                alignment=(),
                read_by=(),
                printed_by=tuple((key[0], shown[key]) for key in sorted(places & shown.keys())),
                lost=bool(found) and all(b.status is BlockStatus.FAILED for b, _ in found),
                evidence_ids=tuple(sorted({i for block, _ in found for i in block.evidence_ids})),
            )
        )

    @staticmethod
    def written(target: Target) -> bool:
        return target.kind is CallKind.DEFINITION

    def passes_on(self, source: Source, reading: Reading, object_id: str) -> bool:
        """Whether a reader only stores the result in a container, which gets its own row."""
        names = {part.name for part in source.site.parts}
        made = any(self.creates(s, object_id) for s in self.lineage.by_object[object_id])
        plain = made and not any(s.in_place for s in self.lineage.by_object[object_id])
        return (
            plain
            and reading.kind is InputKind.DATA
            and reading.name in names
            and any(output.path is not None for output in self.outputs.get(source, ()))
        )

    def stored_elsewhere(self, object_id: str) -> bool:
        return any(
            self.passes_on(source, reading, object_id)
            for source in self.outputs
            for reading in self.lineage.inputs(source)
            if object_id in reading.object_ids
        )

    def put_aside(self, object_id: str, reason: SetAsideReason | None) -> None:
        """Set a result aside with a reason, or keep a row if none applies."""
        name = object_id.rpartition("#")[0]
        made = max(s.order for s in self.lineage.by_object[object_id] if s in self.outputs)
        later = [
            source
            for source in self.lineage.sources
            if source.site.name == name
            and not source.in_place
            and source.order > made
            and source.version is not None
            and object_id not in source.object_ids
            and source.block.status is not BlockStatus.FAILED  # its bindings were lost
        ]
        replaced = later[0].version if later else None
        if reason is None:
            unused, overwritten = SetAsideReason.UNUSED, SetAsideReason.OVERWRITTEN_BEFORE_USE
            reason = overwritten if replaced else unused
        version = self.lineage.latest(object_id, (len(self.ledger.block_facts), 0))
        self.set_aside.append(
            SetAside(
                candidate_id=self.candidate_id,
                version=version.id if version else None,
                reason=reason,
                replaced_by=replaced.id if replaced else None,
            )
        )

    # One row

    def row(self, object_id: str, readers: list[Reader]) -> ResultRow:
        """Build one provisional row. Any doubt blocks attribution."""
        unread = self.unread(object_id)
        limit = min((reading.limit for _, reading in readers), default=unread.limit)
        makers = [
            s
            for s in self.lineage.by_object[object_id]
            if s.order < limit and s.skipped is None and s.site.kind is not SiteKind.OTHER
        ]
        reasons: set[AttributionReason] = set()
        path = self.single_path(object_id, makers, reasons)

        doubts: set[ChangeReason] = set()
        for reading in [reading for _, reading in readers] or [unread]:
            own = self.lineage.resolution(reading, object_id).reasons
            doubts.update(own, reading.reasons)
        if doubts:
            reasons.add(AttributionReason.UNSETTLED_VERSION)
        inputs = [item for source in makers for item in self.lineage.inputs(source)]
        behind = set(self.lineage.trace(inputs).reasons)
        if behind:
            reasons.add(AttributionReason.UNSETTLED_INPUT)

        steps = self.alignment(object_id, limit, path)
        reasons |= {ALIGNMENT_REASONS[s.status] for s in steps if s.status in ALIGNMENT_REASONS}
        if any(step.status is AlignmentStatus.PENDING for step in steps):
            reasons.add(self.extractor.pending)
        deriver = self.extractor.deriver
        if deriver is not None and not deriver.agrees(object_id):
            reasons.add(AttributionReason.DERIVATION_DISAGREES)

        values = self.values(object_id, makers, limit, path, reasons)
        version = self.lineage.latest(object_id, limit)
        fallback = None
        # Fallback positions are given only when nothing is in doubt.
        if not reasons and values is not None:
            fallback = tuple(i for i, value in enumerate(values) if value == self.default)
        evidence = {i for s in makers if s.version for i in s.version.evidence_ids}
        status = AttributionStatus.INDETERMINATE if reasons else AttributionStatus.ESTABLISHED
        return ResultRow(
            candidate_id=self.candidate_id,
            version=version.id if version else None,
            status=status,
            reasons=tuple(sorted(reasons)),
            doubts=tuple(sorted(doubts | behind)),
            path=path,
            items=len(values) if values is not None else None,
            fallback_positions=fallback,
            alignment=tuple(steps),
            read_by=tuple(sorted({place for place, _ in readers})),
            printed_by=(),
            lost=False,
            evidence_ids=tuple(sorted(evidence)),
        )

    def unread(self, object_id: str) -> Reading:
        """The result as it stands at the proposal, or at the content write it was put in."""
        limit = (len(self.ledger.block_facts) - 1, sys.maxsize)
        if object_id == SUBMISSION:
            last = max(s.order for s in self.lineage.by_object[object_id] if s in self.outputs)
            limit = (last[0], last[1] + 1)
        name = object_id.rpartition("#")[0]
        return Reading(name, InputKind.DATA, (object_id,), limit, ())

    def single_path(
        self, object_id: str, makers: list[Source], reasons: set[AttributionReason]
    ) -> tuple[int | str, ...] | None:
        """The one place that always holds this candidate's result, and nothing else does."""
        added = [source for source in makers if source.in_place]
        makes = [source for source in makers if self.creates(source, object_id)]
        if added:
            starts_empty = all(
                source.site.empty
                or source.site.container in (Container.GROUPED_LISTS, Container.GROUPED_SETS)
                for source in makes
            )
            if not makes or not starts_empty:
                reasons.add(AttributionReason.SEVERAL_PRODUCERS)
        found = [output for source in added or makes for output in self.outputs.get(source, ())]
        if any(source not in self.outputs for source in added or makes):
            reasons.add(AttributionReason.SEVERAL_PRODUCERS)
        if any(not output.certain for output in found):
            reasons.add(AttributionReason.SEVERAL_PRODUCERS)
        paths = {output.path for output in found}
        if len(paths) != 1 or None in paths:
            reasons.add(AttributionReason.OUTPUT_NOT_STORED)
            return None
        return next(iter(paths))

    def values(
        self,
        object_id: str,
        makers: list[Source],
        limit: tuple[int, int],
        path: tuple[int | str, ...] | None,
        reasons: set[AttributionReason],
    ) -> list[str] | None:
        """The stored categories, read from a snapshot of this revision."""
        if path is None:
            return None
        repeated = not any(s.in_place for s in makers) and any(s.site.at.in_loop for s in makers)
        observed = self.extractor.known(object_id, limit)
        if observed is None or repeated:  # a loop variable only shows its last value
            reasons.add(self.extractor.pending)
            return None
        items = observed if any(source.in_place for source in makers) else (observed,)
        try:
            values = [part_of(item, path) for item in items]
        except (LookupError, TypeError):
            reasons.add(self.extractor.pending)
            return None
        if any(value not in self.texts for value in values if isinstance(value, str)):
            reasons.add(AttributionReason.VALUE_NOT_RETURNED)
        if not all(isinstance(value, str) for value in values):
            reasons.add(self.extractor.pending)
            return None
        return values

    # Alignment

    def alignment(
        self, object_id: str, limit: tuple[int, int], path: tuple[int | str, ...] | None
    ) -> list[Alignment]:
        """Check each loop that fills the result, back to the first source it can follow."""
        steps: list[Alignment] = []
        seen = set()
        while object_id not in seen:
            seen.add(object_id)
            added = [
                source
                for source in self.lineage.by_object.get(object_id, ())
                if source.in_place and source.order < limit and source.skipped is None
            ]
            if not any(source.site.at.in_loop for source in added):
                break
            step, following = self.align(object_id, limit, added, path)
            steps.append(step)
            if following is None:
                break
            object_id, limit, path = following.object_ids[0], following.limit, None
        return steps

    def align(
        self,
        object_id: str,
        limit: tuple[int, int],
        added: list[Source],
        path: tuple[int | str, ...] | None,
    ) -> tuple[Alignment, Reading | None]:
        """Check one loop, and give the list it went through."""
        unresolved = Alignment(AlignmentStatus.UNRESOLVED)
        targets = self.loop_targets(added[0])
        if len(added) != 1 or len({target.site.at.path for target in targets}) != 1:
            return unresolved, None  # several stores, nested loops or a loop without targets
        loop = targets[0]
        iterates = loop.site.iterates
        if iterates is None:
            return unresolved, None
        reading = self.lineage.read(loop, iterates.name, InputKind.DATA)
        if len(reading.object_ids) != 1:
            return unresolved, None
        source = self.extractor.known(reading.object_ids[0], reading.limit)
        items = self.extractor.known(object_id, limit)
        partial = holds([source, items], Unknown)
        if source is None or partial or not isinstance(items, tuple):
            return Alignment(AlignmentStatus.PENDING), reading
        if iterates.form is IterationForm.TEXT_LINES or self.cut_from_text(reading):
            lines = source.splitlines() if isinstance(source, str) else source
            plain = [self.without(item, path) for item in items]
            step = align_lines(lines, plain)
            filtered = self.is_filtered(added[0], loop)
            return (step if filtered else self.explain(step, added[0], loop)), None
        if not isinstance(source, tuple):
            return unresolved, None
        carried = self.carried(added[0], targets) if iterates.form is IterationForm.ITEMS else []
        skips = added[0].site.at.skip != loop.site.at.skip
        filtered = self.is_filtered(added[0], loop) and not skips
        step = align_items(source, items, carried, filtered)
        return self.explain(step, added[0], loop), reading

    @staticmethod
    def is_filtered(store: Source, loop: Source) -> bool:
        """Whether a condition inside the loop decides which records are stored."""
        at, outer = store.site.at, loop.site.at
        return (at.controls, at.control_calls) != (outer.controls, outer.control_calls)

    def explain(self, step: Alignment, store: Source, loop: Source) -> Alignment:
        """A loss behind a skipping `try` waits for Step 4 when the skip can be rebuilt.

        The observer records no caught exception, so the handler alone never proves a skip.
        """
        skip = store.site.at.skip
        if step.status is not AlignmentStatus.LOSS or skip in (None, loop.site.at.skip):
            return step
        controls = [r for r in self.lineage.inputs(store) if r.kind is not InputKind.DATA]
        if not skip.rebuildable or self.lineage.trace(controls).reasons:
            return step
        return self.rebuilt(replace(step, status=AlignmentStatus.PENDING), store, loop)

    def rebuilt(self, step: Alignment, store: Source, loop: Source) -> Alignment:
        """Name the skipped records when the derivation accounts for every missing one."""
        deriver, at = self.extractor.deriver, store.site.at
        found = deriver and deriver.loop(store.block_id, at.statement, store.site.name)
        if not found or len(loop.site.at.path) != 1 or len(found.stored) != step.outputs:
            return step
        missing = set(range(found.records)) - set(found.stored)
        filtered = self.is_filtered(store, loop)
        if not found.skipped or not (filtered or missing <= set(found.skipped)):
            return step
        return replace(step, status=AlignmentStatus.SKIPPED, skipped=found.skipped)

    def loop_targets(self, store: Source) -> list[Source]:
        path = store.site.at.path
        return [
            source
            for source in self.lineage.sources
            if source.block_id == store.block_id
            and source.site.kind is SiteKind.FOR_TARGET
            and source.site.at.statement == store.site.at.statement
            and path[: len(source.site.at.path)] == source.site.at.path
        ]

    def cut_from_text(self, reading: Reading) -> bool:
        """Whether a list was made by cutting a text into lines."""
        makers = self.lineage.makers(reading)
        return len(makers) == 1 and (
            makers[0].site.iterates is not None
            and makers[0].site.iterates.form is IterationForm.TEXT_LINES
        )

    @staticmethod
    def without(item: object, path: tuple[int | str, ...] | None) -> object:
        """A stored item without the category, which does not come from the source line."""
        if path and isinstance(item, tuple):
            return tuple(part for index, part in enumerate(item) if index != path[0])
        if path and isinstance(item, Mapping):
            return {key: part for key, part in item.items() if key != path[0]}
        return item

    def carried(
        self, store: Source, targets: list[Source]
    ) -> list[tuple[tuple[int, ...], tuple[int | str, ...]]]:
        """Pairs of (place in the source record, place in the stored item) kept unchanged."""
        found = []
        for part in store.site.parts:
            if part.name is not None:
                makers = self.lineage.makers(self.lineage.read(store, part.name, InputKind.DATA))
                if len(makers) == 1 and makers[0] in targets:
                    found.append((makers[0].site.index, part.path))
        return found


def extract_candidates(prefix: ProposalPrefix, deriver: Deriver | None = None) -> Extraction:
    """Candidates and provisional attribution for one proposal, from its frozen prefix only.

    Without a deriver, values that the observer did not record are left pending.
    """
    return Extractor(prefix, deriver).extract()
