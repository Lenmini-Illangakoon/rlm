"""Runs the scripted cases and judges them, one assertion at a time (Step 10, v3.3 §8.2 T19).
The arms are N (native only), R (observer and RootCheck) and, only after a difference, O
(observer only). A difference between N and R is a FAIL, whatever O shows.
"""

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import cached_property
from itertools import zip_longest
from pathlib import Path
from typing import Any

from native_cases import MODELS
from native_child import digest

from experiments.focused_benchmark.rootcheck.decide import CLOSING, decide, effective_proposal
from experiments.focused_benchmark.rootcheck.ledger import (
    Ledger,
    NonProposalKind,
    build_ledger,
    proposal_prefix,
)
from experiments.focused_benchmark.rootcheck.models import CheckStatus, load_policy
from experiments.focused_benchmark.rootcheck.run_offline import turn_report
from experiments.focused_benchmark.rootcheck.tokens import load_counter
from experiments.focused_benchmark.rootcheck.trace_reader import BENCHMARK_DIR

CHILD = Path(__file__).with_name("native_child.py")
RUNS = BENCHMARK_DIR / ".local" / "rootcheck" / "step10" / "runs"
REMOVAL_SECONDS = 10  # maximum wait for temporary-folder cleanup
SAFETY_SECONDS = 180  # ends a stuck process. No native limit, and far above a normal run.
# Copied by name. No other variable of the parent is read, listed or handed over.
KEPT_VARIABLES = ("SYSTEMROOT",)
CHILD_VARIABLES = {"SYSTEMROOT", "TEMP", "TMP"}

PASS, FAIL = CheckStatus.PASS, CheckStatus.FAIL
BLOCKED, NOT_RUN = CheckStatus.BLOCKED, CheckStatus.NOT_RUN


# Incidental differences. The same rules go over both arms before anything is compared. Each
# one names a place and a form. A value at another place or of another form is compared as it is.

BLOCK_RESULT = "returned.trajectory.iterations[].code_blocks[].result"
NORMALISED = {
    "*.ns": "Clock reading of the probe, one in each row.",
    "request.observer_context": "Random ids of the observer (node, action, slot). None without "
    "it. No part of the prompt, model or sampling settings.",
    "block_start.code": "Folder of the REPL in the native code that loads the context, before "
    "the script runs. Its name is random.",
    "returned.trajectory.iterations[].timestamp": "Wall clock of the native log.",
    "returned.trajectory.iterations[].iteration_time": "Duration of a turn.",
    f"{BLOCK_RESULT}.execution_time": "Duration of a block.",
    f"{BLOCK_RESULT}.locals.f": "The file object of that loading code, which names the folder.",
    f"{BLOCK_RESULT}.rlm_calls[].execution_time": "Duration of a helper or child completion.",
}  # The log of a child, in `rlm_calls[].metadata`, follows the same rules.

# rlm/environments/local_repl.py, `LocalREPL.add_context` for a text
LOADER = re.compile(
    r"with open\(r'(?P<folder>[A-Za-z]:\\[^'\"\n]*\\repl_env_[0-9a-f-]{36}_\w+)\\context_0\.txt', "
    r"'r'\) as f:\n    context_0 = f\.read\(\)"
)
WALL_CLOCK = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?")
EVENT_ID = re.compile(r"[\w-]+:e\d{5}")


class Normaliser:
    """Marks the incidental parts of one arm, in a copy of its rows. Nothing is removed, so a
    part that only one arm has still shows."""

    def __init__(self, rows: list[dict[str, Any]]):
        self.places: Counter[str] = Counter()
        self.folders: dict[str, str] = {}  # those that a loader of this arm really used
        self.rows = copy.deepcopy(rows)
        loading = False
        for row in self.rows:
            self.mark(row, "ns", type(row.get("ns")) is int, "<clock>", "*.ns")
            kind = row["kind"]
            if kind == "completion_start":
                loading = True
            elif kind == "environment_ready":  # what follows is code of the script
                loading = False
            elif kind == "block_start" and loading:
                self.loader(row)
            elif kind == "request":
                known = observer_ids(row.get("observer_context"))
                place = "request.observer_context"
                self.mark(row, "observer_context", known, "<observer ids>", place)
            elif kind == "returned" and row["trajectory"] is not None:
                self.trajectory(row["trajectory"])

    def mark(self, holder: dict, name: str, known: bool, mark: str, place: str) -> None:
        if known:
            holder[name] = mark
            self.places[place] += 1

    def seconds(self, holder: dict, name: str, place: str) -> None:
        self.mark(holder, name, type(holder.get(name)) is float, "<duration>", place)

    def loader(self, row: dict) -> None:
        if found := LOADER.fullmatch(row["code"]):
            folder = found["folder"]
            mark = self.folders.setdefault(folder, f"<REPL folder {len(self.folders) + 1}>")
            self.mark(row, "code", True, row["code"].replace(folder, mark), "block_start.code")

    def trajectory(self, log: dict) -> None:
        turn_place = "returned.trajectory.iterations[]"
        for turn in log["iterations"]:
            clock = type(turn["timestamp"]) is str and WALL_CLOCK.fullmatch(turn["timestamp"])
            self.mark(turn, "timestamp", bool(clock), "<clock>", f"{turn_place}.timestamp")
            self.seconds(turn, "iteration_time", f"{turn_place}.iteration_time")
            for block in turn["code_blocks"]:
                result = block["result"]
                self.seconds(result, "execution_time", f"{BLOCK_RESULT}.execution_time")
                self.handle(result["locals"])
                for call in result["rlm_calls"]:
                    place = f"{BLOCK_RESULT}.rlm_calls[].execution_time"
                    self.seconds(call, "execution_time", place)
                    if call.get("metadata"):
                        self.trajectory(call["metadata"])

    def handle(self, names: dict) -> None:
        """The variable `f`, only while it still shows the file of a loader of this arm.
        A text of the same form would show in the typed REPL state, which has no such rule."""
        for folder, mark in self.folders.items():
            shown = repr(folder + "\\context_0.txt")
            start = f"<_io.TextIOWrapper name={shown} mode='r' encoding="
            value = names.get("f")
            if type(value) is str and re.fullmatch(re.escape(start) + r"'[\w-]+'>", value):
                text = f"<file of the loader in {mark}>"
                self.mark(names, "f", True, text, f"{BLOCK_RESULT}.locals.f")


def observer_ids(value: Any) -> bool:
    """Whether this is the node, action and slot of the observer, or three times nothing."""
    if type(value) is not list or len(value) != 3:
        return False
    *ids, slot = value
    known = all(i is None or (type(i) is str and EVENT_ID.fullmatch(i)) for i in ids)
    return known and (slot is None or type(slot) is int)


# Child processes


def child_environment(scratch: Path) -> dict[str, str]:
    """All that a child process gets: the system folder and a temporary folder of its own."""
    kept = {name: os.environ[name] for name in KEPT_VARIABLES}
    return kept | {"TEMP": str(scratch), "TMP": str(scratch)}


def remove(scratch: Path) -> None:
    """Delete the temporary folder, retrying after a permission error.

    Windows may take time to release files after a process ends.
    Raise the error if the cleanup deadline is exceeded.
    """
    deadline = time.monotonic() + REMOVAL_SECONDS
    while True:
        try:
            return shutil.rmtree(scratch)
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def launch(
    mode: str,
    case_id: str,
    folder: Path,
    seconds: float = SAFETY_SECONDS,
    child: Path = CHILD,
) -> str | None:
    """Run one arm in a fresh process. Returns why it did not finish, or None."""
    scratch = folder / "tmp"
    scratch.mkdir(parents=True)
    command = [sys.executable, "-I", "-B", str(child), mode, case_id, str(folder)]
    try:
        with (folder / "output.txt").open("xb") as output:
            done = subprocess.run(
                command,
                env=child_environment(scratch),
                cwd=folder,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=seconds,
            )
    except subprocess.TimeoutExpired:  # `run` has ended the process
        return "safety timeout"
    finally:
        remove(scratch)
    return None if done.returncode == 0 else f"exit code {done.returncode}, see output.txt"


def lines(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@dataclass
class Arm:
    """The saved evidence of one run."""

    mode: str
    rows: list[dict[str, Any]]
    outcome: dict[str, Any]
    events: list[dict[str, Any]] = field(default_factory=list)  # of the native observer
    records: dict[int, dict[str, Any]] = field(default_factory=dict)  # RootCheck, by turn
    processing: dict[str, Any] = field(default_factory=dict)
    ended: str | None = None

    @classmethod
    def load(cls, mode: str, folder: Path, ended: str | None = None) -> "Arm":
        def read(path: Path) -> dict[str, Any]:
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

        saved = sorted((folder / "decisions").glob("turn-*.json"))
        return cls(
            mode,
            lines(folder / "evidence.jsonl"),
            read(folder / "outcome.json"),
            lines(folder / "work" / "events.jsonl"),
            {int(path.stem.split("-")[1]): read(path) for path in saved},
            read(folder / "decisions" / "processing.json"),
            ended,
        )

    def of(self, *kinds: str, **values: Any) -> list[dict[str, Any]]:
        return [
            row
            for row in self.rows
            if row["kind"] in kinds and all(row.get(k) == v for k, v in values.items())
        ]

    @cached_property
    def normaliser(self) -> Normaliser:
        return Normaliser(self.rows)

    @cached_property
    def normal(self) -> "Arm":
        """This arm with its incidental parts marked, for the comparison with another arm."""
        return replace(self, rows=self.normaliser.rows)

    @cached_property
    def root_blocks(self) -> list[dict[str, Any]]:
        """Root blocks of the script, without those that load the context."""
        ready = next((row["n"] for row in self.of("environment_ready", depth=0)), 0)
        return [row for row in self.of("block_end", depth=0) if row["n"] > ready]

    @cached_property
    def stop(self) -> dict[str, Any]:
        """Why the run ended, read from native steps only."""
        if raised := self.of("raised"):
            return {"stop": "native error", **{k: raised[0][k] for k in ERROR_FIELDS}}
        if not self.of("returned"):
            return {"stop": "unknown"}
        default = self.of("native_path", path="_default_answer", depth=0)
        return {"stop": "default answer" if default else "explicit answer"}

    @cached_property
    def ledger(self) -> Ledger:
        """Built again from the saved events of the finished run, apart from the live one."""
        return ledger_of(self.events)

    def problem(self) -> tuple[CheckStatus, str] | None:
        """Why this arm gives no usable evidence."""
        if self.outcome.get("blocked"):
            return BLOCKED, self.outcome["blocked"]
        if self.ended or not self.outcome:
            return FAIL, f"arm {self.mode} did not finish: {self.ended}"
        return None


ERROR_FIELDS = ("type", "text", "details")


def ledger_of(events: list[dict[str, Any]]) -> Ledger:
    return build_ledger([{"source": "worker", "event": event} for event in events], POLICY)


POLICY = load_policy()


# Native behaviour: what is compared between the arms (assertions 01 to 16)

Extract = Callable[[dict, Arm], tuple[Any, list[dict]]]  # the value and the lines behind it


def fields_of(rows: list[dict], *names: str) -> list[dict]:
    return [{name: row.get(name) for name in names} for row in rows]


def requests(*roles: str) -> Extract:
    def extract(case: dict, arm: Arm) -> tuple[Any, list[dict]]:
        rows = [row for row in arm.of("request") if row["role"] in roles]
        return [f"{row['number']}:{row['role']}" for row in rows], rows

    return extract


def picked(kinds: tuple[str, ...], *names: str) -> Extract:
    def extract(case: dict, arm: Arm) -> tuple[Any, list[dict]]:
        rows = arm.of(*kinds)
        return fields_of(rows, "kind", *names), rows

    return extract


def whole(*kinds: str) -> Extract:
    def extract(case: dict, arm: Arm) -> tuple[Any, list[dict]]:
        rows = arm.of(*kinds)
        return rows, rows

    return extract


def final_answer(case: dict, arm: Arm) -> tuple[Any, list[dict]]:
    rows = arm.of("returned")
    return (rows[0]["response"] if rows else "no answer was returned"), rows


def state(case: dict, arm: Arm) -> tuple[Any, list[dict]]:
    """The declared variables after each root block and at the end, then every variable."""
    rows = arm.of("block_end", "repl_end")
    declared = [
        {name: row["state"].get(name, "missing") for name in case["state"]}
        for row in [*arm.root_blocks, *arm.of("repl_end", depth=0)]
    ]
    return {"declared": declared, "all": fields_of(rows, "depth", "state")}, rows


def turns(case: dict, arm: Arm) -> tuple[Any, list[dict]]:
    rows = arm.of("turn_end", depth=0)
    return fields_of(rows, "blocks"), rows


def stop(case: dict, arm: Arm) -> tuple[Any, list[dict]]:
    return arm.stop, arm.of("raised", "returned", "native_path")


def usage(case: dict, arm: Arm) -> tuple[Any, list[dict]]:
    rows = arm.of("reply")
    returned = arm.of("returned")
    total = returned[0]["native_usage"] if returned else None  # a native error returns none
    return {"replies": [row["usage"] for row in rows], "native": total}, rows + returned


def trajectory(case: dict, arm: Arm) -> tuple[Any, list[dict]]:
    rows = arm.of("returned")
    return (rows[0]["trajectory"] if rows else None), rows


def every_step(case: dict, arm: Arm) -> tuple[Any, list[dict]]:
    return arm.rows, arm.rows


COMPARED: dict[int, tuple[str, Extract]] = {
    1: ("Number and order of root requests", requests("root")),
    2: ("Number and order of helper and child requests", requests("helper", "child")),
    3: ("Full prompt contents", picked(("request",), "number", "prompt")),
    4: ("Model and sampling settings", picked(("request",), "number", "model", "sampling_args")),
    5: ("Helper calls and replies", whole("helper_call", "helper_reply", "child_result")),
    6: ("Executed code", picked(("block_start",), "depth", "code")),
    7: ("Standard output and errors", picked(("block_end",), "depth", "stdout", "stderr")),
    8: ("Captured answer of each block", picked(("block_end",), "depth", "final_answer")),
    9: ("Selected final answer", final_answer),
    10: ("REPL state after every block and at the end", state),
    11: ("Number of root turns", turns),
    12: ("Native limit settings and checks", whole("limit_check")),
    13: ("Stop reason or native error", stop),
    14: ("Native usage", usage),
    15: ("Native trajectory", trajectory),
    16: ("Every native step in order", every_step),
}


# The expected values of a case, worked out before the first run


def without_types(value: Any) -> Any:
    """The plain value behind the typed form of the probe."""
    if not isinstance(value, dict):
        return value
    if "items" in value:
        return [without_types(item) for item in value["items"]]
    if "pairs" in value:
        return {without_types(key): without_types(item) for key, item in value["pairs"]}
    return value.get("value", "opaque")


def expected_usage(case: dict) -> dict[str, list[float]]:
    """Totals by model, from the figures that the scripted transport gives to each request."""
    totals: dict[str, list[float]] = {}
    for number, reply in enumerate(case["replies"], 1):
        # A child of the root uses the root's model (rlm.py, `_subcall`).
        model = MODELS["helper" if reply["role"] == "helper" else "root"]
        row = totals.setdefault(model, [0, 0, 0, 0.0])
        for place, amount in enumerate((1, 100 + number, 10 * number, 0.25)):
            row[place] += amount
    return totals


def wanted(number: int, case: dict, arm: Arm) -> tuple[Any, Any] | None:
    """The expected and the observed value of an assertion that has a fixed expectation."""
    replies = [f"{n}:{reply['role']}" for n, reply in enumerate(case["replies"], 1)]
    if number in (1, 2):
        roles = ("root",) if number == 1 else ("helper", "child")
        return [r for r in replies if r.split(":")[1] in roles], requests(*roles)(case, arm)[0]
    if number == 8:
        found = [row["final_answer"] for row in arm.root_blocks]
        return [answer for turn in case["captures"] for answer in turn], found
    if number == 9 and case["response"] is not None:
        return {"type": "str", "value": case["response"]}, final_answer(case, arm)[0]
    if number == 10:
        # After the last block, and again after the last limit check.
        ends = [*arm.root_blocks[-1:], *arm.of("repl_end", depth=0)]
        found = [
            {name: without_types(row["state"].get(name)) for name in case["final_state"]}
            for row in ends
        ]
        return [case["final_state"]] * 2, found
    if number == 11:
        return [{"blocks": len(turn)} for turn in case["captures"]], turns(case, arm)[0]
    if number == 13:
        found = arm.stop
        if "error" in case:
            kind, text = case["error"]
            return [case["stop"], kind, text], [found["stop"], found.get("type"), found.get("text")]
        return case["stop"], found["stop"]
    if number == 14 and arm.of("returned") and not arm.of("child_result"):
        models = usage(case, arm)[0]["native"]["model_usage_summaries"]
        return expected_usage(case), {name: list(row.values()) for name, row in models.items()}
    return None


# Assertions


@dataclass
class Result:
    """One assertion with its status. The values of a PASS are kept short."""

    id: str
    title: str
    status: CheckStatus
    applicable: bool = True  # False when the definition of the case leaves the assertion out
    note: str = ""  # why it did not run, or what differs
    expected: Any = None
    observed: Any = None
    evidence: list[str] = field(default_factory=list)


def first_difference(left: Any, right: Any, place: str = "") -> str:
    """Where two values differ first."""
    if type(left) is type(right):
        if isinstance(left, dict) and left != right:
            for key in [*left, *right]:
                if left.get(key, "absent") != right.get(key, "absent"):
                    there = f"{place}.{key}"
                    return first_difference(
                        left.get(key, "absent"), right.get(key, "absent"), there
                    )
        if isinstance(left, list) and left != right:
            if len(left) != len(right):
                return f"{place}: {len(left)} items against {len(right)}"
            for index, (one, other) in enumerate(zip(left, right, strict=True)):
                if one != other:
                    return first_difference(one, other, f"{place}[{index}]")
    return f"{place}: {str(left)[:200]!r} against {str(right)[:200]!r}"


def compared(number: int, case: dict, base: Arm, other: Arm) -> Result:
    """One comparison of N with another arm, and of both with the fixed expectation."""
    title, extract = COMPARED[number]
    result = Result(f"{case['id']}-{number:02d}", title, PASS)
    left, left_rows = extract(case, base.normal)
    right, right_rows = extract(case, other.normal)
    result.evidence = [f"{base.mode}:{row['n']}" for row in left_rows]
    result.evidence += [f"{other.mode}:{row['n']}" for row in right_rows]
    if left != right:
        result.status, result.note = FAIL, f"{base.mode} and {other.mode} differ"
        result.observed = first_difference(left, right)
        return result
    for arm in (base, other):
        pair = wanted(number, case, arm)
        if pair is not None:
            result.expected, result.observed = pair
            if pair[0] != pair[1]:
                result.status, result.note = FAIL, f"{arm.mode} differs from the expectation"
                return result
    return result


Check = Callable[[dict, Arm, Arm], tuple[bool, Any, Any, list[str]]]


def once_per_turn(case: dict, n: Arm, r: Arm):
    """Each finished turn, of the root or a child, reached the original check exactly once."""
    found = {}
    for arm in (n, r):
        order = [row["kind"] for row in arm.of("turn_end", "limit_check")]
        found[arm.mode] = order == ["turn_end", "limit_check"] * len(arm.of("turn_end"))
        numbers = [row["iteration"] for row in arm.of("limit_check", depth=0)]
        found[arm.mode] = found[arm.mode] and numbers == list(range(len(case["captures"])))
    rows = [f"{arm.mode}:{row['n']}" for arm in (n, r) for row in arm.of("limit_check")]
    return all(found.values()), {"N": True, "R": True}, found, rows


def after_native_checks(case: dict, n: Arm, r: Arm):
    """RootCheck started only behind a check that passed, on exactly those turns."""
    checks = {row["iteration"] + 1: row for row in r.of("limit_check", depth=0)}
    passed = [turn for turn, row in checks.items() if row["passed"]]
    watched = {row["turn"]: row["started_ns"] for row in r.processing.get("turns", [])}
    if not watched:  # the summary itself could not be written
        watched = dict.fromkeys(r.outcome["watched_turns"])
    late = [t for t, began in watched.items() if began and began <= checks[t]["ns"]]
    observed = {"assessed": sorted(watched), "before the check": late}
    rows = [f"R:{row['n']}" for row in checks.values()]
    return observed == {"assessed": passed, "before the check": []}, passed, observed, rows


def root_only(case: dict, n: Arm, r: Arm):
    """A child ran and passed its own check, and RootCheck looked at root turns only."""
    children = r.of("limit_check", passed=True, depth=1)
    inside = [row["n"] for row in r.of("completion_start", "completion_end", depth=1)]
    began = [row["started_ns"] for row in r.processing["turns"]]
    spans = [r.rows[number - 1]["ns"] for number in inside]
    during = [b for b in began if spans[0] <= b <= spans[1]]
    observed = {
        "child checks": len(children),
        "assessed": r.outcome["watched_turns"],
        "assessed inside the child": len(during),
    }
    expected = {"child checks": 1, "assessed": [1, 2], "assessed inside the child": 0}
    return observed == expected, expected, observed, [f"R:{number}" for number in inside]


def before_selection(case: dict, n: Arm, r: Arm):
    """The submitting turn was assessed before the native loop chose its answer."""
    turn = len(case["captures"])
    chosen = r.of("selection", depth=0)[turn - 1]
    watched = r.processing["turns"][turn - 1]
    ended = watched["started_ns"] + watched["total_ns"]
    observed = {"turn": watched["turn"], "ended first": ended < chosen["ns"]}
    ids = [f"R:{chosen['n']}"]
    if record := r.records.get(turn, {}):
        # The observer's own selection event of this turn came later too.
        if "events_seen" in record:
            root = next(e["event_id"] for e in r.events if e["kind"] == "node_start")
            selections = [
                e for e in r.events if e["kind"] == "iteration_selection" and e["node"] == root
            ]
            observed["ended first"] &= selections[turn - 1]["seq"] > record["events_seen"]
            ids.append(selections[turn - 1]["event_id"])
    expected = {"turn": turn, "ended first": True}
    return observed == expected, expected, observed, ids


def restored(case: dict, n: Arm, r: Arm):
    names = ("left_by_the_arm", "left_by_the_probe")
    observed = {arm.mode: [arm.outcome[name] for name in names] for arm in (n, r)}
    expected = {"N": [[], []], "R": [[], []]}
    return observed == expected, expected, observed, ["outcome.json"]


def hold_unused(case: dict, n: Arm, r: Arm):
    states = [record["hold"]["consumed"] for record in r.records.values()]
    observed = {"at the end": r.outcome["hold_consumed"], "in a record": any(states)}
    expected = {"at the end": False, "in a record": False}
    return observed == expected, expected, observed, ["outcome.json", *record_names(r)]


def record_names(r: Arm) -> list[str]:
    return [f"turn-{turn:03d}.json" for turn in r.records]


def no_feedback(case: dict, n: Arm, r: Arm):
    """No prompt, output or state of R holds the message or its closing sentence."""
    actions = [record["assessment"]["proposed_action"] for record in assessed(r).values()]
    messages = [action["message"] for action in actions if action["message"]]
    text = json.dumps(r.rows, ensure_ascii=False)
    needles = [json.dumps(item, ensure_ascii=False)[1:-1] for item in [CLOSING, *messages]]
    found = [needle[:40] for needle in needles if needle in text]
    return not found, [], found, [f"R:{row['n']}" for row in r.of("request")]


def assessed(r: Arm) -> dict[int, dict]:
    """The records that hold a decision."""
    return {turn: record for turn, record in r.records.items() if "assessment" in record}


def no_added_request(case: dict, n: Arm, r: Arm):
    observed = {
        arm.mode: [
            len(arm.of("request")),
            arm.outcome["unused_replies"],
            arm.outcome["script_problems"],
        ]
        for arm in (n, r)
    }
    expected = dict.fromkeys(("N", "R"), [len(case["replies"]), 0, []])
    return observed == expected, expected, observed, [f"R:{row['n']}" for row in r.of("request")]


def no_provider(case: dict, n: Arm, r: Arm):
    """The scripted client was the only client class in the process."""
    observed = {arm.mode: arm.outcome["client_classes"] for arm in (n, r)}
    expected = dict.fromkeys(("N", "R"), ["RecordingClient"])
    return observed == expected, expected, observed, ["outcome.json"]


def isolated(case: dict, n: Arm, r: Arm):
    """No control had to refuse anything, and no other variable reached the process."""
    observed = {
        arm.mode: [
            arm.outcome["refusals"],
            sorted(set(arm.outcome["environment"]) - CHILD_VARIABLES),
            arm.outcome["rootcheck_loaded"],
        ]
        for arm in (n, r)
    }
    expected = {"N": [[], [], False], "R": [[], [], True]}
    return observed == expected, expected, observed, ["outcome.json"]


def as_decided(case: dict, n: Arm, r: Arm):
    """The action and the reasons of every assessed turn, as the frozen rules require."""
    observed = {}
    for turn, record in assessed(r).items():
        action = record["assessment"]["proposed_action"]
        observed[turn] = [action["action"], action["reasons"]]
    expected = {turn: list(found) for turn, found in case["decisions"].items()}
    ids = [i for record in assessed(r).values() for i in boundaries(record) if i]
    return observed == expected, expected, observed, ids


def boundaries(report: dict) -> list[str | None]:
    """The capture and the last event before CP5, of a report or of the record that holds it."""
    shown = report.get("assessment", report)["recorded_evidence"]
    return [shown["capture_id"], shown["last_event_before_cp5"]]


# Parts of a report that differ only because the finished run has a selection event.
REPRESENTATION_ONLY = {
    "recorded_evidence.turn.selection_id": "The event did not exist at CP5.",
    "recorded_evidence.non_proposals": "At CP5 the answer is listed as not selected yet.",
    "derived_assessment.possible_reuse": "The report adds it for selected proposals only. No "
    "decision reads it.",
}
# A turn without code blocks is known to the ledger only from its selection event. At CP5 its
# report says "no turn", later it says "a turn with no blocks". This difference was first seen as
# a failure of X1 and is accepted by the owner only when `against_empty_turn` finds nothing.
EMPTY_TURN = "recorded_evidence.turn"
COUNTER: list[Any] = []


def counter():
    if not COUNTER:
        COUNTER.append(load_counter(POLICY.tokenizer))
    return COUNTER[0]


def differing(left: Any, right: Any, place: str = "") -> list[str]:
    """Every place where two reports differ, down to the listed ones."""
    if left == right:
        return []
    if place not in REPRESENTATION_ONLY and isinstance(left, dict) and isinstance(right, dict):
        return [
            found
            for key in sorted({*left, *right})
            for found in differing(
                left.get(key, "absent"), right.get(key, "absent"), f"{place}.{key}".lstrip(".")
            )
        ]
    return [place]


def against_empty_turn(r: Arm, turn: int, later: dict) -> list[str]:
    """What speaks against a root turn that merely had no blocks. `later` is the report of the
    finished run. Counts and numbers also come from the probe, apart from observer and ledger."""
    record, live = r.records[turn], r.records[turn]["assessment"]
    evidence, shown_turn = later["recorded_evidence"], later["recorded_evidence"]["turn"] or {}
    ends, checks = r.of("turn_end", depth=0), r.of("limit_check", depth=0)
    choice = next(
        (e for e in r.events if e["event_id"] == shown_turn.get("selection_id")),
        {},
    )
    index = turn - 1  # native iterations start at 0
    both = (live, later)
    facts = {
        "no turn at CP5": (live["recorded_evidence"]["turn"], None),
        "turn number": (
            [record["watched"]["turn"], shown_turn.get("number"), choice.get("iteration")],
            [turn] * 3,
        ),
        "native index": (
            [
                record["native_iteration"],
                shown_turn.get("native_index"),
                checks[index]["iteration"],
            ],
            [index] * 3,
        ),
        "number of blocks": (
            [
                record["watched"]["blocks"],
                ends[index]["blocks"],
                choice.get("code_block_count"),
                shown_turn.get("block_ids"),
                *(report["recorded_evidence"]["blocks"] for report in both),
            ],
            [0, 0, 0, [], [], []],
        ),
        "selected answer": (choice.get("selected", "no event"), None),
        "proposal": (
            [[report["proposal_id"], report["eligible_proposal"]] for report in both],
            [[None, False]] * 2,
        ),
        "decision": (
            [
                [report["proposed_action"]["action"], report["proposed_action"]["reasons"]]
                for report in both
            ],
            [["NATIVE", ["NO_ROOT_PROPOSAL"]]] * 2,
        ),
        "evidence boundary": ([boundaries(live), boundaries(later)], [[None, None]] * 2),
        "recorded as": (
            [[item["kind"], item["turn"]] for item in evidence["non_proposals"]],
            [["PLAIN_TEXT", turn]],
        ),
    }
    return [f"{name}: {found}" for name, (found, wanted) in facts.items() if found != wanted]


def replayed(r: Arm, turn: int) -> dict[str, list[str]]:
    """Decide again from the saved events, once cut at CP5 and once with the finished run."""
    live = r.records[turn]["assessment"]
    seen, blocks = r.records[turn]["events_seen"], r.records[turn]["watched"]["blocks"]
    cut = ledger_of(r.events[:seen])
    again = turn_report(cut, decide(cut, counter(), turn=turn, block_count=blocks))
    whole_run = turn_report(r.ledger, decide(r.ledger, counter(), turn=turn))
    allowed = set(REPRESENTATION_ONLY)
    places, against = differing(live, whole_run), []
    if EMPTY_TURN in places:
        against = against_empty_turn(r, turn, whole_run)
        if not against:
            allowed.add(EMPTY_TURN)
    found = [place for place in places if place not in allowed]
    return {"cut at CP5": differing(live, again), "finished run": found + against}


def same_on_replay(case: dict, n: Arm, r: Arm):
    observed = {turn: replayed(r, turn) for turn in assessed(r)}
    expected = {turn: {"cut at CP5": [], "finished run": []} for turn in case["decisions"]}
    ids = [i for record in assessed(r).values() for i in boundaries(record) if i]
    return observed == expected, expected, observed, ids


def observer_unchanged(case: dict, n: Arm, r: Arm):
    """RootCheck left every event of the observer as it was and added none.

    Kinds and numbers come from the file. The snapshots around each assessment show a change even
    when the file holds it too, as after a call of `emit`."""
    source = "".join(
        (BENCHMARK_DIR / name).read_text(encoding="utf-8")
        for name in ("observation.py", "runtime.py")
    )
    known = set(re.findall(r"emit\(\s*\"(\w+)\"", source))
    kept = r.outcome["observer_events"]
    spans, final = kept["spans"], kept["in_memory"]
    names = [span["around"] + (f" {span['turn']}" if span["turn"] else "") for span in spans]
    written = [digest(event) for event in r.events]
    pairs = enumerate(zip_longest(final, written), 1)
    observed = {
        "unknown kinds": sorted({event["kind"] for event in r.events} - known),
        "in order": [e["seq"] for e in r.events] == list(range(1, len(r.events) + 1)),
        "watched": names,
        # Between two snapshots only RootCheck ran, so any difference is its own.
        "changed by RootCheck": {
            name: span["differences"] or "replaced objects"
            for name, span in zip(names, spans, strict=True)
            if span["before"] != span["after"] or not span["same_objects"]
        },
        # Every snapshot is still the beginning of the final list.
        "changed later": [
            name
            for name, span in zip(names, spans, strict=True)
            if final[: len(span["after"])] != span["after"]
        ],
        "memory against events.jsonl": [place for place, (a, b) in pairs if a != b],
    }
    expected = {
        "unknown kinds": [],
        "in order": True,
        "watched": [*(f"assessment {turn}" for turn in r.outcome["watched_turns"]), "closing"],
        "changed by RootCheck": {},
        "changed later": [],
        "memory against events.jsonl": [],
    }
    return observed == expected, expected, observed, [e["event_id"] for e in r.events]


def own_errors(case: dict, n: Arm, r: Arm):
    """RootCheck had no error of its own, or exactly the injected ones, all recorded."""
    inject = case.get("inject")
    text = f"{inject['error']}: injected by the test" if inject else ""
    count = 0
    if inject:
        # One for each assessed turn. A failed writer also fails for the closing summary.
        count = len(case["captures"]) + (inject["where"] == "write_report")
    observed = r.outcome["rootcheck_failures"]
    saved = [e for row in r.processing.get("turns", []) for e in row["errors"]]
    if inject and inject["where"] == "decide":
        observed = {"kept": observed, "saved": saved}
        expected: Any = {"kept": [text] * count, "saved": [text] * count}
    else:
        expected = [text] * count
    return observed == expected, expected, observed, ["outcome.json", "processing.json"]


def case_specific(case: dict, n: Arm, r: Arm):
    return SPECIFIC[case["id"]](case, n, r)


INVARIANTS: dict[int, tuple[str, Check]] = {
    20: ("Original limit check once per turn", once_per_turn),
    21: ("Assessed only after passed native checks", after_native_checks),
    22: ("Only the root is assessed", root_only),
    23: ("Submitting turn assessed before native selection", before_selection),
    24: ("Every patch restored", restored),
    25: ("No hold consumed", hold_unused),
    26: ("No feedback delivered or inserted", no_feedback),
    27: ("No additional request", no_added_request),
    28: ("No provider client", no_provider),
    29: ("No refused operation, minimal environment", isolated),
    30: ("Decisions as expected", as_decided),
    31: ("Live decision equals the replay", same_on_replay),
    32: ("Observer events untouched", observer_unchanged),
    33: ("RootCheck errors visible", own_errors),
    34: ("Point of the case", case_specific),
}


# The point of each case (assertion 34)


def event(r: Arm, event_id: str) -> dict:
    return next(item for item in r.events if item["event_id"] == event_id)


def empty_is_explicit(case: dict, n: Arm, r: Arm):
    """An empty answer is a proposal and a returned value, never a missing one."""
    evidence = r.records[2]["assessment"]["recorded_evidence"]
    observed = {
        "proposal": r.records[2]["assessment"]["eligible_proposal"],
        "characters": evidence["answer"]["characters"],
        "N": n.of("returned")[0]["response"],
        "R": r.of("returned")[0]["response"],
        "default answers": len(n.of("native_path")) + len(r.of("native_path")),
    }
    text = {"type": "str", "value": ""}
    expected = {"proposal": True, "characters": 0, "N": text, "R": text, "default answers": 0}
    return observed == expected, expected, observed, boundaries(r.records[2])


def last_capture_counts(case: dict, n: Arm, r: Arm):
    """Two captures in one block: the boundary is the last one, which native selection uses."""
    captures = [e for e in r.events if e["kind"] == "candidate_capture"]
    observed = {
        "captured": [e["content"] for e in captures],
        "boundary": boundaries(r.records[2])[0],
    }
    expected = {"captured": ["first", "second"], "boundary": captures[-1]["event_id"]}
    return observed == expected, expected, observed, [e["event_id"] for e in captures]


def restoration_captures(case: dict, n: Arm, r: Arm):
    """The replaced dictionary is captured by the native restoration, without any write event."""
    capture = event(r, boundaries(r.records[2])[0])
    answer = r.root_blocks[-1]["state"]["answer"]["type"]
    writes = [e for e in r.events if e["kind"] == "answer_write_attempt"]
    observed = [capture.get("capture_path"), capture["content"], answer, len(writes)]
    expected = ["scaffold_restoration", case["response"], "_AnswerDict", 0]
    return observed == expected, expected, observed, [capture["event_id"]]


def boundary_stays(case: dict, n: Arm, r: Arm):
    """The later block ran and changed state. The evidence for A to C still ends at the capture."""
    record = r.records[2]
    capture_id, end_id = boundaries(record)
    first, second = (b["id"] for b in record["assessment"]["recorded_evidence"]["blocks"])
    ledger = ledger_of(r.events[: record["events_seen"]])
    proposal = effective_proposal(ledger, 2, at_cp5=True)
    prefix = proposal_prefix(ledger, proposal)
    # The same turn as if the later block had never been in the reply.
    end = next(e["seq"] for e in r.events if e["kind"] == "python_result" and e["action"] == first)
    alone = ledger_of(r.events[:end])
    shorter = turn_report(alone, decide(alone, counter(), turn=2, block_count=1))
    results = [e for e in r.events if e["kind"] == "python_result"][-2:]
    observed = {
        "capture in": event(r, capture_id)["action"],
        "end in": event(r, end_id)["action"],
        "evidence ends at": prefix.ledger.events[-1].id,
        "names": [e["locals"]["names"] for e in results],
        "A to C": record["assessment"]["derived_assessment"],
    }
    expected = {
        "capture in": first,
        "end in": second,
        "evidence ends at": capture_id,
        "names": [["ash", "birch"], ["ash", "birch", "cedar"]],
        "A to C": shorter["derived_assessment"],
    }
    return observed == expected, expected, observed, [capture_id, end_id]


def hold_only_proposed(case: dict, n: Arm, r: Arm):
    """All four questions qualify in the shared analyser, and the answer is returned anyway."""
    assessment = r.records[4]["assessment"]
    (row,) = assessment["derived_assessment"]["rows"]
    (d,) = assessment["simulated_feasibility"]
    action, facts = assessment["proposed_action"], case["qualifying"]
    names = ("numerator", "denominator")
    observed = {
        "states": [row["record"]["a"], row["record"]["b"], row["record"]["c"], d["state"]],
        "exposure": tuple(row["record"]["exposure"][name] for name in names),
        "fallback": tuple(row["record"]["fallback_share"][name] for name in names),
        "selected": len(action["selected"]),
        "sample": len(d["question_d"]["sample"]["positions"]),
        "message ends with the closing sentence": action["message"].endswith(CLOSING),
        "fits": action["message_tokens"] <= POLICY.message_limit_tokens,
        "returned": without_types(r.of("returned")[0]["response"]),
    }
    expected = {
        "states": ["YES", "YES", "UNCHECKED", "YES"],
        "exposure": facts["exposure"],
        "fallback": facts["fallback"],
        "selected": 1,
        "sample": facts["sample"],
        "message ends with the closing sentence": True,
        "fits": True,
        "returned": case["response"],
    }
    return observed == expected, expected, observed, boundaries(r.records[4])


def error_kept_apart(case: dict, n: Arm, r: Arm):
    """Each interrupted turn has a record with the error and without a decision."""
    observed = {
        turn: [
            record["watched"]["action"],
            len(record["watched"]["errors"]),
            "assessment" in record,
        ]
        for turn, record in r.records.items()
    }
    expected = {turn: [None, 1, False] for turn in range(1, len(case["captures"]) + 1)}
    return observed == expected, expected, observed, record_names(r)


def native_error_first(case: dict, n: Arm, r: Arm):
    """The answer of the failed turn is no proposal, and RootCheck never saw that turn."""
    kinds = {item.kind for item in r.ledger.non_proposals}
    observed = {
        "assessed": sorted(r.records),
        "proposals": len(r.ledger.proposals),
        "unselected": NonProposalKind.UNSELECTED_CANDIDATE in kinds,
        "selections": len(r.of("selection")),
    }
    expected = {"assessed": [1], "proposals": 0, "unselected": True, "selections": 1}
    return observed == expected, expected, observed, [f"R:{r.of('raised')[0]['n']}"]


def helper_is_no_risk(case: dict, n: Arm, r: Arm):
    """A helper call leaves the search complete and creates no candidate."""
    derived = r.records[2]["assessment"]["derived_assessment"]
    observed = {
        "helper requests": len(r.of("request", role="helper")),
        "search complete": derived["candidate_search"]["complete"],
        "candidates": derived["candidate_set"],
        "rows": len(derived["rows"]),
    }
    expected = {
        "helper requests": 1,
        "search complete": True,
        "candidates": "EMPTY",
        "rows": 0,
    }
    return observed == expected, expected, observed, boundaries(r.records[2])


def text_is_no_proposal(case: dict, n: Arm, r: Arm):
    """The plain text made no proposal, neither at CP5 nor in the finished run."""
    kinds = [(item.kind.value, item.turn) for item in r.ledger.non_proposals]
    observed = {
        "proposal": r.records[1]["assessment"]["proposal_id"],
        "blocks": r.records[1]["watched"]["blocks"],
        "recorded as": kinds,
        "proposals": [item.turn for item in r.ledger.proposals],
    }
    expected = {
        "proposal": None,
        "blocks": 0,
        "recorded as": [("PLAIN_TEXT", 1)],
        "proposals": [2],
    }
    return observed == expected, expected, observed, [r.ledger.turns[0].selection_id]


def default_is_no_proposal(case: dict, n: Arm, r: Arm):
    """The default answer came from the native path, and no proposal was made of it."""
    kinds = sorted(item.kind.value for item in r.ledger.non_proposals)
    observed = {
        "native path": [row["path"] for row in r.of("native_path")],
        "assessed": sorted(r.records),
        "proposals": len(r.ledger.proposals),
        "recorded as": kinds,
    }
    expected = {
        "native path": ["_default_answer"],
        "assessed": [1, 2],
        "proposals": 0,
        "recorded as": ["DEFAULT_ANSWER", "MISSING"],
    }
    return observed == expected, expected, observed, [f"R:{r.of('native_path')[0]['n']}"]


def child_passes(case: dict, n: Arm, r: Arm):
    """The child made an explicit answer of its own, which is no root proposal."""
    observed = {
        "child answers": [row["final_answer"] for row in r.of("block_end", depth=1)][-1],
        "root proposals": [item.candidate.content for item in r.ledger.proposals],
    }
    expected = {"child answers": "yes", "root proposals": ["done"]}
    return observed == expected, expected, observed, [f"R:{r.of('child_result')[0]['n']}"]


def nothing_written(case: dict, n: Arm, r: Arm):
    """The records could not be written. The errors are kept in memory and reported."""
    observed = {"records": len(r.records), "assessed": r.outcome["watched_turns"]}
    expected = {"records": 0, "assessed": [1, 2]}
    return observed == expected, expected, observed, ["outcome.json"]


SPECIFIC: dict[str, Check] = {
    "T19-A": empty_is_explicit,
    "T19-B": last_capture_counts,
    "T19-C": restoration_captures,
    "T19-D": boundary_stays,
    "X6": hold_only_proposed,
    "X5": error_kept_apart,
    "X3": native_error_first,
    "X4": helper_is_no_risk,
    "X1": text_is_no_proposal,
    "X2": default_is_no_proposal,
    "G1": child_passes,
    "G2": nothing_written,
}


def not_run(case: dict, number: int) -> str | None:
    """Why a case does not reach an assertion. Fixed by its definition, never by its result."""
    roles = {reply["role"] for reply in case["replies"]}
    inject = case.get("inject", {})
    if number == 5 and roles == {"root"}:
        return "The script makes no helper call, so nothing is compared. See X4 and G1."
    if number in (9, 15) and case["stop"] == "native error":
        return "The run ends with a native error, so nothing is returned."
    if number == 22 and "child" not in roles:
        return "No child runs in this case. See G1."
    if number == 23 and case["stop"] != "explicit answer":
        return "No submitting turn reaches native selection."
    if number == 23 and inject.get("where") == "write_report":
        return "The times of this run could not be saved. See X5."
    if number in (30, 31) and inject:
        return "The assessment or its record is interrupted on purpose."
    return None


def applicable(case: dict) -> list[int]:
    return [number for number in (*COMPARED, *INVARIANTS) if not_run(case, number) is None]


def judge(case: dict, n: Arm, r: Arm) -> list[Result]:
    """Every assertion of one case."""
    problem = n.problem() or r.problem()
    results = []
    for number in (*COMPARED, *INVARIANTS):
        title = (COMPARED.get(number) or INVARIANTS[number])[0]
        result = Result(f"{case['id']}-{number:02d}", title, NOT_RUN)
        results.append(result)
        if reason := not_run(case, number):
            result.applicable, result.note = False, reason
        elif problem:
            result.status, result.note = problem
        elif number in COMPARED:
            results[-1] = compared(number, case, n, r)
        else:
            try:
                ok, expected, observed, ids = INVARIANTS[number][1](case, n, r)
            except Exception as error:  # evidence is missing or has another form
                result.status, result.note = FAIL, f"{type(error).__name__}: {error}"
                continue
            result.status = PASS if ok else FAIL
            result.expected, result.observed, result.evidence = expected, observed, ids
    return results


def case_status(results: list[Result], required: list[str]) -> CheckStatus:
    """The status of a whole case, from the assertions that its definition requires.

    An assertion that should have run and did not is never part of a PASS. Beside others that
    passed it makes the case BLOCKED, and `run_case` lists it.
    """
    found = {result.id: result.status for result in results}
    statuses = {found.get(name, NOT_RUN) for name in required}
    if FAIL in statuses:
        return FAIL
    if BLOCKED in statuses or statuses == {PASS, NOT_RUN}:
        return BLOCKED
    return PASS if statuses == {PASS} else NOT_RUN


# Groups of cases


def new_folder(runs: Path = RUNS) -> Path:
    """A new numbered folder. Earlier evidence is never written over."""
    runs.mkdir(parents=True, exist_ok=True)
    number = 1 + max((int(path.name) for path in runs.iterdir()), default=0)
    folder = runs / f"{number:03d}"
    folder.mkdir()
    return folder


def run_case(case: dict, folder: Path) -> dict[str, Any]:
    """Run N and R, judge them, and run O only to explain a difference."""
    places = {mode: folder / case["id"] / mode for mode in ("N", "R")}
    # Two separate processes that share nothing, so they run side by side. Cases stay in order.
    with ThreadPoolExecutor(2) as pool:
        ended = {mode: pool.submit(launch, mode, case["id"], p) for mode, p in places.items()}
    arms = {mode: Arm.load(mode, place, ended[mode].result()) for mode, place in places.items()}
    results = judge(case, arms["N"], arms["R"])
    differing_ids = [
        int(item.id[-2:]) for item in results if item.status is FAIL and int(item.id[-2:]) <= 16
    ]
    diagnosis = None
    if differing_ids:
        place = folder / case["id"] / "O"
        observer = Arm.load("O", place, launch("O", case["id"], place))
        diagnosis = [
            plain_result(compared(number, case, arms["N"], observer)) for number in differing_ids
        ]
    required = [f"{case['id']}-{number:02d}" for number in applicable(case)]
    ran = {item.id for item in results if item.status is not NOT_RUN}
    return {
        "case": case["id"],
        "title": case["title"],
        "status": str(case_status(results, required)),
        "required_but_not_run": [name for name in required if name not in ran],
        "assertions": [plain_result(item) for item in results],
        "observer_only": diagnosis,
        "normalised": {mode: dict(arm.normaliser.places) for mode, arm in arms.items()},
        "processing": arms["R"].processing.get("turns", []),
    }


def plain_result(result: Result) -> dict[str, Any]:
    return json.loads(json.dumps(vars(result), default=str))


def run_group(name: str, cases: list[dict], folder: Path) -> dict[str, dict[str, Any]]:
    """Run a group in order and save its results before anything else runs."""
    found = [run_case(case, folder) for case in cases]
    content = {
        "group": name,
        "normalised": NORMALISED,
        "representation_only": REPRESENTATION_ONLY
        | {EMPTY_TURN: "Only for a root turn without blocks, see `against_empty_turn`."},
        "cases": found,
    }
    with (folder / f"{name}.json").open("x", encoding="utf-8") as file:
        json.dump(content, file, indent=2, ensure_ascii=False)
    return {item["id"]: item for case in found for item in case["assertions"]}
