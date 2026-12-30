"""The corrections of Step 11 without any native run (correction round, F1 to F7).
Fabricated controls, a fake launcher and small stand-ins only. Nothing here starts a process, and
no result here is a scored case.
"""

import json
from contextlib import ExitStack
from types import SimpleNamespace

import hold_checks as checks
import hold_child
import hold_gates as gates
import pytest
from hold_cases import (
    ADDITIONAL,
    ANSWER_B,
    BROKEN,
    CASES,
    CONTROL,
    HELD_TURN,
    LAST_TURN,
    REGRESSION_MANDATORY,
    SPARE,
    T20,
)
from hold_checks import PHASE_0, Judgement, Reason, StoppedForReview, applicable
from made_up_trace import POLICY
from native_checks import BLOCKED, FAIL, NOT_RUN, PASS
from native_checks import applicable as applicable_in_step10

from experiments.focused_benchmark.rootcheck import mock_hold, mock_intervention
from experiments.focused_benchmark.rootcheck.intervention import HoldState
from experiments.focused_benchmark.rootcheck.mock_hold import WatchedTurn
from experiments.focused_benchmark.rootcheck.mock_intervention import (
    BlockAnswer,
    EvidenceError,
    IntegrityError,
    Intervention,
    Suppression,
)
from experiments.focused_benchmark.rootcheck.models import Action


class Unshowable(RuntimeError):
    """An error whose own text cannot be made."""

    def __str__(self):
        raise ValueError("no text")


SHOWN_ANYWAY = "Unshowable: this error cannot be shown as text"


# F1. The rollback is proven, or the run stops


class Block:
    """A block result whose clearing, restoring and reading back can be made to fail."""

    def __init__(self, answer, on_clear=None, on_read=None, keeps=None):
        self.value, self.on_clear, self.on_read, self.keeps = answer, on_clear, on_read, keeps
        self.cleared = self.restored = False

    @property
    def final_answer(self):
        if self.restored and self.on_read is not None:
            error, self.on_read = self.on_read, None  # once
            raise error
        return self.value

    @final_answer.setter
    def final_answer(self, value):
        if value is None and not self.cleared:
            self.cleared = True
            if self.on_clear is not None:
                raise self.on_clear
            self.value = None
        else:
            self.restored = True
            self.value = value if self.keeps is None else self.keeps[0]


def suppression(answers):
    blocks = tuple(BlockAnswer(f"b{i}", a, a and f"c{i}") for i, a in enumerate(answers))
    return Suppression("run", "root", 1, 0, 5, 4, "proposal:1", "c0", blocks, "message")


@pytest.fixture
def adapter(monkeypatch):
    """An adapter at a HOLD, with the preparation and the files replaced by stand-ins."""

    def make(results, answers):
        found = Intervention(POLICY, len, "none")
        found.hold, found.allowance, found.written = HoldState("run"), 5, {}

        def proposes(instance, iteration, iteration_num):
            instance.decision = SimpleNamespace(action=Action.HOLD, proposal_id="proposal:1")
            instance.turns.append(WatchedTurn(1, 0))

        monkeypatch.setattr(mock_hold.Watch, "assess", proposes)
        monkeypatch.setattr(found, "prepare", lambda *args: suppression(answers))
        monkeypatch.setattr(found, "write", found.written.__setitem__)
        blocks = [SimpleNamespace(result=result) for result in results]
        return found, SimpleNamespace(code_blocks=blocks)

    return make


def test_a_proven_rollback_goes_on_with_none_and_empty_text_in_order(adapter):
    answers = [None, "", "two"]
    results = [Block(None), Block(""), Block("two", on_clear=RuntimeError("clear"))]
    found, iteration = adapter(results, answers)
    found.assess(iteration, 0)
    assert [result.value for result in results] == answers
    assert found.written["hold-not-applied"]["reason"] == "ROLLED_BACK"
    assert not found.hold.consumed and found.suppression is None


@pytest.mark.parametrize(
    ("answers", "wrong"),
    [
        (["one", "two"], None),
        (["", "two"], None),
        ([None, "two"], ""),
        (["one", "two"], "two"),
        (["one", "two"], type("Text", (str,), {})("one")),
    ],
    ids=["lost", "empty text became None", "None became empty text", "other value", "other type"],
)
def test_a_wrong_answer_that_nobody_reported_stops_the_run(adapter, answers, wrong):
    clear = RuntimeError("clear")
    results = [Block(answers[0], keeps=[wrong]), Block(answers[1], on_clear=clear)]
    found, iteration = adapter(results, answers)
    with pytest.raises(IntegrityError, match="were not restored") as caught:
        found.assess(iteration, 0)
    assert isinstance(caught.value.__cause__, EvidenceError)
    assert caught.value.__context__ is clear
    assert "hold-not-applied" not in found.written and found.not_applied is None
    assert not found.hold.consumed


def test_an_error_while_reading_back_stops_the_run_and_keeps_both_errors(adapter):
    clear, read = RuntimeError("clear"), RuntimeError("read")
    results = [Block("one", on_read=read), Block("two", on_clear=clear)]
    found, iteration = adapter(results, ["one", "two"])
    with pytest.raises(IntegrityError) as caught:
        found.assess(iteration, 0)
    assert (caught.value.__cause__, caught.value.__context__) == (read, clear)
    assert found.turns[-1].errors[0] == "RuntimeError: clear"
    assert found.turns[-1].errors[1].startswith("IntegrityError: ")
    assert "hold-not-applied" not in found.written


@pytest.mark.parametrize("count", [1, 3])
def test_another_number_of_answers_stops_the_run(count):
    results = [Block("one") for _ in range(count)]
    with pytest.raises(IntegrityError) as caught:
        Intervention.put_back(results, suppression(["one", "one"]))
    assert isinstance(caught.value.__cause__, ValueError)


def test_an_error_without_a_text_prevents_neither_the_rollback_nor_the_stop(adapter):
    results = [Block("one"), Block("two", on_clear=Unshowable())]
    found, iteration = adapter(results, ["one", "two"])
    found.assess(iteration, 0)
    assert [result.value for result in results] == ["one", "two"]
    assert found.turns[-1].errors == [SHOWN_ANYWAY]
    results = [Block("one", on_read=Unshowable()), Block("two", on_clear=Unshowable())]
    found, iteration = adapter(results, ["one", "two"])
    with pytest.raises(IntegrityError, match="cannot be shown as text"):
        found.assess(iteration, 0)


@pytest.mark.parametrize("kind", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("place", ["on_clear", "on_read"])
def test_an_interrupt_or_exit_is_not_caught(adapter, kind, place):
    first = Block("one", on_read=kind() if place == "on_read" else None)
    last = Block("two", on_clear=kind() if place == "on_clear" else RuntimeError("clear"))
    found, iteration = adapter([first, last], ["one", "two"])
    with pytest.raises(kind):
        found.assess(iteration, 0)


# F5. Nothing in the follow-up changes the native outcome


class Observed:
    """An observer whose events can be read, or fail."""

    def __init__(self, error=None):
        self.error, self.readings = error, 0

    @property
    def events(self):
        self.readings += 1
        if self.error is not None:
            raise self.error
        return []


@pytest.fixture
def after_a_hold(monkeypatch):
    """An adapter whose hold was applied and whose native run is over."""

    def make(error=None):
        found = Intervention(POLICY, len, "none")
        found.written, found.calls, found.observer = {}, [], Observed(error)
        found.hold = HoldState("run").after_suppression("proposal:1")
        found.suppression = suppression(["one"])
        monkeypatch.setattr(mock_hold, "write_report", lambda *args: None)
        monkeypatch.setattr(mock_intervention, "reassess", lambda *a: found.calls.append(a))
        monkeypatch.setattr(found, "write", found.written.__setitem__)
        return found

    return make


@pytest.mark.parametrize("native", [None, ValueError("native")])
@pytest.mark.parametrize("error", [RuntimeError("events"), Unshowable()])
def test_unreadable_final_events_are_reported_and_leave_the_native_outcome(
    after_a_hold, native, error
):
    found = after_a_hold(error)
    hold = found.hold
    assert not found.__exit__(native and ValueError, native, None)  # nothing is suppressed
    text = SHOWN_ANYWAY if isinstance(error, Unshowable) else "RuntimeError: events"
    record = found.written["hold-outcome"]
    assert found.failures == [text] == [record["evidence_error"]]
    assert record["native_error"] == (native and "ValueError: native")
    assert "follow_up" not in record  # not reported as a reassessment
    assert (found.calls, found.observer.readings, found.hold) == ([], 1, hold)


def test_a_native_error_without_a_text_is_described_safely(after_a_hold):
    found = after_a_hold(RuntimeError("events"))
    found.__exit__(Unshowable, Unshowable(), None)
    assert found.written["hold-outcome"]["native_error"] == SHOWN_ANYWAY


def test_errors_of_the_summary_the_preparation_and_the_log_stay_inside(after_a_hold, monkeypatch):
    def fails(*args):
        raise Unshowable

    found = after_a_hold()
    monkeypatch.setattr(mock_hold, "write_report", fails)
    monkeypatch.setattr(found, "write", fails)
    found.__exit__(None, None, None)
    # The summary is written by the accepted passive file, whose own note of the error fails. That
    # second error is kept. The follow-up still ran and kept the error of its own log.
    assert found.failures[0] == "ValueError: no text" and found.failures[-1] == SHOWN_ANYWAY
    found = after_a_hold()
    monkeypatch.setattr(found, "hold_state", fails)
    found.__exit__(None, None, None)
    assert SHOWN_ANYWAY in found.failures


@pytest.mark.parametrize("kind", [KeyboardInterrupt, SystemExit])
def test_an_interrupt_or_exit_in_the_follow_up_is_not_caught(after_a_hold, kind):
    with pytest.raises(kind):
        after_a_hold(kind()).__exit__(None, None, None)


def test_a_patch_that_cannot_be_removed_is_not_hidden(after_a_hold):
    def fails():
        raise RuntimeError("a patch is left")

    found = after_a_hold()
    found.patches = ExitStack()
    found.patches.callback(fails)
    with pytest.raises(RuntimeError, match="a patch is left"):
        found.__exit__(None, None, None)
    assert found.written == {}  # the follow-up starts only behind the restored patches


# F2 and F3. What the evidence holds


def test_only_the_early_failure_may_leave_a_hold_without_a_reassessment():
    held = {name: case for name, case in CASES.items() if case.get("applied")}
    exempt = {name for name, case in held.items() if not checks.reassessments_wanted(case)}
    defects = {name for name in exempt if name.startswith("broken-follow-up-unprotected")}
    assert exempt - defects == {"Y13a", "Y13b"} and len(defects) == 2
    others = [case for case in CASES.values() if not case.get("applied")]
    assert others and not any(checks.reassessments_wanted(case) for case in others)


def test_a_copy_holds_values_and_types_and_no_live_reference():
    call = type("RLMChatCompletion", (), {"__module__": "rlm.core.types"})()
    call.response, call.execution_time = "oak", 0.5
    live = {"items": [1, True, 1.0, "1", None], "seen": {"b", "a"}, "calls": [call], "at": object()}
    copy = json.dumps(hold_child.exact(live))
    kept = json.loads(copy)
    items = kept["pairs"][0][1]["items"]
    assert [item["type"] for item in items] == ["int", "bool", "float", "str", "NoneType"]
    fields = kept["pairs"][2][1]["items"][0]["fields"]
    assert fields["response"]["value"] == "oak" and fields["execution_time"]["value"] == "0.5"
    live["items"].append(2)
    call.response = "ash"
    assert json.loads(copy) == kept and json.dumps(hold_child.exact(live)) != copy
    other = {**live, "at": object()}  # another object of the same kind
    assert hold_child.exact(other)["pairs"][3] != hold_child.exact(live)["pairs"][3]


# F4. The gates


def write_lines(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def fabricated(place, mode, case, change=lambda arm: None):
    """The files of a complete control, made up from its script, with one change to them."""
    arm = {
        "rows": [
            *(
                {"kind": "request", "n": n, "role": "root"}
                for n in range(1, len(case["replies"]) + 1)
            ),
            {"kind": "returned", "n": 90, "response": {"type": "str", "value": case["response"]}},
        ],
        "outcome": {
            "mode": mode,
            "blocked": None,
            "unused_replies": 0,
            "script_problems": [],
            "refusals": [],
            "left_by_the_arm": [],
            "left_by_the_probe": [],
            "client_classes": ["RecordingClient"],
            "rootcheck_loaded": mode != "N",
        },
        "events": [],
        "decisions": {},
    }
    if mode != "N":
        arm["outcome"] |= {
            "hold_consumed": False,
            "watched_turns": list(case["decisions"]),
            "rootcheck_failures": [],
            "adapter_sha256": checks.sha256(checks.ADAPTER),
        }
        arm["events"] = [{"kind": "actual_return"}, {"kind": "run_return"}]
        arm["decisions"] = {turn: list(found) for turn, found in case["decisions"].items()}
    change(arm)
    write_lines(place / "evidence.jsonl", arm["rows"])
    (place / "outcome.json").write_text(json.dumps(arm["outcome"]), encoding="utf-8")
    for folder in ("work", "decisions"):
        (place / folder).mkdir()
    write_lines(place / "work" / "events.jsonl", arm["events"])
    for turn, (name, reasons) in arm["decisions"].items():
        action = {"assessment": {"proposed_action": {"action": name, "reasons": reasons}}}
        path = place / "decisions" / f"turn-{turn:03d}.json"
        path.write_text(json.dumps(action), encoding="utf-8")


@pytest.fixture
def fake(monkeypatch, work_dir):
    """A launcher that starts nothing. It notes each request and writes a fabricated control, or
    a blocked arm for everything that depends on one."""
    launched, change = [], {}

    def launch(mode, case_id, place, child):
        launched.append((mode, case_id))
        place.mkdir(parents=True)
        if mode == "H":
            blocked = {"outcome": "made up", "blocked": "ImportError: made up"}
            (place / "outcome.json").write_text(json.dumps(blocked), encoding="utf-8")
        else:
            fabricated(place, mode, CASES[case_id], change.get(mode, lambda arm: None))
        return change.get("ended")

    monkeypatch.setattr(checks.step10, "launch", launch)
    return SimpleNamespace(launched=launched, change=change, folder=work_dir)


CONTROL_ARMS = [("N", CONTROL["id"]), ("R", CONTROL["id"])]
DEFECT_ARMS = [*CONTROL_ARMS, ("N", LAST_TURN["id"])]


def set_outcome(**values):
    return lambda arm: arm["outcome"].update(values)


REJECTED = {
    "one unused reply in both": dict.fromkeys("NR", set_outcome(unused_replies=1)),
    "another answer in both": dict.fromkeys(
        "NR", lambda arm: arm["rows"][-1].update(response={"type": "str", "value": ANSWER_B})
    ),
    "a second answer in both": dict.fromkeys("NR", lambda arm: arm["rows"].append(arm["rows"][-1])),
    "a request too few in both": dict.fromkeys("NR", lambda arm: arm["rows"].pop(0)),
    "an execution problem": {"N": set_outcome(blocked="ImportError: made up")},
    "a fact is missing": {"N": lambda arm: arm["outcome"].pop("unused_replies")},
    "nothing was returned": {"N": lambda arm: arm["rows"].pop()},
    "a refused operation": {"N": set_outcome(refusals=["socket.connect"])},
    "a watcher in the native arm": {"N": set_outcome(hold_consumed=False)},
    "a used hold": {"R": set_outcome(hold_consumed=True)},
    "no word about the hold": {"R": lambda arm: arm["outcome"].pop("hold_consumed")},
    "an error of RootCheck": {"R": set_outcome(rootcheck_failures=["RuntimeError: x"])},
    "the passive HOLD is missing": {
        "R": lambda arm: arm["decisions"].update({HELD_TURN: ["ALLOW", ["EVIDENCE_UNCERTAIN"]]})
    },
    "a decision is missing": {"R": lambda arm: arm["decisions"].pop(1)},
    "no observer events": {"R": lambda arm: arm["events"].clear()},
    "another adapter": {"R": set_outcome(adapter_sha256="x")},
}


@pytest.mark.parametrize("name", list(REJECTED))
def test_a_rejected_control_starts_no_dependent_run(fake, name):
    fake.change.update(REJECTED[name])
    with pytest.raises(StoppedForReview):
        gates.scored_controls(fake.folder)
    saved = json.loads((fake.folder / "control.json").read_text(encoding="utf-8"))
    assert saved["problems"] and (fake.folder / "STOPPED.json").exists()
    # Whoever asks next, and in whatever order, gets the stop and no process.
    controls = dict.fromkeys(CONTROL_ARMS)
    for later in (
        lambda: gates.scored_additional(fake.folder, controls),
        lambda: gates.scored_step10_others(fake.folder),
        lambda: gates.scored_t19(fake.folder),
        lambda: gates.scored_t20(fake.folder, controls),
        lambda: gates.run_defects(fake.folder, controls, {}),
    ):
        with pytest.raises(StoppedForReview):
            later()
    assert sorted(fake.launched) == CONTROL_ARMS


def test_complete_controls_open_the_gate_and_a_failed_t20_closes_it_again(fake):
    controls = gates.scored_controls(fake.folder)
    assert sorted(fake.launched) == CONTROL_ARMS
    found = gates.scored_t20(fake.folder, controls)
    assert {found[f"{case['id']}-06"]["status"] for case in T20} == {"BLOCKED"}
    launched = sorted(fake.launched)
    assert launched == sorted([*CONTROL_ARMS, *(("H", case["id"]) for case in T20)])
    for later in (gates.scored_t19, gates.scored_step10_others):
        with pytest.raises(StoppedForReview):
            later(fake.folder)
    assert sorted(fake.launched) == launched


def test_the_native_runs_of_step10_cases_are_controls_too(fake):
    cases = [
        {"case": name, "assertions": [{"id": i, "status": "PASS"} for i in required]}
        for name, required in gates.required_of(T20).items()
    ]
    checks.write(fake.folder / "t20.json", {"cases": cases})
    fake.change["N"] = set_outcome(unused_replies=1)
    with pytest.raises(StoppedForReview):
        gates.scored_t19(fake.folder)
    assert sorted(fake.launched) == [("N", case["id"]) for case in REGRESSION_MANDATORY]


def test_a_rejected_supporting_control_starts_neither_the_spare_case_nor_a_defect(fake):
    fake.change.update(REJECTED["one unused reply in both"])
    with pytest.raises(StoppedForReview):
        gates.defect_controls(fake.folder)
    with pytest.raises(StoppedForReview):
        gates.run_defects(fake.folder, {}, {})
    assert sorted(fake.launched) == sorted(DEFECT_ARMS)


def test_a_spare_case_with_every_check_blocked_starts_no_defect(fake):
    """No check failed, so the old test of the spare case called this a success."""
    with pytest.raises(StoppedForReview):
        gates.defect_controls(fake.folder)
    (spare,) = json.loads((fake.folder / "spare.json").read_text(encoding="utf-8"))["cases"]
    states = {item["status"] for item in spare["assertions"] if item["id"] in spare["required"]}
    assert (spare["status"], states) == ("BLOCKED", {"BLOCKED"})
    with pytest.raises(StoppedForReview):
        gates.run_defects(fake.folder, {}, {})
    assert sorted(fake.launched) == sorted([*DEFECT_ARMS, ("H", SPARE["id"])])


def item(name, status):
    return {"id": name, "status": status}


@pytest.mark.parametrize(
    ("items", "status"),
    [
        ([item("a", "PASS"), item("b", "PASS")], "PASS"),
        ([item("a", "PASS")], "BLOCKED"),
        ([item("a", "PASS"), item("b", "PASS"), item("b", "PASS")], "BLOCKED"),
        ([item("a", "PASS"), item("b", "BLOCKED")], "BLOCKED"),
        ([item("a", "BLOCKED"), item("b", "BLOCKED")], "BLOCKED"),
        ([item("a", "PASS"), item("b", "NOT RUN")], "BLOCKED"),
        ([item("a", "BLOCKED"), item("b", "FAIL")], "FAIL"),
        ([item("a", "PASS"), item("b", "FAIL"), item("b", "PASS")], "FAIL"),
        ([item("a", "NOT RUN"), item("b", "NOT RUN")], "NOT RUN"),
        ([], "NOT RUN"),
    ],
    ids=[
        "complete",
        "missing",
        "duplicate",
        "one blocked",
        "all blocked",
        "unexpectedly not run",
        "failed before blocked",
        "a failure behind a duplicate",
        "nothing ran",
        "empty",
    ],
)
def test_only_every_required_check_once_and_passed_is_a_pass(items, status):
    assert checks.status_of(items, ["a", "b"]) == status
    assert (checks.shortfalls(items, ["a", "b"]) == []) == (status == "PASS")


def test_checks_that_do_not_apply_are_listed_apart_and_nothing_required_is_no_pass():
    items = [item("a", "PASS"), item("z", "NOT RUN")]
    assert checks.shortfalls(items, ["a"]) == []
    assert checks.shortfalls([item("a", "PASS"), item("z", "PASS")], ["a"]) == ["z: PASS"]
    assert checks.shortfalls([], []) == ["no check is required"]


def test_a_saved_group_must_hold_exactly_its_cases(work_dir):
    with pytest.raises(StoppedForReview, match="cases"):
        gates.require_passed(work_dir, "t20", {"T20a": ["T20a-01"]})


@pytest.fixture
def own_manifest(monkeypatch, work_dir):
    """A manifest over one made-up file, with folders of its own."""
    repo = checks.BENCHMARK_DIR.parents[1]
    covered = work_dir / "covered.txt"
    covered.write_text("one", encoding="utf-8")
    monkeypatch.setattr(checks, "MANIFESTS", work_dir / "manifests")
    monkeypatch.setattr(checks, "RUNS", work_dir / "runs")
    monkeypatch.setattr(checks, "covered_files", lambda: [covered])
    checks.MANIFESTS.mkdir()
    line = f"{checks.sha256(covered)}  {covered.relative_to(repo).as_posix()}\n"
    (checks.MANIFESTS / "001.sha256").write_bytes(line.encode())
    return covered


def test_a_changed_input_starts_no_run(own_manifest):
    assert checks.new_run("made up").name == "001"
    own_manifest.write_text("two", encoding="utf-8")
    with pytest.raises(StoppedForReview, match=r"covered\.txt"):
        checks.new_run("made up")


def test_a_stopped_run_starts_no_other_run_under_its_manifest(own_manifest):
    checks.stop_for_review(checks.new_run("made up"), "control", {})
    with pytest.raises(StoppedForReview, match="run 001 was stopped"):
        checks.new_run("made up")


# F6. The clean side of every defect. The fixtures of the defect tests go through these same calls


def saved_case(name, required):
    return {"case": name, "assertions": [item(i, "PASS") for i in required]}


def assertions_of(path, case):
    """A saved group and the assertions of one of its cases, to be changed and written back."""
    saved = json.loads(path.read_text(encoding="utf-8"))
    return saved, next(c for c in saved["cases"] if c["case"] == case)["assertions"]


def write_back(path, saved):
    path.write_text(json.dumps(saved), encoding="utf-8")


def spare_passes(j, numbers):
    return [Judgement(f"{SPARE['id']}-{number:02d}", "made up", PASS) for number in numbers]


@pytest.fixture
def scored(own_manifest):
    """A complete scored run that is made up, under a manifest of its own."""
    folder = checks.new_run("a made-up scored run")
    for name, cases in (("t20", T20), ("additional", ADDITIONAL)):
        found = [saved_case(*pair) for pair in gates.required_of(cases).items()]
        checks.write(folder / f"{name}.json", {"cases": found})
    return folder


@pytest.fixture
def defects(scored, fake, monkeypatch):
    """The steps of the defect tests up to the clean spare case, in their order."""
    clean = gates.scored_results()[1]
    folder = checks.new_run("made-up defects")
    with monkeypatch.context() as patches:
        patches.setattr(gates, "judge", spare_passes)
        controls = gates.defect_controls(folder)
    return SimpleNamespace(folder=folder, controls=controls, clean=clean, launched=fake.launched)


def defects_started(launched):
    return [case for _, case in launched if case.startswith("broken-")]


def test_the_clean_spare_case_comes_from_the_run_of_the_defects(defects, scored):
    assert not (scored / "spare.json").exists()
    found = gates.run_defects(defects.folder, defects.controls, defects.clean)
    assert defects_started(defects.launched) == [f"broken-{name}" for name in BROKEN]
    assert found["second-hold"]["clean case"] == {37: "PASS"}
    for name, (_, numbers, _) in BROKEN.items():
        assert found[name]["clean case"] == dict.fromkeys(numbers, "PASS")
    # Each reference names the run and the group that it was read from.
    sources = json.loads((defects.folder / "clean.json").read_text(encoding="utf-8"))
    wanted = {f"{case['id']}-{n:02d}" for case, numbers, _ in BROKEN.values() for n in numbers}
    assert set(sources) == wanted
    _, digest = checks.frozen_manifest()
    assert sources["spare-37"] == {
        "status": "PASS",
        "run": defects.folder.name,
        "group": "spare",
        "manifest": digest,
    }
    assert sources["T20b-09"] == {
        "status": "PASS",
        "run": scored.name,
        "group": "t20",
        "manifest": digest,
    }
    others = {row["run"] for name, row in sources.items() if not name.startswith("spare-")}
    assert others == {scored.name}


def without(items, name):
    items[:] = [i for i in items if i["id"] != name]


def with_status(status):
    def change(items):
        next(i for i in items if i["id"] == "spare-37")["status"] = status

    return change


SPARE_DAMAGE = {
    "a required assertion is missing": lambda items: without(items, "spare-37"),
    "the same result twice": lambda items: items.append(item("spare-37", "PASS")),
    "a conflicting result behind it": lambda items: items.append(item("spare-37", "FAIL")),
    "a conflicting result before it": lambda items: items.insert(0, item("spare-37", "FAIL")),
    "a result of another case": lambda items: items.append(item("T20b-09", "NOT RUN")),
    "failed": with_status("FAIL"),
    "blocked": with_status("BLOCKED"),
    "unexpectedly not run": with_status("NOT RUN"),
}


def refused(defects):
    """No defect starts, the run is marked as stopped, and nothing starts in it later either."""
    for _ in range(2):
        with pytest.raises(StoppedForReview):
            gates.run_defects(defects.folder, defects.controls, defects.clean)
    assert defects_started(defects.launched) == []
    assert (defects.folder / "STOPPED.json").exists()
    assert not (defects.folder / "defects.json").exists()


@pytest.mark.parametrize("name", list(SPARE_DAMAGE))
def test_an_invalid_clean_spare_result_starts_no_defect(defects, name):
    path = defects.folder / "spare.json"
    saved, items = assertions_of(path, SPARE["id"])
    SPARE_DAMAGE[name](items)
    write_back(path, saved)
    refused(defects)


def test_a_spare_file_with_another_case_starts_no_defect(defects):
    path = defects.folder / "spare.json"
    saved, _ = assertions_of(path, SPARE["id"])
    saved["cases"][0]["case"] = "T20b"
    write_back(path, saved)
    refused(defects)


def test_an_earlier_spare_case_does_not_stand_in_for_a_missing_one(defects, scored):
    """Both earlier runs belong to the same manifest, and that is still not enough."""
    text = (defects.folder / "spare.json").read_text(encoding="utf-8")
    (scored / "spare.json").write_text(text, encoding="utf-8")
    (defects.folder / "spare.json").unlink()
    refused(defects)


@pytest.mark.parametrize("digest", ["0" * 64, None])
def test_a_spare_case_under_another_manifest_starts_no_defect(defects, digest):
    path = defects.folder / "run.json"
    run = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(run | {"manifest_sha256": digest}), encoding="utf-8")
    refused(defects)


def test_a_reference_that_the_scored_run_does_not_hold_starts_no_defect(defects):
    defects.clean = {n: found for n, found in defects.clean.items() if n != "Y13a-65"}
    refused(defects)


def test_an_id_that_both_runs_hold_is_not_overwritten(defects):
    defects.clean = {**defects.clean, "spare-37": defects.clean["T20b-09"]}
    refused(defects)


@pytest.mark.parametrize(
    "change",
    [
        lambda items: without(items, "Y13a-65"),
        lambda items: items.append(item("Y13a-65", "PASS")),
        lambda items: items.append(item("T20b-09", "NOT RUN")),
        lambda items: items[0].update(status="FAIL"),
    ],
    ids=["missing", "twice", "of another case", "failed"],
)
def test_an_invalid_scored_result_is_no_clean_case(scored, change):
    path = scored / "additional.json"
    saved, items = assertions_of(path, "Y13a")
    change(items)
    write_back(path, saved)
    with pytest.raises(StoppedForReview):
        gates.scored_results()


def test_a_scored_run_under_another_manifest_is_no_clean_case(scored):
    run = json.loads((scored / "run.json").read_text(encoding="utf-8"))
    changed = json.dumps(run | {"manifest_sha256": "0" * 64})
    (scored / "run.json").write_text(changed, encoding="utf-8")
    with pytest.raises(StoppedForReview, match="not passed under the frozen manifest"):
        gates.scored_results()


# F6. A broken check is no detected defect


def judged_by(check, monkeypatch):
    monkeypatch.setitem(checks.ASSERTIONS, 12, ("made up", check))
    (found,) = checks.judge(checks.Judged(T20[1], checks.HoldArm("H", [], {"mode": "H"})), [12])
    return found


def test_an_exception_of_a_check_is_visible_and_proves_nothing(monkeypatch):
    def crash(j):
        raise KeyError("applied")

    found = judged_by(crash, monkeypatch)
    assert (found.status, found.reason) == (FAIL, Reason.CHECKER)
    assert checks.undetected(found, "KeyError")  # even when the text would fit
    assert checks.undetected(found, "")


def test_missing_evidence_is_named_and_proves_nothing_either(monkeypatch):
    def reads(j):
        return j.h.turn_rows("cp5_after")[3]

    found = judged_by(reads, monkeypatch)
    assert (found.status, found.reason) == (FAIL, Reason.MISSING)
    assert found.note == "cp5_after of native turn 3"
    assert checks.undetected(found, "cp5_after")


def test_a_difference_counts_only_where_it_was_predicted(monkeypatch):
    found = judged_by(lambda j: ({"a": 1, "b": 2}, {"a": 1, "b": 3}, []), monkeypatch)
    assert (found.status, found.reason) == (FAIL, Reason.MISMATCH)
    assert checks.undetected(found, ".b") is None
    assert checks.undetected(found, ".b", "against '3'") is None
    assert checks.undetected(found, ".a") and checks.undetected(found, ".b", "against '4'")


@pytest.mark.parametrize("status", [BLOCKED, NOT_RUN, PASS])
def test_no_other_status_proves_a_defect(status):
    assert checks.undetected(Judgement("a", "", status, note=".a"), ".a")


@pytest.mark.parametrize("ended", ["safety timeout", "the defect was not injected"])
def test_an_arm_without_evidence_proves_nothing(ended):
    arm = checks.HoldArm("H", [], {"mode": "H"}, ended=ended)
    (found,) = checks.judge(checks.Judged(T20[1], arm), [12])
    assert (found.status, found.reason) == (FAIL, Reason.ARM)
    assert checks.undetected(found, "arm H")


def test_the_code_in_the_process_is_compared_with_the_file():
    clean, broken = T20[1], CASES["broken-hold-unused"]
    same = checks.HoldArm("H", [], {"adapter_sha256": checks.sha256(checks.ADAPTER)})
    other = checks.HoldArm("H", [], {"adapter_sha256": "x"})
    assert checks.other_adapter(same, clean) is checks.other_adapter(other, broken) is None
    assert checks.other_adapter(same, broken) == "the defect was not injected"
    assert "not the one" in checks.other_adapter(other, clean)


# F7. Every part of P0 §10, written down from the frozen record and not from the map

# Each part in the words of the record, with the assertions that it cannot do without.
INVENTORY = {
    "T19": {
        "Behaviour unchanged": {16},
        "requests": {1, 2},
        "prompts": {3},
        "selected answer": {9},
        "relevant state": {10},
        "stop reason": {13},
    },
    "T20a": {
        "One hold": {9, 12, 37},
        "next proposal released": {19, 20},
        "C `PARTIAL`": {33},
        "Both original candidates recorded, then suppressed": {7, 8, 9, 10},
        "Exactly one feedback message in the next scripted root request": {13, 14},
        "REPL state kept": {17, 18, 45},
        "All requested comparisons completed": {30, 32, 34, 35},
        "Fresh submission accepted": {19, 20},
        "Passive reassessment gives `PARTIAL`": {31, 33},
    },
    "T20b": {
        "One hold": {9, 12, 37},
        "next proposal released": {19, 20},
        "C `UNCHECKED`": {33},
        "Both original candidates recorded, then suppressed": {7, 8, 9, 10},
        "Exactly one feedback message delivered": {13, 14},
        "Root resubmits without checking": {22, 32, 34, 35, 44},
        "Next submission accepted": {19, 20},
        "Passive reassessment gives `UNCHECKED`": {31, 33},
        "No second hold": {37},
    },
}


def frozen_rows():
    """The two columns of P0 §10 for each test, as text."""
    path = checks.BENCHMARK_DIR / ".local" / "review" / checks.PHASE_0_RECORD
    assert checks.sha256(path).startswith("53393c6969ec2f45897dc1b72df740dc")
    lines = path.read_text(encoding="utf-8").split("## 10. Expected outcomes")[1].splitlines()
    cells = [[cell.strip() for cell in line.split("|")] for line in lines if line.startswith("| T")]
    return {row[1]: (row[2], row[3]) for row in cells}


def test_the_inventory_holds_every_part_of_the_frozen_record():
    rows = frozen_rows()
    for case_id in ("T20a", "T20b"):
        outcome, required = rows[case_id]
        parts = [*outcome.split(", "), *required.rstrip(".").split(". ")]
        assert parts == list(INVENTORY[case_id])
    outcome, required = rows["T19"]
    named = required.split(" match in ")[1].replace(" and ", ", ").split(", ")
    assert [outcome, *named] == list(INVENTORY["T19"])


def mapping_problems(mapping):
    """What keeps a map from showing every part of the inventory."""
    found = []
    fits = {case["id"]: set(applicable(case)) for case in T20}
    fits["T19"] = set.intersection(*(set(applicable_in_step10(c)) for c in REGRESSION_MANDATORY))
    for case_id, parts in INVENTORY.items():
        mapped = mapping.get(case_id, {})
        found += [f"{case_id}: unknown part {part}" for part in mapped if part not in parts]
        for part, needed in parts.items():
            numbers = set(mapped.get(part, ()))
            if not numbers:
                found.append(f"{case_id}: no entry for {part}")
            elif lost := needed - numbers:
                found.append(f"{case_id}: {part} lost {sorted(lost)}")
            elif idle := numbers - fits[case_id]:
                found.append(f"{case_id}: {part} rests on {sorted(idle)}, which do not apply")
    return found


def test_the_map_shows_every_part():
    assert mapping_problems(PHASE_0) == []


@pytest.mark.parametrize(
    ("case_id", "part"), [(case_id, part) for case_id in INVENTORY for part in INVENTORY[case_id]]
)
def test_a_lost_entry_or_assertion_is_noticed(case_id, part):
    without = {c: {p: n for p, n in parts.items()} for c, parts in PHASE_0.items()}
    del without[case_id][part]
    assert mapping_problems(without) == [f"{case_id}: no entry for {part}"]
    for number in INVENTORY[case_id][part]:
        kept = [n for n in PHASE_0[case_id][part] if n != number]
        weaker = {**PHASE_0, case_id: {**PHASE_0[case_id], part: kept}}
        assert mapping_problems(weaker) != []


def test_an_assertion_that_does_not_apply_shows_nothing():
    part = "Root resubmits without checking"
    wrong = {**PHASE_0, "T20b": {**PHASE_0["T20b"], part: [*PHASE_0["T20b"][part], 36]}}
    assert mapping_problems(wrong) == [f"T20b: {part} rests on [36], which do not apply"]


def test_engineering_checks_are_told_from_the_frozen_requirements():
    mapped = {n for name in ("T20a", "T20b") for part in PHASE_0[name].values() for n in part}
    assert set(checks.ENGINEERING) == set(checks.ASSERTIONS) - mapped
    assert {62, 63, 64, 65} <= set(checks.ENGINEERING)
