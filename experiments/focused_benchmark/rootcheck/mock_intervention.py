"""Carries out one proposed hold in a scripted native run (Step 11, P0 §7, v3.3 §4.1 and §6.8).
It suppresses the held answers, adds the prepared message to the next root prompt and lets the
next proposal pass. Opt-in: `Watch` alone stays passive. The shared analyser decides everything.
"""

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import wraps
from time import perf_counter_ns
from typing import Any
from unittest.mock import patch

from .decide import Decision, decide
from .intervention import Delivery, HoldState
from .ledger import GapCode, Ledger, build_ledger
from .mock_hold import ROOT_DEPTH, Watch, WatchedTurn, WatchError, described
from .models import Action
from .reassess import FollowUp, reassess
from .run_offline import plain, report_bytes, turn_report, write_report

NOTES = {
    "decision": "A proposed action. What was done is recorded apart, in the files named hold-*.",
    "simulated_feasibility": "Assumed amounts, not the usage or the limits of this run.",
}
OUTCOME_NOTES = {
    "insertion": "What the adapter did. Only a later request can show that the message arrived.",
    "follow_up": "Observations after the hold. They decided nothing and judge no answer.",
}


class EvidenceError(RuntimeError):
    """The evidence for a hold is missing or contradicts itself, so no hold is carried out."""


class IntegrityError(RuntimeError):
    """Some answers were cleared and could not be put back. The native run must not go on."""


class NotApplied(StrEnum):
    """Why a proposed hold was not carried out. The hold then stays unused."""

    NO_TURN_LEFT = "NO_TURN_LEFT"  # The native loop allows no turn after this one.
    TURNS_UNKNOWN = "TURNS_UNKNOWN"  # The native allowance cannot be read.
    NOT_PREPARED = "NOT_PREPARED"  # Evidence, message or private record is incomplete.
    ROLLED_BACK = "ROLLED_BACK"  # Clearing failed midway and every answer was put back.


@dataclass(frozen=True)
class BlockAnswer:
    """What one block had captured before the hold."""

    block_id: str
    answer: str | None  # an empty text is an answer, None is not
    capture_id: str | None  # None only without an answer


@dataclass(frozen=True)
class Suppression:
    """The evidence of one hold. It is complete before any answer is cleared."""

    run: str
    root: str
    turn: int
    iteration_num: int  # native, zero-based
    max_iterations: int  # of the running root
    remaining_turns: int  # native turns after the held one. Says nothing about time or cost.
    proposal_id: str
    capture_id: str
    blocks: tuple[BlockAnswer, ...]  # in the order of the native scan
    message: str
    applied: bool = False  # True once every answer was seen to be None


def safely_described(failure: BaseException) -> str:
    """As `described`, and safe when an error cannot be shown as text. Keeping a note of one error
    must never raise another one in its place."""
    try:
        return described(failure)
    except Exception:
        return f"{type(failure).__name__}: this error cannot be shown as text"


def turns_left(max_iterations: Any, iteration_num: int) -> int | None:
    """Native turns after this one, None when the allowance is unknown (v3.3 §7.2)."""
    if type(max_iterations) is not int:
        return None
    return max_iterations - (iteration_num + 1)


def block_answers(ledger: Ledger, turn: int) -> tuple[BlockAnswer, ...]:
    """The recorded answer of every block of a turn. A missing record is never read as None."""
    ids = next((item.block_ids for item in ledger.turns if item.number == turn), ())
    found = []
    for block in (item for item in ledger.blocks if item.id in ids):
        result = ledger.event(block.result_id).raw if block.result_id else {}
        if "final_answer" not in result:
            raise EvidenceError(f"{block.id} has no recorded answer")
        answer, capture = result["final_answer"], None
        if answer is not None:
            capture = block.capture_ids[-1] if block.capture_ids else None
            if capture is None or ledger.event(capture).raw.get("content") != answer:
                raise EvidenceError(f"{block.id} has no capture of its answer")
        found.append(BlockAnswer(block.id, answer, capture))
    return tuple(found)


@dataclass(frozen=True)
class MismatchReading:
    """One native choice that differs from the mirrored one. The gap itself stays in the ledger."""

    event_id: str
    authorised: bool  # the hold of this run explains it completely
    against: tuple[str, ...]  # what the evidence does not show


def read_mismatches(ledger: Ledger, done: Suppression | None) -> tuple[MismatchReading, ...]:
    """Tell the demonstrated hold from any other `SELECTION_MISMATCH`. A held run gets no pass."""
    ids = [gap.event_id for gap in ledger.gaps if gap.code is GapCode.SELECTION_MISMATCH]
    found = []
    for event_id in ids:
        against = tuple(unexplained(ledger, event_id, done))
        found.append(MismatchReading(event_id, not against, against))
    return tuple(found)


def unexplained(ledger: Ledger, event_id: str, done: Suppression | None) -> list[str]:
    """Everything that speaks against this hold as the cause of one mismatch."""
    if done is None or not done.applied:
        return ["no suppression is shown"]
    choice = ledger.event(event_id)
    turn = next(item for item in ledger.turns if item.selection_id == event_id)
    proposal = next((item for item in ledger.proposals if item.turn == turn.number), None)
    try:
        blocks = block_answers(ledger, turn.number)
    except EvidenceError:
        blocks = None
    facts = {
        "run": ledger.run == done.run,
        "root": choice.node == ledger.root == done.root,
        "turn": turn.number == choice.raw.get("iteration") == done.turn,
        "proposal": proposal is not None and proposal.id == done.proposal_id,
        "capture": proposal is not None and proposal.candidate.capture_id == done.capture_id,
        "original answers": blocks == done.blocks,
        # A missing field is no evidence of None.
        "nothing selected": "selected" in choice.raw and choice.raw["selected"] is None,
    }
    return [name for name, shown in facts.items() if not shown]


def check_restored(found: list[Any], answers: list[str | None]) -> None:
    """Number, order, type and value of every answer. An empty text is not None."""
    if [(type(item), item) for item in found] != [(type(item), item) for item in answers]:
        raise EvidenceError("the answers that were read back are not the original ones")


def feedback_turn(message: str) -> dict[str, str]:
    """The message as a user turn of its own, exactly as it was prepared."""
    return {"role": "user", "content": message}


class Intervention(Watch):
    """A `Watch` that also carries out one hold. All state belongs to this one run."""

    def __init__(self, *args: Any):
        super().__init__(*args)
        self.allowance: Any = None  # `max_iterations` of the running root
        self.decision: Decision | None = None  # of the turn being assessed
        self.ledger: Ledger | None = None  # behind that decision
        self.held: Decision | None = None
        self.held_iteration: Any = None  # the very object that native formatting receives next
        self.suppression: Suppression | None = None
        self.not_applied: NotApplied | None = None
        self.insertion: str | None = None  # None before the held turn was formatted
        self.follow_up: FollowUp | None = None

    def __enter__(self) -> "Intervention":
        from rlm.core import rlm as core

        super().__enter__()
        # The passive wrapper calls the native check once and assesses a root turn behind it.
        native_format, checked = core.format_iteration, core.RLM._check_iteration_limits

        @wraps(checked)
        def noted(instance: Any, *args: Any, **kwargs: Any) -> Any:
            if instance.depth == ROOT_DEPTH:
                self.allowance = getattr(instance, "max_iterations", None)
            return checked(instance, *args, **kwargs)

        @wraps(native_format)
        def formatted(iteration: Any, *args: Any, **kwargs: Any) -> Any:
            # Outside every `try`: a native error leaves here unchanged.
            messages = native_format(iteration, *args, **kwargs)
            if self.held is None or iteration is not self.held_iteration or self.insertion:
                return messages
            return self.with_feedback(messages)

        with ExitStack() as undo:
            undo.callback(self.patches.close)  # only if a patch below fails
            # Before `Observer.install`, so the observer wraps this one and is unwound first.
            self.patches.enter_context(patch.object(core, "format_iteration", formatted))
            self.patches.enter_context(patch.object(core.RLM, "_check_iteration_limits", noted))
            undo.pop_all()
        return self

    def __exit__(self, *error: Any) -> None:
        # Outside every `try`: a patch that cannot be removed must not be hidden.
        self.patches.close()
        # The native run is over. Its answer or error leaves here unchanged, whatever fails now.
        try:
            super().__exit__(*error)  # the patches are gone, so only the summary is left
        except Exception as failure:
            self.errors.append(safely_described(failure))
        try:
            if self.suppression is not None:
                self.close_hold(error[1])
        except Exception as failure:
            self.errors.append(safely_described(failure))

    # The decision

    def decided(self, found: WatchedTurn) -> dict[str, Any]:
        """As in `Watch`, which was accepted unchanged, but the decision itself is kept."""
        if self.observer is None:
            raise WatchError("no observer is installed, so there are no events")
        start = perf_counter_ns()
        events = list(self.observer.events)
        ledger = build_ledger([{"source": "worker", "event": e} for e in events], self.policy)
        built = perf_counter_ns()
        found.ledger_ns = built - start
        decision = decide(
            ledger, self.count_tokens, turn=found.turn, block_count=found.blocks, hold=self.hold
        )
        found.decision_ns = perf_counter_ns() - built
        found.action = decision.action.value
        self.ledger, self.decision = ledger, decision
        return {
            "run": ledger.run,
            "events_seen": len(events),
            "last_event": events[-1]["event_id"],
            "assessment": turn_report(ledger, decision),
        }

    def save(self, found: WatchedTurn, iteration_num: int, record: dict[str, Any]) -> None:
        """The private record of one decision, before anything is done about it."""
        content = {
            "notes": NOTES,
            "native_iteration": iteration_num,
            "watched": plain(found),
            **record,
            "hold": self.hold_state(self.hold),
        }
        self.write(f"turn-{found.turn:03d}", content)

    def write(self, name: str, content: dict[str, Any]) -> None:
        write_report(name, self.folder, report_bytes(content))

    @staticmethod
    def hold_state(hold: HoldState | None) -> dict[str, Any] | None:
        return {**plain(hold), "consumed": hold.consumed} if hold else None

    # The hold

    def assess(self, iteration: Any, iteration_num: int) -> None:
        """Decide and save as `Watch` does, then act on a real HOLD while the hold is unused."""
        self.decision = self.ledger = None
        super().assess(iteration, iteration_num)
        decision, found = self.decision, self.turns[-1]
        if decision is None or decision.action is not Action.HOLD or self.hold.consumed:
            return
        # Only RootCheck's own work is inside. An `IntegrityError` has to reach the native loop.
        try:
            self.carry_out(iteration, iteration_num, decision, found)
        except IntegrityError as failure:
            found.errors.append(safely_described(failure))
            raise
        except Exception as failure:
            found.errors.append(safely_described(failure))

    def carry_out(
        self, iteration: Any, iteration_num: int, decision: Decision, found: WatchedTurn
    ) -> None:
        """Check the native allowance, prepare and save the evidence, then clear the answers."""
        remaining = turns_left(self.allowance, iteration_num)
        if remaining is None or remaining < 1:
            reason = NotApplied.TURNS_UNKNOWN if remaining is None else NotApplied.NO_TURN_LEFT
            return self.leave(reason, iteration_num, remaining)
        try:
            if found.errors:
                raise EvidenceError("the decision could not be saved")
            prepared = self.prepare(iteration, iteration_num, decision, remaining)
            after = self.hold.after_suppression(decision.proposal_id)
            content = {"evidence": plain(prepared), "hold_if_applied": self.hold_state(after)}
            self.write("hold-prepared", content)
        except Exception as failure:
            found.errors.append(safely_described(failure))
            return self.leave(NotApplied.NOT_PREPARED, iteration_num, remaining)

        results = [block.result for block in iteration.code_blocks]
        try:
            self.clear(results)
        except Exception as failure:
            found.errors.append(safely_described(failure))
            self.put_back(results, prepared)
            return self.leave(NotApplied.ROLLED_BACK, iteration_num, remaining)
        # From here on the hold is used, whatever happens to the records or the message.
        self.hold, self.held, self.held_iteration = after, decision, iteration
        self.suppression = replace(prepared, applied=True)
        content = {"evidence": plain(self.suppression), "hold": self.hold_state(self.hold)}
        self.write("hold-applied", content)

    def leave(self, reason: NotApplied, iteration_num: int, remaining: int | None) -> None:
        """Keep a proposed hold as a proposal. Native selection goes on as it would have."""
        self.not_applied = reason
        content = {
            "reason": plain(reason),
            "proposal_id": self.decision.proposal_id,
            "native_iteration": iteration_num,
            "max_iterations": self.allowance if type(self.allowance) is int else None,
            "remaining_turns": remaining,
            "hold": self.hold_state(self.hold),
        }
        self.write("hold-not-applied", content)

    def prepare(
        self, iteration: Any, iteration_num: int, decision: Decision, remaining: int
    ) -> Suppression:
        """Copy every original answer with its evidence. Any contradiction stops the hold."""
        ledger, message = self.ledger, decision.message
        blocks = block_answers(ledger, decision.turn)
        first = next((item for item in blocks if item.answer is not None), None)
        candidate = decision.candidate
        proposed = BlockAnswer(candidate.block_id, candidate.content, decision.capture_id)
        if [block.result.final_answer for block in iteration.code_blocks] != [
            item.answer for item in blocks
        ]:
            raise EvidenceError("the native answers differ from the recorded ones")
        if first != proposed:
            raise EvidenceError("the first native answer is not the assessed one")
        if not message:
            raise EvidenceError("the decision holds no message")
        return Suppression(
            run=ledger.run,
            root=ledger.root,
            turn=decision.turn,
            iteration_num=iteration_num,
            max_iterations=self.allowance,
            remaining_turns=remaining,
            proposal_id=decision.proposal_id,
            capture_id=decision.capture_id,
            blocks=blocks,
            message=message,
        )

    @staticmethod
    def clear(results: list[Any]) -> None:
        """Clear every answer that the native loop is about to scan."""
        for result in results:
            result.final_answer = None
        if any(result.final_answer is not None for result in results):
            raise EvidenceError("an answer is still there after it was cleared")

    @staticmethod
    def put_back(results: list[Any], prepared: Suppression) -> None:
        """Undo a partial suppression and prove it. Without that proof the run has to stop.

        It is called while the clearing error is handled, so that error stays in the chain.
        """
        answers = [item.answer for item in prepared.blocks]
        failures: list[Exception] = []
        try:
            for result, answer in zip(results, answers, strict=True):
                try:
                    result.final_answer = answer
                except Exception as failure:  # the other answers still have to be put back
                    failures.append(failure)
            if not failures:
                check_restored([result.final_answer for result in results], answers)
        except Exception as failure:  # reading back or comparing failed, so nothing is shown
            failures.append(failure)
        if failures:
            texts = [safely_described(failure) for failure in failures]
            raise IntegrityError(f"original answers were not restored: {texts}") from failures[0]

    # The message

    def with_feedback(self, messages: list[dict[str, str]]) -> list[dict[str, str]]:
        """The native messages of the held turn and one more. Tried once, never again."""
        self.insertion = "FAILED"
        try:
            longer = [*messages, feedback_turn(self.suppression.message)]
            # Inserted is not delivered: no request has shown the message yet.
            self.hold = self.hold.after_delivery(Delivery.UNKNOWN)
        except Exception as failure:
            self.errors.append(safely_described(failure))
            self.hold = self.hold.after_delivery(Delivery.FAILED)
            return messages
        self.insertion = "INSERTED"
        return longer

    # After the run

    def close_hold(self, ended_with: BaseException | None) -> None:
        """Reassess once and save what followed. The native result or error is not touched."""
        started = perf_counter_ns()
        content: dict[str, Any] = {
            "notes": OUTCOME_NOTES,
            "hold": self.hold_state(self.hold),
            "insertion": self.insertion or "NOT_REACHED",
            "native_error": safely_described(ended_with) if ended_with is not None else None,
        }

        def attempt(name: str, work: Callable[[], Any]) -> Any:
            """One piece of the follow-up. Its error is kept and stops nothing else."""
            try:
                found = work()
                content[name] = plain(found)
                return found
            except Exception as failure:
                self.errors.append(safely_described(failure))
                content[name], content[f"{name}_error"] = None, safely_described(failure)
                return None

        try:
            rows = [{"source": "worker", "event": event} for event in self.observer.events]
            ledger = build_ledger(rows, self.policy)
        except Exception as failure:
            self.errors.append(safely_described(failure))
            content["evidence_error"] = safely_described(failure)
        else:
            self.follow_up = attempt("follow_up", lambda: reassess(self.held, ledger, self.hold))
            attempt("mismatches", lambda: read_mismatches(ledger, self.suppression))
        content["follow_up_ns"] = perf_counter_ns() - started
        try:
            self.write("hold-outcome", content)
        except Exception as failure:
            self.errors.append(safely_described(failure))
