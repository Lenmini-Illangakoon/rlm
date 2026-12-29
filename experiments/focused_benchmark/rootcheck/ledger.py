"""Evidence ledger: ordered events, root turns, blocks, proposals and result versions.
Steps 2 and 2a (P0 §2, v3.3 §3). `Event.raw` is recorded evidence; all else is derived.
A missing or unclear fact becomes a gap or an unresolved change. Nothing is filled in.
"""

import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from .bindings import Scope as CodeScope
from .models import Policy
from .names import Definition, Meanings
from .program import Program
from .versions import (
    Binding,
    BlockFacts,
    BlockStatus,
    CallRecord,
    ChangeReason,
    NameChange,
    Resolution,
    SkippedChange,
    UnresolvedChange,
    Version,
    VersionStatus,
    VersionTracker,
    name_persists,
    resolve_binding,
)

NATIVE_FIRST_TURN = 0  # rlm/core/rlm.py:420, `for i in range(self.max_iterations)`
OBSERVED_FIRST_TURN = 1  # observation.py:241, `logger.iteration_count + 1`

# local_repl.py:592 appends this after any exception inside a block.
EXCEPTION_TEXT = re.compile(r"\n[^\W\d]\w*: ")
COMPILE_ERROR = re.compile(r"\n(?:SyntaxError|IndentationError|TabError): ")
# Code with these words may write exception-like text to stderr itself.
STDERR_WRITERS = ("stderr", "traceback", "logging", "warn")
# Root events that show the run went on after a block, so its result should have been recorded.
RUN_CONTINUES = {"python_start", "iteration_selection", "actual_return", "node_failure"}

# Fields each event kind needs; a missing one is recorded as a gap.
REQUIRED_FIELDS = {
    "node_start": ("depth", "parent_node"),
    "python_start": ("code", "phase"),
    "python_result": ("final_answer", "locals", "phase", "stderr", "stdout"),
    "iteration_selection": ("code_block_count", "iteration", "response", "selected"),
    "candidate_capture": ("content",),
    "answer_write_attempt": ("key", "value"),
    "helper_start": ("batch", "helper", "inputs", "route"),
    "helper_return": ("helper", "result"),
    "recursive_dispatch": ("depth", "route"),
    "finalization_path": ("path",),
}


class LedgerError(ValueError):
    """The rows cannot be ordered, so no ledger can be built from them."""


class Scope(StrEnum):
    """Where an event was recorded. Only ROOT events are analysed."""

    ROOT = "ROOT"  # The root run.
    CHILD = "CHILD"  # A recursive child run.
    OUTSIDE = "OUTSIDE"  # Recorded outside any RLM node.
    HOST = "HOST"  # Harness event with no node or run order.
    UNKNOWN = "UNKNOWN"  # Its node cannot be identified.


class NonProposalKind(StrEnum):
    """Answers that are not proposals, so they can never be held (P0 §2.7)."""

    PLAIN_TEXT = "PLAIN_TEXT"  # A reply with text and no code.
    DEFAULT_ANSWER = "DEFAULT_ANSWER"  # A native fallback answer.
    UNSELECTED_CANDIDATE = "UNSELECTED_CANDIDATE"  # The turn never reached native selection.
    MISSING = "MISSING"  # The run holds no explicit proposal.


class GapCode(StrEnum):
    """Missing or inconsistent evidence that later stages must not read past."""

    HOST_EVENTS_UNORDERED = "HOST_EVENTS_UNORDERED"  # Host events cannot be ordered in the run.
    MISSING_FIELD = "MISSING_FIELD"  # An expected event field is absent.
    MISSING_EVENTS = "MISSING_EVENTS"  # Sequence numbers skip.
    UNKNOWN_NODE = "UNKNOWN_NODE"  # An event or parent node is not recorded.
    NO_SINGLE_ROOT = "NO_SINGLE_ROOT"  # The root run cannot be identified.
    MISSING_RESULT = "MISSING_RESULT"  # The run went on without the block's result.
    CODE_UNAVAILABLE = "CODE_UNAVAILABLE"  # Block code cannot be read.
    BLOCK_COUNT_MISMATCH = "BLOCK_COUNT_MISMATCH"  # The turn reports another number of blocks.
    TURN_NUMBER_MISMATCH = "TURN_NUMBER_MISMATCH"  # The recorded turn number differs.
    CANDIDATE_UNCERTAIN = "CANDIDATE_UNCERTAIN"  # A block's answer is not recorded.
    CAPTURE_UNMATCHED = "CAPTURE_UNMATCHED"  # Block answer differs from its last capture.
    CAPTURE_POSITION_UNKNOWN = "CAPTURE_POSITION_UNKNOWN"  # Capture has no place in the code.
    SELECTION_MISMATCH = "SELECTION_MISMATCH"  # Native choice differs from the mirrored one.


@dataclass(frozen=True)
class Gap:
    """One recorded problem with the evidence."""

    code: GapCode
    event_id: str | None = None
    detail: str = ""


@dataclass(frozen=True)
class Event:
    """One recorded event with the facts about its node."""

    id: str
    seq: int  # recorded order
    kind: str
    scope: Scope
    node: str | None
    parent: str | None
    depth: int | None
    action: str | None  # id of the enclosing action
    raw: Mapping[str, Any]


@dataclass(frozen=True)
class Node:
    """An RLM run confirmed by its own `node_start`, never by a route label or a dispatch."""

    id: str
    parent: str | None
    depth: int | None
    dispatch_id: str | None


@dataclass(frozen=True)
class HelperCall:
    """A root helper call and any child run it started."""

    start_id: str
    return_id: str | None
    block_id: str | None
    helper: str | None
    route_label: str | None
    dispatch_ids: tuple[str, ...]  # intent only
    child_node_ids: tuple[str, ...]  # confirmed child runs


@dataclass(frozen=True)
class Block:
    """One executed root code block."""

    id: str
    turn: int
    index: int
    status: BlockStatus
    result_id: str | None
    write_ids: tuple[str, ...]
    capture_ids: tuple[str, ...]  # successful ready captures
    helper_ids: tuple[str, ...]
    final_answer: str | None


@dataclass(frozen=True)
class Turn:
    """One root turn and its blocks."""

    number: int
    native_index: int
    block_ids: tuple[str, ...]
    selection_id: str | None  # None when the turn never reached native selection


@dataclass(frozen=True)
class Candidate:
    """The native choice within a turn. `capture_id` is None when it cannot be matched."""

    block_id: str
    capture_id: str | None
    content: str
    other_block_ids: tuple[str, ...]


@dataclass(frozen=True)
class Proposal:
    """An explicit answer that native selection would return (P0 §2.7)."""

    id: str
    turn: int
    candidate: Candidate


@dataclass(frozen=True)
class NonProposal:
    """An answer or ending that is not a proposal."""

    kind: NonProposalKind
    turn: int | None
    event_id: str | None


@dataclass(frozen=True)
class Ledger:
    """Everything read from one run's events, up to where the events were cut."""

    run: str
    root: str | None
    events: tuple[Event, ...]
    host_events: tuple[Event, ...]
    nodes: tuple[Node, ...]
    turns: tuple[Turn, ...]
    blocks: tuple[Block, ...]
    setup_block_ids: tuple[str, ...]
    helper_calls: tuple[HelperCall, ...]
    proposals: tuple[Proposal, ...]
    pending: Proposal | None  # answer of a last turn that native selection has not reached
    non_proposals: tuple[NonProposal, ...]
    versions: tuple[Version, ...]  # evidenced result revisions
    changes: tuple[UnresolvedChange, ...]  # possible changes that are not settled
    skipped: tuple[SkippedChange, ...]  # conditional appends shown not to run
    calls: tuple[CallRecord, ...]  # root calls to visible definitions
    definitions: tuple[Definition, ...]
    not_run: tuple[str, ...]  # blocks the REPL could not compile
    gaps: tuple[Gap, ...]
    repl: Mapping[str, Binding]  # names a next block would see
    namespaces: Mapping[str, Mapping[str, Binding]]  # names inside each block at its end
    history: Mapping[str, tuple[NameChange, ...]]  # how those names changed inside the block
    revisions: Mapping[tuple[int, int], Mapping[str, int]]  # by position, evidenced or not
    block_facts: tuple[BlockFacts, ...] = field(repr=False)
    program: Program = field(repr=False, compare=False)
    policy: Policy = field(repr=False)

    def event(self, event_id: str) -> Event:
        return next(event for event in self.events if event.id == event_id)

    def resolve(self, name: str, inside: str | None = None) -> Resolution:
        """Current version of a name at the end of this ledger.

        `inside` is the block doing the reading. Only that block sees names the REPL drops.
        """
        names = self.repl if inside is None else self.namespaces[inside]
        return resolve_binding(name, names.get(name), self.versions, self.changes)

    def resolve_global(
        self, definition_id: str, name: str, call: CallRecord | None = None
    ) -> Resolution:
        """What a function sees for a global name when it is called, or at the end without one.

        A function looks names up at call time in the namespace of the block that defined it
        (local_repl.py:577). Rebindings in later blocks are invisible to it, while changes to the
        same object are visible.
        """
        block_id = self.program.catalogue.definitions[definition_id].block_id
        if call is None:
            return self.resolve(name, inside=block_id)
        found = self.global_at(block_id, name, call, call.order[1])
        if call.loop_end is None:
            return found
        last = self.global_at(block_id, name, call, call.loop_end + 1)
        if last == found:
            return found
        # A later line of the loop changes what the next iteration sees.
        reasons = {*found.reasons, *last.reasons, ChangeReason.EXECUTION_UNKNOWN}
        return Resolution(VersionStatus.INDETERMINATE, found.version, tuple(sorted(reasons)))

    def global_at(self, block_id: str, name: str, call: CallRecord, position: int) -> Resolution:
        """Resolve a name of `block_id` using only what came before a position of the call."""
        binding = self.binding_at(name, block_id, call.block_id, position)
        return self.resolve_before(name, binding, (call.order[0], position))

    def binding_at(self, name: str, inside: str, reader: str, position: int) -> Binding | None:
        """What a name of block `inside` points to at a source position of block `reader`."""
        binding = None
        for item in self.history.get(inside, ()):
            if item.name == name and (reader != inside or item.order < position):
                binding = item.binding
        return binding

    def resolve_before(
        self, name: str, binding: Binding | None, limit: tuple[int, int]
    ) -> Resolution:
        """Resolve a binding from the versions and changes that came before `limit`."""
        return resolve_binding(
            name,
            binding,
            tuple(version for version in self.versions if version.order < limit),
            tuple(change for change in self.changes if change.order < limit),
        )


@dataclass(frozen=True)
class ProposalPrefix:
    """Everything recorded up to and including the effective capture, and nothing after it."""

    proposal_id: str
    capture_id: str
    block_id: str
    ledger: Ledger

    def resolve(self, name: str) -> Resolution:
        return self.ledger.resolve(name, inside=self.block_id)


def freeze(value: Any) -> Any:
    """A read-only copy, so that evidence cannot be changed later."""
    if isinstance(value, Mapping):
        return MappingProxyType({key: freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze(item) for item in value)
    return value


def ordered_events(rows: Iterable[Mapping[str, Any]]) -> tuple[list[Event], list[Event], str]:
    """Split rows by source and keep recorded order. Node facts are added later."""
    events: dict[str, list[Event]] = {"worker": [], "host": []}
    runs = set()
    for position, row in enumerate(rows, 1):
        if set(row) != {"source", "event"} or row["source"] not in events:
            raise LedgerError(f"row {position}: expected a worker or host event")
        source, raw = row["source"], freeze(row["event"])
        host = source == "host"
        missing = {"kind", "seq"} - set(raw) | (
            set() if host else {"event_id", "run_id"} - set(raw)
        )
        if missing:
            raise LedgerError(f"row {position}: missing {sorted(missing)}")
        if events[source] and raw["seq"] <= events[source][-1].seq:
            raise LedgerError(f"row {position}: {source} events are out of order")
        if not host:
            runs.add(raw["run_id"])
        events[source].append(
            Event(
                id=f"host:{raw['seq']:05d}" if host else raw["event_id"],
                seq=raw["seq"],
                kind=raw["kind"],
                scope=Scope.HOST if host else Scope.UNKNOWN,
                node=None,
                parent=None,
                depth=None,
                action=raw.get("action"),
                raw=raw,
            )
        )
    if len(runs) != 1:
        raise LedgerError(f"expected one run, found {len(runs)}")
    if len({event.id for event in events["worker"]}) != len(events["worker"]):
        raise LedgerError("repeated event id")
    return events["worker"], events["host"], runs.pop()


def block_status(
    code: str | None, result: Event | None, raised: bool, new_names: set[str]
) -> BlockStatus:
    """Whether a block completed, failed or cannot be told (local_repl.py:576-603)."""
    if raised:
        return BlockStatus.FAILED
    if result is None or type(result.raw.get("stderr")) is not str:
        return BlockStatus.INDETERMINATE
    if not EXCEPTION_TEXT.search(result.raw["stderr"]):
        return BlockStatus.COMPLETED  # an exception always leaves this text
    # A failed block never copies names back, so a new name shows that the block finished.
    if new_names:
        return BlockStatus.COMPLETED
    if code is None or any(word in code for word in STDERR_WRITERS):
        return BlockStatus.INDETERMINATE  # the block may have written that text itself
    return BlockStatus.FAILED


class LedgerBuilder:
    """Builds a ledger in order: fields, nodes, turns, proposals, then code."""

    def __init__(self, rows: Iterable[Mapping[str, Any]], policy: Policy):
        self.events, self.host_events, self.run = ordered_events(rows)
        self.gaps: list[Gap] = []
        self.by_id = {event.id: event for event in self.events}
        self.nodes: dict[str, Node] = {}
        self.root: str | None = None
        self.turns: list[Turn] = []
        self.blocks: list[Block] = []
        self.setup_block_ids: list[str] = []
        self.non_proposals: list[NonProposal] = []
        self.pending: Proposal | None = None
        self.policy = policy
        self.program = Program(policy)
        self.tracker = VersionTracker(self.run, self.program)
        self.block_facts: list[BlockFacts] = []
        self.not_run: list[str] = []
        self.snapshots: dict[str, tuple[Mapping[str, Any] | None, Mapping[str, Any] | None]] = {}

    def gap(self, code: GapCode, event_id: str | None = None, detail: str = "") -> None:
        self.gaps.append(Gap(code, event_id, detail))

    def build(self) -> Ledger:
        self.check_fields()
        self.identify_nodes()
        self.read_turns()
        proposals = self.read_proposals()
        self.read_bindings()
        return Ledger(
            run=self.run,
            root=self.root,
            events=tuple(self.events),
            host_events=tuple(self.host_events),
            nodes=tuple(self.nodes.values()),
            turns=tuple(self.turns),
            blocks=tuple(self.blocks),
            setup_block_ids=tuple(self.setup_block_ids),
            helper_calls=self.read_helpers(),
            proposals=proposals,
            pending=self.pending,
            non_proposals=tuple(self.non_proposals),
            versions=tuple(self.tracker.versions),
            changes=tuple(self.tracker.changes),
            skipped=tuple(self.tracker.skipped),
            calls=tuple(self.tracker.calls),
            definitions=self.program.definitions(),
            not_run=tuple(self.not_run),
            gaps=tuple(self.gaps),
            repl=freeze(self.tracker.repl),
            namespaces=freeze(self.tracker.namespaces),
            history=freeze(self.tracker.history),
            revisions=freeze(self.tracker.numbers),
            block_facts=tuple(self.block_facts),
            program=self.program,
            policy=self.policy,
        )

    def check_fields(self) -> None:
        """Record gaps for missing events and fields."""
        if self.host_events:
            self.gap(
                GapCode.HOST_EVENTS_UNORDERED,
                detail=f"{len(self.host_events)} host events lack event_id, node, action, slot",
            )
        for previous, event in zip(self.events, self.events[1:], strict=False):
            if event.seq != previous.seq + 1:
                self.gap(GapCode.MISSING_EVENTS, event.id, f"after seq {previous.seq}")
        if self.events[0].seq != 1:
            self.gap(GapCode.MISSING_EVENTS, self.events[0].id, "before the first event")
        for event in self.events:
            for name in ("node", "action", *REQUIRED_FIELDS.get(event.kind, ())):
                if name not in event.raw:
                    self.gap(GapCode.MISSING_FIELD, event.id, name)

    def identify_nodes(self) -> None:
        """Find the root node and link child nodes to their dispatch."""
        for event in self.events:
            if event.kind == "node_start":
                dispatch = self.by_id.get(event.action or "")
                self.nodes[event.id] = Node(
                    id=event.id,
                    parent=event.raw.get("parent_node"),
                    depth=event.raw.get("depth"),
                    dispatch_id=dispatch.id
                    if dispatch is not None and dispatch.kind == "recursive_dispatch"
                    else None,
                )
        roots = [
            node.id
            for node in self.nodes.values()
            if node.depth == 0 and self.by_id[node.id].raw.get("parent_node", node.id) is None
        ]
        if len(roots) == 1:
            self.root = roots[0]
        else:
            self.gap(GapCode.NO_SINGLE_ROOT, detail=f"found {len(roots)}")
        for node in self.nodes.values():
            if node.parent is not None and node.parent not in self.nodes:
                self.gap(GapCode.UNKNOWN_NODE, node.id, "parent")
        for index, event in enumerate(self.events):
            # The observer emits node_start before entering the node, so it names itself.
            node_id = event.id if event.kind == "node_start" else event.raw.get("node")
            node = self.nodes.get(node_id or "")
            if node is None:
                scope = Scope.OUTSIDE if node_id is None and "node" in event.raw else Scope.UNKNOWN
                if scope is Scope.UNKNOWN:
                    self.gap(GapCode.UNKNOWN_NODE, event.id)
            elif self.root is None:
                scope = Scope.UNKNOWN
            else:
                scope = Scope.ROOT if node.id == self.root else Scope.CHILD
            self.events[index] = self.by_id[event.id] = replace(
                event,
                scope=scope,
                node=node_id,
                parent=node.parent if node else None,
                depth=node.depth if node else None,
            )

    def ancestor(self, event: Event, kind: str) -> Event | None:
        """Nearest enclosing action of a kind, following recorded action links backwards."""
        current = event
        while current.action is not None:
            enclosing = self.by_id.get(current.action)
            if enclosing is None or enclosing.seq >= current.seq:
                return None
            if enclosing.kind == kind:
                return enclosing
            current = enclosing
        return None

    def read_turns(self) -> None:
        """Group root blocks into turns. A turn closes at its `iteration_selection`."""
        owned: dict[str, list[Event]] = {}
        root_events = [event for event in self.events if event.scope is Scope.ROOT]
        for event in root_events:
            start = self.ancestor(event, "python_start")
            if start is not None:
                owned.setdefault(start.id, []).append(event)

        number, starts, default_answer = OBSERVED_FIRST_TURN, [], False
        known: Mapping[str, Any] | None = None  # last REPL snapshot, None while unknown
        for event in root_events:
            if event.kind == "python_start":
                result = next(
                    (e for e in owned.get(event.id, ()) if e.kind == "python_result"), None
                )
                if event.raw.get("phase") == "execution":
                    after = result.raw.get("locals") if result else None
                    new_names = set(after or ()) - set(known) if known is not None else set()
                    self.snapshots[event.id] = (known, after)
                    self.add_block(
                        event, result, owned.get(event.id, []), (number, len(starts)), new_names
                    )
                    starts.append(event)
                    if self.blocks[-1].status is BlockStatus.INDETERMINATE and any(
                        later.kind in RUN_CONTINUES and later.seq > event.seq
                        for later in root_events
                        if result is None
                    ):
                        self.gap(GapCode.MISSING_RESULT, event.id)
                else:
                    self.setup_block_ids.append(event.id)
                known = result.raw.get("locals") if result else None
            elif event.kind == "finalization_path":
                # Native fallbacks answer without an explicit proposal.
                self.non_proposals.append(
                    NonProposal(NonProposalKind.DEFAULT_ANSWER, None, event.id)
                )
                default_answer = True
            elif event.kind == "iteration_selection" and default_answer:
                default_answer = False  # logs the default answer, not a turn
            elif event.kind == "iteration_selection":
                self.close_turn(event, number, starts)
                number, starts = number + 1, []
        if starts:
            self.turns.append(self.make_turn(number, starts, None))
            # A ledger cut at a capture ends inside a block, where no choice exists yet.
            complete = self.blocks[-1].result_id is not None
            candidate = self.find_candidate(self.turns[-1]) if complete else None
            if candidate is not None:
                self.pending = Proposal(f"proposal:{number}", number, candidate)
                self.non_proposals.append(
                    NonProposal(NonProposalKind.UNSELECTED_CANDIDATE, number, candidate.block_id)
                )

    def make_turn(self, number: int, starts: list[Event], selection_id: str | None) -> Turn:
        native = number - OBSERVED_FIRST_TURN + NATIVE_FIRST_TURN
        return Turn(number, native, tuple(start.id for start in starts), selection_id)

    def close_turn(self, selection: Event, number: int, starts: list[Event]) -> None:
        self.turns.append(self.make_turn(number, starts, selection.id))
        if selection.raw.get("iteration") != number:
            self.gap(GapCode.TURN_NUMBER_MISMATCH, selection.id)
        if selection.raw.get("code_block_count") != len(starts):
            self.gap(GapCode.BLOCK_COUNT_MISMATCH, selection.id)
        if not starts and (selection.raw.get("response") or "").strip():
            self.non_proposals.append(NonProposal(NonProposalKind.PLAIN_TEXT, number, selection.id))

    def add_block(
        self,
        start: Event,
        result: Event | None,
        owned: list[Event],
        position: tuple[int, int],
        new_names: set[str],
    ) -> None:
        def ids(kind: str) -> tuple[str, ...]:
            return tuple(event.id for event in owned if event.kind == kind)

        raised = bool(ids("python_raised"))
        status = block_status(start.raw.get("code"), result, raised, new_names)
        self.blocks.append(
            Block(
                id=start.id,
                turn=position[0],
                index=position[1],
                status=status,
                result_id=result.id if result else None,
                write_ids=ids("answer_write_attempt"),
                capture_ids=ids("candidate_capture"),
                helper_ids=ids("helper_start"),
                final_answer=result.raw.get("final_answer") if result else None,
            )
        )

    def find_candidate(self, turn: Turn) -> Candidate | None:
        """Mirror rlm.py:475-480, the first block whose answer is not None."""
        blocks = [block for block in self.blocks if block.id in turn.block_ids]
        for block in blocks:
            result = self.by_id.get(block.result_id or "")
            if result is None or "final_answer" not in result.raw:
                self.gap(GapCode.CANDIDATE_UNCERTAIN, block.id)
                return None
            if block.final_answer is not None:
                last = self.by_id[block.capture_ids[-1]] if block.capture_ids else None
                matched = last is not None and last.raw.get("content") == block.final_answer
                if not matched:
                    self.gap(GapCode.CAPTURE_UNMATCHED, block.id)
                return Candidate(
                    block_id=block.id,
                    capture_id=last.id if matched else None,
                    content=block.final_answer,
                    other_block_ids=tuple(
                        other.id
                        for other in blocks
                        if other.id != block.id and other.final_answer is not None
                    ),
                )
        return None

    def read_proposals(self) -> tuple[Proposal, ...]:
        """Turns that reached native selection with an explicit answer."""
        proposals = []
        for turn in self.turns:
            if turn.selection_id is None:
                continue
            candidate = self.find_candidate(turn)
            selected = self.by_id[turn.selection_id].raw.get("selected")
            if selected != (candidate.content if candidate else None):
                self.gap(GapCode.SELECTION_MISMATCH, turn.selection_id)
            if candidate is not None:
                proposals.append(Proposal(f"proposal:{turn.number}", turn.number, candidate))
        ended = next(
            (
                event.id
                for event in self.events
                if event.scope is Scope.ROOT and event.kind in ("actual_return", "node_failure")
            ),
            None,
        )
        if ended is not None and not proposals:
            self.non_proposals.append(NonProposal(NonProposalKind.MISSING, None, ended))
        return tuple(proposals)

    def read_helpers(self) -> tuple[HelperCall, ...]:
        """Root helper calls, with dispatches and confirmed child runs."""
        calls = []
        for start in self.events:
            if start.kind != "helper_start" or start.scope is not Scope.ROOT:
                continue
            inner = [e for e in self.events if self.ancestor(e, "helper_start") is start]
            block = self.ancestor(start, "python_start")
            calls.append(
                HelperCall(
                    start_id=start.id,
                    return_id=next((e.id for e in inner if e.kind == "helper_return"), None),
                    block_id=block.id if block else None,
                    helper=start.raw.get("helper"),
                    route_label=start.raw.get("route"),
                    dispatch_ids=tuple(e.id for e in inner if e.kind == "recursive_dispatch"),
                    child_node_ids=tuple(
                        e.id for e in inner if e.kind == "node_start" and e.parent == start.node
                    ),
                )
            )
        return tuple(calls)

    def read_bindings(self) -> None:
        """Read the code of each root block in order and track what it binds and changes."""
        env: dict[str, Meanings] = {}
        established: set[str] = set()  # names whose binding is shown to have run
        escaped = False
        for ordinal, block in enumerate(self.blocks):
            code = self.by_id[block.id].raw.get("code")
            result = self.by_id.get(block.result_id or "")
            scope = None
            if type(code) is str:
                try:
                    scope = self.program.add_block(block.id, code, env, established)
                except (SyntaxError, ValueError):
                    if result and COMPILE_ERROR.search(result.raw.get("stderr") or ""):
                        self.not_run.append(block.id)  # the REPL could not compile it either
            if scope is not None:
                escaped = escaped or scope.answer_escapes
            before, after = self.snapshots[block.id]
            facts = BlockFacts(
                id=block.id,
                turn=block.turn,
                index=block.index,
                ordinal=ordinal,
                status=block.status,
                has_result=result is not None,
                reached=self.capture_order(block, scope, escaped) if scope else None,
                names_before=before,
                names_after=after,
                evidence_ids=tuple(
                    event_id
                    for event_id in (
                        block.id,
                        block.result_id or (block.capture_ids or (None,))[-1],
                    )
                    if event_id is not None
                ),
            )
            self.block_facts.append(facts)
            if scope is not None:
                self.tracker.add_block(scope, facts)
                following = self.carried_names(env, scope, block, after)
                established = self.carried_evidence(established, env, scope, block, after)
                env = following
            elif block.id not in self.not_run:
                escaped, established = True, set()
                self.gap(GapCode.CODE_UNAVAILABLE, block.id)
                self.tracker.unreadable_block(facts, ChangeReason.CODE_UNAVAILABLE)

    def carried_names(
        self,
        env: dict[str, Meanings],
        scope: CodeScope,
        block: Block,
        after: Mapping[str, Any] | None,
    ) -> dict[str, Meanings]:
        """Meanings the next block starts with. A failed block passes none on."""
        if block.status is BlockStatus.FAILED:
            return env
        kept = {name: value for name, value in scope.env.items() if name_persists(name, after)}
        if block.status is BlockStatus.COMPLETED:
            return env | kept
        merged = {name: value | env.get(name, frozenset()) for name, value in kept.items()}
        return env | merged

    def carried_evidence(
        self,
        established: set[str],
        env: dict[str, Meanings],
        scope: CodeScope,
        block: Block,
        after: Mapping[str, Any] | None,
    ) -> set[str]:
        """Names whose binding is still shown to have run when the next block starts."""
        if block.status is BlockStatus.FAILED:
            return established
        shown = {name for name in scope.established or () if name_persists(name, after)}
        if block.status is BlockStatus.COMPLETED:
            return shown
        return {name for name in shown & established if scope.env.get(name) == env.get(name)}

    def capture_order(self, block: Block, scope: CodeScope, escaped: bool) -> int | None:
        """Source order of the write behind the last capture, or None when it is unclear."""
        if not block.capture_ids:
            return None
        capture = self.by_id[block.capture_ids[-1]]
        if capture.raw.get("capture_path") == "scaffold_restoration":
            return sys.maxsize  # this path runs only after the whole block succeeded
        sites = [site for site in scope.sites if site.name == "answer" and site.key == "ready"]
        attempts = [
            event_id
            for event_id in block.write_ids
            if self.by_id[event_id].raw.get("key") == "ready"
            and self.by_id[event_id].seq < capture.seq
        ]
        once_each = all(site.at.needs == () for site in sites)
        single = len(sites) == 1 and not sites[0].at.in_loop
        if escaped or not (once_each or single) or not 1 <= len(attempts) <= len(sites):
            self.gap(GapCode.CAPTURE_POSITION_UNKNOWN, block.id)
            return None
        return sites[len(attempts) - 1].at.order


def build_ledger(rows: Iterable[Mapping[str, Any]], policy: Policy) -> Ledger:
    """Build from rows of the form {"source": "worker" | "host", "event": {...}}."""
    return LedgerBuilder(rows, policy).build()


def proposal_prefix(ledger: Ledger, proposal: Proposal) -> ProposalPrefix | None:
    """Rebuild from the events up to the capture, so later evidence cannot take part.

    Returns None when the capture could not be matched, because the cutoff is then unknown.
    """
    capture_id = proposal.candidate.capture_id
    if capture_id is None:
        return None
    # A later event cannot change an earlier proposal.
    cutoff = ledger.event(capture_id).seq
    rows = [{"source": "worker", "event": e.raw} for e in ledger.events if e.seq <= cutoff]
    prefix = build_ledger(rows, ledger.policy)
    return ProposalPrefix(proposal.id, capture_id, proposal.candidate.block_id, prefix)
