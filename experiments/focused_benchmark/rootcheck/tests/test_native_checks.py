"""The comparison and the case status of native_checks, on made-up evidence (Step 10, v3.3 §8.2).
No process is started. The rows have the form that the probe of native_child writes.
"""

import copy
import threading

import native_checks as checks
import pytest
from native_cases import T19_A
from native_checks import BLOCKED, COMPARED, FAIL, NOT_RUN, PASS, Arm, Result

NAMES = ("ns", "timestamp", "execution_time", "iteration_time", "observer_context")
FOLDERS = {
    mode: rf"C:\made\up\{mode}\tmp\repl_env_{digit * 8}-1111-4111-8111-{digit * 12}_ab{digit}"
    for mode, digit in (("N", "1"), ("R", "2"))
}
OTHER_FOLDER = FOLDERS["N"].replace("ab1", "ab9")


def text(value):
    return {"type": "str", "value": value}


def loader(mode):
    """The code with which LocalREPL loads a text context."""
    path = rf"{FOLDERS[mode]}\context_0.txt"
    return f"with open(r'{path}', 'r') as f:\n    context_0 = f.read()"


def handle(mode):
    """How the native log shows the file of that code, which stays in the variable `f`."""
    path = rf"{FOLDERS[mode]}\context_0.txt"
    return f"<_io.TextIOWrapper name={path!r} mode='r' encoding='cp1252'>"


def made_up(mode):
    """One turn as the probe notes it. The two arms differ in incidental parts only."""
    late = 1 if mode == "R" else 0
    state = {"names": {"type": "list", "items": [text("ash")]}, "f": {"type": "T", "opaque": True}}
    prompt = [{"role": "user", "content": "Say something."}]
    ids = ["made-up:e00004", None, None] if late else [None, None, None]
    result = {
        "stdout": "",
        "stderr": "",
        "locals": {"names": ["ash"], "f": handle(mode)},
        "execution_time": 0.25 + late,
        "rlm_calls": [],
        "final_answer": "ash",
    }
    iteration = {
        "type": "iteration",
        "iteration": 1,
        "timestamp": f"2026-12-29T10:00:0{late}.000001",
        "prompt": prompt,
        "response": "Next.",
        "code_blocks": [{"code": "names = ['ash']", "result": result}],
        "final_answer": "ash",
        "iteration_time": 0.5 + late,
    }
    found = {"stdout": "", "stderr": "", "final_answer": None, "state": copy.deepcopy(state)}
    rows = [
        {"kind": "completion_start", "depth": 0},
        {"kind": "block_start", "depth": 0, "code": loader(mode)},
        {"kind": "block_end", "depth": 0, **copy.deepcopy(found)},
        {"kind": "environment_ready", "depth": 0},
        {
            "kind": "request",
            "number": 1,
            "role": "root",
            "model": "scripted/root",
            "prompt": copy.deepcopy(prompt),
            "sampling_args": {"seed": 1},
            "observer_context": ids,
        },
        {"kind": "reply", "number": 1, "content": "Next.", "usage": {"cost": "0.25"}},
        {"kind": "helper_reply", "helper": "_llm_query", "result": text("oak")},
        {"kind": "block_start", "depth": 0, "code": "names = ['ash']"},
        {"kind": "block_end", "depth": 0, **found, "final_answer": "ash"},
        {"kind": "turn_end", "depth": 0, "blocks": 1},
        {"kind": "repl_end", "depth": 0, "state": state},
        {
            "kind": "returned",
            "response": text("ash"),
            "native_usage": {"model_usage_summaries": {}},
            "trajectory": {"run_metadata": {"backend": "made up"}, "iterations": [iteration]},
        },
    ]
    rows = [{"n": n, "ns": 1000 * n + late, **row} for n, row in enumerate(rows, 1)]
    return Arm(mode, rows, {"mode": mode})


def differences(n, r):
    """Numbers of the comparisons in which the two arms differ."""
    found = {number: checks.compared(number, T19_A, n, r) for number in COMPARED}
    return {number for number, result in found.items() if result.note == "N and R differ"}


def row(arm, kind, place=-1):
    return arm.of(kind)[place]


def in_log(arm):
    """The block result inside the native trajectory."""
    return row(arm, "returned")["trajectory"]["iterations"][0]["code_blocks"][0]["result"]


# F3: what is incidental stays ignored


def test_clocks_durations_ids_and_the_folder_of_the_repl_are_ignored():
    n, r = made_up("N"), made_up("R")
    assert n.rows != r.rows
    assert differences(n, r) == set()


@pytest.mark.parametrize(
    "change",
    [
        lambda r: row(r, "request").update(ns=5),
        lambda r: row(r, "returned")["trajectory"]["iterations"][0].update(
            timestamp="2027-01-01T00:00:00"
        ),
        lambda r: row(r, "returned")["trajectory"]["iterations"][0].update(iteration_time=9.5),
        lambda r: in_log(r).update(execution_time=9.5),
        lambda r: row(r, "request").update(observer_context=["other:e00009", "other:e00010", 0]),
    ],
    ids=NAMES[:2] + ("iteration_time", "execution_time", "observer_context"),
)
def test_a_genuine_diagnostic_difference_is_ignored(change):
    n, r = made_up("N"), made_up("R")
    change(r)
    assert differences(n, r) == set()


# F3: what has a meaning is noticed, also under a diagnostic name or in the form of one

ADDRESS = "<object at 0x{}>"


def both(change):
    """Give both arms a value of the same form, which differs in its content."""

    def apply(n, r):
        change(n, OTHER_FOLDER, ADDRESS.format("0" * 8), 1)
        change(r, OTHER_FOLDER.replace("ab9", "ab8"), ADDRESS.format("1" * 8), 2)

    return apply


def in_state(name):
    return both(lambda a, _, __, v: row(a, "block_end")["state"].update({name: text(str(v))}))


def in_locals(name):
    return both(lambda a, _, __, v: in_log(a)["locals"].update({name: v}))


NOTICED = {
    **{f"a variable named {name}": (in_state(name), {10, 16}) for name in NAMES},
    **{f"a logged variable named {name}": (in_locals(name), {15, 16}) for name in NAMES},
    "nested application data in the log": (
        both(lambda a, _, __, v: in_log(a)["locals"].update(log=[{"at": {"timestamp": v}}])),
        {15, 16},
    ),
    "a field of a prompt message": (
        both(lambda a, _, __, v: row(a, "request")["prompt"][0].update(timestamp=v)),
        {3, 16},
    ),
    "a path in a prompt": (
        both(lambda a, path, _, __: row(a, "request")["prompt"][0].update(content=path)),
        {3, 16},
    ),
    "an address in a prompt": (
        both(lambda a, _, address, __: row(a, "request")["prompt"][0].update(content=address)),
        {3, 16},
    ),
    "a path in a reply": (
        both(lambda a, path, _, __: row(a, "reply").update(content=path)),
        {16},
    ),
    "an address in a reply": (
        both(lambda a, _, address, __: row(a, "reply").update(content=address)),
        {16},
    ),
    "an address in a helper reply": (
        both(lambda a, _, address, __: row(a, "helper_reply").update(result=text(address))),
        {5, 16},
    ),
    "an answer like a temporary path": (
        both(lambda a, path, _, __: row(a, "returned").update(response=text(path))),
        {9, 16},
    ),
    "an answer like an address": (
        both(lambda a, _, address, __: row(a, "returned").update(response=text(address))),
        {9, 16},
    ),
    "a path in executed code": (
        both(lambda a, path, _, __: row(a, "block_start").update(code=f"open(r'{path}')")),
        {6, 16},
    ),
    "an address in the output": (
        both(lambda a, _, address, __: row(a, "block_end").update(stdout=address)),
        {7, 16},
    ),
    "a path in a REPL variable": (
        both(lambda a, path, _, __: row(a, "block_end")["state"].update(names=text(path))),
        {10, 16},
    ),
    "a reused variable f": (
        both(lambda a, path, _, __: in_log(a)["locals"].update(f=path)),
        {15, 16},
    ),
    # Diagnostic places that do not hold what belongs there
    "a loader that opens another file": (
        both(lambda a, _, __, v: row(a, "block_start", 0).update(code=f"open('{v}.txt')")),
        {6, 15, 16},  # no folder is known then, so `f` in the log is compared as it is
    ),
    "a duration that only one arm has": (
        lambda n, r: in_log(r).pop("execution_time"),
        {15, 16},
    ),
    "ids of another form": (
        lambda n, r: row(r, "request").update(observer_context=["feedback", None, None]),
        {16},
    ),
}


@pytest.mark.parametrize("name", list(NOTICED))
def test_a_meaningful_difference_is_noticed(name):
    change, numbers = NOTICED[name]
    n, r = made_up("N"), made_up("R")
    change(n, r)
    assert differences(n, r) == numbers


@pytest.mark.parametrize("kind", ["prompt", "reply", "nested"])
def test_a_plain_difference_in_content_is_noticed(kind):
    n, r = made_up("N"), made_up("R")
    if kind == "prompt":
        row(r, "request")["prompt"][0]["content"] = "Say nothing."
    elif kind == "reply":
        row(r, "reply")["content"] = "Later."
    else:
        row(r, "block_end")["state"]["names"]["items"][0]["value"] = "elm"
    assert differences(n, r) == {"prompt": {3, 16}, "reply": {16}, "nested": {10, 16}}[kind]


# F4: the status of a whole case

APPLICABLE = [1, 2, 3]  # the made-up case defines these. 4 does not apply to it
STATUSES = {
    "all pass": ([PASS, PASS, PASS], PASS),
    "blocked without a failure": ([BLOCKED, BLOCKED, BLOCKED], BLOCKED),
    "pass and blocked": ([PASS, BLOCKED, PASS], BLOCKED),
    "failed and blocked": ([PASS, BLOCKED, FAIL], FAIL),
    "failed": ([PASS, PASS, FAIL], FAIL),
    "nothing executed": ([NOT_RUN, NOT_RUN, NOT_RUN], NOT_RUN),
    # Not a PASS. It is reported as BLOCKED, with the ids that did not run.
    "a required one not executed": ([PASS, PASS, NOT_RUN], BLOCKED),
    "a required one missing": ([PASS, PASS], BLOCKED),
    "a required one not executed after a failure": ([PASS, FAIL, NOT_RUN], FAIL),
}


@pytest.mark.parametrize("inapplicable", [False, True], ids=["", "with an inapplicable one"])
@pytest.mark.parametrize("name", list(STATUSES))
def test_status_of_a_case(name, inapplicable, work_dir, monkeypatch):
    statuses, expected = STATUSES[name]
    results = [Result(f"T19-A-{n:02d}", "made up", s) for n, s in enumerate(statuses, 1)]
    if inapplicable:
        results.append(Result("T19-A-04", "made up", NOT_RUN, "The case does not reach it."))
    monkeypatch.setattr(checks, "launch", lambda *args: None)
    monkeypatch.setattr(checks, "applicable", lambda case: APPLICABLE)
    monkeypatch.setattr(checks, "judge", lambda case, n, r: results)
    # A failure below 17 would start the observer-only run, which has no evidence here.
    monkeypatch.setattr(checks, "compared", lambda *args: results[0])
    found = checks.run_case(T19_A, work_dir)
    assert found["status"] == expected
    assert [item["status"] for item in found["assertions"]] == [str(i.status) for i in results]


# The temporary folder of an ended process


def held_file(folder):
    folder.mkdir()
    return (folder / "held").open("x", encoding="utf-8")


def test_a_file_released_a_moment_later_is_removed(work_dir):
    file = held_file(work_dir / "tmp")
    timer = threading.Timer(0.3, file.close)
    timer.start()
    checks.remove(work_dir / "tmp")
    timer.join()
    assert not (work_dir / "tmp").exists()


def test_a_file_that_stays_in_use_is_an_error(work_dir, monkeypatch):
    monkeypatch.setattr(checks, "REMOVAL_SECONDS", 0.2)
    with held_file(work_dir / "tmp"), pytest.raises(PermissionError):
        checks.remove(work_dir / "tmp")
