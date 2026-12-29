"""One decision per root proposal: allow it, or propose one hold (Step 8, P0 §7, v3.3 §6.6).
Joins the ledger, candidates and Questions A to D, ranks what qualifies and prepares the
message. The offline analyser and the scripted run share it. Nothing is suppressed here.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from fractions import Fraction

from .candidates import (
    AttributionReason,
    AttributionStatus,
    CandidateSet,
    Extraction,
    ResultRow,
    SetAside,
    extract_candidates,
)
from .dependence import (
    Edge,
    Relevance,
    RelevanceReason,
    RelevanceRow,
    Slice,
    assess_relevance,
)
from .derivation import Deriver, derive_values
from .feasibility import (
    HELPER_AUDIT,
    AuditMethod,
    CombinedResources,
    Condition,
    ConditionStatus,
    Feasibility,
    FeasibilityRow,
    ResourceCheck,
    TurnEnd,
    assess_feasibility,
    combine_resources,
    turn_end,
)
from .feedback import Concern, Describer, FeedbackGap, write_message
from .intervention import HoldState
from .ledger import Candidate, Gap, GapCode, Ledger, Proposal, ProposalPrefix, proposal_prefix
from .models import (
    Action,
    Assessment,
    CoverageState,
    EvidenceStatus,
    FeasibilityState,
    Policy,
    ReasonCode,
    RelevanceState,
    ResultVersion,
    RiskState,
    Share,
    SimulatedResources,
    risk_identity,
)
from .risks import RiskRow, Risks, assess_risks
from .search import Search, SearchGapReason
from .tokens import CountTokens
from .verification import (
    RISK,
    SCOPE,
    Coverage,
    CoverageRow,
    Sample,
    assess_verification,
)

# The last sentence of every message, exactly as in P0 §7 (owner ruling). Not a setting.
CLOSING = 'When you are done, set answer["ready"] = True again to resubmit.'

# Calls that the settings do not list. They make a search incomplete (P0 §2.2 and §8).
UNRECOGNISED = {
    SearchGapReason.UNRECOGNISED_HARNESS,
    SearchGapReason.UNRECOGNISED_LIBRARY,
    SearchGapReason.UNRESOLVED_CALL,
}


# Questions A to C


@dataclass(frozen=True)
class Answers:
    """Questions A to C for one frozen proposal prefix."""

    prefix: ProposalPrefix = field(repr=False)
    deriver: Deriver = field(repr=False)
    extraction: Extraction
    relevance: Relevance
    risks: Risks
    coverage: Coverage


def answer_questions(prefix: ProposalPrefix, requested: Iterable[Sample] = ()) -> Answers:
    """Run A to C in order on the evidence up to the capture. Their rules are not repeated here."""
    deriver = derive_values(prefix)
    extraction = extract_candidates(prefix, deriver)
    relevance = assess_relevance(prefix, extraction, deriver)
    risks = assess_risks(prefix, extraction, relevance, deriver)
    coverage = assess_verification(prefix, extraction, relevance, risks, requested)
    return Answers(prefix, deriver, extraction, relevance, risks, coverage)


# Records


@dataclass(frozen=True)
class AssessedRow:
    """One result version, risk and scope: the common record and the detail of each stage."""

    record: Assessment
    result: ResultRow
    relevance: RelevanceRow
    risk: RiskRow
    coverage: CoverageRow
    feasibility: FeasibilityRow
    qualifies: bool  # all four outcomes meet the hold condition of the settings


@dataclass(frozen=True)
class RiskKey:
    """What makes two findings the same one. Equal names or values never do."""

    version: ResultVersion
    risk_type: str
    classifier_id: str  # ID of the definition
    scope: str

    @property
    def risk_id(self) -> str:
        return risk_identity(self.risk_type, self.classifier_id)


@dataclass(frozen=True)
class Qualified:
    """One eligible risk, with all that ranking and the message need."""

    key: RiskKey
    exposure: Share
    event_seq: int  # recorded order of the block that produced the version
    order: tuple[int, int]  # position of the version in the code, for one block
    end_id: str | None  # the CP5 state that Question D read
    resources: tuple[ResourceCheck, ...]  # simulated
    temporaries: tuple[str, ...]
    concern: Concern | FeedbackGap


class FitReason(StrEnum):
    """Why a group of risks has no plan that is shown to fit."""

    RESOURCES_SHORT = "RESOURCES_SHORT"  # The added reserves exceed a simulated resource.
    RESOURCES_UNKNOWN = "RESOURCES_UNKNOWN"  # An amount is missing.
    DIFFERENT_STATES = "DIFFERENT_STATES"  # The checks were judged on different REPL states.
    CHECKS_INTERFERE = "CHECKS_INTERFERE"  # One check could replace what another one reads.
    FEEDBACK_INCOMPLETE = "FEEDBACK_INCOMPLETE"  # A required part cannot be written.
    MESSAGE_TOO_LONG = "MESSAGE_TOO_LONG"  # The complete message exceeds the limit.


@dataclass(frozen=True)
class FitAttempt:
    """One leading group that was tried. Its amounts are simulated."""

    risks: tuple[RiskKey, ...]
    resources: CombinedResources | None  # None when the amounts cannot be combined
    message: str | None = field(repr=False)  # None when it cannot be written completely
    tokens: int | None
    limit: int
    reasons: tuple[FitReason, ...]
    feedback_gaps: tuple[FeedbackGap, ...]

    @property
    def fits(self) -> bool:
        return not self.reasons


@dataclass(frozen=True)
class Selection:
    """Ranking and fitting of the eligible risks."""

    ranked: tuple[Qualified, ...]
    duplicates: tuple[Qualified, ...]  # same classifier, version, risk type and scope
    attempts: tuple[FitAttempt, ...]  # largest group first

    @property
    def plan(self) -> FitAttempt | None:
        """The first group that fits. Smaller ones are not tried after it."""
        return self.attempts[-1] if self.attempts and self.attempts[-1].fits else None

    @property
    def omitted(self) -> tuple[tuple[Qualified, tuple[FitReason, ...]], ...]:
        """Eligible risks outside the message, with the reasons of the group they would join.
        No reason means that the largest number of risks per message was already reached.
        """
        size = len(self.plan.risks) if self.plan else 0
        reasons = {len(attempt.risks): attempt.reasons for attempt in self.attempts}
        return tuple(
            (item, reasons.get(rank, ())) for rank, item in enumerate(self.ranked, 1) if rank > size
        )


@dataclass(frozen=True)
class Decision:
    """The decision on one root turn. A HOLD is only proposed, under simulated resources."""

    run: str
    turn: int | None
    proposal_id: str | None
    candidate: Candidate | None  # raw evidence: the effective answer and its events
    capture_id: str | None  # evidence boundary of Questions A to C
    end_id: str | None  # evidence boundary of Question D (CP5)
    action: Action
    reasons: tuple[ReasonCode, ...]
    policy_revision: str
    hold_available: bool  # before this decision, which never uses the hold up
    search: Search | None = None
    candidate_set: CandidateSet | None = None
    set_aside: tuple[SetAside, ...] = ()
    gaps: tuple[Gap, ...] = ()  # problems of the evidence up to CP5
    turn_incomplete: bool = False  # events between the capture and CP5 are missing
    rows: tuple[AssessedRow, ...] = ()
    selection: Selection | None = None

    @property
    def message(self) -> str | None:
        """The prepared message of a proposed hold."""
        plan = self.selection.plan if self.selection else None
        return plan.message if plan else None

    @property
    def selected(self) -> tuple[AssessedRow, ...]:
        """The rows in the message, highest rank first."""
        plan = self.selection.plan if self.selection else None
        items = self.selection.ranked[: len(plan.risks)] if plan else ()
        rows = {(r.result.candidate_id, r.result.version): r for r in self.rows}
        return tuple(rows[(item.key.classifier_id, item.key.version)] for item in items)


# Rows

A_REASONS = {
    RelevanceState.NO_PATH: ReasonCode.NO_DEPENDENCY,
    RelevanceState.NO_BELOW_THRESHOLD: ReasonCode.BELOW_THRESHOLD,
    RelevanceState.INDETERMINATE: ReasonCode.EVIDENCE_UNCERTAIN,
}
B_REASONS = {
    RiskState.NO: ReasonCode.RISK_NOT_PRESENT,
    RiskState.INDETERMINATE: ReasonCode.EVIDENCE_UNCERTAIN,
}
C_REASONS = {
    CoverageState.FAILED: ReasonCode.CHECK_DISAGREES,
    CoverageState.COVERED: ReasonCode.CHECK_COVERED,
    CoverageState.PARTIAL: ReasonCode.CHECK_PARTIAL,
    CoverageState.INCONCLUSIVE: ReasonCode.CHECK_INCONCLUSIVE,
    CoverageState.INDETERMINATE: ReasonCode.EVIDENCE_UNCERTAIN,
}


def meets_condition(
    a: RelevanceState, b: RiskState, c: CoverageState, d: FeasibilityState, policy: Policy
) -> bool:
    """The hold condition of the settings, for one row."""
    wanted = policy.hold_condition
    return (a, b, c, d) == (wanted.a, wanted.b, wanted.c, wanted.d)


def row_reasons(
    a: RelevanceState,
    b: RiskState,
    c: CoverageState,
    d: FeasibilityState,
    failed: Iterable[Condition] = (),
) -> tuple[ReasonCode, ...]:
    """Why a row does not qualify, from the first question that stopped it."""
    for state, reasons in ((a, A_REASONS), (b, B_REASONS), (c, C_REASONS)):
        if state in reasons:
            return (reasons[state],)
    if d is FeasibilityState.INDETERMINATE:
        return (ReasonCode.EVIDENCE_UNCERTAIN,)
    if d is not FeasibilityState.NO:
        return ()
    failed = set(failed)
    found = [ReasonCode.LATER_SAME_TURN_CHECK] if Condition.NOT_RESOLVED_LATER in failed else []
    if failed - {Condition.NOT_RESOLVED_LATER}:
        found.append(ReasonCode.NOT_FEASIBLE)
    return tuple(found)


def path_step(edge: Edge) -> str:
    """One step of the dependency path, in the names of the trace."""

    def label(version: ResultVersion | None) -> str:
        return f"{version.binding}#{version.revision}" if version else "?"

    return (
        f"{edge.producer_event} {label(edge.producer)} -> "
        f"{edge.consumer_event} {label(edge.consumer)} ({edge.kind})"
    )


def attribution_basis(row: ResultRow) -> EvidenceStatus:
    """What the link between stored records and their producer rests on."""
    if row.status is AttributionStatus.ESTABLISHED:
        return EvidenceStatus.DERIVED
    several = AttributionReason.SEVERAL_PRODUCERS in row.reasons
    return EvidenceStatus.AMBIGUOUS if several else EvidenceStatus.UNAVAILABLE


def assessed_rows(
    answers: Answers, feasibility: Feasibility, resources: SimulatedResources
) -> list[AssessedRow]:
    """One record for every row, also for those that an early question stopped."""
    ledger = answers.prefix.ledger
    seq = {event.id: event.seq for event in ledger.events}
    found = []
    for result, a, b, c, d in zip(
        answers.extraction.rows,
        answers.relevance.rows,
        answers.risks.rows,
        answers.coverage.rows,
        feasibility.rows,
        strict=True,
    ):
        cited = {*result.evidence_ids, *a.evidence_ids, *b.evidence_ids, *c.evidence_ids}
        events = tuple(sorted(cited, key=seq.__getitem__))
        # A slot is named only when the evidence has exactly one.
        slots = {str(s) for i in events if (s := ledger.event(i).raw.get("slot")) is not None}
        states = (a.state, b.state, c.state, d.state)
        qualifies = meets_condition(*states, ledger.policy)
        failed = (k for k, item in d.conditions.items() if item.status is ConditionStatus.FAILED)
        exposure = a.exposure
        known = exposure.exposed is not None and exposure.members is not None
        record = Assessment(
            run=ledger.run,
            proposal_id=answers.prefix.proposal_id,
            version=result.version,
            risk_type=RISK,
            classifier_id=result.candidate_id,
            scope=SCOPE,
            policy_revision=ledger.policy.revision,
            a=a.state,
            b=b.state,
            c=c.state,
            d=d.state,
            source_event_ids=events,
            helper_slot=slots.pop() if len(slots) == 1 else None,
            dependency_path=tuple(path_step(edge) for edge in a.edges),
            exposure=Share(exposure.exposed, exposure.members, exposure.unit) if known else None,
            fallback_share=b.fallback,
            attribution_basis=attribution_basis(result),
            reasons=(ReasonCode.QUALIFYING_RISK,)
            if qualifies
            else row_reasons(*states, failed=failed),
            matching_check_ids=c.matching_check_ids,
            budget_snapshot=resources if d.resources else None,
        )
        found.append(AssessedRow(record, result, a, b, c, d, qualifies))
    return found


# Ranking (P0 §7, v3.3 §6.6)


def rank(items: Iterable[Qualified]) -> tuple[tuple[Qualified, ...], tuple[Qualified, ...]]:
    """Distinct risks in order, and the duplicates that were left out.

    Higher exposure comes first, then the earlier event, then the risk ID. Exposures are
    compared only within one unit. With a single risk family, groups of other units keep the
    order of their first event (v3.3 §6.6).
    """

    def place(item: Qualified) -> tuple:
        # The parts after the risk ID only make the order complete.
        version = item.key.version
        last = (item.key.scope, item.order, version.binding, version.revision)
        return item.event_seq, item.key.risk_id, *last

    first: dict[str, tuple] = {}
    items = sorted(items, key=place)
    for item in items:
        first.setdefault(item.exposure.unit, place(item))

    def precedence(item: Qualified) -> tuple:
        share = Fraction(item.exposure.numerator, item.exposure.denominator)  # exact
        return first[item.exposure.unit], -share, place(item)

    distinct: dict[RiskKey, Qualified] = {}
    duplicates = []
    for item in sorted(items, key=precedence):
        if item.key in distinct:
            duplicates.append(item)
        else:
            distinct[item.key] = item
    return tuple(distinct.values()), tuple(duplicates)


# Fitting (P0 §6 and §7)


def interfere(group: Sequence[Qualified]) -> bool:
    """Whether a check could replace what another check reads. Unnamed values count as such."""
    if any(not item.temporaries for item in group):
        return True
    written = {name for item in group for name in item.temporaries}
    concerns = [item.concern for item in group if isinstance(item.concern, Concern)]
    return bool(written & {name for c in concerns for name in (c.labels, c.texts)})


def try_group(
    group: Sequence[Qualified], policy: Policy, count_tokens: CountTokens, helper: str
) -> FitAttempt:
    """Test one leading group as a whole. Each risk was already found feasible alone."""
    reasons = []
    same_state = len({item.end_id for item in group}) == 1
    combined = combine_resources([item.resources for item in group]) if same_state else None
    if combined is None:
        reasons.append(FitReason.DIFFERENT_STATES)
    elif combined.status is ConditionStatus.FAILED:
        reasons.append(FitReason.RESOURCES_SHORT)
    elif combined.status is ConditionStatus.UNKNOWN:
        reasons.append(FitReason.RESOURCES_UNKNOWN)
    if interfere(group):
        reasons.append(FitReason.CHECKS_INTERFERE)
    gaps = tuple(item.concern for item in group if isinstance(item.concern, FeedbackGap))
    message = tokens = None
    if gaps:
        reasons.append(FitReason.FEEDBACK_INCOMPLETE)
    else:
        message = write_message([item.concern for item in group], helper, CLOSING)
        tokens = count_tokens(message)
        if tokens > policy.message_limit_tokens:
            reasons.append(FitReason.MESSAGE_TOO_LONG)
    return FitAttempt(
        risks=tuple(item.key for item in group),
        resources=combined,
        message=message,
        tokens=tokens,
        limit=policy.message_limit_tokens,
        reasons=tuple(reasons),
        feedback_gaps=gaps,
    )


def select(
    items: Iterable[Qualified],
    policy: Policy,
    count_tokens: CountTokens,
    helper: str = HELPER_AUDIT.helper,
) -> Selection:
    """The largest leading group that fits. A higher-ranked risk is never passed over."""
    ranked, duplicates = rank(items)
    attempts: list[FitAttempt] = []
    for size in range(min(policy.risks_per_message, len(ranked)), 0, -1):
        attempts.append(try_group(ranked[:size], policy, count_tokens, helper))
        if attempts[-1].fits:
            break
    return Selection(ranked, duplicates, tuple(attempts))


def fit_reasons(last: FitAttempt) -> tuple[ReasonCode, ...]:
    """Why even the highest-ranked risk has no plan. The attempt keeps the details."""
    found = []
    if FitReason.MESSAGE_TOO_LONG in last.reasons:
        found.append(ReasonCode.MESSAGE_TOO_LONG)
    if set(last.reasons) - {FitReason.MESSAGE_TOO_LONG}:
        found.append(ReasonCode.NO_CONFIRMED_FIT)
    return tuple(found)


# The decision


def silence_reasons(answers: Answers, records: Iterable[Assessment]) -> tuple[ReasonCode, ...]:
    """Why no risk qualifies. None of these says that the answer was verified."""
    found = {
        RelevanceReason.EMPTY_CANDIDATE_SET: [ReasonCode.NO_SUPPORTED_RISK_FOUND],
        RelevanceReason.NO_CURRENT_RESULT: [ReasonCode.NO_CURRENT_RESULT],
    }.get(answers.relevance.reason, [])
    found += [reason for record in records for reason in record.reasons]
    gaps = answers.extraction.search.gaps
    if gaps:
        found.append(ReasonCode.SEARCH_INCOMPLETE)
    if any(gap.reason in UNRECOGNISED for gap in gaps):
        found.append(ReasonCode.UNRECOGNISED_CALL)
    return tuple(dict.fromkeys(found))


def effective_proposal(ledger: Ledger, turn: int, at_cp5: bool) -> Proposal | None:
    """The explicit root answer that native selection takes, or would take, in this turn.

    A turn without a selection event counts only when the caller vouches for CP5. Otherwise
    a native limit may have ended the run first.
    """
    pending = (ledger.pending,) if at_cp5 and ledger.pending is not None else ()
    return next((p for p in (*ledger.proposals, *pending) if p.turn == turn), None)


def qualified_items(
    rows: Sequence[AssessedRow],
    answers: Answers,
    feasibility: Feasibility,
    method: AuditMethod,
) -> list[Qualified]:
    """The eligible rows with their rank values and what the message says about them."""
    ledger = answers.prefix.ledger
    order: Mapping[ResultVersion, tuple[int, int]] = {v.id: v.order for v in ledger.versions}
    behind = Slice(answers.prefix, answers.deriver)
    open_rows = [row for row in rows if row.feasibility.stopped_by is None]
    describers = {
        index: Describer(
            feasibility.turn_state,
            index,
            row.result,
            row.relevance,
            row.risk,
            row.feasibility,
            behind,
            method,
        )
        for index, row in enumerate(open_rows)
        if row.qualifies
    }
    # One message can hold several risks, so no point may show the label of another one.
    hidden = frozenset(label for item in describers.values() for label in item.stored.values())
    found = []
    for index, describer in describers.items():
        row = open_rows[index]
        assert row.result.version is not None  # Question A is not YES without one
        key = RiskKey(row.result.version, RISK, row.result.candidate_id, SCOPE)
        found.append(
            Qualified(
                key=key,
                exposure=row.record.exposure,
                event_seq=ledger.event(key.version.event).seq,
                order=order[key.version],
                end_id=row.feasibility.end_id,
                resources=row.feasibility.resources,
                temporaries=row.feasibility.temporaries,
                concern=describer.describe(hidden),
            )
        )
    return found


def turn_gaps(ledger: Ledger, turn: int) -> tuple[Gap, ...]:
    """Gaps of the blocks of one turn, for a turn that has no usable capture."""
    ids = {i for item in ledger.turns if item.number == turn for i in item.block_ids}
    return tuple(gap for gap in ledger.gaps if gap.event_id in ids)


def decide(
    ledger: Ledger,
    count_tokens: CountTokens,
    turn: int | None = None,
    block_count: int | None = None,
    hold: HoldState | None = None,
    resources: SimulatedResources | None = None,
    planned: Iterable[Sample] = (),
    method: AuditMethod = HELPER_AUDIT,
) -> Decision:
    """Decide on the proposal of one root turn, by default the last one of the ledger.

    Before native selection has run, the caller names the turn and its number of code blocks.
    That states that every block finished and that the native limit checks passed (CP5).
    """
    if block_count is not None and turn is None:
        raise ValueError("a turn without a selection event has to be named")
    if hold is not None and hold.run != ledger.run:
        raise ValueError("the hold state belongs to another run")
    if turn is None:
        turn = ledger.turns[-1].number if ledger.turns else None
    policy = ledger.policy
    available = hold is None or not hold.consumed
    proposal = None if turn is None else effective_proposal(ledger, turn, block_count is not None)

    if proposal is None:
        gaps = () if turn is None else turn_gaps(ledger, turn)
        uncertain = any(gap.code is GapCode.CANDIDATE_UNCERTAIN for gap in gaps)
        return Decision(
            run=ledger.run,
            turn=turn,
            proposal_id=None,
            candidate=None,
            capture_id=None,
            end_id=None,
            action=Action.NATIVE,
            reasons=(ReasonCode.NO_ROOT_PROPOSAL,)
            + ((ReasonCode.EVIDENCE_UNCERTAIN,) if uncertain else ()),
            policy_revision=policy.revision,
            hold_available=available,
            gaps=gaps,
        )

    def allow(*reasons: ReasonCode) -> Decision:
        """Release without an assessment."""
        return Decision(
            run=ledger.run,
            turn=turn,
            proposal_id=proposal.id,
            candidate=proposal.candidate,
            capture_id=proposal.candidate.capture_id,
            end_id=None,
            action=Action.ALLOW,
            reasons=reasons,
            policy_revision=policy.revision,
            hold_available=available,
            gaps=turn_gaps(ledger, turn),
        )

    if not available:  # the release after a hold never waits for an analysis
        return allow(ReasonCode.ALREADY_HELD)
    prefix, end = proposal_prefix(ledger, proposal), turn_end(ledger, proposal, block_count)
    if prefix is None or end is None:  # the cutoff is unknown, so nothing can be assessed
        return allow(ReasonCode.EVIDENCE_UNCERTAIN)
    return assess_proposal(
        proposal,
        prefix,
        end,
        count_tokens,
        resources or policy.simulated_resources,
        planned,
        method,
    )


def assess_proposal(
    proposal: Proposal,
    prefix: ProposalPrefix,
    end: TurnEnd,
    count_tokens: CountTokens,
    resources: SimulatedResources,
    planned: Iterable[Sample],
    method: AuditMethod,
) -> Decision:
    """Questions A to D, ranking and fitting for a proposal that could still be held."""
    policy = prefix.ledger.policy
    answers = answer_questions(prefix)
    feasibility = assess_feasibility(
        prefix,
        end,
        answers.extraction,
        answers.relevance,
        answers.risks,
        answers.coverage,
        answers.deriver,
        planned,
        resources,
        method,
    )
    rows = assessed_rows(answers, feasibility, resources)
    selection = None
    if any(row.qualifies for row in rows):
        items = qualified_items(rows, answers, feasibility, method)
        selection = select(items, policy, count_tokens, method.helper)
        plan = selection.plan
        action = Action.HOLD if plan else Action.ALLOW
        reasons = (ReasonCode.QUALIFYING_RISK,) if plan else fit_reasons(selection.attempts[-1])
    else:
        action = Action.ALLOW
        reasons = silence_reasons(answers, [row.record for row in rows])
    return Decision(
        run=prefix.ledger.run,
        turn=proposal.turn,
        proposal_id=proposal.id,
        candidate=proposal.candidate,
        capture_id=prefix.capture_id,
        end_id=end.end_id,
        action=action,
        reasons=reasons,
        policy_revision=policy.revision,
        hold_available=True,
        search=answers.extraction.search,
        candidate_set=answers.extraction.candidate_set,
        set_aside=answers.extraction.set_aside,
        gaps=end.ledger.gaps,
        turn_incomplete=end.lost,
        rows=tuple(with_action(row, action) for row in rows),
        selection=selection,
    )


def with_action(row: AssessedRow, action: Action) -> AssessedRow:
    return replace(row, record=replace(row.record, action=action))
