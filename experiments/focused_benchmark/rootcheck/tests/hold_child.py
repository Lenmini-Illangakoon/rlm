"""One scripted run of a hold case in its own process (Step 11, P0 §7 and §13, v3.3 §4.1).
The controls of Step 10 come first and are the same ones. Arms: N native only, R passive
RootCheck, H with the hold. Usage: python -I -B hold_child.py <arm> <case> <new folder>.
"""

import hashlib
import json
import os
import sys
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # `-I` leaves this folder out

import native_child as step10  # only the standard library, so nothing native is loaded yet

ADAPTER = "experiments.focused_benchmark.rootcheck.mock_intervention"
# rlm/core/types.py: the details of a helper call that a block result keeps
CALL_RECORDS = {"RLMChatCompletion", "UsageSummary", "ModelUsageSummary"}


def exact(value: object, seen: tuple[int, ...] = ()) -> object:
    """A typed copy of a value for a comparison within one run.

    As `shown` of Step 10, and it opens the native records of helper calls. An object of another
    kind keeps its identity, so its replacement shows. No live reference stays in the copy.
    """
    kind = type(value)
    if value is None or kind in (bool, int, float, str):
        return step10.shown(value)
    if id(value) in seen:
        return {"type": kind.__name__, "cycle": True}
    seen = (*seen, id(value))
    if kind in (list, tuple):
        return {"type": kind.__name__, "items": [exact(item, seen) for item in value]}
    if kind in (set, frozenset):
        return {"type": kind.__name__, "items": sorted((exact(i, seen) for i in value), key=str)}
    if kind in (dict, defaultdict) or kind.__name__ == "_AnswerDict":
        pairs = [[exact(key, seen), exact(item, seen)] for key, item in dict.items(value)]
        return {"type": kind.__name__, "pairs": pairs}
    if kind.__module__ == "rlm.core.types" and kind.__name__ in CALL_RECORDS:
        fields = {name: exact(item, seen) for name, item in vars(value).items()}
        return {"type": kind.__name__, "fields": fields}
    return {"type": kind.__name__, "opaque": True, "id": id(value)}


class HoldProbe(step10.Probe):
    """The passive probe of Step 10 with three more views, the same ones in every arm.

    The native messages are copied before anything is added, and the REPL is read around the
    end of a turn and before each block. No argument or result is changed.

    The whole contents of a turn are copied right before and right after the adapter. These
    copies go to a file of their own, so no comparison of two runs ever reads their raw times.
    """

    def __init__(self, stream, copies):
        super().__init__(stream)
        self.copies = copies
        self.copied = None  # depth and iteration of the last copy before the adapter

    def copy_turn(self, moment, instance, iteration, iteration_num, error=None) -> None:
        env = self.repls[instance.depth]
        row = {
            "moment": moment,
            "behind_row": self.count,
            "depth": instance.depth,
            "iteration": iteration_num,
            "error": error,
            "response": exact(iteration.response),
            "blocks": [
                {
                    "objects": [id(block), id(block.result)],
                    "code": exact(block.code),
                    "result": {name: exact(item) for name, item in vars(block.result).items()},
                }
                for block in iteration.code_blocks
            ],
            "repl": exact(env.locals),
            "capture_slot": exact(env._last_final_answer),
        }
        self.copies.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
        self.copies.flush()

    def install(self, max_errors: int | None) -> None:
        from unittest.mock import patch

        from rlm.core import rlm as core
        from rlm.environments.local_repl import LocalREPL

        super().install(max_errors)
        self.repls = {}  # the REPL of each depth. The scripts run one completion at a time.
        environment, execute = core.get_environment, LocalREPL.execute_code
        limits, native_format = core.RLM._check_iteration_limits, core.format_iteration
        turn_prompt = core.build_user_prompt

        def environment_view(*args, **kwargs):
            env = environment(*args, **kwargs)
            self.repls[self.depth] = env
            return env

        def execute_view(env, code):
            self.note("before_block", depth=self.depth, state=self.state_of(env))
            return execute(env, code)

        def limits_view(instance, iteration, iteration_num, lm_handler):
            result = limits(instance, iteration, iteration_num, lm_handler)
            self.end_of_turn("cp5_before", instance, iteration, iteration_num)
            self.copy_turn("before", instance, iteration, iteration_num)
            self.copied = (instance.depth, iteration_num)
            return result

        def format_view(iteration):
            messages = native_format(iteration)
            self.note("native_format", depth=self.depth, messages=messages)
            return messages

        def turn_prompt_view(*args, **kwargs):
            message = turn_prompt(*args, **kwargs)
            self.note("turn_prompt", depth=self.depth, message=message)
            return message

        for owner, name, replacement in (
            (core, "get_environment", environment_view),
            (LocalREPL, "execute_code", execute_view),
            (core.RLM, "_check_iteration_limits", limits_view),
            (core, "format_iteration", format_view),
            (core, "build_user_prompt", turn_prompt_view),
        ):
            self.patches.enter_context(patch.object(owner, name, replacement))

    def outer_view(self):
        """The same reading behind RootCheck. It is entered after it and left before it."""
        from unittest.mock import patch

        from rlm.core import rlm as core

        limits = core.RLM._check_iteration_limits

        def behind(instance, iteration, iteration_num, lm_handler):
            turn = (instance, iteration, iteration_num)
            try:
                result = limits(*turn, lm_handler)
            except BaseException as error:
                # A native error comes before the first copy. Behind it only the adapter raises.
                if self.copied == (instance.depth, iteration_num):
                    self.copy_turn("stopped", *turn, error=type(error).__name__)
                raise
            self.copy_turn("after", *turn)
            self.end_of_turn("cp5_after", *turn)
            return result

        return patch.object(core.RLM, "_check_iteration_limits", behind)

    @staticmethod
    def state_of(env) -> dict:
        return {name: step10.shown(value) for name, value in env.locals.items()}

    def end_of_turn(self, kind, instance, iteration, iteration_num) -> None:
        self.note(
            kind,
            depth=instance.depth,
            iteration=iteration_num,
            answers=[step10.shown(block.result.final_answer) for block in iteration.code_blocks],
            state=self.state_of(self.repls[instance.depth]),
        )


def adapter_source() -> str:
    return (step10.ROOTCHECK / "mock_intervention.py").read_text(encoding="utf-8")


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def broken_adapter(changes: list[tuple[str, str]]) -> str:
    """Load the adapter with deliberate defects, in this process only. The file is not touched.
    Returns the hash of the source that really runs."""
    import importlib.util

    source = adapter_source()
    for old, new in changes:
        if source.count(old) != 1:
            raise ValueError(f"the adapter holds this text {source.count(old)} times: {old}")
        source = source.replace(old, new)
    module = importlib.util.module_from_spec(importlib.util.find_spec(ADAPTER))
    exec(compile(source, "broken mock_intervention", "exec"), vars(module))
    sys.modules[ADAPTER] = module
    sys.modules[ADAPTER.rpartition(".")[0]].mock_intervention = module
    return text_hash(source)


def refusing_results(numbers: list[int]):
    """Make the native result object refuse some of the times that an answer is cleared."""
    from unittest.mock import patch

    from rlm.core.types import REPLResult

    count = [0]

    def assign(result, name, value):
        if name == "final_answer" and value is None and "final_answer" in vars(result):
            count[0] += 1
            if count[0] in numbers:
                raise RuntimeError("injected by the test")
        elif name == "final_answer" and "final_answer" in vars(result) and 0 in numbers:
            raise RuntimeError("injected by the test, while putting back")
        object.__setattr__(result, name, value)

    return patch.object(REPLResult, "__setattr__", assign, create=True)


def failing_rollback(loses_first: bool, fired: dict) -> ExitStack:
    """The second clear fails. The rollback then puts both answers back, or silently loses the
    first one, and its first reading of an answer fails once. `fired` tells what happened."""
    from unittest.mock import patch

    from rlm.core.types import REPLResult

    fired |= {
        "clears": 0,
        "put_back": 0,
        "lost": 0,
        "failed_reads": 0,
        "read_inside_rollback": None,
    }

    def assign(result, name, value):
        if name == "final_answer" and "final_answer" in vars(result):
            if value is None:
                fired["clears"] += 1
                if fired["clears"] == 2:
                    raise RuntimeError("injected by the test")
            elif fired["clears"] == 2:
                fired["put_back"] += 1
                if loses_first and fired["put_back"] == 1:
                    fired["lost"] += 1
                    return
        object.__setattr__(result, name, value)

    def read(result, name):
        if name == "final_answer" and fired["put_back"] == 2 and not fired["failed_reads"]:
            fired["failed_reads"] += 1
            callers, frame = set(), sys._getframe(1)
            while frame:
                callers.add(frame.f_code.co_name)
                frame = frame.f_back
            fired["read_inside_rollback"] = "put_back" in callers
            raise RuntimeError("injected by the test, while reading back")
        return object.__getattribute__(result, name)

    with ExitStack() as patches:
        for name, replacement in (("__setattr__", assign), ("__getattribute__", read)):
            patches.enter_context(patch.object(REPLResult, name, replacement, create=True))
        return patches.pop_all()


def unreadable_events(kind: type, fired: dict):
    """The final events cannot be read inside the follow-up. The observer itself is untouched,
    so the independent snapshots around the follow-up still read it."""
    from unittest.mock import patch

    fired["event_reads"] = 0
    close_hold = kind.close_hold

    class Unreadable:
        @property
        def events(self):
            fired["event_reads"] += 1
            raise RuntimeError("injected by the test")

    def without_events(instance, *args):
        observer, instance.observer = instance.observer, Unreadable()
        try:
            return close_hold(instance, *args)
        finally:
            instance.observer = observer

    return patch.object(kind, "close_hold", without_events)


def inject(case: dict, arm: ExitStack, module, fired: dict) -> None:
    """The faults that a case declares, in RootCheck's own work or in the native result object."""
    from unittest.mock import patch

    if "rollback" in case:
        arm.enter_context(failing_rollback(case["rollback"] == "first answer lost", fired))
    if case.get("unreadable_events"):
        arm.enter_context(unreadable_events(module.Intervention, fired))
    if "refuse" in case:
        arm.enter_context(refusing_results(case["refuse"]))
    if fault := case.get("inject"):
        owner = getattr(module, fault["owner"]) if "owner" in fault else module
        name = fault["where"]
        original = getattr(owner, name)

        def failing(*args, **kwargs):
            # A writer fails for one file only, so the other records still show what happened.
            if fault.get("file") and not any(value == fault["file"] for value in args):
                return original(*args, **kwargs)
            raise RuntimeError("injected by the test")

        arm.enter_context(patch.object(owner, name, failing))


def watch_events(watcher, mode: str, arm: ExitStack, outcome: dict) -> dict:
    """Snapshots of the observer's events around every piece of RootCheck's work, and of the
    first decision before and after everything that follows it."""
    from unittest.mock import patch

    kind = type(watcher)

    def events():
        return watcher.observer.events if watcher.observer else []

    guard, late = step10.EventGuard(events), step10.EventGuard(events)
    kept = {"guard": guard, "late": late}
    assess = kind.assess

    def guarded(instance, iteration, iteration_num):
        guard.begin("assessment", iteration_num + 1)
        try:
            return assess(instance, iteration, iteration_num)
        finally:
            guard.end()
            if getattr(instance, "held", None) is not None and "first" not in kept:
                kept["ledger"] = instance.ledger
                kept["first"] = kept["seen"] = instance.held
                outcome["decision_at_the_hold"] = decision_text(instance.ledger, instance.held)

    arm.enter_context(patch.object(kind, "assess", guarded))
    if mode == "H":
        for name, label, own in (
            ("with_feedback", "formatting", guard),
            ("close_hold", "reassessment", late),
        ):
            original = getattr(kind, name)

            def around(instance, value, original=original, label=label, own=own):
                own.begin(label)
                try:
                    return original(instance, value)
                finally:
                    own.end()

            arm.enter_context(patch.object(kind, name, around))
    arm.callback(guard.end)  # closed in reverse order, so after the exit of the watcher
    return kept


def count_reassessments(module, watcher, kept: dict, probe: HoldProbe, probed: dict):
    """Note every call of the function that the adapter really resolves, before it runs. An
    injected failure counts too. The snapshots around `close_hold` cannot see a second call."""
    from unittest.mock import patch

    resolved, calls = module.reassess, []

    def counted(decision, ledger, hold, *args, **kwargs):
        calls.append(None)
        probe.note(
            "reassess_call",
            number=len(calls),
            held_decision=decision is kept.get("first"),
            decision=decision_digest(decision),
            events=[event.id for event in ledger.events],
            hold={
                "of_the_adapter": hold is watcher.hold,
                "suppressed": hold.suppressed,
                "consumed": hold.consumed,
            },
            patches_left=step10.changed(probed, step10.attributes()),
        )
        return resolved(decision, ledger, hold, *args, **kwargs)

    return patch.object(module, "reassess", counted)


def decision_digest(decision) -> str:
    from experiments.focused_benchmark.rootcheck.run_offline import plain

    return text_hash(json.dumps(plain(decision)))


def decision_text(ledger, decision) -> dict:
    """The whole first decision as it is now: its report and a digest of every shown field."""
    from experiments.focused_benchmark.rootcheck.run_offline import turn_report

    return {"report": turn_report(ledger, decision), "fields": decision_digest(decision)}


def run_case(case: dict, mode: str, folder: Path, probe: HoldProbe, outcome: dict) -> None:
    from experiments.focused_benchmark import runtime

    native = step10.attributes()
    probe.install(case.get("max_errors"))
    probed = step10.attributes()
    transport = step10.ScriptedTransport(case["replies"], case["models"], probe)
    request = {
        "run_id": case.get("run_id", f"scripted-{case['id']}"),
        "config": case["config"],
        "context": case["context"],
        "query": case["query"],
        "instrumented": mode != "N",
    }
    work = folder / "work"
    work.mkdir()
    arm = ExitStack()
    watcher, kept, fired = None, {}, {}
    if mode != "N":
        # Imported in these arms only, so the baseline never loads RootCheck.
        import experiments.focused_benchmark.rootcheck.mock_intervention  # noqa: F401

        # Kept with every run, so its evidence can always be bound to the code behind it.
        outcome["adapter_sha256"] = text_hash(adapter_source())
        if "broken" in case:
            outcome["adapter_sha256"] = broken_adapter(case["broken"])
        from experiments.focused_benchmark.rootcheck import mock_hold, mock_intervention, tokens
        from experiments.focused_benchmark.rootcheck.models import load_policy

        policy = load_policy()
        relative = folder.relative_to(step10.LOCAL / "rootcheck").as_posix()
        kind = mock_intervention.Intervention if mode == "H" else mock_hold.Watch
        counter = tokens.load_counter(policy.tokenizer)
        watcher = kind(policy, counter, f"{relative}/decisions")
        if mode == "H":
            inject(case, arm, mock_intervention, fired)
        kept = watch_events(watcher, mode, arm, outcome)
        if mode == "H":
            arm.enter_context(count_reassessments(mock_intervention, watcher, kept, probe, probed))
        arm.enter_context(watcher)
        arm.callback(kept["guard"].begin, "closing")
    arm.enter_context(probe.outer_view())
    try:
        with arm:
            result = runtime.run(request, work, transport=transport)
        probe.note(
            "returned",
            response=step10.shown(result["response"]),
            native_usage=result["native_usage"],
            trajectory=result["trajectory"],
        )
    except Exception as error:  # the native error is evidence of the case, never hidden
        kind = type(error)
        details = {name: step10.shown(value) for name, value in vars(error).items()}
        probe.note(
            "raised", type=f"{kind.__module__}.{kind.__name__}", text=str(error), details=details
        )
        # Beside the rows that two arms are compared on.
        outcome["raised_from"] = {
            name: None if behind is None else f"{type(behind).__name__}: {behind}"
            for name, behind in (("cause", error.__cause__), ("context", error.__context__))
        }
    outcome["left_by_the_arm"] = step10.changed(probed, step10.attributes())
    probe.patches.close()
    outcome["left_by_the_probe"] = step10.changed(native, step10.attributes())
    outcome["unused_replies"] = len(transport.replies) - transport.used
    outcome["script_problems"] = transport.problems
    outcome["injected"] = fired
    if watcher is not None:
        outcome["watched_turns"] = [turn.turn for turn in watcher.turns]
        outcome["rootcheck_failures"] = watcher.failures
        outcome["hold_consumed"] = watcher.hold.consumed if watcher.hold else False
        guard, late = kept["guard"], kept["late"]
        outcome["observer_events"] = {
            "spans": guard.spans,
            "reassessment": late.spans,
            "in_memory": [step10.digest(event) for event in guard.events()],
        }
        if "first" in kept:
            outcome["decision_at_the_end"] = decision_text(kept["ledger"], kept["first"])
            follow = watcher.follow_up
            outcome["same_decision"] = watcher.held is kept["first"] and (
                follow is None or follow.decision is kept["first"]
            )
    from rlm.clients.base_lm import BaseLM

    outcome["client_classes"] = sorted(kind.__name__ for kind in BaseLM.__subclasses__())
    outcome["rootcheck_loaded"] = any(name.endswith("rootcheck.decide") for name in sys.modules)


def main(mode: str, case_id: str, folder: Path) -> None:
    isolation = step10.Isolation(folder)
    isolation.install()
    sys.path.insert(0, str(step10.REPO))
    outcome = {"mode": mode, "case": case_id, "environment": sorted(os.environ), "blocked": None}
    from hold_cases import CASES

    with (
        (folder / "evidence.jsonl").open("x", encoding="utf-8") as stream,
        (folder / "contents.jsonl").open("x", encoding="utf-8") as copies,
    ):
        probe = HoldProbe(stream, copies)
        try:
            run_case(CASES[case_id], mode, folder, probe, outcome)
        except ImportError as error:  # a missing dependency. Nothing is installed.
            outcome["blocked"] = f"{type(error).__name__}: {error}"
    outcome["refusals"] = list(isolation.refusals)
    with (folder / "outcome.json").open("x", encoding="utf-8") as file:
        json.dump(outcome, file, indent=2)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], Path(sys.argv[3]).resolve())
