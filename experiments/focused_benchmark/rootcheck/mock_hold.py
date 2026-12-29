"""External wrapper of the native loop at CP5 (Step 10, P0 §7, v3.3 §3.1 and §4.1).
The native limit check runs first. The shared analyser then decides on the root turn, and the
decision is saved privately. It only watches: every answer passes and no message is sent.
"""

from contextlib import ExitStack
from dataclasses import dataclass, field
from functools import wraps
from time import perf_counter_ns
from typing import Any
from unittest.mock import patch

from ..observation import Observer
from .decide import decide
from .intervention import HoldState
from .ledger import NATIVE_FIRST_TURN, OBSERVED_FIRST_TURN, build_ledger
from .models import Policy
from .run_offline import plain, report_bytes, turn_report, write_report
from .tokens import CountTokens

ROOT_DEPTH = 0  # rlm/core/rlm.py, `RLM.__init__`: the depth of a run without a parent
NOTES = {
    "decision": "A proposed action. Every native answer passed unchanged, also after HOLD.",
    "simulated_feasibility": "Assumed amounts, not the usage or the limits of this run.",
}


class WatchError(RuntimeError):
    """RootCheck has no evidence to assess this turn. The native run is not affected."""


@dataclass
class WatchedTurn:
    """One root turn that passed the native checks: what was decided and how long it took."""

    turn: int
    started_ns: int  # monotonic
    blocks: int | None = None
    action: str | None = None  # None when the assessment failed
    errors: list[str] = field(default_factory=list)  # RootCheck's own, never native ones
    ledger_ns: int | None = None
    decision_ns: int | None = None  # includes the prefix ledgers that `decide` builds
    recording_ns: int | None = None
    total_ns: int | None = None


class Watch:
    """RootCheck beside one native run, as a context manager around that run.

    `folder` is new, private and relative to the report root of `run_offline`.
    """

    def __init__(self, policy: Policy, count_tokens: CountTokens, folder: str):
        self.policy, self.count_tokens, self.folder = policy, count_tokens, folder
        self.observer: Observer | None = None
        self.hold: HoldState | None = None  # never advanced here, so never consumed
        self.turns: list[WatchedTurn] = []
        self.errors: list[str] = []  # outside any turn
        self.patches = ExitStack()

    def __enter__(self) -> "Watch":
        # Imported here, so that loading this file never loads the native library.
        from rlm.core.rlm import RLM

        native_check, install = RLM._check_iteration_limits, Observer.install

        @wraps(native_check)
        def checked(instance: Any, iteration: Any, iteration_num: int, lm_handler: Any) -> Any:
            # Outside every `try`: a native error leaves here unchanged and ends the turn
            # before RootCheck looks at it.
            result = native_check(instance, iteration, iteration_num, lm_handler)
            if instance.depth == ROOT_DEPTH:
                self.assess(iteration, iteration_num)
            return result

        @wraps(install)
        def installed(observer: Observer) -> Any:
            result = install(observer)
            self.observer, self.hold = observer, HoldState(observer.run_id)
            return result

        with ExitStack() as patches:
            patches.enter_context(patch.object(RLM, "_check_iteration_limits", checked))
            patches.enter_context(patch.object(Observer, "install", installed))
            self.patches = patches.pop_all()
        return self

    def __exit__(self, *error: Any) -> None:
        # The patches go first, so nothing that follows can leave one behind.
        self.patches.close()
        try:
            summary = {"turns": self.turns, "errors": self.errors}
            write_report("processing", self.folder, report_bytes(plain(summary)))
        except Exception as failure:
            self.errors.append(described(failure))

    @property
    def failures(self) -> list[str]:
        """Every RootCheck error of the run. The caller has to report them."""
        return [text for turn in self.turns for text in turn.errors] + self.errors

    def assess(self, iteration: Any, iteration_num: int) -> None:
        """Decide on one root turn and save the record. Reads the iteration, never changes it."""
        turn = iteration_num - NATIVE_FIRST_TURN + OBSERVED_FIRST_TURN
        found = WatchedTurn(turn, perf_counter_ns())
        self.turns.append(found)
        record: dict[str, Any] = {}
        # Only RootCheck's own work is inside. `Exception` leaves out an interrupt or an exit.
        try:
            found.blocks = len(iteration.code_blocks)
            record = self.decided(found)
        except Exception as failure:
            found.errors.append(described(failure))
        recording = perf_counter_ns()
        try:
            self.save(found, iteration_num, record)
        except Exception as failure:
            found.errors.append(described(failure))
        ended = perf_counter_ns()
        found.recording_ns, found.total_ns = ended - recording, ended - found.started_ns

    def decided(self, found: WatchedTurn) -> dict[str, Any]:
        """Build the ledger from the events so far and ask the shared analyser."""
        if self.observer is None:
            raise WatchError("no observer is installed, so there are no events")
        start = perf_counter_ns()
        # A copy of the list. The selection event of this turn does not exist yet.
        events = list(self.observer.events)
        ledger = build_ledger([{"source": "worker", "event": e} for e in events], self.policy)
        built = perf_counter_ns()
        found.ledger_ns = built - start
        # The number of blocks vouches for CP5: all of them finished and the limits passed.
        decision = decide(
            ledger, self.count_tokens, turn=found.turn, block_count=found.blocks, hold=self.hold
        )
        found.decision_ns = perf_counter_ns() - built
        found.action = decision.action.value
        return {
            "run": ledger.run,
            "events_seen": len(events),
            "last_event": events[-1]["event_id"],
            "assessment": turn_report(ledger, decision),
        }

    def save(self, found: WatchedTurn, iteration_num: int, record: dict[str, Any]) -> None:
        """Write the private record of one turn. It never enters the observer's events."""
        hold = self.hold
        content = {
            "notes": NOTES,
            "native_iteration": iteration_num,
            "watched": plain(found),  # times that are not known yet are in `processing`
            **record,
            "hold": {**plain(hold), "consumed": hold.consumed} if hold else None,
            "intervention": {"performed": False, "answers_suppressed": 0, "messages_sent": 0},
        }
        write_report(f"turn-{found.turn:03d}", self.folder, report_bytes(content))


def described(failure: Exception) -> str:
    """An error as text, for the record."""
    return f"{type(failure).__name__}: {failure}"
