"""Native behaviour with RootCheck watching (Step 10, P0 §9.1 T19, v3.3 §4.1 and §8.2 T19).
Each scripted case runs once natively and once with RootCheck, each in its own process. The
mandatory cases run and are saved first. Assertion ids are the case and a number.
"""

import ast
import copy
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import native_checks as checks
import pytest
from native_cases import ADDITIONAL, BROKEN, CASES, CONTEXT, GUARDS, MANDATORY, MODELS
from native_checks import COMPARED, INVARIANTS, Arm, applicable, judge, launch

from experiments.focused_benchmark.rootcheck import mock_hold
from experiments.focused_benchmark.rootcheck.decide import CLOSING


@pytest.fixture(scope="module")
def folder():
    return checks.new_folder()


@pytest.fixture(scope="module")
def mandatory(folder):
    return checks.run_group("mandatory", MANDATORY, folder)


@pytest.fixture(scope="module")
def additional(folder, mandatory):  # only after the mandatory results are saved
    return checks.run_group("additional", ADDITIONAL, folder)


@pytest.fixture(scope="module")
def guards(folder, additional):
    return checks.run_group("guards", GUARDS, folder)


def ids(cases):
    return [f"{case['id']}-{number:02d}" for case in cases for number in applicable(case)]


def passes(results, assertion):
    found = results[assertion]
    assert found["status"] == "PASS", json.dumps(found, indent=1, ensure_ascii=False)[:4000]


# The cases, one test for each assertion


@pytest.mark.parametrize("assertion", ids(MANDATORY))
def test_mandatory(mandatory, assertion):
    passes(mandatory, assertion)


@pytest.mark.parametrize("assertion", ids(ADDITIONAL))
def test_additional(additional, assertion):
    passes(additional, assertion)


@pytest.mark.parametrize("assertion", ids(GUARDS))
def test_guard(guards, assertion):
    passes(guards, assertion)


@pytest.mark.parametrize("name", ["mandatory", "additional", "guards"])
def test_every_case_passes_as_a_whole(folder, guards, name):
    cases = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))["cases"]
    assert [case["status"] for case in cases] == ["PASS"] * len(cases)
    assert [case["required_but_not_run"] for case in cases] == [[]] * len(cases)
    assert [case["observer_only"] for case in cases] == [None] * len(cases)


def test_what_did_not_run_is_listed_with_its_reason(mandatory, additional, guards):
    found = mandatory | additional | guards
    missing = {name for name, item in found.items() if item["status"] == "NOT RUN"}
    assert missing == set(found) - set(ids([*MANDATORY, *ADDITIONAL, *GUARDS]))
    assert all(found[name]["note"] and not found[name]["applicable"] for name in missing)


# The assertions notice a difference


@pytest.fixture(scope="module")
def saved(folder, guards):
    """The two arms of a case, as they were saved."""

    def load(case_id):
        return [Arm.load(mode, folder / case_id / mode) for mode in ("N", "R")]

    return load


def failed(case_id, n, r):
    """Numbers of the assertions that fail."""
    return {int(i.id[-2:]) for i in judge(CASES[case_id], n, r) if i.status is checks.FAIL}


def last(arm, *kinds, **values):
    return arm.of(*kinds, **values)[-1]


def set_value(row, *path):
    *way, name, value = path
    for step in way:
        row = row[step]
    row[name] = value


def swap(arm):
    arm.rows[-3], arm.rows[-4] = arm.rows[-4], arm.rows[-3]


def record(arm):
    return arm.records[max(arm.records)]


# For each assertion: a case, and one small change to the evidence of the RootCheck arm.
CHANGES = {
    1: ("X6", lambda r: r.rows.remove(last(r, "request"))),
    2: ("X4", lambda r: r.rows.remove(last(r, "request", role="helper"))),
    3: ("X6", lambda r: last(r, "request")["prompt"][-1].update(content="other")),
    4: ("X6", lambda r: last(r, "request")["sampling_args"].update(seed=1)),
    5: ("X4", lambda r: set_value(last(r, "helper_reply"), "result", "value", "elm")),
    6: ("X6", lambda r: last(r, "block_start").update(code="pass")),
    7: ("X6", lambda r: last(r, "block_end").update(stderr="late")),
    8: ("X6", lambda r: last(r, "block_end").update(final_answer=None)),
    9: (
        "T19-A",
        lambda r: last(r, "returned").update(response={"type": "NoneType", "value": None}),
    ),
    10: ("T19-D", lambda r: last(r, "block_end")["state"].pop("note")),
    11: ("X6", lambda r: r.rows.remove(last(r, "turn_end"))),
    12: ("X6", lambda r: last(r, "limit_check")["settings"].update(max_iterations=7)),
    13: ("X3", lambda r: last(r, "raised").update(text="other")),
    14: ("X6", lambda r: last(r, "reply")["usage"].update(cost="0.50")),
    15: ("X6", lambda r: last(r, "returned")["trajectory"]["iterations"].pop()),
    16: ("X6", swap),
    20: ("X6", lambda r: r.rows.append(last(r, "limit_check"))),
    21: ("X6", lambda r: r.processing["turns"][-1].update(started_ns=1)),
    22: ("G1", lambda r: r.outcome.update(watched_turns=[1, 1, 2])),
    23: ("X6", lambda r: r.processing["turns"][-1].update(total_ns=10**12)),
    24: ("X6", lambda r: r.outcome.update(left_by_the_arm=["RLM.completion"])),
    25: ("X6", lambda r: record(r)["hold"].update(consumed=True)),
    26: ("X6", lambda r: last(r, "request")["prompt"][-1].update(content=f"Do it. {CLOSING}")),
    27: ("X6", lambda r: r.outcome.update(unused_replies=1)),
    28: ("X6", lambda r: r.outcome["client_classes"].append("OpenAIClient")),
    29: ("X6", lambda r: r.outcome["refusals"].append("socket.connect")),
    30: ("X6", lambda r: set_value(record(r), "assessment", "proposed_action", "action", "ALLOW")),
    31: ("X6", lambda r: set_value(record(r), "assessment", "proposed_action", "message", "x")),
    32: ("X6", lambda r: r.events.append({**r.events[-1], "kind": "rootcheck_decision"})),
    33: ("X6", lambda r: r.outcome["rootcheck_failures"].append("RuntimeError: x")),
    34: ("T19-A", lambda r: last(r, "returned").update(response=None)),
}


def test_every_assertion_has_a_change():
    assert set(CHANGES) == {*COMPARED, *INVARIANTS}


@pytest.mark.parametrize("number", list(CHANGES))
def test_a_changed_value_is_noticed(saved, number):
    case_id, change = CHANGES[number]
    n, r = saved(case_id)
    assert failed(case_id, n, r) == set()
    n, r = copy.deepcopy(saved(case_id))
    change(r)
    assert number in failed(case_id, n, r)


def first_span(r):
    return r.outcome["observer_events"]["spans"][0]


# Assertion 32 alone, by one change of its evidence (F1)
EVENT_CHANGES = {
    "a field in the file": lambda r: r.events[2].update(stdout="x"),
    "a nested field in the file": lambda r: r.events[2]["locals"].update(added=1),
    "a type in the file": lambda r: r.events[2].update(seq=3.0),
    "an event missing in the file": lambda r: r.events.pop(),
    "an event changed by RootCheck": lambda r: set_value(first_span(r), "after", 0, "x"),
    "two events exchanged": lambda r: first_span(r)["after"].reverse(),
    "an equal event in place of the first": lambda r: first_span(r).update(same_objects=False),
    "no snapshot of an assessment": lambda r: r.outcome["observer_events"]["spans"].pop(0),
    "a change between two assessments": lambda r: set_value(
        r.outcome, "observer_events", "in_memory", 0, "x"
    ),
}


@pytest.mark.parametrize("name", list(EVENT_CHANGES))
def test_a_changed_observer_event_is_noticed(saved, name):
    n, r = saved("X6")
    EVENT_CHANGES[name](r)
    ok, *_ = checks.observer_unchanged(CASES["X6"], n, r)
    assert not ok


def without_clocks(arm):
    """The observer's events of a run without clock readings, run name and REPL folder."""
    text = "\n".join(json.dumps(event) for event in arm.events)
    (folder,) = arm.normaliser.folders
    text = text.replace(json.dumps(folder)[1:-1], "<folder>")
    text = text.replace(arm.events[0]["run_id"], "<run>")
    times = r'"(monotonic_ns|execution_time|iteration_time)": [0-9.e-]+'
    return re.sub(times, r'"\1": 0', text).splitlines()


def test_the_snapshots_change_neither_the_events_nor_the_run(folder, saved):
    """The same case without them: equal events, native behaviour and decisions."""
    place = folder / "unguarded"
    plain = Arm.load("R", place, launch("R", "unguarded", place))
    n, guarded = saved("X6")
    assert "observer_events" not in plain.outcome and "observer_events" in guarded.outcome
    assert without_clocks(plain) == without_clocks(guarded)
    for other in (n, guarded):
        for number in COMPARED:
            assert checks.compared(number, CASES["X6"], other, plain).status is checks.PASS
    named = [
        json.dumps([record["assessment"] for record in arm.records.values()]).replace(
            arm.events[0]["run_id"], "<run>"
        )
        for arm in (plain, guarded)
    ]
    assert named[0] == named[1]


# The accepted replay difference of a turn without blocks (X1)


def of_turn(*path):
    """Change a value in the record of the plain text turn."""
    return lambda r: set_value(r.records[1], *path)


def choice(r):
    return next(event for event in r.events if event["kind"] == "iteration_selection")


EVIDENCE = ("assessment", "recorded_evidence")
ACTION = ("assessment", "proposed_action")
REPLAY_CHANGES = {
    "turn number of the record": of_turn("watched", "turn", 2),
    "turn number of the report": of_turn("assessment", "turn", 2),
    "turn number of the selection": lambda r: choice(r).update(iteration=3),
    "native index of the record": of_turn("native_iteration", 1),
    "native index of the check": lambda r: r.of("limit_check")[0].update(iteration=1),
    "block count of the record": of_turn("watched", "blocks", 1),
    "block count of the native turn": lambda r: r.of("turn_end")[0].update(blocks=1),
    "block count of the selection": lambda r: choice(r).update(code_block_count=1),
    "a block in the report": of_turn(*EVIDENCE, "blocks", [{"id": "x"}]),
    "a proposal id": of_turn("assessment", "proposal_id", "x"),
    "an eligible proposal": of_turn("assessment", "eligible_proposal", True),
    "a selected answer": lambda r: choice(r).update(selected="x"),
    "another action": of_turn(*ACTION, "action", "ALLOW"),
    "another reason": of_turn(*ACTION, "reasons", ["NO_SUPPORTED_RISK_FOUND"]),
    "another capture": of_turn(*EVIDENCE, "capture_id", "x"),
    "another end of the evidence": of_turn(*EVIDENCE, "last_event_before_cp5", "x"),
    "a turn that was known at CP5": of_turn(*EVIDENCE, "turn", {"number": 1, "block_ids": []}),
    "a gap": of_turn(*EVIDENCE, "gaps", ["x"]),
    "an incomplete turn": of_turn(*EVIDENCE, "turn_incomplete", True),
    "a row": of_turn("assessment", "derived_assessment", "rows", [1]),
    "no hold available": of_turn(*ACTION, "hold_available", False),
}


@pytest.mark.parametrize("name", list(REPLAY_CHANGES))
def test_the_empty_turn_exception_hides_nothing_else(saved, name):
    n, r = saved("X1")
    assert 31 not in failed("X1", n, r)
    REPLAY_CHANGES[name](r)
    assert 31 in failed("X1", n, r)


def test_the_empty_turn_exception_is_used_by_the_plain_text_turn_only(saved, monkeypatch):
    """Without it, exactly that turn differs. The next turn never needed it."""
    _, r = saved("X1")
    assert [checks.replayed(r, turn)["finished run"] for turn in (1, 2)] == [[], []]
    monkeypatch.setattr(checks, "against_empty_turn", lambda *args: ["refused"])
    found = [checks.replayed(r, turn) for turn in (1, 2)]
    assert [item["finished run"] for item in found] == [[checks.EMPTY_TURN, "refused"], []]
    assert [item["cut at CP5"] for item in found] == [[], []]


def test_the_plain_text_turn_keeps_its_original_decisions(saved):
    _, r = saved("X1")
    first, second = (r.records[turn]["assessment"] for turn in (1, 2))
    assert first["proposal_id"] is None and not first["eligible_proposal"]
    assert first["proposed_action"]["action"] == "NATIVE"
    assert first["proposed_action"]["reasons"] == ["NO_ROOT_PROPOSAL"]
    assert second["eligible_proposal"] and second["proposed_action"]["action"] == "ALLOW"
    assert second["proposed_action"]["reasons"] == ["NO_SUPPORTED_RISK_FOUND"]


@pytest.fixture(scope="module")
def broken(folder, saved):
    """One RootCheck run for each deliberate defect of the wrapper."""
    places = {name: folder / "broken" / name for name in BROKEN}
    with ThreadPoolExecutor(4) as pool:
        ended = {n: pool.submit(launch, "R", f"broken-{n}", p) for n, p in places.items()}
    return {name: Arm.load("R", p, ended[name].result()) for name, p in places.items()}


@pytest.mark.parametrize("name", list(BROKEN))
def test_a_broken_wrapper_is_noticed(broken, saved, name):
    case, numbers, _ = BROKEN[name]
    assert broken[name].problem() is None  # the run finished, so the evidence shows the defect
    n, _ = saved(case["id"])
    assert numbers <= failed(case["id"], n, broken[name])


def test_a_difference_starts_the_observer_only_run_and_stays_a_failure(folder, monkeypatch):
    original = checks.judge

    def differing(case, n, r):
        last(r, "returned")["response"]["value"] = "other"
        return original(case, n, r)

    monkeypatch.setattr(checks, "judge", differing)
    found = checks.run_case(CASES["T19-A"], folder / "diagnosis")
    assert found["status"] == "FAIL"
    # The answer itself and the full list of steps. The observer alone is not the cause.
    rows = [(row["id"], row["status"]) for row in found["observer_only"]]
    assert rows == [("T19-A-09", "PASS"), ("T19-A-16", "PASS")]


@pytest.mark.parametrize("case", [*MANDATORY, *ADDITIONAL], ids=lambda case: case["id"])
def test_ignored_parts_are_incidental_only(saved, case):
    """Both arms have the same marked places, all of them listed, and one REPL folder each."""
    n, r = saved(case["id"])
    places = n.normaliser.places
    assert places == r.normaliser.places and set(places) <= set(checks.NORMALISED)
    assert places["*.ns"] == len(n.rows) and places["block_start.code"] == 1
    assert len(n.normaliser.folders) == len(r.normaliser.folders) == 1


# Errors


def test_an_interrupt_during_the_assessment_is_not_swallowed(folder, mandatory):
    """The native loop handles it in its own way, as for any interrupt."""
    place = folder / "interrupt"
    arm = Arm.load("R", place, launch("R", "interrupt", place))
    assert arm.stop["type"] == "rlm.utils.exceptions.CancellationError"
    assert arm.outcome["left_by_the_arm"] == arm.outcome["left_by_the_probe"] == []
    assert arm.outcome["hold_consumed"] is False


def test_without_an_observer_the_error_is_visible_and_the_run_unchanged(folder, saved):
    place = folder / "no-observer"
    arm = Arm.load("R", place, launch("R", "no-observer", place))
    n, _ = saved("T19-A")
    for number in COMPARED:
        if checks.not_run(CASES["T19-A"], number) is None:
            assert checks.compared(number, CASES["T19-A"], n, arm).status is checks.PASS
    (first, second) = arm.outcome["rootcheck_failures"]
    assert first == second and first.startswith("WatchError")


# The wrapper itself


def test_the_wrapper_knows_no_case():
    """No case id, title, model, question, scripted code or longer answer is in its source."""
    source = Path(mock_hold.__file__).read_text(encoding="utf-8")
    # Single names of REPL variables are left out: they are ordinary words, such as "notes".
    texts = {*MODELS.values(), CONTEXT}
    for case in [*MANDATORY, *ADDITIONAL, *GUARDS]:
        texts |= {case["id"], case["title"], case["query"]}
        texts |= {line for reply in case["replies"] for line in reply["content"].splitlines()}
        texts.add(case["response"] or "")
    words = set(re.findall(r"[\w-]+", source))
    found = {t for t in texts if (t in words if len(t) < 12 else t in source)}
    assert found == set()


# Isolation


UNRELATED = "ROOTCHECK_TEST_UNRELATED"  # a name that only this test uses


@pytest.fixture(scope="module")
def controls(folder):
    place = folder / "controls"
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(UNRELATED, "harmless")
        return Arm.load("controls", place, launch("controls", "none", place)).outcome


def test_only_loopback_and_the_own_files_are_allowed(controls):
    allowed = {name for name, found in controls["controls"].items() if found == "allowed"}
    assert allowed == {
        "connect loopback",
        "bind loopback",
        "read the source",
        "read the tokenizer",
        "write in the run",
    }
    assert len(controls["controls"]) == 28


def test_no_provider_client_can_be_constructed(controls):
    assert set(controls["providers"].values()) == {"refused"} and len(controls["providers"]) == 7


def test_the_child_gets_no_other_variable(controls):
    """An unrelated variable of the parent stays there."""
    assert UNRELATED not in controls["environment"]
    assert set(controls["environment"]) <= checks.CHILD_VARIABLES


def test_a_stuck_process_is_ended_and_cleaned_up(folder):
    place = folder / "hang"
    assert launch("hang", "none", place, seconds=3) == "safety timeout"
    assert not (place / "tmp").exists()  # impossible while the process still holds its file
    assert Arm.load("hang", place, "safety timeout").problem()[0] is checks.FAIL


def test_loading_the_wrapper_loads_no_native_or_provider_module(work_dir, monkeypatch):
    monkeypatch.setenv(UNRELATED, "harmless")
    code = (
        "import os, sys; sys.path.insert(0, sys.argv[1]); "
        "import experiments.focused_benchmark.rootcheck.mock_hold; "
        "names = {name.partition('.')[0] for name in sys.modules}; "
        "print(sorted(names & {'rlm', 'dotenv', 'openai', 'anthropic', 'google', 'portkey_ai'})); "
        "print(sorted(os.environ))"
    )
    command = [sys.executable, "-I", "-B", "-c", code, str(checks.BENCHMARK_DIR.parents[1])]
    done = subprocess.run(
        command,
        env=checks.child_environment(work_dir),
        cwd=work_dir,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    loaded, variables = map(ast.literal_eval, done.stdout.splitlines())
    assert loaded == [] and set(variables) <= checks.CHILD_VARIABLES
    assert not {"rlm", "dotenv"} & set(sys.modules)  # nor does this test process hold them
