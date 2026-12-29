"""What happened after a hold (Step 8, v3.3 §6.8). Observation only.
Reuses Questions A to C on the evidence at the next submission or at the end of the run.
The first decision is never changed, and nothing here can hold, delay or judge an answer.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from .candidates import ResultRow
from .decide import Answers, AssessedRow, Decision, answer_questions, effective_proposal
from .dependence import PathStatus, RelevanceRow, Slice, assess_row
from .intervention import Delivery, HoldState
from .ledger import Ledger, ProposalPrefix, build_ledger, proposal_prefix
from .models import (
    Action,
    CoverageState,
    RelevanceState,
    ResultVersion,
    RiskState,
    SampleCompletion,
)
from .verification import CoverageRow, Sample, verify


class Ending(StrEnum):
    """How the run went on after the hold."""

    RESUBMITTED = "RESUBMITTED"  # A new explicit root answer.
    DEFAULT_ANSWER = "DEFAULT_ANSWER"  # The native loop gave its own answer instead.
    RUN_FAILED = "RUN_FAILED"  # The run ended with an error or a native limit.
    RETURNED_WITHOUT_PROPOSAL = "RETURNED_WITHOUT_PROPOSAL"  # It ended with no explicit answer.
    NOT_RECORDED = "NOT_RECORDED"  # The evidence stops before any ending.


# Root events that end a run, in the order in which they can appear.
ENDINGS = {
    "finalization_path": Ending.DEFAULT_ANSWER,
    "node_failure": Ending.RUN_FAILED,
    "actual_return": Ending.RETURNED_WITHOUT_PROPOSAL,
}


class Link(StrEnum):
    """Whether the new answer still depends on the held result. NO_LONGER_USED is no check."""

    STILL_USED = "STILL_USED"  # An evidenced path from that version reaches the new answer.
    NO_LONGER_USED = "NO_LONGER_USED"  # A complete search shows no path.
    UNKNOWN = "UNKNOWN"  # Neither is shown.
    NOT_APPLICABLE = "NOT_APPLICABLE"  # There is no new answer.


class Correspondence(StrEnum):
    """How another result of the new answer relates to the held one."""

    LATER_REVISION = "LATER_REVISION"  # The same definition filled the same variable again.
    SAME_CLASSIFIER = "SAME_CLASSIFIER"  # The same definition filled another variable.
    SAME_VARIABLE = "SAME_VARIABLE"  # Another definition filled the variable later: another risk.
    UNKNOWN = "UNKNOWN"  # No shown relation. It is not taken as a replacement.


@dataclass(frozen=True)
class RiskFollowUp:
    """One held risk afterwards. Doing the sample and covering the risk are separate facts."""

    risk_id: str
    candidate_id: str
    version: ResultVersion  # the version of the hold
    sample: Sample  # as it was requested
    coverage_before: CoverageState
    coverage: CoverageRow  # Question C for the same version, on the new evidence
    completion: SampleCompletion
    matched: tuple[int, ...]  # sampled positions by the outcome of their check
    mismatched: tuple[int, ...]
    unresolved: tuple[int, ...]
    link: Link
    path: RelevanceRow | None  # evidence of the link


@dataclass(frozen=True)
class OtherResult:
    """A result that the first decision did not know, assessed for itself. No state is carried
    over, neither from another version nor from another classifier.
    """

    candidate_id: str
    version: ResultVersion | None
    relations: tuple[tuple[str, ResultVersion, Correspondence], ...]  # to each held risk
    a: RelevanceState
    b: RiskState
    c: CoverageState


@dataclass(frozen=True)
class FollowUp:
    """Observations after one hold. A changed answer says nothing about its quality."""

    decision: Decision = field(repr=False)  # the original one, untouched
    ending: Ending
    ending_id: str | None  # the event that shows the ending
    turn: int | None  # of the new answer
    proposal_id: str | None
    delivery: Delivery  # what the request shows, else what the adapter saw
    delivery_recorded: Delivery  # shown by the next root request alone
    delivery_adapter: Delivery  # as the adapter reported it, also where the two disagree
    delivery_count: int | None  # times the request holds the whole message, None when unknown
    delivery_id: str | None  # the recorded request, None when it shows nothing
    risks: tuple[RiskFollowUp, ...]  # empty when the new evidence has no usable boundary
    others: tuple[OtherResult, ...]
    search_complete: bool | None  # of the new answer
    answer_changed: bool | None  # text only, None without a new answer
    turns: int | None  # root turns after the held one, up to the new answer or the end
    elapsed_ns: int | None  # recorded clock, from CP5 to the last event considered
    helper_calls: int | None  # root helper calls in that period
    tokens: int | None = None  # the observer records totals of whole runs only


def later_ending(ledger: Ledger, after: int) -> tuple[Ending, str | None]:
    """The first recorded root event after the hold that ends the run without a new answer."""
    for event in ledger.events:
        if event.seq > after and event.node == ledger.root and event.kind in ENDINGS:
            return ENDINGS[event.kind], event.id
    return Ending.NOT_RECORDED, None


def closing_prefix(ledger: Ledger, ending_id: str | None) -> ProposalPrefix:
    """All evidence up to the end of the run, in the form that Question C reads."""
    events = ledger.events
    if ending_id is not None:
        events = tuple(e for e in events if e.seq < ledger.event(ending_id).seq)
    rows = [{"source": "worker", "event": event.raw} for event in events]
    found = build_ledger(rows, ledger.policy)
    return ProposalPrefix("no proposal", events[-1].id, found.block_facts[-1].id, found)


@dataclass(frozen=True)
class RequestEvidence:
    """What the next root request shows about the message. It never shows that it was read."""

    delivery: Delivery = Delivery.UNKNOWN
    count: int | None = None  # more than one is an anomaly that stays visible
    event_id: str | None = None


def message_delivery(ledger: Ledger, start: int, turn: int, message: str) -> RequestEvidence:
    """Look for the message in the root request right after the held turn, and in no other one.

    A later request repeats the history, so it cannot stand in for one that is missing. `start`
    is the place of CP5 in the event order.
    """
    # Each selection event keeps the messages of the root request that opened its turn.
    turns = (
        event
        for event in ledger.events
        if event.seq > start
        and event.kind == "iteration_selection"
        and event.node == ledger.root
        and event.raw.get("iteration") != turn
    )
    following = next(turns, None)
    if following is None or following.raw.get("iteration") != turn + 1:
        return RequestEvidence()
    prompt = following.raw.get("prompt")
    messages = prompt if isinstance(prompt, tuple) else ()
    readable = [
        item
        for item in messages
        if isinstance(item, Mapping) and isinstance(item.get("content"), str)
    ]
    # What the model wrote itself is no delivery, also when it repeats the message.
    given = [item["content"] for item in readable if item.get("role") != "assistant"]
    count, complete = sum(text.count(message) for text in given), len(readable) == len(messages) > 0
    if count:
        known = count if complete or count > 1 else None
        return RequestEvidence(Delivery.PRESENT, known, following.id)
    if complete:
        return RequestEvidence(Delivery.FAILED, 0, following.id)
    return RequestEvidence()


def link_of(row: RelevanceRow) -> Link:
    return {
        PathStatus.SUPPORTED: Link.STILL_USED,
        PathStatus.ABSENT: Link.NO_LONGER_USED,
        PathStatus.UNRESOLVED: Link.UNKNOWN,
    }[row.path]


def follow_risks(
    held: tuple[AssessedRow, ...], prefix: ProposalPrefix, answers: Answers | None
) -> tuple[RiskFollowUp, ...]:
    """Question C again for each held version, and whether the new answer still uses it."""
    samples = [row.feasibility.sample for row in held]
    found = []
    for row, sample, after in zip(
        held, samples, verify(prefix, [row.result for row in held], samples), strict=True
    ):
        path, link = None, Link.NOT_APPLICABLE
        if answers is not None:
            behind = Slice(prefix, answers.deriver)
            path = assess_row(behind, row.result, answers.extraction.search.complete)
            link = link_of(path)
        outcomes = [check.outcomes for check in after.checks]
        mismatched = {p for one in outcomes for p in one.mismatched}
        matched = {p for one in outcomes for p in one.matched} - mismatched
        found.append(
            RiskFollowUp(
                risk_id=row.record.risk_id,
                candidate_id=row.result.candidate_id,
                version=row.result.version,
                sample=sample,
                coverage_before=row.record.c,
                coverage=after,
                completion=after.sample_completion,
                matched=tuple(p for p in sample.positions if p in matched),
                mismatched=tuple(p for p in sample.positions if p in mismatched),
                unresolved=tuple(p for p in sample.positions if p not in matched | mismatched),
                link=link,
                path=path,
            )
        )
    return tuple(found)


def correspondence(new: ResultRow, old: ResultRow) -> Correspondence:
    """A relation that the identifiers show. Equal content is not one."""
    later = (
        new.version is not None
        and old.version is not None
        and new.version.binding == old.version.binding
        and new.version.revision > old.version.revision
    )
    if new.candidate_id == old.candidate_id:
        return Correspondence.LATER_REVISION if later else Correspondence.SAME_CLASSIFIER
    return Correspondence.SAME_VARIABLE if later else Correspondence.UNKNOWN


def other_results(decision: Decision, answers: Answers) -> tuple[OtherResult, ...]:
    """New results behind the new answer, with their own A to C.

    A risk that the message left out stays in the first decision only. It was not followed, so
    nothing here suggests that it was checked.
    """
    known = {(row.result.candidate_id, row.result.version) for row in decision.rows}
    return tuple(
        OtherResult(
            candidate_id=row.candidate_id,
            version=row.version,
            relations=tuple(
                (old.record.risk_id, old.result.version, correspondence(row, old.result))
                for old in decision.selected
            ),
            a=a.state,
            b=b.state,
            c=c.state,
        )
        for row, a, b, c in zip(
            answers.extraction.rows,
            answers.relevance.rows,
            answers.risks.rows,
            answers.coverage.rows,
            strict=True,
        )
        if (row.candidate_id, row.version) not in known
    )


def reassess(
    decision: Decision,
    ledger: Ledger,
    hold: HoldState,
    turn: int | None = None,
    block_count: int | None = None,
) -> FollowUp:
    """Link later evidence of the same run to a hold that really took place.

    `turn` and `block_count` name a new answer that native selection has not reached yet, as
    in `decide`. Without them the first later proposal of the ledger is used.
    """
    if decision.action is not Action.HOLD or hold.suppressed != decision.proposal_id:
        raise ValueError("only a proposal that was really held can be followed up")
    if not decision.run == ledger.run == hold.run:
        raise ValueError("the evidence belongs to another run")
    capture = ledger.event(decision.capture_id)
    if capture.raw.get("content") != decision.candidate.content:
        raise ValueError("the evidence does not hold the original proposal")

    if turn is None:
        later = (item for item in ledger.proposals if item.turn > decision.turn)
        proposal = next(later, None)
    else:
        if turn <= decision.turn:
            raise ValueError("the follow-up has to come after the held turn")
        proposal = effective_proposal(ledger, turn, block_count is not None)
    start = ledger.event(decision.end_id)
    answers = None
    if proposal is not None:
        ending, ending_id = Ending.RESUBMITTED, proposal.candidate.capture_id
        prefix = proposal_prefix(ledger, proposal)
        if prefix is not None:
            answers = answer_questions(prefix)
    else:
        ending, ending_id = later_ending(ledger, start.seq)
        prefix = closing_prefix(ledger, ending_id)
    shown = message_delivery(ledger, start.seq, decision.turn, decision.message)
    # A suppressed answer was followed by a message, so a report that is absent is unknown.
    seen = Delivery.UNKNOWN if hold.delivery is Delivery.NOT_ATTEMPTED else hold.delivery
    held = decision.selected
    last = prefix.ledger.events[-1] if prefix else None
    clocks = [event.raw.get("monotonic_ns") if event else None for event in (start, last)]
    last_turn = prefix.ledger.turns[-1].number if prefix else None
    return FollowUp(
        decision=decision,
        ending=ending,
        ending_id=ending_id,
        turn=proposal.turn if proposal else None,
        proposal_id=proposal.id if proposal else None,
        delivery=seen if shown.delivery is Delivery.UNKNOWN else shown.delivery,
        delivery_recorded=shown.delivery,
        delivery_adapter=hold.delivery,
        delivery_count=shown.count,
        delivery_id=shown.event_id,
        risks=follow_risks(held, prefix, answers) if prefix else (),
        others=other_results(decision, answers) if answers else (),
        search_complete=answers.extraction.search.complete if answers else None,
        answer_changed=proposal.candidate.content != decision.candidate.content
        if proposal
        else None,
        turns=None if last_turn is None else last_turn - decision.turn,
        elapsed_ns=None if None in clocks else clocks[1] - clocks[0],
        helper_calls=None
        if last is None
        else sum(
            1
            for call in prefix.ledger.helper_calls
            if prefix.ledger.event(call.start_id).seq > start.seq
        ),
    )
