"""One hold in the scripted native loop (Step 11, P0 §10 T20a and T20b, v3.3 §4.1, §6.8 and §8.2).
The controls run and are saved first, then the mandatory cases. `hold_gates` keeps the order:
nothing else runs if one of them does not pass.
"""

import json
import re
from pathlib import Path

import hold_checks as checks
import hold_gates as gates
import pytest
from hold_cases import (
    ADDITIONAL,
    ANSWER_A,
    CASES,
    CONTEXT,
    CONTROL,
    HELD_TURN,
    LAST_TURN,
    MODELS,
    QUERY,
    REGRESSION_ADDITIONAL,
    REGRESSION_MANDATORY,
    T20,
)
from hold_checks import ASSERTIONS, HELD, PHASE_0, Judged, applicable, judge
from native_checks import PASS, not_run
from native_checks import applicable as applicable_in_step10

from experiments.focused_benchmark.rootcheck import mock_intervention


@pytest.fixture(scope="module")
def folder():
    return checks.new_run("control, T20a and T20b, then the cases of Step 10, then Y1 to Y13")


@pytest.fixture(scope="module")
def controls(folder):
    """The passive control: the shared prefix, natively and with passive RootCheck."""
    return gates.scored_controls(folder)


def control_facts(arms):
    return {
        mode: {
            "problem": arm.problem(),
            "stop": arm.stop["stop"],
            "returned": [checks.without_types(row["response"]) for row in arm.of("returned")],
            "unused replies": arm.outcome["unused_replies"],
            "requests": len(arm.of("request")),
            "hold used": arm.outcome.get("hold_consumed", False),
        }
        for (mode, _), arm in arms.items()
    }


@pytest.fixture(scope="module")
def mandatory(folder, controls):
    return gates.scored_t20(folder, controls)


@pytest.fixture(scope="module")
def t19(folder, mandatory):
    return gates.scored_t19(folder)


@pytest.fixture(scope="module")
def step10_others(folder, t19):
    return gates.scored_step10_others(folder)


@pytest.fixture(scope="module")
def additional(folder, step10_others, controls):
    return gates.scored_additional(folder, controls)


def ids(cases):
    return [f"{case['id']}-{number:02d}" for case in cases for number in applicable(case)]


def step10_ids(cases):
    """The assertions of Step 10, then the two that this round adds to them."""
    return [
        f"H-{c['id']}-{number:02d}"
        for c in cases
        for number in (*applicable_in_step10(c), *checks.BESIDE_STEP10)
    ]


def passes(results, assertion):
    found = results[assertion]
    assert found["status"] == "PASS", json.dumps(found, indent=1, ensure_ascii=False)[:4000]


# The cases, one test for each assertion


@pytest.mark.parametrize("mode", ["N", "R"])
def test_the_passive_control_returns_the_first_answer(controls, mode):
    assert control_facts(controls)[mode] == {
        "problem": None,
        "stop": "explicit answer",
        "returned": [ANSWER_A],
        "unused replies": 0,
        "requests": HELD_TURN,
        "hold used": False,
    }
    expected = gates.expected_control(CONTROL, mode)
    assert gates.control_record(controls[mode, CONTROL["id"]]) == expected


@pytest.mark.parametrize("assertion", ids(T20))
def test_mandatory(mandatory, assertion):
    passes(mandatory, assertion)


@pytest.mark.parametrize("assertion", step10_ids(REGRESSION_MANDATORY))
def test_t19_with_the_hold_enabled(t19, assertion):
    passes(t19, assertion)


@pytest.mark.parametrize("assertion", step10_ids(REGRESSION_ADDITIONAL))
def test_other_step10_cases_with_the_hold_enabled(step10_others, assertion):
    passes(step10_others, assertion)


@pytest.mark.parametrize("assertion", ids(ADDITIONAL))
def test_additional(additional, assertion):
    passes(additional, assertion)


@pytest.mark.parametrize("name", ["t20", "t19-hold-enabled", "x-hold-enabled", "additional"])
def test_every_case_passes_as_a_whole(folder, additional, name):
    cases = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))["cases"]
    assert [case["status"] for case in cases] == ["PASS"] * len(cases)
    assert [case["required_but_not_run"] for case in cases] == [[]] * len(cases)


def test_what_did_not_run_is_listed_with_its_reason(mandatory, t19, step10_others, additional):
    found = mandatory | t19 | step10_others | additional
    missing = {name for name, item in found.items() if item["status"] == "NOT RUN"}
    regressions = [*REGRESSION_MANDATORY, *REGRESSION_ADDITIONAL]
    assert missing == set(found) - set(ids([*T20, *ADDITIONAL]) + step10_ids(regressions))
    assert all(found[name]["note"] and not found[name]["applicable"] for name in missing)


def test_every_required_part_of_phase_0_has_assertions_that_apply():
    """P0 §10 for T20a and T20b. The original map was made before the first scored run, after
    earlier design executions. The correction round added 22 and 44 to the case without an audit.
    """
    for case in T20:
        for part, numbers in PHASE_0[case["id"]].items():
            assert numbers and set(numbers) <= set(applicable(case)), (part, case["id"])


# The assertions notice a difference


@pytest.fixture(scope="module")
def saved(folder, additional):
    """The evidence of a case, read again from its files for each change."""

    def load(case_id):
        def arm(mode, name):
            return checks.load(mode, folder / name / mode)

        native = case_id if case_id == LAST_TURN["id"] else CONTROL["id"]
        controls = arm("N", native), arm("R", CONTROL["id"])
        return Judged(CASES[case_id], arm("H", case_id), *controls)

    return load


def last(j, *kinds, **values):
    return j.h.of(*kinds, **values)[-1]


def put(row, *path):
    """Set one nested value. The last item of the path is the new value."""
    *way, name, value = path
    for step in way:
        row = row[step]
    row[name] = value


def after(j):
    return j.h.turn_rows("cp5_after")[HELD]


def before(j):
    return j.h.turn_rows("cp5_before")[HELD]


def decision(j, turn=HELD_TURN):
    return j.h.records[turn]["assessment"]


def outcome(j):
    return j.h.holds["hold-outcome"]


def risk(j):
    return outcome(j)["follow_up"]["risks"][0]


def evidence(j, name="hold-prepared"):
    return j.h.holds[name]["evidence"]


NONE = {"type": "NoneType", "value": None}
# For each assertion: a case, and one small change to its saved evidence.
CHANGES = {
    1: ("T20a", lambda j: j.h.of("request")[1]["prompt"][-1].update(content="other")),
    2: ("T20a", lambda j: j.h.root_blocks[0].update(stdout="other")),
    3: ("T20a", lambda j: before(j)["state"].pop("kept")),
    4: ("T20a", lambda j: j.h.of("limit_check")[0].update(consecutive_errors=1)),
    5: ("T20a", lambda j: put(decision(j), "proposed_action", "message_tokens", 1)),
    6: ("T20a", lambda j: put(decision(j, 2), "proposed_action", "action", "HOLD")),
    7: ("T20a", lambda j: checks.held_events(j, "candidate_capture")[1].update(content="x")),
    8: ("T20a", lambda j: evidence(j)["blocks"].reverse()),
    9: ("T20a", lambda j: put(after(j), "answers", 1, {"type": "str", "value": "x"})),
    10: ("T20a", lambda j: j.h.held_choice.pop("selected")),
    11: ("T20a", lambda j: j.h.rows.insert(0, {"kind": "returned", "n": 0})),
    12: ("T20a", lambda j: evidence(j, "hold-applied").update(remaining_turns=2)),
    13: ("T20a", lambda j: j.next_request["prompt"].append({"role": "user", "content": j.message})),
    14: ("T20a", lambda j: j.next_request["prompt"][0].update(content="other")),
    15: (
        "T20a",
        lambda j: last(j, "request", role="helper").update(prompt=j.message),
    ),
    16: ("T20a", lambda j: evidence(j).update(message=j.message + " ")),
    17: ("T20a", lambda j: after(j)["state"].pop("answer")),
    18: (
        "T20a",
        lambda j: j.h.after_hold("before_block", depth=0)[0]["state"].pop("lines"),
    ),
    19: ("T20a", lambda j: put(decision(j, 5), "proposed_action", "reasons", ["CHECK_COVERED"])),
    20: ("T20a", lambda j: last(j, "returned").update(response=NONE)),
    21: ("T20a", lambda j: j.h.rows.append(last(j, "limit_check"))),
    22: ("T20a", lambda j: j.h.rows.remove(last(j, "request"))),
    23: ("T20a", lambda j: j.case.update(replies=j.case["replies"][1:])),
    24: ("T20a", lambda j: last(j, "returned").update(kind="other")),
    25: (
        "T20a",
        lambda j: put(last(j, "returned"), "trajectory", "iterations", HELD, "final_answer", "x"),
    ),
    26: ("T20a", lambda j: put(j.h.outcome, "decision_at_the_end", "fields", "x")),
    27: ("T20a", lambda j: outcome(j)["follow_up"].update(delivery_count=2)),
    28: ("T20a", lambda j: outcome(j)["follow_up"].update(answer_changed=True)),
    29: ("T20a", lambda j: put(risk(j), "coverage", "population", 305)),
    30: ("T20a", lambda j: risk(j)["sample"]["positions"].reverse()),
    31: ("T20a", lambda j: put(risk(j), "version", "revision", 9)),
    32: ("T20a", lambda j: risk(j).update(completion="NO")),
    33: ("T20b", lambda j: put(risk(j), "coverage", "state", "INDETERMINATE")),
    34: ("T20a", lambda j: risk(j)["matched"].pop()),
    35: ("T20b", lambda j: last(j, "repl_end")["state"].update(audit_result=NONE)),
    36: (
        "T20a",
        lambda j: last(j, "request", role="helper").update(
            prompt=last(j, "request", role="helper")["prompt"] + " (place)"
        ),
    ),
    37: ("T20a", lambda j: put(j.h.turn_rows("cp5_after")[4], "answers", 0, "x")),
    38: ("T20a", lambda j: put(j.h.outcome, "observer_events", "in_memory", 0, "x")),
    39: ("T20a", lambda j: outcome(j)["mismatches"][0].update(authorised=False)),
    40: ("T20a", lambda j: j.h.outcome["left_by_the_arm"].append("rlm.core.rlm.format_iteration")),
    41: ("T20a", lambda j: j.h.outcome["client_classes"].append("OpenAIClient")),
    42: ("T20a", lambda j: j.h.outcome["refusals"].append("socket.connect")),
    43: ("Y2", lambda j: j.h.outcome["rootcheck_failures"].clear()),
    44: ("T20a", lambda j: j.h.of("block_start")[-1].update(code="pass")),
    45: ("T20a", lambda j: last(j, "repl_end")["state"].pop("marked")),
    46: ("T20a", lambda j: put(decision(j, 5), "proposed_action", "action", "HOLD")),
    47: ("T20a", lambda j: put(decision(j), "derived_assessment", "rows", 0, "risk_id", "x")),
    48: ("T20a", lambda j: j.h.held_choice.update(selected="x")),
    49: ("T20a", lambda j: last(j, "repl_end")["state"].pop("answer")),
    51: ("Y1", lambda j: last(j, "returned").update(response=NONE)),
    52: ("Y1", lambda j: j.h.holds["hold-not-applied"].update(reason="ROLLED_BACK")),
    53: ("Y1", lambda j: j.h.holds["hold-not-applied"].update(native_iteration=4)),
    54: ("Y2", lambda j: j.next_request["prompt"].append({"content": j.message})),
    55: ("Y4", lambda j: outcome(j)["follow_up"].update(answer_changed=False)),
    56: ("Y6", lambda j: last(j, "raised").update(text="other")),
    57: ("Y7", lambda j: j.h.outcome["watched_turns"].append(1)),
    58: ("Y8", lambda j: outcome(j)["follow_up"].update(proposal_id="proposal:5")),
    59: ("Y9", lambda j: outcome(j).pop("follow_up_error")),
    60: ("Y10", lambda j: after(j)["answers"].reverse()),
    61: ("Y11", lambda j: j.h.outcome.update(hold_consumed=True)),
    62: ("T20a", lambda j: j.h.rows.append({**last(j, "reassess_call"), "number": 2})),
    63: ("T20a", lambda j: put(copied(j)["blocks"][0], "result", "stderr", "value", "x")),
    64: ("Y12b", lambda j: put(j.h.outcome, "raised_from", "context", None)),
    65: ("Y13a", lambda j: last(j, "returned").update(response=NONE)),
}
# Where the first difference has to be, so that a FAIL for another reason does not count. The
# places of 1 to 61 are known from the earlier runs (17 was a broken check until this round).
PLACES = {
    1: [".N"],
    2: [".N"],
    3: [".N"],
    4: [".N"],
    5: [".report"],
    6: [".turns with HOLD"],
    7: [".captured[1]"],
    8: [".blocks[0].block_id"],
    9: [".after[1]"],
    10: [".observer"],
    11: [".ended before it"],
    12: [".remaining"],
    13: [".occurrences"],
    14: [".whole request"],
    15: [".helpers and children[0]"],
    16: [".prepared text"],
    17: [".every variable", ".answer"],
    18: [".every variable"],
    19: [".action[1][0]"],
    20: [".returned[0]"],
    21: [".once per turn"],
    22: [".Number and order of helper and child requests"],
    23: [".Native usage.scripted/root[0]"],
    24: [".Stop reason or native error"],
    25: [".answers[3]"],
    26: [".whole decision"],
    27: [".RootCheck read[1]"],
    28: [".answer_changed"],
    29: [".after the hold"],
    30: [".followed[0]"],
    31: [".risks[0][1].revision"],
    32: [": 'YES' against 'NO'"],
    33: [".after"],
    34: [".matched"],
    35: [".audit names"],
    36: [".numbered texts[9]"],
    37: [".turns with changed answers"],
    38: [".changed later"],
    39: [".readings[0][1]"],
    40: ["[0]"],
    41: [": 1 items against 2"],
    42: [".refusals"],
    43: [": 1 items against 0"],
    44: ["[8]"],
    45: [".marked"],
    46: [".5[0]"],
    47: [".4"],
    48: [".scripted-T20:e00040"],
    49: [".REPL state after every block and at the end[1].answer"],
    51: [".Selected final answer[0]"],
    52: [".reason"],
    53: ["[0][1]"],
    54: [".message in any request"],
    55: [".answer_changed"],
    56: [".raised[1]"],
    57: [".assessed turns"],
    58: [".new proposal"],
    59: [".error"],
    60: [".native scan[0]"],
    61: [".hold used"],
    62: [".calls: 1 items against 2"],
    63: [".contents.3", ".blocks[0].result.stderr"],
    64: [".raised from.context"],
    65: [".native outcome[0]"],
}


def copied(j, moment="after"):
    return j.h.turn_copies(HELD)[moment]


def test_every_assertion_has_a_change():
    assert set(CHANGES) == set(ASSERTIONS) == set(PLACES)


# The contents of a turn that only assertion 63 reads: one change for each part of it
CONTENTS = {
    "response": (lambda c: put(c, "response", "value", "x"), ".response"),
    "code": (lambda c: put(c["blocks"][1], "code", "value", "x"), ".blocks[1].code"),
    "stdout": (lambda c: put(c["blocks"][1], "result", "stdout", "value", "x"), ".result.stdout"),
    "execution time": (
        lambda c: put(c["blocks"][0], "result", "execution_time", "value", "9.0"),
        ".result.execution_time",
    ),
    "type": (lambda c: put(c["blocks"][0], "result", "stdout", "type", "bytes"), ".stdout.type"),
    "helper call": (
        lambda c: c["blocks"][0]["result"]["rlm_calls"]["items"].append("x"),
        ".result.rlm_calls",
    ),
    "block locals": (lambda c: c["blocks"][0]["result"]["locals"]["pairs"].pop(), ".locals"),
    "REPL state": (lambda c: c["repl"]["pairs"].pop(), ".repl"),
    "order of blocks": (lambda c: c["blocks"].reverse(), ".blocks[0]"),
    "number of blocks": (lambda c: c["blocks"].pop(), ".blocks"),
}


@pytest.mark.parametrize("part", list(CONTENTS))
def test_each_part_of_the_held_turn_is_compared(saved, part):
    change, place = CONTENTS[part]
    j = saved("T20a")
    change(copied(j))
    (found,) = judge(j, [63])
    assert checks.undetected(found, f".contents.{HELD}", place) is None


def test_the_returned_log_is_compared_with_the_copy_before_the_adapter(saved):
    j = saved("T20a")
    log = last(j, "returned")["trajectory"]["iterations"][HELD]["code_blocks"]
    log[1]["result"]["stdout"] = "x"
    (found,) = judge(j, [63])
    assert checks.undetected(found, f".native log.{HELD}", ".blocks[1].stdout") is None


def test_the_copies_of_a_turn_stay_out_of_the_comparison_of_two_runs(saved):
    """Their raw times differ between two processes. No row that two arms share holds them."""
    j = saved("T20a")
    assert j.h.copies and all("moment" not in row for row in j.h.rows)
    for copy in j.h.copies:
        for block in copy["blocks"]:
            block["result"]["execution_time"]["value"] = "9.0"
    assert [item.status for item in judge(j, [1, 2, 3, 4])] == [PASS] * 4


@pytest.mark.parametrize("name", ["T20b", "Y6", "Y8", "Y9", "Y1", "Y10", "Y13a"])
def test_one_more_call_of_the_reassessment_is_noticed(saved, name):
    """The result of the added call is seen by nobody else. Without a hold even one is wrong."""
    call = {"kind": "reassess_call", "number": 1, "n": 1, "held_decision": True, "decision": "x"}
    call |= {"events": [], "hold": {}, "patches_left": []}
    j = saved(name)
    j.h.rows.append(call)
    (found,) = judge(j, [62])
    count = checks.reassessments_wanted(j.case)
    assert checks.undetected(found, f".calls: {count} items against {count + 1}") is None


@pytest.mark.parametrize("number", list(CHANGES))
def test_a_changed_value_is_noticed(saved, mandatory, number):
    case_id, change = CHANGES[number]
    j = saved(case_id)
    j.case = dict(j.case)
    assert number in applicable(j.case)
    if number != 47:  # the replay takes seconds, and its PASS is a test of its own
        assert [item.status for item in judge(j, [number])] == [PASS]
    else:
        assert mandatory["T20a-47"]["status"] == "PASS"
    j = saved(case_id)
    j.case = dict(j.case)
    change(j)
    (found,) = judge(j, [number])
    assert found.status is checks.FAIL
    assert checks.undetected(found, *PLACES[number]) is None


# The adapter knows no case


def test_the_adapter_knows_no_case():
    """No case id, title, model, question, scripted code or longer answer is in its source."""
    source = Path(mock_intervention.__file__).read_text(encoding="utf-8")
    texts = {*MODELS.values(), *CONTEXT.splitlines(), QUERY}
    for case in [*T20, CONTROL, *ADDITIONAL]:
        texts |= {case["id"], case["title"], case["response"] or ""}
        texts |= {line for reply in case["replies"] for line in reply["content"].splitlines()}
    words = set(re.findall(r"[\w-]+", source))
    found = {t for t in texts if (t in words if len(t) < 12 else t in source)}
    assert found - {""} == set()


def test_step10_leaves_the_same_assertions_out():
    """The hold-enabled runs use the applicability of Step 10 without any change."""
    for case in [*REGRESSION_MANDATORY, *REGRESSION_ADDITIONAL]:
        left_out = {n for n in checks.COMPARED if not_run(case, n)}
        assert not left_out & set(applicable_in_step10(case))
