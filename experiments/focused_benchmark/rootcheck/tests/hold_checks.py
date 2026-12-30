"""Runs the hold cases and judges them, one assertion at a time (Step 11, P0 §10, v3.3 §8.2 T20).
Arms: N native only, R passive RootCheck, H with the hold. The comparisons, the normalisation
and the status rule are those of Step 10. The proposed and the applied hold are kept apart.
"""

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from enum import StrEnum
from functools import cached_property
from pathlib import Path
from typing import Any

import native_checks as step10
from hold_cases import (
    ANSWER_A,
    ANSWER_B,
    AUDIT_REPLY,
    AUDIT_REQUEST,
    CASES,
    CONTROL,
    FALLBACK,
    HELD_TURN,
    INJECTED,
    KINDS,
    LEFT_AFTER_STOP,
    MESSAGE_TOKENS,
    NOTES,
    POPULATION,
    READING_BACK,
    SAMPLE,
)
from native_checks import COMPARED, FAIL, NOT_RUN, PASS, Arm, Result, wanted, without_types

from experiments.focused_benchmark.rootcheck.decide import CLOSING, decide
from experiments.focused_benchmark.rootcheck.intervention import HoldState
from experiments.focused_benchmark.rootcheck.ledger import GapCode
from experiments.focused_benchmark.rootcheck.run_offline import turn_report
from experiments.focused_benchmark.rootcheck.trace_reader import BENCHMARK_DIR

CHILD = Path(__file__).with_name("hold_child.py")
ADAPTER = BENCHMARK_DIR / "rootcheck" / "mock_intervention.py"
STEP11 = BENCHMARK_DIR / ".local" / "rootcheck" / "step11"
RUNS, MANIFESTS = STEP11 / "runs", STEP11 / "manifests"
HELD = HELD_TURN - 1  # native, zero-based
SIDE_BY_SIDE = 6  # processes at a time
PHASE_0_RECORD = "rootcheck-phase0-record-20261225-amended2.md"


# Evidence


class MissingEvidence(LookupError):
    """One named piece of evidence does not exist. Told apart from a mistake in a check."""


class Evidence(dict):
    """Saved records by name. A record that does not exist is reported by its name."""

    def __init__(self, name: str, items: Any = ()):
        super().__init__(items)
        self.name = name

    def __missing__(self, key: Any) -> Any:
        raise MissingEvidence(self.name.format(key))


@dataclass
class HoldArm(Arm):
    """The saved evidence of one run, with the records of the adapter."""

    holds: dict[str, dict[str, Any]] = field(default_factory=dict)  # by file name
    # Whole turns right before and right after the adapter, for comparisons inside this run only
    copies: list[dict[str, Any]] = field(default_factory=list)

    def turn_rows(self, kind: str) -> dict[int, dict[str, Any]]:
        """The end-of-turn views of the root, by native iteration."""
        rows = {row["iteration"]: row for row in self.of(kind, depth=0)}
        return Evidence(f"{kind} of native turn {{}}", rows)

    def turn_copies(self, iteration: int, depth: int = 0) -> dict[str, dict[str, Any]]:
        """The copies of one turn by their moment: `before` and `after`, or `stopped`."""
        rows = [c for c in self.copies if (c["iteration"], c["depth"]) == (iteration, depth)]
        return Evidence(f"copy {{}} of native turn {iteration}", {c["moment"]: c for c in rows})

    def root_requests(self) -> list[dict[str, Any]]:
        return self.of("request", role="root")

    def after_hold(self, *kinds: str, **values: Any) -> list[dict[str, Any]]:
        """Rows of the probe behind the end of the held turn."""
        place = self.turn_rows("cp5_after")[HELD]["n"]
        return [row for row in self.of(*kinds, **values) if row["n"] > place]

    @cached_property
    def held_choice(self) -> dict[str, Any]:
        """The observer's selection event of the held turn."""
        for event in self.events:
            if event["kind"] == "iteration_selection" and event["iteration"] == HELD_TURN:
                return event
        raise MissingEvidence("selection event of the held turn")


def load(mode: str, folder: Path, ended: str | None = None) -> HoldArm:
    arm = HoldArm.load(mode, folder, ended)
    arm.records = Evidence("turn-{:03d}.json", arm.records)
    arm.holds = Evidence("{}.json")
    for path in sorted((folder / "decisions").glob("hold-*.json")):
        arm.holds[path.stem] = json.loads(path.read_text(encoding="utf-8"))
    arm.copies = step10.lines(folder / "contents.jsonl")
    return arm


@dataclass
class Judged:
    """What the assertions of one case read: its run with the hold and the runs beside it."""

    case: dict
    h: HoldArm
    n: HoldArm | None = None  # the native run of the same script, or of the shared prefix
    r: HoldArm | None = None  # the passive run of the shared prefix

    @property
    def message(self) -> str:
        """As the shared analyser proposed it, read from the record of the decision."""
        return self.h.records[HELD_TURN]["assessment"]["proposed_action"]["message"]

    @cached_property
    def next_request(self) -> dict[str, Any]:
        for row in self.h.after_hold("request", role="root"):
            return row
        raise MissingEvidence("root request behind the held turn")

    def expected_place(self) -> int:
        """Where the message belongs: behind the history and the native messages of the turn."""
        before = [row for row in self.h.root_requests() if row["n"] < self.next_request["n"]]
        return len(before[-1]["prompt"]) + len(self.native_messages())

    def native_messages(self) -> list[dict[str, str]]:
        """The native output for the held turn, copied before anything could be added."""
        return self.h.after_hold("native_format", depth=0)[0]["messages"]

    def next_request_text(self) -> str:
        """The user message that the next request really held at the place of the message."""
        return self.next_request["prompt"][self.expected_place()]["content"]


Found = tuple[Any, Any, list[str]]  # expected, observed, evidence
Check = Callable[[Judged], Found]


def ids(rows: list[dict[str, Any]], arm: str = "H") -> list[str]:
    return [f"{arm}:{row['n']}" for row in rows]


# The shared prefix (01 to 05)


def shared_rows(arm: HoldArm, *kinds: str) -> list[dict[str, Any]]:
    """Every native step up to the point just before the suppression, normalised as in Step 10."""
    rows = arm.normal.rows
    end = next(r["n"] for r in rows if r["kind"] == "cp5_before" and r["iteration"] == HELD)
    return [row for row in rows if row["n"] <= end and (not kinds or row["kind"] in kinds)]


def shared(*kinds: str) -> Check:
    def check(j: Judged) -> Found:
        own = shared_rows(j.h, *kinds)
        observed = {}
        for control in (j.n, j.r):
            other = shared_rows(control, *kinds)
            same = other == own
            observed[control.mode] = same or step10.first_difference(other, own)
        return {"N": True, "R": True}, observed, ids(own)

    return check


def same_first_decision(j: Judged) -> Found:
    """Candidate, classifier, version, population and simulated resources, all in one report."""
    passive, own = (arm.records[HELD_TURN] for arm in (j.r, j.h))
    observed = {
        "report": step10.differing(passive["assessment"], own["assessment"]),
        "events seen": own["events_seen"] == passive["events_seen"],
    }
    return {"report": [], "events seen": True}, observed, [f"turn-{HELD_TURN:03d}.json"]


# Proposal and suppression (06 to 12)


def actions(arm: Arm) -> dict[int, list[Any]]:
    return {
        turn: [record["assessment"]["proposed_action"][k] for k in ("action", "reasons")]
        for turn, record in step10.assessed(arm).items()
    }


def one_qualifying_decision(j: Judged) -> Found:
    report = j.h.records[HELD_TURN]["assessment"]
    (row,), (d,) = report["derived_assessment"]["rows"], report["simulated_feasibility"]
    record = row["record"]
    share = ("numerator", "denominator")
    observed = {
        "turns with HOLD": [turn for turn, (name, _) in actions(j.h).items() if name == "HOLD"],
        "proposal": report["proposal_id"],
        "states": [record["a"], record["b"], record["c"], d["state"]],
        "exposure": [record["exposure"][name] for name in share],
        "fallback": [record["fallback_share"][name] for name in share],
        "result": [record["version"][name] for name in ("binding", "turn")],
        "capture": step10.event(j.h, step10.boundaries(report)[0])["content"],
    }
    expected = {
        "turns with HOLD": [HELD_TURN],
        "proposal": f"proposal:{HELD_TURN}",
        "states": ["YES", "YES", "UNCHECKED", "YES"],
        "exposure": [3, 4],
        "fallback": [POPULATION, len(NOTES)],
        "result": ["marked", 2],
        "capture": ANSWER_A,
    }
    return expected, observed, step10.boundaries(report)


def held_events(j: Judged, kind: str) -> list[dict[str, Any]]:
    """Events of the held turn, between the two selection events."""
    after = j.h.held_choice["seq"]
    before = max(
        e["seq"] for e in j.h.events if e["kind"] == "iteration_selection" and e["seq"] < after
    )
    return [e for e in j.h.events if e["kind"] == kind and before < e["seq"] < after]


def originals_observed(j: Judged) -> Found:
    captures, results = held_events(j, "candidate_capture"), held_events(j, "python_result")
    observed = {
        "captured": [e["content"] for e in captures],
        "block results": [e["final_answer"] for e in results],
    }
    both = [ANSWER_A, ANSWER_B]
    found = [e["event_id"] for e in (*captures, *results)]
    return {"captured": both, "block results": both}, observed, found


def originals_saved(j: Judged) -> Found:
    """The private record made before the suppression, against the observer's own events."""
    record = j.h.holds["hold-prepared"]
    evidence = record["evidence"]
    captures, starts = held_events(j, "candidate_capture"), held_events(j, "python_start")
    observed = {
        "applied": evidence["applied"],
        "blocks": evidence["blocks"],
        "proposal": [evidence["proposal_id"], evidence["capture_id"], evidence["turn"]],
        "message": evidence["message"] == j.message,
        "prospective hold": [
            record["hold_if_applied"]["suppressed"],
            record["hold_if_applied"]["consumed"],
        ],
        "decision saved": j.h.records[HELD_TURN]["hold"]["consumed"],
    }
    expected = {
        "applied": False,
        "blocks": [
            {"block_id": start["event_id"], "answer": text, "capture_id": capture["event_id"]}
            for start, capture, text in zip(starts, captures, (ANSWER_A, ANSWER_B), strict=True)
        ],
        "proposal": [f"proposal:{HELD_TURN}", captures[0]["event_id"], HELD_TURN],
        "message": True,
        "prospective hold": [f"proposal:{HELD_TURN}", True],
        "decision saved": False,
    }
    return expected, observed, ["hold-prepared.json", *(e["event_id"] for e in captures)]


def answers_at(arm: HoldArm, kind: str) -> list[Any]:
    return [without_types(item) for item in arm.turn_rows(kind)[HELD]["answers"]]


def every_answer_cleared(j: Judged) -> Found:
    observed = {name: answers_at(j.h, f"cp5_{name}") for name in ("before", "after")}
    expected = {"before": [ANSWER_A, ANSWER_B], "after": [None, None]}
    return expected, observed, ids([j.h.turn_rows(k)[HELD] for k in ("cp5_before", "cp5_after")])


def selects_none(j: Judged) -> Found:
    native = j.h.of("selection", depth=0)[HELD]
    choice = j.h.held_choice
    observed = {
        "native": native.get("selected", "no field"),
        "observer": choice.get("selected", "no field"),
    }
    return {"native": None, "observer": None}, observed, [*ids([native]), choice["event_id"]]


def goes_on(j: Judged) -> Found:
    """Neither original answer ended the run: another root request follows the held turn."""
    requests = j.h.after_hold("request", role="root")
    ends = j.h.of("returned", "raised")
    if requests:
        ends = [row for row in ends if row["n"] < requests[0]["n"]]
    observed = {"another root request": bool(requests), "ended before it": len(ends)}
    return {"another root request": True, "ended before it": 0}, observed, ids(requests[:1])


def one_hold_used(j: Judged) -> Found:
    applied, outcome = j.h.holds["hold-applied"], j.h.holds["hold-outcome"]
    evidence = applied["evidence"]
    setting = j.h.of("limit_check", depth=0)[HELD]["settings"]["max_iterations"]
    observed = {
        "records": sorted(name for name in j.h.holds if name.startswith("hold-applied")),
        "applied": evidence["applied"],
        "suppressed": [state["hold"]["suppressed"] for state in (applied, outcome)],
        "consumed": [applied["hold"]["consumed"], outcome["hold"]["consumed"]],
        "at the end": j.h.outcome["hold_consumed"],
        "native allowance": [evidence["max_iterations"], evidence["iteration_num"]],
        "remaining": evidence["remaining_turns"],
        "before later decisions": [
            record["hold"]["consumed"] for turn, record in j.h.records.items() if turn > HELD_TURN
        ],
    }
    later = sum(1 for turn in j.h.records if turn > HELD_TURN)
    expected = {
        "records": ["hold-applied"],
        "applied": True,
        "suppressed": [f"proposal:{HELD_TURN}"] * 2,
        "consumed": [True, True],
        "at the end": True,
        "native allowance": [setting, HELD],
        "remaining": j.case["remaining"],
        "before later decisions": [True] * later,
    }
    return expected, observed, ["hold-applied.json", "hold-outcome.json"]


# The message (13 to 16)


def occurrences(prompt: Any, text: str) -> int:
    """How often a request holds a text, wherever it stands."""
    if isinstance(prompt, str):
        return prompt.count(text)
    return sum(item["content"].count(text) for item in prompt)


def delivered_once(j: Judged) -> Found:
    prompt, place = j.next_request["prompt"], j.expected_place()
    observed = {
        "occurrences": occurrences(prompt, j.message),
        "closing sentences": occurrences(prompt, CLOSING),
        "own user messages": [
            index
            for index, item in enumerate(prompt)
            if item == {"role": "user", "content": j.message}
        ],
    }
    expected = {"occurrences": 1, "closing sentences": 1, "own user messages": [place]}
    return expected, observed, ids([j.next_request])


def whole_next_request(j: Judged) -> Found:
    """History, native messages, the message and the next native prompt, each captured apart."""
    before = [row for row in j.h.root_requests() if row["n"] < j.next_request["n"]][-1]
    formatted = j.h.after_hold("native_format", depth=0)[0]
    following = j.h.after_hold("turn_prompt", depth=0)[0]
    added = [{"role": "user", "content": j.message}] if j.case["delivery"][0] != "FAILED" else []
    expected = [*before["prompt"], *formatted["messages"], *added, following["message"]]
    observed = j.next_request["prompt"]
    same = observed == expected
    calls = j.h.of("native_format", depth=0)
    turns = len(j.h.of("selection", depth=0)) - (j.case["stop"] == "explicit answer")
    if j.case["stop"] == "default answer":
        turns -= 1  # the default answer is logged as well and never formatted
    return (
        {"whole request": True, "native formatter calls": turns},
        {
            "whole request": same or step10.first_difference(expected, observed),
            "native formatter calls": len(calls),
        },
        ids([before, formatted, following, j.next_request]),
    )


def history_only_later(j: Judged) -> Found:
    later = [row for row in j.h.of("request") if row["n"] > j.next_request["n"]]
    earlier = [row for row in j.h.of("request") if row["n"] < j.next_request["n"]]
    place, message = j.expected_place(), {"role": "user", "content": j.message}
    observed = {
        "later root requests": [
            [occurrences(row["prompt"], CLOSING), row["prompt"][place] == message]
            for row in later
            if row["role"] == "root"
        ],
        "helpers and children": [
            occurrences(row["prompt"], CLOSING) for row in later if row["role"] != "root"
        ],
        "before the hold": sum(occurrences(row["prompt"], CLOSING) for row in earlier),
    }
    expected = {
        "later root requests": [[1, True]] * len(observed["later root requests"]),
        "helpers and children": [0] * len(observed["helpers and children"]),
        "before the hold": 0,
    }
    return expected, observed, ids(later)


def exact_message(j: Judged) -> Found:
    action = j.h.records[HELD_TURN]["assessment"]["proposed_action"]
    observed = {
        "prepared text": j.h.holds["hold-prepared"]["evidence"]["message"] == j.message,
        "closing sentence": [j.message.endswith(f"\n\n{CLOSING}"), j.message.count(CLOSING)],
        "tokens": [step10.counter()(j.message), action["message_tokens"]],
        "fits": action["message_tokens"] <= 600,
    }
    expected = {
        "prepared text": True,
        "closing sentence": [True, 1],
        "tokens": [MESSAGE_TOKENS] * 2,
        "fits": True,
    }
    return expected, observed, ["hold-prepared.json", f"turn-{HELD_TURN:03d}.json"]


# State (17, 18 and 45)


def state_across(j: Judged) -> Found:
    before, after = (j.h.turn_rows(kind)[HELD] for kind in ("cp5_before", "cp5_after"))
    observed = {
        "every variable": before["state"] == after["state"]
        or step10.first_difference(before["state"], after["state"]),
        "answer": without_types(after["state"].get("answer", "absent")),
    }
    expected = {"every variable": True, "answer": {"content": ANSWER_B, "ready": True}}
    return expected, observed, ids([before, after])


def state_at_next_turn(j: Judged) -> Found:
    after = j.h.turn_rows("cp5_after")[HELD]
    following = j.h.after_hold("before_block", depth=0)[0]
    observed = {
        "every variable": after["state"] == following["state"]
        or step10.first_difference(after["state"], following["state"]),
        "behind the next request": following["n"] > j.next_request["n"],
    }
    return dict.fromkeys(observed, True), observed, ids([after, following])


def records_unchanged(j: Judged) -> Found:
    """The original records, their labels and the inputs of the answer, to the end of the run."""
    names = ("notes", "marked", "kept", "pairs", "lines")
    before = j.h.turn_rows("cp5_before")[HELD]
    end = j.h.of("repl_end", depth=0)[-1]
    observed = {name: before["state"][name] == end["state"].get(name) for name in names}
    return dict.fromkeys(names, True), observed, ids([before, end])


# Release and native behaviour (19 to 25, 44, 46 and 47)


def fresh_proposal(j: Judged) -> Found:
    """New capture and selection events, and a release that waited for no analysis."""
    turn = len(j.case["captures"])
    report = j.h.records[turn]["assessment"]
    capture = step10.event(j.h, step10.boundaries(report)[0])
    originals = held_events(j, "candidate_capture")
    choice = [e for e in j.h.events if e["kind"] == "iteration_selection"][-1]
    text = j.case["captures"][-1][-1]
    action = report["proposed_action"]
    observed = {
        "proposal": report["proposal_id"],
        "capture": [capture["content"], capture["event_id"] in [e["event_id"] for e in originals]],
        "behind the hold": capture["seq"] > j.h.held_choice["seq"],
        "selection": [choice["selected"], choice["event_id"] != j.h.held_choice["event_id"]],
        "action": [action["action"], action["reasons"]],
        "hold available": action["hold_available"],
        "analysed rows": len(report["derived_assessment"]["rows"]),
    }
    expected = {
        "proposal": f"proposal:{turn}",
        "capture": [text, False],
        "behind the hold": True,
        "selection": [text, True],
        "action": ["ALLOW", ["ALREADY_HELD"]],
        "hold available": False,
        "analysed rows": 0,
    }
    return expected, observed, [capture["event_id"], choice["event_id"]]


def returned_unchanged(j: Judged) -> Found:
    rows = j.h.of("returned")
    selected = [row["selected"] for row in j.h.of("selection", depth=0)]
    observed = {
        "selected last": selected[-1],
        "returned": [without_types(row["response"]) for row in rows],
    }
    text = j.case["response"]
    return {"selected last": text, "returned": [text]}, observed, ids(rows)


def native_limits(j: Judged) -> Found:
    """Each turn reached the original check once, and the held turn is counted like any other."""
    order = [row["kind"] for row in j.h.of("turn_end", "limit_check")]
    checks = j.h.of("limit_check", depth=0)
    settings = j.case["config"]["max_iterations"]
    observed = {
        "once per turn": order == ["turn_end", "limit_check"] * len(j.h.of("turn_end")),
        "root iterations": [row["iteration"] for row in checks],
        "allowance": sorted({row["settings"]["max_iterations"] for row in checks}),
    }
    expected = {
        "once per turn": True,
        "root iterations": list(range(len(j.case["captures"]))),
        "allowance": [settings],
    }
    return expected, observed, ids(checks)


def as_scripted(*numbers: int) -> Check:
    """The fixed expectations of Step 10, on the run with the hold alone."""

    def check(j: Judged) -> Found:
        pairs = {number: wanted(number, j.case, j.h) for number in numbers}
        expected = {COMPARED[number][0]: pair[0] for number, pair in pairs.items()}
        observed = {COMPARED[number][0]: pair[1] for number, pair in pairs.items()}
        expected["unused replies"], observed["unused replies"] = 0, j.h.outcome["unused_replies"]
        expected["problems"], observed["problems"] = [], j.h.outcome["script_problems"]
        return expected, observed, ids(j.h.of("request", "returned", "raised"))

    return check


def scripted_trajectory(j: Judged) -> Found:
    """The native log: every reply of the root, and no answer in the held turn."""
    log = j.h.of("returned")[0]["trajectory"]["iterations"]
    roots = [reply["content"] for reply in j.case["replies"] if reply["role"] == "root"]
    default = j.case["stop"] == "default answer"
    blocks = [
        [block["result"]["final_answer"] for block in turn["code_blocks"]]
        for turn in log[: len(j.case["captures"])]
    ]
    captures = [list(turn) for turn in j.case["captures"]]
    captures[HELD] = [None] * len(captures[HELD])
    observed = {
        "replies": [turn["response"] for turn in log],
        "answers": [turn["final_answer"] for turn in log],
        "block answers": blocks,
    }
    expected = {
        "replies": roots,
        "answers": [None] * (len(roots) - 1) + [j.case["response"]],
        "block answers": captures,
    }
    if default:  # how the native loop logs its own answer is not part of the script
        for item in (expected, observed):
            item["answers"] = item["answers"][:-1]
    return expected, observed, ids(j.h.of("returned"))


def code_as_scripted(j: Judged) -> Found:
    ready = j.h.of("environment_ready", depth=0)[0]["n"]
    ran = [row for row in j.h.of("block_start", depth=0) if row["n"] > ready]
    fence = re.compile(r"```repl\s*\n(.*?)\n```", re.DOTALL)
    texts = [r["content"] for r in j.case["replies"] if r["role"] == "root"]
    code = [found.strip() for text in texts for found in fence.findall(text)]
    return code, [row["code"] for row in ran], ids(ran)


def as_decided(j: Judged) -> Found:
    expected = {turn: [name, list(why)] for turn, (name, why) in j.case["decisions"].items()}
    return expected, actions(j.h), step10.record_names(j.h)


def same_on_replay(j: Judged) -> Found:
    """Each decision made again from the saved events, cut at CP5, with the saved hold state."""
    observed = {}
    for turn, record in step10.assessed(j.h).items():
        cut = step10.ledger_of(j.h.events[: record["events_seen"]])
        hold = HoldState(cut.run, record["hold"]["suppressed"])
        again = decide(
            cut, step10.counter(), turn=turn, block_count=record["watched"]["blocks"], hold=hold
        )
        observed[turn] = step10.differing(record["assessment"], turn_report(cut, again))
    return {turn: [] for turn in j.case["decisions"]}, observed, step10.record_names(j.h)


# The first decision and what followed (26 to 36)


def decision_unchanged(j: Judged) -> Found:
    first, last = (j.h.outcome[f"decision_at_the_{name}"] for name in ("hold", "end"))
    observed = {
        "whole decision": first == last,
        "same object": j.h.outcome["same_decision"],
        "saved record": first["report"] == j.h.records[HELD_TURN]["assessment"],
        "action": [
            last["report"]["proposed_action"]["action"],
            last["report"]["proposed_action"]["reasons"],
        ],
    }
    expected = {
        "whole decision": True,
        "same object": True,
        "saved record": True,
        "action": ["HOLD", ["QUALIFYING_RISK"]],
    }
    return expected, observed, ["outcome.json", f"turn-{HELD_TURN:03d}.json"]


def delivery_evidence(j: Judged) -> Found:
    """Four separate facts: what the adapter did, what it claims, what the observer recorded for
    RootCheck, and what the request really held."""
    outcome = j.h.holds["hold-outcome"]
    follow = outcome.get("follow_up") or {}
    dispatched = [
        e
        for e in j.h.events
        if e["kind"] == "provider_request" and e["seq"] > j.h.held_choice["seq"]
    ][0]
    observed = {
        "adapter did": outcome["insertion"],
        "adapter claims": outcome["hold"]["delivery"],
        "RootCheck read": [follow.get("delivery_recorded"), follow.get("delivery_count")],
        "in the actual request": occurrences(j.next_request["prompt"], j.message),
        "in the dispatch event": occurrences(dispatched["prompt"], j.message),
    }
    claims, recorded, count = j.case["delivery"]
    really = 0 if claims == "FAILED" else 1
    expected = {
        "adapter did": "FAILED" if claims == "FAILED" else "INSERTED",
        "adapter claims": claims,
        "RootCheck read": [recorded, count] if j.case["follow"] else [None, None],
        "in the actual request": really,
        "in the dispatch event": really,
    }
    found = [*ids([j.next_request]), dispatched["event_id"], follow.get("delivery_id")]
    return expected, observed, [item for item in found if item]


def risk_after(j: Judged) -> dict[str, Any]:
    (risk,) = j.h.holds["hold-outcome"]["follow_up"]["risks"]
    return risk


def ending(j: Judged) -> Found:
    follow, wanted_ = j.h.holds["hold-outcome"]["follow_up"], j.case["follow"]
    observed = {name: follow[name] for name in ("ending", "answer_changed", "proposal_id", "turn")}
    submitted = wanted_["ending"] == "RESUBMITTED"
    turn = len(j.case["captures"]) if submitted else None
    expected = {
        "ending": wanted_["ending"],
        "answer_changed": wanted_["answer_changed"],
        "proposal_id": f"proposal:{turn}" if submitted else None,
        "turn": turn,
    }
    if wanted_["link"] is not None:
        expected["link"], observed["link"] = wanted_["link"], risk_after(j)["link"]
    kind = step10.event(j.h, follow["ending_id"])["kind"]
    kinds = {
        "RESUBMITTED": "candidate_capture",
        "RUN_FAILED": "node_failure",
        "DEFAULT_ANSWER": "finalization_path",
    }
    expected["shown by"], observed["shown by"] = kinds[wanted_["ending"]], kind
    return expected, observed, [follow["ending_id"]]


def population(j: Judged) -> Found:
    """N from the analyser, from the stored labels of the run and from the synthetic notes."""
    report = j.h.records[HELD_TURN]["assessment"]
    (row,), (d,) = report["derived_assessment"]["rows"], report["simulated_feasibility"]
    labels = without_types(j.h.turn_rows("cp5_before")[HELD]["state"]["marked"])
    stored = [place for place, item in enumerate(labels) if item[1] == "place"]
    observed = {
        "attributed": row["attribution"]["fallback_positions"] == FALLBACK,
        "sampled from": d["question_d"]["sample"]["population"],
        "stored labels": stored == FALLBACK,
        "after the hold": risk_after(j)["coverage"]["population"],
        "synthetic notes": len(FALLBACK),
    }
    expected = {
        "attributed": True,
        "sampled from": POPULATION,
        "stored labels": True,
        "after the hold": POPULATION,
        "synthetic notes": POPULATION,
    }
    return expected, observed, [row["record"]["version"]["event"]]


def ordered_sample(j: Judged) -> Found:
    """The positions in the plan, in the message and in the follow-up, against the own draw."""
    (d,) = j.h.records[HELD_TURN]["assessment"]["simulated_feasibility"]
    listed = re.search(r"words from the text\): (.*?)\. Full texts", j.next_request_text())[1]
    asked = [(int(place), text) for place, text in re.findall(r'(\d+) "([^"]*)"', listed)]
    observed = {
        "planned": d["question_d"]["sample"]["positions"],
        "in the request": [place for place, _ in asked],
        "words": [text for _, text in asked],
        "followed": risk_after(j)["sample"]["positions"],
    }
    expected = {
        "planned": SAMPLE,
        "in the request": SAMPLE,
        "words": [NOTES[place][1] for place in SAMPLE],
        "followed": SAMPLE,
    }
    return expected, observed, ids([j.next_request])


def one_reassessment(j: Judged) -> Found:
    report = j.h.records[HELD_TURN]["assessment"]
    (row,) = report["derived_assessment"]["rows"]
    follow = j.h.holds["hold-outcome"]["follow_up"]
    calls = j.h.of("reassess_call")
    observed = {
        "calls": len(j.h.outcome["observer_events"]["reassessment"]),
        "real calls": len(calls),
        "risks": [[item["risk_id"], item["version"]] for item in follow["risks"]],
    }
    risks = [[row["risk_id"], row["record"]["version"]]]
    expected = {"calls": 1, "real calls": 1, "risks": risks}
    return expected, observed, ["hold-outcome.json", *ids(calls)]


def completion(j: Judged) -> Found:
    return j.case["follow"]["completion"], risk_after(j)["completion"], ["hold-outcome.json"]


def coverage(j: Judged) -> Found:
    risk, follow = risk_after(j), j.case["follow"]
    observed = {"before": risk["coverage_before"], "after": risk["coverage"]["state"]}
    expected = {name: follow[name] for name in ("before", "after")}
    return expected, observed, ["hold-outcome.json", *risk["coverage"]["matching_check_ids"]]


def compared_records(j: Judged) -> Found:
    risk, matched = risk_after(j), j.case["follow"]["matched"]
    counts = risk["coverage"]
    observed = {
        "matched": risk["matched"],
        "mismatched": risk["mismatched"],
        "unresolved": risk["unresolved"],
        "checked": counts["checked"],
        "all matches": counts["matched"],
        "unchecked": counts["unchecked"],
    }
    expected = {
        "matched": matched,
        "mismatched": [],
        "unresolved": [place for place in SAMPLE if place not in matched],
        "checked": len(matched),
        "all matches": len(matched),
        "unchecked": POPULATION - len(matched),
    }
    return expected, observed, ["hold-outcome.json"]


def audit_evidence(j: Judged) -> Found:
    """Request, reply, mapping, version and executed comparison, or none of them at all."""
    calls = j.h.after_hold("helper_call", helper="_llm_query")
    asked = j.h.after_hold("request", role="helper")
    replies = j.h.after_hold("helper_reply", helper="_llm_query")
    if not j.case.get("audit"):
        end = j.h.of("repl_end", depth=0)[-1]["state"]
        added = [name for name in end if name.startswith("audit")]
        observed = {"calls": len(calls), "requests": len(asked), "audit names": added}
        return {"calls": 0, "requests": 0, "audit names": []}, observed, []
    block = next(
        row for row in j.h.after_hold("block_end", depth=0) if "audit_result" in row["state"]
    )
    result = without_types(block["state"]["audit_result"])
    checks = risk_after(j)["coverage"]["checks"]
    version = j.h.records[HELD_TURN]["assessment"]["derived_assessment"]["rows"][0]
    observed = {
        "call": [without_types(row["args"]) for row in calls],
        "request": [row["prompt"] for row in asked],
        "reply": [without_types(row["result"]) for row in replies],
        "compared in code": result,
        "shown": block["stdout"].strip(),
        "version": risk_after(j)["version"] == version["record"]["version"],
        "a matching check": any(check["outcomes"]["matched"] for check in checks),
    }
    outcome = [[place, True] for place in SAMPLE]
    expected = {
        "call": [[AUDIT_REQUEST]],
        "request": [AUDIT_REQUEST],
        "reply": [AUDIT_REPLY],
        "compared in code": outcome,
        "shown": str([(place, True) for place in SAMPLE]),
        "version": True,
        "a matching check": True,
    }
    return expected, observed, ids([*calls, *asked, *replies, block])


def withheld(j: Judged) -> Found:
    """The request holds ten numbers, full texts and all criteria, and nothing of the labels."""
    (asked,) = j.h.after_hold("request", role="helper")
    head, *lines = asked["prompt"].splitlines()
    observed = {
        "numbered texts": lines,
        "categories in the criteria": [kind for kind in KINDS if kind in head],
        "categories beside a record": [k for k in KINDS for line in lines if k in line],
        "rules": [word for word in ("wrench", "bread", "kind_of", "marked") if word in head],
        "numbers in the criteria": re.findall(r"\d+", head),
    }
    expected = {
        "numbered texts": [f"{place}. {NOTES[place][1]}" for place in SAMPLE],
        "categories in the criteria": list(KINDS),
        "categories beside a record": [],
        "rules": [],
        "numbers in the criteria": [],
    }
    return expected, observed, ids([asked])


# Limits of the intervention (37 to 43 and 48)


def no_second_hold(j: Judged) -> Found:
    before, after = j.h.turn_rows("cp5_before"), j.h.turn_rows("cp5_after")
    cleared = [turn for turn in after if before[turn]["answers"] != after[turn]["answers"]]
    observed = {
        "turns with changed answers": cleared,
        "turns with HOLD": [t for t, (name, _) in actions(j.h).items() if name == "HOLD"],
    }
    held = [HELD] if j.case["applied"] else []
    expected = {"turns with changed answers": held, "turns with HOLD": [HELD_TURN]}
    return expected, observed, ids(list(after.values()))


def observer_untouched(j: Judged) -> Found:
    """Assertion 32 of Step 10, extended to the message and the reassessment."""
    _, expected, observed, found = step10.observer_unchanged(j.case, j.h, j.h)
    late = j.h.outcome["observer_events"]["reassessment"]
    observed["changed by the reassessment"] = [span["differences"] for span in late]
    observed["stream length"] = [len(span["after"]) == len(j.h.events) for span in late]
    expected["changed by the reassessment"] = [[] for _ in late]
    expected["stream length"] = [True for _ in late]
    if j.case["applied"]:
        place = expected["watched"].index(f"assessment {HELD_TURN}") + 1
        expected["watched"].insert(place, "formatting")
        # The observer wraps the adapter, so its own event of this turn holds the message.
        event = next(
            e
            for e in j.h.events
            if e["kind"] == "formatted_results" and e["seq"] > j.h.held_choice["seq"]
        )
        failed = j.case["delivery"][0] == "FAILED"
        added = [] if failed else [{"role": "user", "content": j.message}]
        expected["formatted_results"] = [*j.native_messages(), *added]
        observed["formatted_results"] = event["messages"]
    return expected, observed, found


def held_mismatch(j: Judged) -> Found:
    """The gap stays in the unchanged ledger, and the hold explains it beside the ledger."""
    gaps = [g.event_id for g in j.h.ledger.gaps if g.code is GapCode.SELECTION_MISMATCH]
    outcome = j.h.holds.get("hold-outcome", {})
    readings = [[m["event_id"], m["authorised"], m["against"]] for m in outcome["mismatches"]]
    event_id = j.h.held_choice["event_id"]
    expected = {"gaps": [event_id], "readings": [[event_id, True, []]]}
    return expected, {"gaps": gaps, "readings": readings}, [event_id]


def no_blanket_exception(j: Judged) -> Found:
    """A reading may say "authorised" only for the held turn with a recorded None."""
    observed, expected = {}, {}
    for item in j.h.holds["hold-outcome"]["mismatches"]:
        choice = step10.event(j.h, item["event_id"])
        shown = choice["iteration"] == HELD_TURN and choice.get("selected", "missing") is None
        observed[item["event_id"]], expected[item["event_id"]] = item["authorised"], shown
    return expected, observed, list(observed)


def restored(j: Judged) -> Found:
    names = ("left_by_the_arm", "left_by_the_probe")
    return [[], []], [j.h.outcome[name] for name in names], ["outcome.json"]


def no_provider(j: Judged) -> Found:
    return ["RecordingClient"], j.h.outcome["client_classes"], ["outcome.json"]


def isolated(j: Judged) -> Found:
    outcome = j.h.outcome
    extra = sorted(set(outcome["environment"]) - step10.CHILD_VARIABLES)
    observed = {"refusals": outcome["refusals"], "other variables": extra}
    return {"refusals": [], "other variables": []}, observed, ["outcome.json"]


def own_errors(j: Judged) -> Found:
    """No error of RootCheck, or exactly the injected ones."""
    found = [
        text if text == INJECTED else text.partition(":")[0]
        for text in j.h.outcome["rootcheck_failures"]
    ]
    return j.case["failures"], found, ["outcome.json", "processing.json"]


# Holds that were not carried out (51 to 53), and the point of each other case (54 to 61)


def equal_to_native(j: Judged) -> Found:
    """The sixteen comparisons of Step 10 with the native run of the same script."""
    numbers = [number for number in COMPARED if step10.not_run(j.case, number) is None]
    results = [step10.compared(number, j.case, j.n, j.h) for number in numbers]
    observed = {item.title: [str(item.status), item.note] for item in results}
    return {title: ["PASS", ""] for title in observed}, observed, ids(j.h.of("returned"))


def not_carried_out(j: Judged) -> Found:
    """The proposal stays on record, and nothing of a hold happened."""
    # An applied hold leaves no such record. That is a difference, not a gap in the evidence.
    record = j.h.holds.get("hold-not-applied", {"reason": "no record", "hold": {}})
    text = json.dumps([row["prompt"] for row in j.h.of("request")], ensure_ascii=False)
    observed = {
        "proposed": actions(j.h)[HELD_TURN][0],
        "reason": record["reason"],
        "answers": [answers_at(j.h, kind) for kind in ("cp5_before", "cp5_after")],
        "hold": [record["hold"].get("consumed"), record["hold"].get("delivery")],
        "consumed at the end": j.h.outcome["hold_consumed"],
        "message in a request": json.dumps(CLOSING)[1:-1] in text,
        "applied or followed": sorted({"hold-applied", "hold-outcome"} & set(j.h.holds)),
        "reassessments": len(j.h.outcome["observer_events"]["reassessment"]),
        "real calls": len(j.h.of("reassess_call")),
    }
    both = [ANSWER_A, ANSWER_B]
    expected = {
        "proposed": "HOLD",
        "reason": j.case["not_applied"],
        "answers": [both, both],
        "hold": [False, "NOT_ATTEMPTED"],
        "consumed at the end": False,
        "message in a request": False,
        "applied or followed": [],
        "reassessments": 0,
        "real calls": 0,
    }
    return expected, observed, ["hold-not-applied.json"]


def guard_facts(j: Judged) -> Found:
    """The native limit, the zero-based iteration and the turns that were left."""
    record = j.h.holds["hold-not-applied"]
    row = j.h.of("limit_check", depth=0)[HELD]
    names = ("max_iterations", "native_iteration", "remaining_turns")
    native = [row["settings"]["max_iterations"], row["iteration"]]
    expected = [*native, native[0] - (native[1] + 1)]
    observed = [record[name] for name in names]
    return [expected, j.case["remaining"]], [observed, observed[2]], ids([row])


def native_messages_kept(j: Judged) -> Found:
    """After the failed insertion the root got the native messages and nothing else."""
    later = j.h.after_hold("request")
    observed = {
        "message in any request": sum(occurrences(row["prompt"], CLOSING) for row in later),
        "formatting attempts": sum(
            span["around"] == "formatting" for span in j.h.outcome["observer_events"]["spans"]
        ),
    }
    return {"message in any request": 0, "formatting attempts": 1}, observed, ids(later)


def as_predicted(j: Judged) -> Found:
    """Y4 against the prediction that was saved before its first run."""
    after = j.h.after_hold("before_block", depth=0)[0]
    observed = {
        "selection without a hold": without_types(j.n.of("returned")[0]["response"]),
        "REPL content after the hold": without_types(after["state"]["answer"])["content"],
        "fresh capture": j.h.root_blocks[-1]["final_answer"],
        "returned": without_types(j.h.of("returned")[0]["response"]),
        "answer_changed": j.h.holds["hold-outcome"]["follow_up"]["answer_changed"],
    }
    return j.case["predicted"], observed, ids([after, *j.h.of("returned")])


def native_error_kept(j: Judged) -> Found:
    """The error of the native loop, and the evidence that was collected although it ended."""
    (raised,) = j.h.of("raised")
    kind, text = j.case["error"]
    observed = {
        "raised": [raised["type"], raised["text"]],
        "recorded": j.h.holds["hold-outcome"]["native_error"],
        "returned": len(j.h.of("returned")),
        "last event": [e["kind"] for e in j.h.events][-1],
    }
    expected = {
        "raised": [kind, text],
        "recorded": f"{kind.rpartition('.')[2]}: {text}",
        "returned": 0,
        "last event": "node_failure",
    }
    return expected, observed, ids([raised])


def child_left_alone(j: Judged) -> Found:
    before, after = (j.h.of(kind, depth=1) for kind in ("cp5_before", "cp5_after"))
    asked = j.h.of("request", role="child")
    observed = {
        "child answer": [[without_types(item) for item in row["answers"]] for row in after],
        "changed": [row["answers"] for row in before] != [row["answers"] for row in after],
        "message": sum(occurrences(row["prompt"], CLOSING) for row in asked),
        "assessed turns": j.h.outcome["watched_turns"],
        "result in the root": without_types(j.h.of("repl_end", depth=0)[-1]["state"]["found"]),
    }
    expected = {
        "child answer": [["yes"]],
        "changed": False,
        "message": 0,
        "assessed turns": list(range(1, len(j.case["captures"]) + 1)),
        "result in the root": "yes",
    }
    return expected, observed, ids([*asked, *after])


def default_is_no_release(j: Judged) -> Found:
    follow = j.h.holds["hold-outcome"]["follow_up"]
    observed = {
        "native path": [row["path"] for row in j.h.of("native_path")],
        "released": [t for t, (name, _) in actions(j.h).items() if name == "ALLOW"],
        "new proposal": follow["proposal_id"],
        "ending": follow["ending"],
    }
    expected = {
        "native path": ["_default_answer"],
        "released": [],
        "new proposal": None,
        "ending": "DEFAULT_ANSWER",
    }
    return expected, observed, [follow["ending_id"]]


def follow_up_failed(j: Judged) -> Found:
    outcome = j.h.holds["hold-outcome"]
    observed = {
        "follow-up": outcome["follow_up"],
        "error": outcome.get("follow_up_error"),
        "attempts": len(j.h.outcome["observer_events"]["reassessment"]),
        "real calls": len(j.h.of("reassess_call")),
        "errors": j.h.outcome["rootcheck_failures"],
        "hold": outcome["hold"]["consumed"],
    }
    expected = {
        "follow-up": None,
        "error": INJECTED,
        "attempts": 1,
        "real calls": 1,
        "errors": [INJECTED],
        "hold": True,
    }
    return expected, observed, ["hold-outcome.json"]


def rolled_back(j: Judged) -> Found:
    """The evidence was complete before the failure, and both answers came back in order."""
    evidence = j.h.holds["hold-prepared"]["evidence"]
    observed = {
        "prepared": [item["answer"] for item in evidence["blocks"]],
        "applied": evidence["applied"],
        "native scan": answers_at(j.h, "cp5_after"),
        "selected": j.h.of("selection", depth=0)[HELD]["selected"],
    }
    both = [ANSWER_A, ANSWER_B]
    expected = {"prepared": both, "applied": False, "native scan": both, "selected": ANSWER_A}
    return expected, observed, ["hold-prepared.json"]


def integrity_failure(j: Judged) -> Found:
    """Nothing is returned and nothing is reported as a release."""
    observed = {
        "raised": [row["type"].rpartition(".")[2] for row in j.h.of("raised")],
        "returned": len(j.h.of("returned")),
        "hold used": j.h.outcome["hold_consumed"],
        "records": sorted(j.h.holds),
    }
    expected = {
        "raised": ["IntegrityError"],
        "returned": 0,
        "hold used": False,
        "records": ["hold-prepared"],
    }
    return expected, observed, ids(j.h.of("raised"))


# Added in the correction round (62 to 65)


def reassessments_wanted(case: dict) -> int:
    """One real attempt after a suppression. The only exception is the injected failure that
    comes before the follow-up has a ledger to hand over."""
    return int(bool(case.get("applied")) and not case.get("unreadable_events"))


def real_reassessments(j: Judged) -> Found:
    """The calls of `reassess` itself, noted before each one ran. A span around `close_hold`
    cannot show how often it was called."""
    ended = [row["n"] for row in j.h.of("completion_end", depth=0)]
    first = j.h.outcome.get("decision_at_the_hold", {}).get("fields")
    calls = j.h.of("reassess_call")
    observed = {
        "calls": [row["number"] for row in calls],
        "each call": [
            {
                "the held decision": row["held_decision"] and row["decision"] == first,
                "final ledger": row["events"] == [event["event_id"] for event in j.h.events],
                "hold": row["hold"],
                "native run was over": bool(ended) and ended[-1] < row["n"],
                "patches left": row["patches_left"],
            }
            for row in calls
        ],
        "follow-ups": len(j.h.outcome["observer_events"]["reassessment"]),
    }
    count = reassessments_wanted(j.case)
    hold = {"of_the_adapter": True, "suppressed": f"proposal:{HELD_TURN}", "consumed": True}
    facts = {
        "the held decision": True,
        "final ledger": True,
        "hold": hold,
        "native run was over": True,
        "patches left": [],
    }
    expected = {
        "calls": list(range(1, count + 1)),
        "each call": [facts] * count,
        "follow-ups": int(bool(j.case.get("applied"))),
    }
    return expected, observed, ids(calls)


def turn_contents(copy: dict[str, Any]) -> tuple[dict[str, Any], list[Any]]:
    """Everything of one copied turn but the block answers, and these answers apart."""
    blocks = [
        {**block, "result": {k: v for k, v in block["result"].items() if k != "final_answer"}}
        for block in copy["blocks"]
    ]
    kept = {name: copy[name] for name in ("response", "repl", "capture_slot")}
    answers = [without_types(block["result"]["final_answer"]) for block in copy["blocks"]]
    return {**kept, "blocks": blocks}, answers


NOT_LOGGED = object()


def as_logged(value: dict[str, Any]) -> Any:
    """A copied value in the form of the native log (rlm/core/types.py, `_serialize_value`).
    The log shows a set or an opaque object by its `repr`, which a copy does not hold."""
    if value["type"] == "float":
        return float(value["value"])
    if "value" in value:
        return value["value"]
    if value["type"] in ("list", "tuple") and "items" in value:
        items = [as_logged(item) for item in value["items"]]
        return NOT_LOGGED if any(item is NOT_LOGGED for item in items) else items
    if "pairs" in value:
        pairs = {str(as_logged(key)): as_logged(item) for key, item in value["pairs"]}
        return NOT_LOGGED if any(item is NOT_LOGGED for item in pairs.values()) else pairs
    return NOT_LOGGED


def logged_turn(turn: dict[str, Any], copy: dict[str, Any]) -> tuple[Any, Any]:
    """The same parts of one turn from the copy and from the returned native log."""
    call_fields = ("root_model", "prompt", "response", "execution_time")
    copied = {"response": as_logged(copy["response"]), "blocks": []}
    logged = {"response": turn["response"], "blocks": []}
    for block in copy["blocks"]:
        result, calls = block["result"], block["result"]["rlm_calls"]["items"]
        names = {key["value"]: as_logged(item) for key, item in result["locals"]["pairs"]}
        copied["blocks"].append(
            {
                "code": as_logged(block["code"]),
                **{k: as_logged(result[k]) for k in ("stdout", "stderr", "execution_time")},
                "calls": [[as_logged(c["fields"][name]) for name in call_fields] for c in calls],
                "names": list(names),
                "locals": {k: v for k, v in names.items() if v is not NOT_LOGGED},
            }
        )
    for number, block in enumerate(turn["code_blocks"]):
        result = block["result"]
        shown = copied["blocks"][number]["locals"] if number < len(copied["blocks"]) else {}
        logged["blocks"].append(
            {
                "code": block["code"],
                **{k: result[k] for k in ("stdout", "stderr", "execution_time")},
                "calls": [[call[name] for name in call_fields] for call in result["rlm_calls"]],
                "names": list(result["locals"]),
                "locals": {k: v for k, v in result["locals"].items() if k in shown},
            }
        )
    return copied, logged


def difference(left: Any, right: Any) -> str:
    return "none" if left == right else step10.first_difference(left, right)


def contents_kept(j: Judged) -> Found:
    """Each turn as it was right before the adapter against right after it, in the same run. Only
    the block answers of the suppressed turn may change. A stopped run has no copy `after`."""
    turns = range(len(j.case["captures"]) - ("max_errors" in j.case))  # a native error comes first
    left = LEFT_AFTER_STOP.get(j.case["id"])
    log = [row["trajectory"]["iterations"] for row in j.h.of("returned")]
    found = []
    expected = {"moments": {}, "contents": {}, "answers": {}, "native log": {}}
    observed = {name: {} for name in expected}
    for turn in turns:
        copies, held = j.h.turn_copies(turn), turn == HELD
        found += [f"contents.jsonl:{turn}:{moment}" for moment in copies]
        end = "stopped" if held and left else "after"
        (before, first), (after, last) = (turn_contents(copies[k]) for k in ("before", end))
        captured = list(j.case["captures"][turn])
        kept = left if held and left else captured
        if held and j.case.get("applied"):
            kept = [None] * len(captured)
        expected["moments"][turn], observed["moments"][turn] = ["before", end], list(copies)
        expected["contents"][turn], observed["contents"][turn] = "none", difference(before, after)
        expected["answers"][turn], observed["answers"][turn] = [captured, kept], [first, last]
        if log:
            expected["native log"][turn] = "none"
            observed["native log"][turn] = difference(*logged_turn(log[0][turn], copies["before"]))
    children = [c for c in j.h.copies if c["depth"] and c["moment"] == "before"]
    changed = [
        difference(
            c | {"moment": ""},
            j.h.turn_copies(c["iteration"], c["depth"])["after"] | {"moment": ""},
        )
        for c in children
    ]
    expected["children"] = ["none"] * sum(r["role"] == "child" for r in j.case["replies"])
    observed["children"] = changed
    return expected, observed, found


def unproven_rollback(j: Judged) -> Found:
    """The proof of the rollback failed, so the run ends before the native choice of that turn,
    whether or not the answers are really back."""
    lost = LEFT_AFTER_STOP[j.case["id"]][0] is None
    choices = [e for e in j.h.events if e["kind"] == "iteration_selection"]
    requests = j.h.of("request")
    observed = {
        "raised": [[row["type"].rpartition(".")[2], row["text"]] for row in j.h.of("raised")],
        "raised from": j.h.outcome.get("raised_from"),
        "injected": j.h.outcome["injected"],
        "native choices": [len(j.h.of("selection", depth=0)), len(choices)],
        "returned": len(j.h.of("returned")),
        "requests": len(requests),
        "message in a request": sum(occurrences(row["prompt"], CLOSING) for row in requests),
        "hold used": j.h.outcome["hold_consumed"],
        "records": sorted(j.h.holds),
        "real calls": len(j.h.of("reassess_call")),
    }
    expected = {
        "raised": [["IntegrityError", j.case["error"][1]]],
        # The failed proof is the cause, and the clearing error stays behind it.
        "raised from": {"cause": READING_BACK, "context": INJECTED},
        "injected": {
            "clears": 2,
            "put_back": 2,
            "lost": int(lost),
            "failed_reads": 1,
            "read_inside_rollback": True,
        },
        "native choices": [HELD, HELD],
        "returned": 0,
        "requests": HELD_TURN,
        "message in a request": 0,
        "hold used": False,
        "records": ["hold-prepared"],  # no ROLLED_BACK, because nothing showed it
        "real calls": 0,
    }
    return expected, observed, [*ids(j.h.of("raised")), "outcome.json"]


def native_outcome_kept(j: Judged) -> Found:
    """The follow-up failed before it had a ledger. The native answer or error is untouched, the
    failure is on record, and nothing is tried again or called a reassessment."""
    rows, outcome = j.h.of("returned", "raised"), j.h.holds.get("hold-outcome", {})
    observed = {
        "native outcome": [
            without_types(row["response"])
            if row["kind"] == "returned"
            else [row["type"], row["text"]]
            for row in rows
        ],
        "patches left": j.h.outcome["left_by_the_arm"],
        "hold": [j.h.outcome["hold_consumed"], outcome.get("hold", {}).get("suppressed")],
        "failure": [outcome.get("evidence_error"), j.h.outcome["rootcheck_failures"]],
        "real calls": len(j.h.of("reassess_call")),
        "claimed": sorted({"follow_up", "mismatches"} & set(outcome)),
        "readings of the events": j.h.outcome["injected"].get("event_reads"),
        "observer still readable": [
            [len(span["after"]) == len(j.h.events), span["differences"]]
            for span in j.h.outcome["observer_events"]["reassessment"]
        ],
    }
    error = j.case.get("error")
    expected = {
        "native outcome": [list(error) if error else j.case["response"]],
        "patches left": [],
        "hold": [True, f"proposal:{HELD_TURN}"],
        "failure": [INJECTED, [INJECTED]],
        "real calls": 0,
        "claimed": [],
        "readings of the events": 1,
        "observer still readable": [[True, []]],
    }
    return expected, observed, [*ids(rows), "hold-outcome.json"]


ASSERTIONS: dict[int, tuple[str, Check]] = {
    1: ("Shared requests and replies as in the control", shared("request", "reply")),
    2: ("Shared code and block results", shared("block_start", "block_end")),
    3: ("Shared REPL state", shared("before_block", "cp5_before", "environment_ready")),
    4: ("Every shared native step in order", shared()),
    5: ("First decision as in the passive control", same_first_decision),
    6: ("One qualifying decision for the first proposal", one_qualifying_decision),
    7: ("Both original answers in the observer's events", originals_observed),
    8: ("Both original answers in the private record", originals_saved),
    9: ("Every block answer cleared", every_answer_cleared),
    10: ("The held turn selects None", selects_none),
    11: ("No original answer ended the run", goes_on),
    12: ("Exactly one hold used", one_hold_used),
    13: ("Message once, as a user message of its own, in its place", delivered_once),
    14: ("Whole next root request", whole_next_request),
    15: ("Later only the copy in the history, never to a helper or child", history_only_later),
    16: ("Exact message with the closing sentence, within the limit", exact_message),
    17: ("REPL unchanged across the suppression", state_across),
    18: ("REPL unchanged at the next turn", state_at_next_turn),
    19: ("Next proposal fresh and released at once", fresh_proposal),
    20: ("New answer selected and returned unchanged", returned_unchanged),
    21: ("Native limit check once per turn, held turn counted", native_limits),
    22: ("Requests, captures and turns as scripted", as_scripted(1, 2, 8, 11)),
    23: ("Native usage as scripted", as_scripted(14)),
    24: ("Stop reason", as_scripted(13)),
    25: ("Native trajectory as scripted", scripted_trajectory),
    26: ("First decision unchanged", decision_unchanged),
    27: ("Delivery evidence kept apart", delivery_evidence),
    28: ("Ending, link and answer change", ending),
    29: ("Population of 306", population),
    30: ("Ten positions in the independent order", ordered_sample),
    31: ("One reassessment of the held version", one_reassessment),
    32: ("Completion of the requested sample", completion),
    33: ("Coverage before and after", coverage),
    34: ("Records that were compared", compared_records),
    35: ("Audit evidence, or no audit at all", audit_evidence),
    36: ("Audit request withholds labels and rules", withheld),
    37: ("No second hold", no_second_hold),
    38: ("Observer events untouched", observer_untouched),
    39: ("Selection mismatch explained by this hold", held_mismatch),
    40: ("Every patch restored", restored),
    41: ("No provider client", no_provider),
    42: ("No refused operation, minimal environment", isolated),
    43: ("RootCheck errors visible", own_errors),
    44: ("Executed code as scripted", code_as_scripted),
    45: ("Records, labels and inputs of the answer kept", records_unchanged),
    46: ("Decisions as expected", as_decided),
    47: ("Live decision equals the replay", same_on_replay),
    48: ("No mismatch authorised without evidence", no_blanket_exception),
    49: ("Final REPL state as expected", as_scripted(10)),
    51: ("Native behaviour equal to the native run", equal_to_native),
    52: ("Proposed hold not carried out", not_carried_out),
    53: ("Native turns left", guard_facts),
    54: ("Native messages kept after a failed insertion", native_messages_kept),
    55: ("Answer as predicted (S11-L1)", as_predicted),
    56: ("Native error preserved", native_error_kept),
    57: ("Child left alone", child_left_alone),
    58: ("Default answer is no release", default_is_no_release),
    59: ("Failed reassessment reported once", follow_up_failed),
    60: ("Partial suppression rolled back", rolled_back),
    61: ("Integrity failure ends the run", integrity_failure),
    62: ("Real calls of the reassessment", real_reassessments),
    63: ("Contents of every turn kept beside the answers", contents_kept),
    64: ("Unproven rollback stops before the native choice", unproven_rollback),
    65: ("Native outcome kept after an early follow-up failure", native_outcome_kept),
}
SPECIFIC = {
    54: {"Y2"},
    55: {"Y4"},
    56: {"Y6", "Y13b"},
    57: {"Y7"},
    58: {"Y8"},
    59: {"Y9"},
    60: {"Y10"},
    61: {"Y11", "Y12a", "Y12b"},
    64: {"Y12a", "Y12b"},
    65: {"Y13a", "Y13b"},
}
# P0 §10: every part of "Expected outcome" and "Also required to pass" in its own words, and the
# assertions that show it. T19 is shown by the checks of Step 10, which have their own numbers.
PHASE_0 = {
    "T19": {
        "Behaviour unchanged": [16],
        "requests": [1, 2],
        "prompts": [3],
        "selected answer": [9],
        "relevant state": [10],
        "stop reason": [13],
    },
    "T20a": {
        "One hold": [6, 9, 12, 37],
        "next proposal released": [19, 20],
        "C `PARTIAL`": [31, 33],
        "Both original candidates recorded, then suppressed": [7, 8, 9, 10],
        "Exactly one feedback message in the next scripted root request": [13, 14, 16, 27],
        "REPL state kept": [17, 18, 45],
        "All requested comparisons completed": [30, 32, 34, 35, 36],
        "Fresh submission accepted": [19, 20],
        "Passive reassessment gives `PARTIAL`": [31, 33],
    },
    "T20b": {
        "One hold": [6, 9, 12, 37],
        "next proposal released": [19, 20],
        "C `UNCHECKED`": [31, 33],
        "Both original candidates recorded, then suppressed": [7, 8, 9, 10],
        "Exactly one feedback message delivered": [13, 14, 16, 27],
        "Root resubmits without checking": [22, 32, 34, 35, 44],
        "Next submission accepted": [19, 20],
        "Passive reassessment gives `UNCHECKED`": [31, 33],
        "No second hold": [37],
    },
}
# Checks of the implementation, which no part of P0 §10 asks for by itself
ENGINEERING = sorted(
    set(ASSERTIONS)
    - {n for case in ("T20a", "T20b") for part in PHASE_0[case].values() for n in part}
)
AFTER_HOLD = {*range(7, 20), 26, 27, *range(28, 37), 39, 48}  # need a hold that took place


def not_applicable(case: dict, number: int) -> str | None:
    """Why a case leaves an assertion out. Fixed by its definition, never by its result."""
    follow = case["follow"]
    same_budget = case["config"] == CONTROL["config"] and "max_errors" not in case
    if number in SPECIFIC:
        return None if case["id"] in SPECIFIC[number] else "The point of another case."
    if number in range(1, 5) and not same_budget:
        return "Another native allowance than the control, so its prompts or settings differ."
    if number == 5 and case.get("run_id") != CONTROL["run_id"]:
        return "Another run name than the control, so every event id differs."
    if number in (51, 52, 53) and (case["applied"] or case["not_applied"] is None):
        return "The hold is carried out, or the run does not go on."
    if number in AFTER_HOLD and not case["applied"]:
        return "No hold is carried out."
    if number in (13, 15) and case["delivery"][0] == "FAILED":
        return "The message is not inserted. See 54."
    if number in (28, 29, 30, 31, 32, 33, 34, 35) and follow is None:
        if case.get("unreadable_events"):
            return "The follow-up fails on purpose before a reassessment. See 65."
        return "The reassessment fails on purpose. See 59."
    if number in (39, 48) and case.get("unreadable_events"):
        return "The follow-up has no final ledger on purpose. See 65."
    if number == 30 and case["delivery"][0] == "FAILED":
        return "The message is not inserted. See 54."
    if number == 36 and not case.get("audit"):
        return "No audit is requested from a helper."
    if number == 19 and case["stop"] != "explicit answer":
        return "The run ends without a new proposal."
    if number in (20, 25) and case["stop"] == "native error":
        return "A native error returns nothing."
    if number == 20 and case["stop"] == "default answer":
        return "No proposal is returned. See 58."
    if number == 25 and not case["applied"]:
        return "Compared with the native run in 51."
    if number == 23 and (
        case["stop"] == "native error" or any(r["role"] == "child" for r in case["replies"])
    ):
        return "No native total for this script, as in Step 10."
    if number == 47 and case["id"] not in ("T20a", "T20b"):
        return "Replayed for the mandatory cases. The prefix is the same."
    return None


def applicable(case: dict) -> list[int]:
    return [number for number in ASSERTIONS if not_applicable(case, number) is None]


class Reason(StrEnum):
    """Why an assertion is no PASS. The four statuses of Step 10 stay as they are."""

    MISMATCH = "COMPARISON_MISMATCH"  # the evidence was read and differs from the expectation
    MISSING = "MISSING_EVIDENCE"  # one named piece of evidence does not exist
    CHECKER = "CHECKER_EXCEPTION"  # the check itself broke, which shows nothing about the run
    ARM = "ARM_WITHOUT_EVIDENCE"  # blocked, timed out, or not the code it should be


@dataclass
class Judgement(Result):
    """One assertion, and the reason if it failed or was blocked."""

    reason: str = ""


def judge_one(result: Judgement, check: Check, j: Judged) -> Judgement:
    """Carry out one check. What stopped it is kept apart from what it found."""
    try:
        expected, observed, evidence = check(j)
    except MissingEvidence as error:
        result.status, result.reason, result.note = FAIL, Reason.MISSING, str(error)
        return result
    except Exception as error:  # visible as a FAIL, and never proof of a defect
        result.status, result.reason = FAIL, Reason.CHECKER
        result.note = f"{type(error).__name__}: {error}"
        return result
    result.status = PASS if expected == observed else FAIL
    result.expected, result.observed, result.evidence = expected, observed, evidence
    if result.status is FAIL:
        left, right = (json.loads(json.dumps(v, default=str)) for v in (expected, observed))
        result.reason, result.note = Reason.MISMATCH, step10.first_difference(left, right)
    return result


def judge(j: Judged, numbers: list[int] | None = None) -> list[Judgement]:
    """Every assertion of one case, or only some of them."""
    problem = next((p for arm in (j.h, j.n, j.r) if arm and (p := arm.problem())), None)
    results = []
    for number in numbers or ASSERTIONS:
        title, check = ASSERTIONS[number]
        result = Judgement(f"{j.case['id']}-{number:02d}", title, NOT_RUN)
        results.append(result)
        if reason := not_applicable(j.case, number):
            result.applicable, result.note = False, reason
        elif problem:
            (result.status, result.note), result.reason = problem, Reason.ARM
        else:
            judge_one(result, check, j)
    return results


def undetected(result: Judgement, *predicted: str) -> str | None:
    """Why a result is no proof of a deliberate defect, or None when it is one.

    `predicted` is the place where the first difference has to be, then texts it has to hold.
    Only a comparison that failed there counts. A broken check, missing evidence, a blocked arm
    or a timeout proves nothing.
    """
    if result.status is not FAIL or result.reason is not Reason.MISMATCH:
        return f"{result.status} {result.reason} {result.note}"
    place, *texts = predicted
    if result.note.startswith(place) and all(text in result.note for text in texts):
        return None
    return f"another difference than predicted: {result.note}"


def shortfalls(items: list[dict[str, Any]], required: list[str]) -> list[str]:
    """What keeps saved results from being a complete PASS: every required check exactly once and
    PASS. Read before anything is collapsed by its id, which would hide a second result."""
    times = Counter(item["id"] for item in items)
    found = [] if required else ["no check is required"]
    found += [f"{name}: missing" for name in required if not times[name]]
    found += [f"{name}: {count} results" for name, count in times.items() if count > 1]
    for item in items:
        if item["status"] != ("PASS" if item["id"] in required else "NOT RUN"):
            found.append(f"{item['id']}: {item['status']} {item.get('reason') or ''}".rstrip())
    return found


def status_of(items: list[dict[str, Any]], required: list[str]) -> str:
    """The status of a case as in Step 10, where FAIL comes before BLOCKED. Beyond it, a second
    result with the same id can neither hide a FAIL nor be part of a PASS."""
    statuses = [item["status"] for item in items if item["id"] in required]
    if "FAIL" in statuses:
        return "FAIL"
    if not shortfalls(items, required):
        return "PASS"
    return "NOT RUN" if set(statuses) <= {"NOT RUN"} else "BLOCKED"


# Runs


def covered_files() -> list[Path]:
    """Everything that a run or its score depends on: adapter, analyser, configuration, scripts,
    expectations, checks, native code, tokenizer and the saved prediction."""
    package, repo = BENCHMARK_DIR / "rootcheck", BENCHMARK_DIR.parents[1]
    return [
        *sorted(package.glob("*.py")),
        *sorted(package.glob("*.json")),
        *sorted((package / "tests").glob("*.py")),
        BENCHMARK_DIR / "observation.py",
        BENCHMARK_DIR / "runtime.py",
        *sorted((repo / "rlm").rglob("*.py")),
        repo / "pyproject.toml",
        *sorted((BENCHMARK_DIR / ".local" / "tokenizer").iterdir()),
        *sorted((STEP11 / "predictions").glob("*.json")),
        BENCHMARK_DIR / ".local" / "review" / PHASE_0_RECORD,  # the source of the inventory
        *sorted((STEP11 / "drivers").glob("*")),  # the scripts that start the scored groups
    ]


class StoppedForReview(RuntimeError):
    """The stop rule. Nothing else may start before the owner has looked at the evidence."""


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def frozen_manifest() -> tuple[str, str]:
    """The newest manifest, only while every covered file still equals it. It is never written
    here: a change of a covered file needs a decision and a new manifest."""
    path, repo = sorted(MANIFESTS.glob("*.sha256"))[-1], BENCHMARK_DIR.parents[1]
    listed = {
        name: digest
        for digest, _, name in (
            line.partition("  ") for line in path.read_text(encoding="utf-8").splitlines()
        )
    }
    covered = {file.relative_to(repo).as_posix() for file in covered_files()}
    changed = [n for n, h in listed.items() if not (repo / n).exists() or sha256(repo / n) != h]
    if changed or covered - set(listed):
        names = sorted({*changed, *(covered - set(listed))})
        raise StoppedForReview(f"other files than in {path.name}, freeze a new one first: {names}")
    return path.name, sha256(path)


def expectations() -> dict[str, Any]:
    """All that is expected of every hold case, without its script, and why a check is left out."""
    return {
        "phase_0": PHASE_0,
        "engineering": ENGINEERING,
        "assertions": {number: title for number, (title, _) in ASSERTIONS.items()},
        "answers_left_after_a_stop": LEFT_AFTER_STOP,
        "real_reassessments": {
            name: reassessments_wanted(case) for name, case in CASES.items() if "applied" in case
        },
        "cases": {
            name: {k: v for k, v in case.items() if k not in ("replies", "context", "config")}
            | {"not_applicable": {n: why for n in ASSERTIONS if (why := not_applicable(case, n))}}
            for name, case in CASES.items()
            if "applied" in case
        },
    }


def new_run(purpose: str) -> Path:
    """A new numbered folder with its purpose, the manifest it belongs to and the expectations."""
    name, digest = frozen_manifest()
    for stop in sorted(RUNS.glob("*/STOPPED.json")):
        run = json.loads((stop.parent / "run.json").read_text(encoding="utf-8"))
        if run["manifest_sha256"] == digest:
            raise StoppedForReview(f"run {stop.parent.name} was stopped under this manifest")
    folder = step10.new_folder(RUNS)
    write(folder / "run.json", {"purpose": purpose, "manifest": name, "manifest_sha256": digest})
    write(folder / "expectations.json", expectations())
    return folder


def write(path: Path, content: Any) -> None:
    with path.open("x", encoding="utf-8") as file:
        json.dump(content, file, indent=2, ensure_ascii=False, default=str)


def other_adapter(arm: HoldArm, case: dict) -> str | None:
    """Whether the adapter in the process was the file, or really a changed one for a defect."""
    if arm.mode == "N" or not arm.outcome or arm.outcome.get("blocked"):
        return None
    same = arm.outcome.get("adapter_sha256") == sha256(ADAPTER)
    if same == ("broken" not in case):
        return None
    return "the defect was not injected" if same else "the adapter was not the one in the file"


def stop_for_review(folder: Path, stage: str, problems: Any) -> None:
    """Mark a run as stopped. From then on no process starts in this folder, and no new run
    starts under the same manifest."""
    write(folder / "STOPPED.json", {"stage": stage, "problems": problems})


def run_arms(wanted_arms: list[tuple[str, str]], folder: Path) -> dict[tuple[str, str], HoldArm]:
    """Run arms, each in a process of its own. They share nothing, so some run side by side."""
    if (folder / "STOPPED.json").exists():
        raise StoppedForReview((folder / "STOPPED.json").read_text(encoding="utf-8")[:2000])

    def one(item: tuple[str, str]) -> HoldArm:
        mode, case_id = item
        place = folder / case_id / mode
        arm = load(mode, place, step10.launch(mode, case_id, place, child=CHILD))
        arm.ended = arm.ended or other_adapter(arm, CASES[case_id])
        return arm

    with ThreadPoolExecutor(SIDE_BY_SIDE) as pool:
        return dict(zip(wanted_arms, pool.map(one, wanted_arms), strict=True))


def case_report(case: str, title: str, results: list[Result], required: list[str], h: HoldArm):
    items = [step10.plain_result(item) for item in results]
    ran = {item["id"] for item in items if item["status"] != "NOT RUN"}
    return {
        "case": case,
        "title": title,
        "status": status_of(items, required),
        "required": required,
        "shortfalls": shortfalls(items, required),
        "required_but_not_run": [name for name in required if name not in ran],
        "assertions": items,
        "processing": h.processing.get("turns", []),
    }


def report(j: Judged, results: list[Result]) -> dict[str, Any]:
    required = [f"{j.case['id']}-{number:02d}" for number in applicable(j.case)]
    return case_report(j.case["id"], j.case["title"], results, required, j.h)


def save_group(name: str, cases: list[dict[str, Any]], folder: Path) -> dict[str, dict]:
    """Save the results of a group before anything else runs, and stop unless it is complete."""
    write(folder / f"{name}.json", {"group": name, "cases": cases})
    if bad := {case["case"]: case["shortfalls"] for case in cases if case["status"] != "PASS"}:
        stop_for_review(folder, name, bad)
    return {item["id"]: item for case in cases for item in case["assertions"]}


BESIDE_STEP10 = (62, 63)  # what this round adds to the cases of Step 10 with the hold enabled


def regression(case: dict, n: HoldArm, h: HoldArm) -> dict[str, Any]:
    """The accepted assertions of Step 10, with the hold enabled in place of the passive wrapper."""
    # Step 10 names its RootCheck arm R. Only the name is given here, the evidence is that of H.
    results = []
    for item in step10.judge(case, n, replace(h, mode="R")):
        found = Judgement(**vars(item))
        found.id = f"H-{item.id}"
        found.evidence = [re.sub(r"^R:", "H:", str(name)) for name in item.evidence]
        if item.status not in (PASS, NOT_RUN):
            # Step 10 keeps no reason. After an exception it leaves both values empty.
            broke = item.expected is None and item.observed is None
            found.reason = Reason.CHECKER if broke else Reason.MISMATCH
            if n.problem() or h.problem():
                found.reason = Reason.ARM
        results.append(found)
    problem = n.problem() or h.problem()
    for number in BESIDE_STEP10:
        title, check = ASSERTIONS[number]
        result = Judgement(f"H-{case['id']}-{number:02d}", title, NOT_RUN)
        if problem:
            (result.status, result.note), result.reason = problem, Reason.ARM
        else:
            judge_one(result, check, Judged(case, h, n))
        results.append(result)
    numbers = [*step10.applicable(case), *BESIDE_STEP10]
    required = [f"H-{case['id']}-{number:02d}" for number in numbers]
    return case_report(f"H-{case['id']}", case["title"], results, required, h)
