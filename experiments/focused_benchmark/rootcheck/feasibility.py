"""Question D: could a useful check still be requested? (P0 §6, §8, v3.3 §6.4, Step 7)
Reads the state at the end of the proposal's turn (CP5) and the simulated resources.
Questions A to C keep their state at capture. Nothing is executed, asked or held here,
and YES never shows that a check would succeed.
"""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, Inexact, localcontext
from enum import StrEnum
from functools import cached_property
from typing import Any

from .candidates import Extraction, ResultRow
from .dependence import Relevance, RelevanceReason, Slice
from .derivation import Deriver
from .evaluator import CONTAINERS, PLAIN, Function, Library, Unknown, is_marker
from .independence import Original, content, uses_helper, words
from .ledger import Ledger, Proposal, ProposalPrefix, Scope, build_ledger
from .lineage import InputKind, supplied
from .marks import bare, leaves
from .models import (
    CoverageState,
    FeasibilityState,
    Policy,
    RelevanceState,
    ResourceAllowance,
    ResultVersion,
    RiskState,
    SimulatedResources,
)
from .names import HARNESS_NAMES
from .provenance import HELPER, UNKNOWN_ORIGIN, Followed, Provenance, Stored, own_marks
from .risks import Condition as RiskCondition
from .risks import RiskRow, Risks
from .search import SearchGapReason
from .specification import read_specification
from .verification import (
    RISK,
    SCOPE,
    CandidateCheck,
    CheckStatus,
    Coverage,
    CoverageRow,
    InspectedBlock,
    RowVerifier,
    Sample,
    WindowGap,
    plan_sample,
    supplied_sample,
)

Amount = int | Decimal | None  # None stands for unknown, never for zero


class Condition(StrEnum):
    """What a feasible check needs. The first six follow P0 §6."""

    SOURCE_AVAILABLE = "SOURCE_AVAILABLE"  # Each sampled record's text is still visible.
    VERSION_IDENTIFIABLE = "VERSION_IDENTIFIABLE"  # The result version and records are known.
    INDEPENDENT_METHOD = "INDEPENDENT_METHOD"  # A P0 §5.1 check can be requested.
    STATE_PRESERVED = "STATE_PRESERVED"  # The check leaves the answer's values alone.
    ANOTHER_TURN = "ANOTHER_TURN"  # A root turn remains after the current one.
    RESOURCES = "RESOURCES"  # Every simulated resource covers its reserve.
    NOT_RESOLVED_LATER = "NOT_RESOLVED_LATER"  # No later check this turn settled it (v3.3 §6.4).


class ConditionStatus(StrEnum):
    """Whether one condition holds."""

    ESTABLISHED = "ESTABLISHED"  # Shown to hold.
    FAILED = "FAILED"  # Shown not to hold.
    UNKNOWN = "UNKNOWN"  # Needed information is missing or uncertain.


class Basis(StrEnum):
    """What a finding rests on. Simulated amounts say nothing about the historical run."""

    EXECUTION_EVIDENCE = "EXECUTION_EVIDENCE"  # Recorded or derived from the run.
    SIMULATED_RESOURCES = "SIMULATED_RESOURCES"  # Assumed amounts from the settings.


class FeasibilityReason(StrEnum):
    """Why a condition fails or stays unknown."""

    STATE_NOT_RECORDED = "STATE_NOT_RECORDED"  # No snapshot shows the end of the turn.
    # Source
    SOURCE_GONE = "SOURCE_GONE"  # No persisted value holds a sampled text.
    SOURCE_NOT_SHOWN = "SOURCE_NOT_SHOWN"  # A hidden value could still hold it.
    # Version
    LABELS_NOT_FOLLOWED = "LABELS_NOT_FOLLOWED"  # Stored categories could not be traced.
    RECORD_NOT_IDENTIFIED = "RECORD_NOT_IDENTIFIED"  # Source of a sampled item is not settled.
    # Method
    HELPER_NOT_RECOGNISED = "HELPER_NOT_RECOGNISED"  # The settings do not list the helper.
    MAY_REPEAT_CLASSIFIER = "MAY_REPEAT_CLASSIFIER"  # The classifier may ask a helper itself.
    CRITERIA_NOT_SHOWN = "CRITERIA_NOT_SHOWN"  # The task does not list every category.
    STORED_LABELS_GONE = "STORED_LABELS_GONE"  # Nothing left to compare a judgement with.
    STORED_LABELS_NOT_SHOWN = "STORED_LABELS_NOT_SHOWN"  # They may be gone or changed.
    # State
    NEEDED_VALUE_OVERWRITTEN = "NEEDED_VALUE_OVERWRITTEN"  # The method must replace one.
    ALIAS_NOT_SETTLED = "ALIAS_NOT_SETTLED"  # A replaced name may hold a needed value.
    ANSWER_STATE_LOST = "ANSWER_STATE_LOST"  # Content replaced, and its inputs are gone.
    ANSWER_STATE_NOT_SETTLED = "ANSWER_STATE_NOT_SETTLED"  # It may have been changed.
    # Resources
    NO_TURN_LEFT = "NO_TURN_LEFT"  # No root iteration remains for the check.
    RESERVE_NOT_COVERED = "RESERVE_NOT_COVERED"  # At least one resource falls short.
    AMOUNT_UNKNOWN = "AMOUNT_UNKNOWN"  # A limit, use or reserve is not known.
    # Later in the same turn
    LATER_SAME_TURN_CHECK = "LATER_SAME_TURN_CHECK"  # A later check covered the whole scope.
    LATER_CHECK_NOT_FULL = "LATER_CHECK_NOT_FULL"  # It matched only some records.
    LATER_CHECK_DISAGREES = "LATER_CHECK_DISAGREES"  # It found a mismatch.
    LATER_CHECK_NOT_DECISIVE = "LATER_CHECK_NOT_DECISIVE"  # It ran without a result.
    LATER_CHECK_NOT_SETTLED = "LATER_CHECK_NOT_SETTLED"  # Later code may hold a check.
    LATER_EVIDENCE_MISSING = "LATER_EVIDENCE_MISSING"  # Something before CP5 was not recorded.


# Only full coverage resolves the risk. Any other later check leaves D open, because the
# POC holds for UNCHECKED alone (owner interpretation for the POC).
LATER = {
    CoverageState.UNCHECKED: (ConditionStatus.ESTABLISHED, ()),
    CoverageState.COVERED: (
        ConditionStatus.FAILED,
        (FeasibilityReason.LATER_SAME_TURN_CHECK,),
    ),
    CoverageState.PARTIAL: (ConditionStatus.UNKNOWN, (FeasibilityReason.LATER_CHECK_NOT_FULL,)),
    CoverageState.FAILED: (ConditionStatus.UNKNOWN, (FeasibilityReason.LATER_CHECK_DISAGREES,)),
    CoverageState.INCONCLUSIVE: (
        ConditionStatus.UNKNOWN,
        (FeasibilityReason.LATER_CHECK_NOT_DECISIVE,),
    ),
    CoverageState.INDETERMINATE: (
        ConditionStatus.UNKNOWN,
        (FeasibilityReason.LATER_CHECK_NOT_SETTLED,),
    ),
}


# Outcomes


def worst(statuses: Iterable[ConditionStatus]) -> ConditionStatus:
    """A known failure comes before an unknown, and an unknown before a pass."""
    found = set(statuses)
    for status in (ConditionStatus.FAILED, ConditionStatus.UNKNOWN):
        if status in found:
            return status
    return ConditionStatus.ESTABLISHED


def judge(states: Mapping[Condition, ConditionStatus]) -> FeasibilityState:
    """The outcome table of P0 §6."""
    return {
        ConditionStatus.FAILED: FeasibilityState.NO,
        ConditionStatus.UNKNOWN: FeasibilityState.INDETERMINATE,
        ConditionStatus.ESTABLISHED: FeasibilityState.YES,
    }[worst(states[condition] for condition in Condition)]


# Simulated resources (P0 §6 and §8)

UNITS = {
    "time_seconds": "seconds",
    "cost_usd": "US dollars",
    "total_tokens": "tokens",
    "requests": "requests",
    "root_iterations": "root iterations",
}
ITERATIONS = "root_iterations"
REQUESTS = "requests"


@dataclass(frozen=True)
class ResourceCheck:
    """One simulated resource against its reserve. Unknown amounts stay None."""

    name: str
    unit: str
    limit: Amount
    used: Amount  # at the proposal; root iterations include the current turn
    reserve: Amount
    remaining: Amount
    margin: Amount
    status: ConditionStatus
    simulated: bool = True


def exact(left: Amount, right: Amount, sign: int) -> Amount:
    """Add or subtract without rounding. An unknown part leaves the result unknown."""
    for value in (left, right):
        if value is not None and type(value) not in (int, Decimal):
            raise TypeError(f"amounts must be exact, not {type(value).__name__}")
    if left is None or right is None:
        return None
    with localcontext() as context:
        context.traps[Inexact] = True  # fail loudly instead of rounding
        return left + sign * right


def check_resource(name: str, limit: Amount, used: Amount, reserve: Amount) -> ResourceCheck:
    """Equality passes, and one unit below the reserve fails."""
    remaining = exact(limit, used, -1)
    margin = exact(remaining, reserve, -1)
    status = ConditionStatus.UNKNOWN
    if margin is not None:
        status = ConditionStatus.ESTABLISHED if margin >= 0 else ConditionStatus.FAILED
    return ResourceCheck(name, UNITS[name], limit, used, reserve, remaining, margin, status)


def check_resources(
    resources: SimulatedResources, extra_requests: int = 0
) -> tuple[ResourceCheck, ...]:
    """Every resource for one check. The request reserve holds one root and one audit request."""
    found = []
    for name in UNITS:
        amount: ResourceAllowance = getattr(resources, name)
        extra = extra_requests if name == REQUESTS else 0
        reserve = exact(amount.reserve, extra, 1)
        found.append(check_resource(name, amount.limit, amount.used, reserve))
    return tuple(found)


def another_turn(check: ResourceCheck) -> ConditionStatus:
    """Whether a root turn remains. The use already includes the current turn."""
    if check.remaining is not None and check.remaining < 1:
        return ConditionStatus.FAILED
    return check.status


@dataclass(frozen=True)
class CombinedResources:
    """The simulated resources that several checks need together."""

    risks: int
    checks: tuple[ResourceCheck, ...]
    status: ConditionStatus


def combine_resources(plans: Sequence[tuple[ResourceCheck, ...]]) -> CombinedResources:
    """Add the reserves of several checks, for Step 8.

    One hold gives one further root turn, so the iteration reserve is shared (owner ruling).
    """
    if not plans:
        raise ValueError("a combined plan needs at least one check")
    found = []
    for parts in zip(*plans, strict=True):
        first = parts[0]
        if any((p.name, p.limit, p.used) != (first.name, first.limit, first.used) for p in parts):
            raise ValueError("the checks were assessed against different resources")
        reserve = first.reserve
        for part in parts[1:]:
            if first.name != ITERATIONS:
                reserve = exact(reserve, part.reserve, 1)
            elif part.reserve != reserve:
                raise ValueError("the shared iteration reserve differs between checks")
        found.append(check_resource(first.name, first.limit, first.used, reserve))
    return CombinedResources(len(plans), tuple(found), worst(check.status for check in found))


# The proposed check


@dataclass(frozen=True)
class AuditMethod:
    """The form of the check that could be requested. It is described here and never run."""

    helper: str = HELPER
    temporaries: tuple[str, ...] = ("audit_prompt", "audit_reply", "audit_labels", "audit_result")
    fixed_names: bool = False  # True when the method cannot use other names
    batched: bool = True  # one request holds all sampled records


# One helper request with the texts, criteria and record numbers, and without the labels.
# This is an assumption for the simulated reserve. No request is made.
HELPER_AUDIT = AuditMethod()


# The end of the turn


@dataclass(frozen=True)
class TurnEnd:
    """Everything recorded up to CP5 of the proposal's turn, and nothing after it."""

    proposal_id: str
    capture_id: str
    block_id: str  # the capturing block
    end_id: str
    ledger: Ledger = field(repr=False)
    lost: bool = False  # whether the last events of the turn are known to be missing

    @cached_property
    def later_ids(self) -> tuple[str, ...]:
        """Events of the same turn after the capture."""
        ids = [event.id for event in self.ledger.events]
        return tuple(ids[ids.index(self.capture_id) + 1 :])


def turn_end(ledger: Ledger, proposal: Proposal, block_count: int | None = None) -> TurnEnd | None:
    """Rebuild from the events before native selection, which runs after the limit checks.

    Returns None when the capture is not matched, as `proposal_prefix` does. Before selection
    has run, as in Step 10, the caller gives the number of code blocks in the reply.
    """
    capture_id = proposal.candidate.capture_id
    if capture_id is None:
        return None
    turn = next(turn for turn in ledger.turns if turn.number == proposal.turn)
    events, lost = ledger.events, False
    if turn.selection_id is not None:
        # Later turns and final totals cannot take part. The selection event itself only
        # tells what was known before it: its place in the order and the number of blocks.
        selection = ledger.event(turn.selection_id)
        events = tuple(event for event in events if event.seq < selection.seq)
        lost = events[-1].seq + 1 != selection.seq
        block_count = selection.raw.get("code_block_count")
    elif block_count is None:
        raise ValueError("without a selection event the number of code blocks is needed")
    lost = lost or block_count != len(turn.block_ids)
    found = build_ledger([{"source": "worker", "event": e.raw} for e in events], ledger.policy)
    block_id = proposal.candidate.block_id
    return TurnEnd(proposal.id, capture_id, block_id, found.events[-1].id, found, lost)


# Records


@dataclass(frozen=True)
class Finding:
    """The status of one condition, with reasons and evidence."""

    status: ConditionStatus
    reasons: tuple[FeasibilityReason, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    basis: Basis = Basis.EXECUTION_EVIDENCE


@dataclass(frozen=True)
class FeasibilityRow:
    """Question D for one result version, risk and scope. Only YES may be considered in Step 8."""

    candidate_id: str
    version: ResultVersion | None
    risk: str
    scope: str
    state: FeasibilityState
    stopped_by: tuple[str, str] | None  # the earlier question and its outcome
    conditions: Mapping[Condition, Finding]  # empty when the question was not evaluated
    sample: Sample | None  # planned only: not requested, completed or verified
    sample_reused: bool
    resources: tuple[ResourceCheck, ...]  # simulated
    temporaries: tuple[str, ...]  # names that the check could use safely
    later_state: CoverageState | None  # Question C on the whole turn; C itself is unchanged
    later_check_ids: tuple[str, ...]  # places that are or could be a check
    capture_id: str  # evidence boundary of Questions A to C
    end_id: str | None  # evidence boundary of Question D
    later_event_ids: tuple[str, ...]
    later_blocks: tuple[InspectedBlock, ...]  # read from the capturing block to CP5
    later_gaps: tuple[WindowGap, ...]  # evidence missing in that period
    policy_revision: str
    evidence_ids: tuple[str, ...]

    @property
    def reasons(self) -> tuple[FeasibilityReason, ...]:
        found = (reason for finding in self.conditions.values() for reason in finding.reasons)
        return tuple(dict.fromkeys(found))

    @property
    def simulated(self) -> bool:
        """Whether the outcome rests on simulated resources, as every evaluated one does."""
        return any(item.basis is Basis.SIMULATED_RESOURCES for item in self.conditions.values())

    @property
    def missing(self) -> tuple[Condition, ...]:
        """Conditions whose evidence is missing or uncertain."""
        return tuple(
            condition
            for condition, finding in self.conditions.items()
            if finding.status is ConditionStatus.UNKNOWN
        )


@dataclass(frozen=True)
class Feasibility:
    """Question D for one proposal."""

    proposal_id: str
    rows: tuple[FeasibilityRow, ...]
    state: FeasibilityState | None  # NOT_EVALUATED when there is no row, otherwise per row
    reason: RelevanceReason | None
    # What the REPL held at CP5, for the evaluated rows in order. Step 8 names variables from it.
    turn_state: "EndState | None" = field(default=None, repr=False, compare=False)

    @property
    def samples(self) -> tuple[Sample, ...]:
        """The planned samples, to pass on so that none is drawn again."""
        return tuple(row.sample for row in self.rows if row.sample is not None)


# Sampling


def sample_for(row: ResultRow, known: Iterable[Sample], policy: Policy) -> tuple[Sample, bool]:
    """The existing sample of this candidate and version, or a new one. True when reused."""
    population = row.fallback_positions
    assert population is not None  # Question C is UNCHECKED only for a known population
    sample = supplied_sample(row, population, known, policy)
    if sample is None:
        return plan_sample(row.candidate_id, row.version, population, policy), False
    return sample, True


# The state at the end of the turn


def shown_texts(value: Any) -> Iterator[str]:
    """Every text that a snapshot value shows."""
    if not is_marker(value):
        yield from (leaf for leaf in snapshot_leaves(value) if isinstance(leaf, str))


def snapshot_leaves(value: Any) -> Iterator[Any]:
    """The values inside a snapshot. Markers for unobserved values are left out."""
    if is_marker(value):
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            yield key
            yield from snapshot_leaves(item)
    elif isinstance(value, tuple):
        for item in value:
            yield from snapshot_leaves(item)
    else:
        yield value


def hides(value: Any) -> bool:
    """Whether a snapshot may leave something out. Mappings can lack keys that are not text."""
    if isinstance(value, tuple):
        return any(map(hides, value))
    return isinstance(value, Mapping)


def ordered_leaves(value: Any) -> Iterator[Any]:
    """Values that keep a place of their own. A set merges equal ones, so it names no record."""
    if isinstance(value, Mapping):
        for item in value.values():
            yield from ordered_leaves(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from ordered_leaves(item)
    elif not isinstance(value, CONTAINERS):
        yield value


def lines_of(texts: Iterable[str]) -> list[str]:
    """Single lines, so that no match runs over two of them."""
    return [line for text in texts for line in text.splitlines()]


class EndState:
    """What the REPL holds at CP5, read once for all rows of a proposal."""

    def __init__(self, prefix: ProposalPrefix, end: TurnEnd, rows: Sequence[ResultRow]):
        self.prefix, self.end, self.ledger = prefix, end, end.ledger
        self.program = end.ledger.program
        self.last = end.ledger.block_facts[-1]
        self.snapshot = self.last.names_after  # None when it was not recorded
        # Question C reads the whole turn here, as `verify` does for a frozen prefix.
        window = ProposalPrefix(end.proposal_id, end.end_id, end.block_id, end.ledger)
        versions = {version.id: version for version in end.ledger.versions}
        followed = tuple(
            Followed(versions[r.version].object_id, versions[r.version].order, r.path, r.items)
            for r in rows
        )
        self.provenance = Provenance(window, followed)
        behind = Slice(window, self.provenance)
        self.verifiers = [
            RowVerifier(behind, self.provenance, index, row) for index, row in enumerate(rows)
        ]
        self.objects = [item.object_id for item in followed]
        capturing = next(f for f in prefix.ledger.block_facts if f.id == prefix.block_id)
        self.limit = (capturing.ordinal, capturing.reached or 0)  # position of the capture

    @property
    def values(self) -> dict[str, Any]:
        """Derived values of the names that persist, with notes on their origin."""
        return {n: v for n, v in self.provenance.names.items() if n != "answer"}

    # Texts

    @cached_property
    def visible_texts(self) -> dict[str, set[str]]:
        """Texts that some persisted name holds as a value of their own, by their content."""
        found: dict[str, set[str]] = {}
        for name in self.snapshot:
            for text in shown_texts(self.snapshot[name]):
                found.setdefault(content(text), set()).add(text)
        return found

    @cached_property
    def loaded_lines(self) -> list[str]:
        """The lines of what the harness loaded, as far as it is still there."""
        given = self.ledger.block_facts[0].names_before or {}
        still = [self.snapshot[name] for name in given if name in self.snapshot]
        return lines_of(text for value in still for text in shown_texts(value))

    @cached_property
    def possible_texts(self) -> tuple[list[tuple[str, str]], bool]:
        """Lines in which a text might still be found, and whether some value is not known.

        Each line comes as its content and as its words.
        """
        found = [text for name in self.snapshot for text in shown_texts(self.snapshot[name])]
        found.append(self.prefix.ledger.event(self.prefix.capture_id).raw["content"])
        hidden = {n for n in self.snapshot if n != "answer" and hides(self.snapshot[n])}
        waiting = [self.values.get(name, Unknown()) for name in hidden]
        waiting += [value for name, value in self.values.items() if name not in self.snapshot]
        unknown = False
        while waiting:
            for leaf in leaves(waiting.pop()):
                value = bare(leaf)
                if isinstance(value, Function):  # it keeps the globals of its own block
                    reads = self.program.global_reads([value.definition_id])
                    waiting += [self.provenance.evaluator.global_value(*read) for read in reads]
                elif isinstance(value, str):
                    found.append(value)
                elif not isinstance(value, (*PLAIN, Library)):
                    unknown = True
        return [(content(line), words(line)) for line in lines_of(found)], unknown

    def text_status(self, original: Original) -> ConditionStatus:
        """Whether one source text can still be read from a visible variable."""
        whole, spelled = content(original.text), words(original.text)
        if any(map(original.equals, self.visible_texts.get(whole, ()))) or any(
            map(original.shown_in, self.loaded_lines)
        ):
            return ConditionStatus.ESTABLISHED
        # Shared words, or the text of another record, do not show that this one is gone either.
        lines, unknown = self.possible_texts
        near = any(whole in line or (spelled.strip() and spelled in w) for line, w in lines)
        return ConditionStatus.UNKNOWN if unknown or near else ConditionStatus.FAILED

    # Objects

    def object_status(self, object_id: str) -> ConditionStatus:
        """Whether a name still gives the object as it was at the capture."""
        names = self.ledger.repl
        given = supplied(object_id)
        holding = [name for name, binding in names.items() if object_id in binding.object_ids]
        if given is not None and given not in names:
            holding.append(given)
        changed = any(
            v.object_id == object_id and v.order > self.limit for v in self.ledger.versions
        )
        if changed or not holding:
            return ConditionStatus.FAILED
        proven = [n for n in holding if n in self.snapshot and (n not in names or names[n].proven)]
        settled = proven and not self.may_have_changed((object_id,))
        return ConditionStatus.ESTABLISHED if settled else ConditionStatus.UNKNOWN

    def may_have_changed(self, object_ids: tuple[str, ...]) -> bool:
        """Whether an unresolved later change could have reached one of these objects."""
        return any(
            change.order > self.limit
            and (
                set(object_ids) & set(change.object_ids)
                or (change.binding is None and not change.object_ids)
            )
            for change in self.ledger.changes
        )


# One row


class RowFeasibility:
    """Judges the conditions that rest on execution evidence for one row."""

    def __init__(
        self,
        state: EndState,
        index: int,
        row: ResultRow,
        risk: RiskRow,
        sample: Sample,
        answer: Slice,
        method: AuditMethod,
    ):
        self.state, self.index, self.row, self.risk = state, index, row, risk
        self.sample, self.answer, self.method = sample, answer, method
        self.verifier = state.verifiers[index]
        self.recorded = state.last.evidence_ids  # where the final snapshot comes from

    def finding(
        self,
        found: Iterable[tuple[ConditionStatus, FeasibilityReason | None]],
        evidence: Iterable[str] = (),
    ) -> Finding:
        """Join several facts. Only reasons with the deciding status are kept."""
        found = list(found)
        status = worst(item for item, _ in found)
        reasons = {reason for item, reason in found if item is status and reason is not None}
        return Finding(status, tuple(sorted(reasons)), tuple(sorted({*evidence, *self.recorded})))

    # Source and version

    def source(self) -> Finding:
        """The original text of every sampled record is still in a visible variable."""
        if self.state.snapshot is None:
            return self.finding([(ConditionStatus.UNKNOWN, FeasibilityReason.STATE_NOT_RECORDED)])
        reasons = {
            ConditionStatus.ESTABLISHED: None,
            ConditionStatus.FAILED: FeasibilityReason.SOURCE_GONE,
            ConditionStatus.UNKNOWN: FeasibilityReason.SOURCE_NOT_SHOWN,
        }
        found = [self.record_source(position) for position in self.sample.positions]
        return self.finding([(status, reasons[status]) for status in found])

    def record_source(self, position: int) -> ConditionStatus:
        texts = self.texts(position)
        found = {self.state.text_status(self.original(text)) for text in texts}
        if len(found) != 1:  # none is known, or only some of the inputs are still there
            return ConditionStatus.UNKNOWN
        return found.pop()

    def texts(self, position: int) -> set[str]:
        """The texts that the classifier read for one record."""
        known = self.verifier.texts[position] if position < len(self.verifier.texts) else set()
        return {text for text in known if text.strip()}

    def original(self, text: str) -> Original:
        """A source text, set apart from those of all other records of the assessed result."""
        return Original.among(text, self.verifier.texts)

    def version(self) -> Finding:
        """The result version and the sampled records are known. Equal values show neither."""
        if self.verifier.labels is None:
            found = [(ConditionStatus.UNKNOWN, FeasibilityReason.LABELS_NOT_FOLLOWED)]
        else:
            found = [
                (ConditionStatus.ESTABLISHED, None)
                if self.is_identified(position)
                else (ConditionStatus.UNKNOWN, FeasibilityReason.RECORD_NOT_IDENTIFIED)
                for position in self.sample.positions
            ]
        return self.finding(found, self.row.evidence_ids)

    def is_identified(self, position: int) -> bool:
        """Whether a stored item is tied to one source record, as Question C requires."""
        made = self.verifier.made[position]
        if made is None:
            return False
        return bool(made.records) or self.verifier.holders(self.texts(position)) == {position}

    # Method

    def independent_method(self) -> Finding:
        """A bounded check from the text and criteria can be asked for and compared."""
        definition = self.state.program.catalogue.definitions[self.row.candidate_id]
        categories = {item.text for item in definition.returns}
        task = read_specification(self.state.ledger)
        named = any(found.closed and categories <= found.names for found in task.lists)
        found = [self.stored_labels()]
        if self.method.helper not in self.state.ledger.policy.recognised_harness_calls:
            found.append((ConditionStatus.FAILED, FeasibilityReason.HELPER_NOT_RECOGNISED))
        if uses_helper(self.state.program, self.row.candidate_id):
            found.append((ConditionStatus.UNKNOWN, FeasibilityReason.MAY_REPEAT_CLASSIFIER))
        if not named:
            found.append((ConditionStatus.UNKNOWN, FeasibilityReason.CRITERIA_NOT_SHOWN))
        documented = self.risk.conditions[RiskCondition.SUBSTANTIVE_CATEGORY].evidence_ids
        return self.finding(found, (*documented, *self.row.evidence_ids))

    def stored_labels(self) -> tuple[ConditionStatus, FeasibilityReason | None]:
        """Whether the sampled categories of this version can still be read for the comparison."""
        labels, snapshot = self.verifier.labels, self.state.snapshot
        if snapshot is None:
            return ConditionStatus.UNKNOWN, FeasibilityReason.STATE_NOT_RECORDED
        if labels is None:
            return ConditionStatus.UNKNOWN, FeasibilityReason.LABELS_NOT_FOLLOWED
        wanted = set(self.sample.positions)
        values = {n: v for n, v in self.state.values.items() if n in snapshot}
        if any(all(self.holds_label(v, p) for p in wanted) for v in values.values()):
            return ConditionStatus.ESTABLISHED, None
        # A single leftover, such as a loop variable, cannot serve the whole sample.
        texts, left = {bare(labels[position]) for position in wanted}, set()
        for leaf in (
            leaf for value in self.state.values.values() for leaf in ordered_leaves(value)
        ):
            unread = isinstance(leaf, Unknown)
            if unread or (bare(leaf) in texts and UNKNOWN_ORIGIN in own_marks(leaf)):
                return ConditionStatus.UNKNOWN, FeasibilityReason.STORED_LABELS_NOT_SHOWN
            if bare(leaf) in texts:
                left |= {m.position for m in own_marks(leaf) if self.verifier.is_own(m)}
        if wanted <= left:
            return ConditionStatus.UNKNOWN, FeasibilityReason.STORED_LABELS_NOT_SHOWN
        return ConditionStatus.FAILED, FeasibilityReason.STORED_LABELS_GONE

    def holds_label(self, value: Any, position: int) -> bool:
        """Whether a list holds the category of one record in the place that names it."""
        item = value
        for key in (position, *self.row.path):
            if not isinstance(item, (list, tuple, dict)):
                return False
            try:
                item = item[key]
            except LookupError:
                return False
        same = bare(item) == bare(self.verifier.labels[position])
        return same and Stored(self.index, position) in own_marks(item)

    # State

    def state_preserved(self) -> tuple[Finding, tuple[str, ...]]:
        """The answer survives the check, and the check has names of its own."""
        if self.state.snapshot is None:
            reason = FeasibilityReason.STATE_NOT_RECORDED
            return self.finding([(ConditionStatus.UNKNOWN, reason)]), ()
        chosen, conflicts = self.choose_names()
        written = [event.id for event in self.later_writes()]
        found = [self.answer_kept(), *conflicts]
        return self.finding(found, (*written, *self.row.evidence_ids)), chosen

    def choose_names(
        self,
    ) -> tuple[tuple[str, ...], list[tuple[ConditionStatus, FeasibilityReason]]]:
        """A free name for each temporary value. A taken name matters only when it is fixed."""
        taken = {*self.state.snapshot, *self.state.ledger.repl, *HARNESS_NAMES, "answer"}
        chosen: list[str] = []
        conflicts = []
        for wanted in self.method.temporaries:
            name, number = wanted, 1
            while name in taken and not self.method.fixed_names:
                number += 1
                name = f"{wanted}_{number}"
            conflict = self.conflict(name) if name in taken else None
            if conflict is not None:
                conflicts.append(conflict)
            chosen.append(name)
            taken.add(name)
        return (() if conflicts else tuple(chosen)), conflicts

    def conflict(self, name: str) -> tuple[ConditionStatus, FeasibilityReason] | None:
        """What replacing a name would do to the values behind the answer."""
        binding = self.state.ledger.repl.get(name)
        objects = binding.object_ids if binding else (f"{name}#0",)
        if name != "answer" and not set(objects) & self.needed:
            return None
        if binding is not None and not binding.proven:
            return ConditionStatus.UNKNOWN, FeasibilityReason.ALIAS_NOT_SETTLED
        others = [b for n, b in self.state.ledger.repl.items() if n != name]
        if any(b.proven and b.object_ids == objects for b in others):
            return None  # another name keeps the same object
        if any(set(b.object_ids) & set(objects) for b in others):
            return ConditionStatus.UNKNOWN, FeasibilityReason.ALIAS_NOT_SETTLED
        return ConditionStatus.FAILED, FeasibilityReason.NEEDED_VALUE_OVERWRITTEN

    @cached_property
    def needed(self) -> set[str]:
        """Objects behind the submitted content, and the result that carries the risk."""
        statements, _ = self.answer.behind()
        found = {object_id for source in statements for object_id in source.object_ids}
        return found | {self.state.objects[self.index]}

    def later_writes(self) -> list[Any]:
        """Writes of a submission text after the capture, in the same turn."""
        later = set(self.state.end.later_ids)
        return [
            event
            for event in self.state.ledger.events
            if event.id in later
            and event.scope is Scope.ROOT
            and event.kind == "answer_write_attempt"
            and event.raw.get("key") == "content"
        ]

    def answer_kept(self) -> tuple[ConditionStatus, FeasibilityReason | None]:
        """Whether the submitted text is still there, or can be written again."""
        state = self.state
        before = state.prefix.ledger.namespaces[state.prefix.block_id].get("answer")
        after = state.ledger.repl.get("answer")
        writes = self.later_writes()
        content = state.prefix.ledger.event(state.prefix.capture_id).raw["content"]
        unsettled = before != after or state.may_have_changed(after.object_ids)
        if not unsettled and (not writes or writes[-1].raw["value"] == content):
            return ConditionStatus.ESTABLISHED, None
        # A later text took its place, so the values it was written from must remain.
        inputs = [
            item.read
            for item in self.answer.inputs(self.answer.submission)
            if item.kind is not InputKind.CONTROL
        ]
        kept = worst(
            state.object_status(read.objects[0]) if read.settled else ConditionStatus.UNKNOWN
            for read in inputs
        )
        if kept is ConditionStatus.ESTABLISHED:
            return kept, None
        if kept is ConditionStatus.FAILED and not unsettled:
            return kept, FeasibilityReason.ANSWER_STATE_LOST
        return ConditionStatus.UNKNOWN, FeasibilityReason.ANSWER_STATE_NOT_SETTLED

    # Later in the same turn

    def later_check(self) -> tuple[Finding, CoverageRow]:
        """Question C on the whole turn. The recorded state of C is not touched.

        The evidence is the period from the capture to CP5. What produced the result cannot
        show that no check followed.
        """
        found, end = self.verifier.assess(None), self.state.end
        status, reasons = LATER[found.state]
        if end.lost and status is ConditionStatus.ESTABLISHED:
            status, reasons = ConditionStatus.UNKNOWN, (FeasibilityReason.LATER_EVIDENCE_MISSING,)
        checks = {i for check in possible_checks(found) for i in check.evidence_ids}
        evidence = tuple(sorted({end.capture_id, *end.later_ids, *checks}))
        return Finding(status, reasons, evidence), found

    def later_period(
        self, found: CoverageRow
    ) -> tuple[tuple[InspectedBlock, ...], tuple[WindowGap, ...]]:
        """The blocks read between the capture and CP5, and what is missing there.

        C had no gap at the capture, or it would not be `UNCHECKED`, so every gap is later.
        """
        end = self.state.end
        ids = [block.id for block in found.window.blocks]
        lost = (WindowGap(SearchGapReason.MISSING_BLOCK, end.end_id),) if end.lost else ()
        blocks = found.window.blocks[ids.index(end.block_id) :]
        return blocks, tuple(dict.fromkeys((*found.window.gaps, *lost)))


def possible_checks(found: CoverageRow) -> list[CandidateCheck]:
    """Places that are or could be a check."""
    return [check for check in found.checks if check.status is not CheckStatus.NOT_A_CHECK]


def resource_findings(checks: tuple[ResourceCheck, ...]) -> dict[Condition, Finding]:
    """The two conditions that rest on simulated amounts."""
    iterations = next(check for check in checks if check.name == ITERATIONS)
    reasons = {
        ConditionStatus.ESTABLISHED: (),
        ConditionStatus.UNKNOWN: (FeasibilityReason.AMOUNT_UNKNOWN,),
    }
    turn, amounts = another_turn(iterations), worst(check.status for check in checks)
    simulated = Basis.SIMULATED_RESOURCES
    no_turn = reasons | {ConditionStatus.FAILED: (FeasibilityReason.NO_TURN_LEFT,)}
    short = reasons | {ConditionStatus.FAILED: (FeasibilityReason.RESERVE_NOT_COVERED,)}
    return {
        Condition.ANOTHER_TURN: Finding(turn, no_turn[turn], (), simulated),
        Condition.RESOURCES: Finding(amounts, short[amounts], (), simulated),
    }


# The assessment


def not_evaluated(prefix: ProposalPrefix, row: ResultRow, stop: tuple[str, str]) -> FeasibilityRow:
    """A row that keeps its place when an earlier question stopped it."""
    return FeasibilityRow(
        candidate_id=row.candidate_id,
        version=row.version,
        risk=RISK,
        scope=SCOPE,
        state=FeasibilityState.NOT_EVALUATED,
        stopped_by=stop,
        conditions={},
        sample=None,
        sample_reused=False,
        resources=(),
        temporaries=(),
        later_state=None,
        later_check_ids=(),
        capture_id=prefix.capture_id,
        end_id=None,
        later_event_ids=(),
        later_blocks=(),
        later_gaps=(),
        policy_revision=prefix.ledger.policy.revision,
        evidence_ids=row.evidence_ids,
    )


def stopped(a: RelevanceState, b: RiskState, c: CoverageRow) -> tuple[str, str] | None:
    """The first question that keeps D from being asked."""
    if a is not RelevanceState.YES:
        return "A", str(a)
    if b is not RiskState.YES:
        return "B", str(b)
    return None if c.state is CoverageState.UNCHECKED else ("C", str(c.state))


def assess_feasibility(
    prefix: ProposalPrefix,
    end: TurnEnd,
    extraction: Extraction,
    relevance: Relevance,
    risks: Risks,
    coverage: Coverage,
    deriver: Deriver,
    planned: Iterable[Sample] = (),
    resources: SimulatedResources | None = None,
    method: AuditMethod = HELPER_AUDIT,
) -> Feasibility:
    """Question D for every row of one proposal, only where C is `UNCHECKED` (v3.3 §6).

    `planned` holds samples that exist already. `resources` defaults to the frozen settings.
    """
    parts = (end, extraction, relevance, risks, coverage)
    if {part.proposal_id for part in parts} != {prefix.proposal_id}:
        raise ValueError("the assessments and the evidence belong to different proposals")
    if deriver.prefix is not prefix or end.capture_id != prefix.capture_id:
        raise ValueError("the derivation or the end of the turn belongs to another capture")
    if any(
        turn.selection_id is not None for turn in end.ledger.turns if turn.number >= turn_of(end)
    ):
        raise ValueError("evidence from after CP5 cannot take part")
    rows = list(zip(extraction.rows, relevance.rows, risks.rows, coverage.rows, strict=True))
    if any(len({(item.candidate_id, item.version) for item in items}) != 1 for items in rows):
        raise ValueError("the earlier questions were assessed for other rows")
    if not rows:
        return Feasibility(prefix.proposal_id, (), FeasibilityState.NOT_EVALUATED, relevance.reason)

    policy = prefix.ledger.policy
    stops = [stopped(a.state, b.state, c) for _, a, b, c in rows]
    open_rows = [items for items, stop in zip(rows, stops, strict=True) if stop is None]
    state = EndState(prefix, end, [row for row, *_ in open_rows]) if open_rows else None
    answer = Slice(prefix, deriver)
    known = [*planned, *(c.sample for *_, c in open_rows if c.sample is not None)]

    def assess(index: int, row: ResultRow, risk: RiskRow) -> FeasibilityRow:
        sample, reused = sample_for(row, known, policy)
        one = RowFeasibility(state, index, row, risk, sample, answer, method)
        extra = 0 if method.batched else len(sample.positions) - 1
        checks = check_resources(resources or policy.simulated_resources, extra)
        preserved, names = one.state_preserved()
        settled, later = one.later_check()
        blocks, gaps = one.later_period(later)
        found = {
            Condition.SOURCE_AVAILABLE: one.source(),
            Condition.VERSION_IDENTIFIABLE: one.version(),
            Condition.INDEPENDENT_METHOD: one.independent_method(),
            Condition.STATE_PRESERVED: preserved,
            **resource_findings(checks),
            Condition.NOT_RESOLVED_LATER: settled,
        }
        evidence = {i for finding in found.values() for i in finding.evidence_ids}
        return FeasibilityRow(
            candidate_id=row.candidate_id,
            version=row.version,
            risk=RISK,
            scope=SCOPE,
            state=judge({condition: finding.status for condition, finding in found.items()}),
            stopped_by=None,
            conditions=found,
            sample=sample,
            sample_reused=reused,
            resources=checks,
            temporaries=names,
            later_state=later.state,
            later_check_ids=tuple(check.id for check in possible_checks(later)),
            capture_id=prefix.capture_id,
            end_id=end.end_id,
            later_event_ids=end.later_ids,
            later_blocks=blocks,
            later_gaps=gaps,
            policy_revision=policy.revision,
            evidence_ids=tuple(sorted(evidence)),
        )

    found = iter([assess(i, row, risk) for i, (row, _, risk, _) in enumerate(open_rows)])
    results = tuple(
        next(found) if stop is None else not_evaluated(prefix, items[0], stop)
        for items, stop in zip(rows, stops, strict=True)
    )
    return Feasibility(prefix.proposal_id, results, None, None, state)


def turn_of(end: TurnEnd) -> int:
    """The turn of the capturing block."""
    return next(block.turn for block in end.ledger.blocks if block.id == end.block_id)
