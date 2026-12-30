"""The order of the Step 11 runs and what each one has to wait for (correction round, F4).
A control is complete or nothing behind it starts. After a stop no process starts any more, in
whatever order the tests ask for a group.
"""

import json
import platform
import sys
from dataclasses import asdict, dataclass
from importlib import metadata
from pathlib import Path
from typing import Any, NoReturn

import hold_checks as checks
from hold_cases import (
    ADDITIONAL,
    BROKEN,
    CONTROL,
    LAST_TURN,
    PREDICTED,
    REGRESSION_ADDITIONAL,
    REGRESSION_MANDATORY,
    SPARE,
    T20,
)
from hold_checks import HoldArm, Judged, StoppedForReview, applicable, judge, without_types

Arms = dict[tuple[str, str], HoldArm]
WATCHER_FACTS = ("watched_turns", "rootcheck_failures", "hold_consumed", "adapter_sha256")


# The controls


def expected_control(case: dict, mode: str) -> dict[str, Any]:
    """Everything that a control has to show, from its script alone. Both the tests and the gate
    use it, and each arm is held against it by itself."""
    failed = case["stop"] == "native error"
    record = {
        "problem": None,
        "stop": case["stop"],
        "error": list(case["error"]) if failed else None,
        "returned": [] if failed else [case["response"]],
        "requests": len(case["replies"]),
        "unused replies": 0,
        "script problems": [],
        "refusals": [],
        "patches left": [[], []],
        "clients": ["RecordingClient"],
        "RootCheck loaded": mode != "N",
    }
    if mode == "N":
        return record | {"evidence of a watcher": []}  # there is none in this arm
    turns = list(range(1, len(case["captures"]) + 1))
    return record | {
        "hold used": False,
        "watched turns": turns,
        "RootCheck errors": [],
        "decisions": {turn: [name, list(why)] for turn, (name, why) in case["decisions"].items()},
        "last events": ["actual_return", "run_return"],  # the observer, then the runtime
        "reassessments": 0,
    }


def control_record(arm: HoldArm) -> dict[str, Any]:
    """The same facts as the arm really shows them. What it does not hold is `absent`."""
    shown = arm.outcome.get
    stop = arm.stop
    record = {
        "problem": arm.problem(),
        "stop": stop["stop"],
        "error": [stop["type"], stop["text"]] if "type" in stop else None,
        "returned": [without_types(row["response"]) for row in arm.of("returned")],
        "requests": len(arm.of("request")),
        "unused replies": shown("unused_replies", "absent"),
        "script problems": shown("script_problems", "absent"),
        "refusals": shown("refusals", "absent"),
        "patches left": [shown(f"left_by_the_{who}", "absent") for who in ("arm", "probe")],
        "clients": shown("client_classes", "absent"),
        "RootCheck loaded": shown("rootcheck_loaded", "absent"),
    }
    if arm.mode == "N":
        found = [name for name in WATCHER_FACTS if name in arm.outcome]
        return record | {"evidence of a watcher": [*found, *arm.records, *arm.holds]}
    return record | {
        "hold used": shown("hold_consumed", "absent"),
        "watched turns": shown("watched_turns", "absent"),
        "RootCheck errors": shown("rootcheck_failures", "absent"),
        "decisions": checks.actions(arm),
        "last events": [event["kind"] for event in arm.events[-2:]],
        "reassessments": len(arm.of("reassess_call")),
    }


def run_controls(name: str, wanted: list[tuple[str, dict]], folder: Path) -> Arms:
    """Run controls and save them. Anything incomplete or unexpected stops the run here."""
    arms = checks.run_arms([(mode, case["id"]) for mode, case in wanted], folder)
    records, problems = {}, {}
    for mode, case in wanted:
        label = f"{mode} {case['id']}"
        record, expected = control_record(arms[mode, case["id"]]), expected_control(case, mode)
        records[label] = record
        if record != expected:
            problems[label] = {
                fact: [value, record.get(fact, "absent")]
                for fact, value in expected.items()
                if record.get(fact, "absent") != value
            }
    checks.write(folder / f"{name}.json", {"controls": records, "problems": problems})
    if problems:
        checks.stop_for_review(folder, name, problems)
        raise StoppedForReview(f"{name}: {problems}")
    return arms


def require_passed(folder: Path, name: str, required: dict[str, list[str]]) -> None:
    """A saved group is complete: exactly the expected cases, each required check once and PASS."""
    path = folder / f"{name}.json"
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"] if path.exists() else []
    bad: dict[str, Any] = {
        case["case"]: found
        for case in cases
        if (found := checks.shortfalls(case["assertions"], required.get(case["case"], [])))
    }
    if [case["case"] for case in cases] != list(required):
        bad["cases"] = [case["case"] for case in cases]
    if bad:
        refuse(folder, name, bad)


def refuse(folder: Path, name: str, problems: Any) -> NoReturn:
    """Stop a run here. An earlier mark of a stop stays as it is."""
    if not (folder / "STOPPED.json").exists():
        checks.stop_for_review(folder, name, problems)
    raise StoppedForReview(f"{name}: {problems}")


def required_of(cases: list[dict]) -> dict[str, list[str]]:
    return {c["id"]: [f"{c['id']}-{number:02d}" for number in applicable(c)] for c in cases}


def required_beside_step10(cases: list[dict]) -> dict[str, list[str]]:
    return {
        f"H-{c['id']}": [
            f"H-{c['id']}-{number:02d}"
            for number in (*checks.step10.applicable(c), *checks.BESIDE_STEP10)
        ]
        for c in cases
    }


# The scored groups, in their order


def scored_controls(folder: Path) -> Arms:
    """The shared prefix, natively and with passive RootCheck. T20 waits for both."""
    return run_controls("control", [("N", CONTROL), ("R", CONTROL)], folder)


def scored_t20(folder: Path, controls: Arms) -> dict[str, dict]:
    arms = checks.run_arms([("H", case["id"]) for case in T20], folder)
    n, r = controls["N", CONTROL["id"]], controls["R", CONTROL["id"]]
    judged = [Judged(case, arms["H", case["id"]], n, r) for case in T20]
    return checks.save_group("t20", [checks.report(j, judge(j)) for j in judged], folder)


def with_hold_enabled(name: str, cases: list[dict], folder: Path) -> dict[str, dict]:
    """Cases of Step 10. Their native runs are controls, so they come first."""
    native = run_controls(f"{name}-native", [("N", case) for case in cases], folder)
    held = checks.run_arms([("H", case["id"]) for case in cases], folder)
    found = [checks.regression(c, native["N", c["id"]], held["H", c["id"]]) for c in cases]
    return checks.save_group(name, found, folder)


def scored_t19(folder: Path) -> dict[str, dict]:
    require_passed(folder, "t20", required_of(T20))
    return with_hold_enabled("t19-hold-enabled", REGRESSION_MANDATORY, folder)


def scored_step10_others(folder: Path) -> dict[str, dict]:
    require_passed(folder, "t20", required_of(T20))
    require_passed(folder, "t19-hold-enabled", required_beside_step10(REGRESSION_MANDATORY))
    return with_hold_enabled("x-hold-enabled", REGRESSION_ADDITIONAL, folder)


def scored_additional(folder: Path, controls: Arms) -> dict[str, dict]:
    require_passed(folder, "t20", required_of(T20))
    require_passed(folder, "t19-hold-enabled", required_beside_step10(REGRESSION_MANDATORY))
    require_passed(folder, "x-hold-enabled", required_beside_step10(REGRESSION_ADDITIONAL))
    last = run_controls("last-turn-native", [("N", LAST_TURN)], folder)
    arms = checks.run_arms([("H", case["id"]) for case in ADDITIONAL], folder)
    found = []
    for case in ADDITIONAL:
        n = last["N", case["id"]] if case is LAST_TURN else controls["N", CONTROL["id"]]
        j = Judged(case, arms["H", case["id"]], n, controls["R", CONTROL["id"]])
        found.append(checks.report(j, judge(j)))
    return checks.save_group("additional", found, folder)


@dataclass(frozen=True)
class CleanResult:
    """One saved check of the correct adapter, and the run and group that hold it."""

    status: str
    run: str
    group: str
    manifest: str | None


Clean = dict[str, CleanResult]


def clean_results(folder: Path, groups: dict[str, dict[str, list[str]]]) -> Clean:
    """Every check of complete groups by its id. Nothing is collapsed before each group is shown
    to be complete and each id to belong to its case, once."""
    path = folder / "run.json"
    run = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    found: Clean = {}
    for group, required in groups.items():
        require_passed(folder, group, required)
        for case in json.loads((folder / f"{group}.json").read_text(encoding="utf-8"))["cases"]:
            for item in case["assertions"]:
                name = item["id"]
                if name in found or name.rpartition("-")[0] != case["case"]:
                    refuse(folder, group, {case["case"]: f"{name} is not its own or not unique"})
                digest = run.get("manifest_sha256")
                found[name] = CleanResult(item["status"], folder.name, group, digest)
    return found


def scored_results() -> tuple[str, Clean]:
    """The newest complete scored run under the frozen manifest and its checks. The defects wait
    for it, and it is their clean case, so T20 is not run a second time for them. Only the spare
    case is missing in it. That one runs with the defects."""
    _, digest = checks.frozen_manifest()
    for folder in sorted(checks.RUNS.iterdir(), reverse=True):
        run = json.loads((folder / "run.json").read_text(encoding="utf-8"))
        if run["manifest_sha256"] != digest or not (folder / "additional.json").exists():
            continue
        groups = {"t20": required_of(T20), "additional": required_of(ADDITIONAL)}
        return folder.name, clean_results(folder, groups)
    raise StoppedForReview("the scored cases have not passed under the frozen manifest yet")


# The deliberate defects


def in_defect_suite(case: dict) -> list[int]:
    """All but the replay of the decisions (47). It takes seconds and names no defect here. The
    scored cases and the test of their changed inputs still replay."""
    return [number for number in applicable(case) if number != 47]


def judged(arms: Arms, case: dict, name: str) -> Judged:
    native = LAST_TURN["id"] if case["id"] == LAST_TURN["id"] else CONTROL["id"]
    return Judged(case, arms["H", name], arms["N", native], arms["R", CONTROL["id"]])


def defect_controls(folder: Path) -> Arms:
    """The supporting controls first, then the correct adapter with a spare turn. No defect starts
    before both are complete."""
    wanted = [("N", CONTROL), ("R", CONTROL), ("N", LAST_TURN)]
    arms = run_controls("controls", wanted, folder)
    arms |= checks.run_arms([("H", SPARE["id"])], folder)
    j = judged(arms, SPARE, SPARE["id"])
    results = judge(j, in_defect_suite(SPARE))
    required = required_spare()
    case = checks.case_report(SPARE["id"], SPARE["title"], results, required[SPARE["id"]], j.h)
    checks.save_group("spare", [case], folder)
    require_passed(folder, "spare", required)
    return arms


def required_spare() -> dict[str, list[str]]:
    name = SPARE["id"]
    return {name: [f"{name}-{number:02d}" for number in in_defect_suite(SPARE)]}


def clean_references(folder: Path, scored: Clean) -> Clean:
    """The clean side of every named assertion of every defect, complete before a defect starts.

    The spare case is read from the files of this very run, where `defect_controls` has just
    saved it. Every other case comes from the scored run. Both belong to one manifest.
    """
    spare = clean_results(folder, {"spare": required_spare()})
    if twice := sorted(set(spare) & set(scored)):
        refuse(folder, "clean", {"in both runs": twice})
    every, (manifest,) = scored | spare, {found.manifest for found in spare.values()}
    names = {f"{case['id']}-{n:02d}" for case, numbers, _ in BROKEN.values() for n in numbers}
    wanted = {name: every.get(name) for name in sorted(names)}
    bad = {
        name: asdict(found) if found else "absent"
        for name, found in wanted.items()
        if not found or found.status != "PASS" or not manifest or found.manifest != manifest
    }
    if bad:
        refuse(folder, "clean", bad)
    checks.write(folder / "clean.json", {name: asdict(found) for name, found in wanted.items()})
    return wanted


def run_defects(folder: Path, controls: Arms, scored: Clean) -> dict[str, dict[str, Any]]:
    """Every defect in a process of its own, with the reason of each failed assertion."""
    clean = clean_references(folder, scored)
    arms = controls | checks.run_arms([("H", f"broken-{name}") for name in BROKEN], folder)
    found = {}
    for name, (case, numbers, _) in BROKEN.items():
        j = judged(arms, case, f"broken-{name}")
        results = {int(item.id[-2:]): item for item in judge(j, in_defect_suite(case))}
        found[name] = {
            "case": case["id"],
            "must fail": sorted(numbers),
            "adapter_sha256": j.h.outcome.get("adapter_sha256"),
            "problem": j.h.problem(),
            "clean case": {n: clean[f"{case['id']}-{n:02d}"].status for n in numbers},
            "not proven": {
                n: why
                for n in numbers
                if (why := checks.undetected(results[n], *PREDICTED[name][n]))
            },
            "failed": {
                n: [item.reason, item.note[:400]]
                for n, item in results.items()
                if item.status is checks.FAIL
            },
        }
    checks.write(folder / "defects.json", found)
    return found


# The frozen inputs


def environment() -> dict[str, Any]:
    packages = sorted(
        {f"{item.metadata['Name']}=={item.version}" for item in metadata.distributions()}
    )
    return {
        "interpreter": sys.executable,
        "interpreter_sha256": checks.sha256(Path(sys.executable)),
        "python": sys.version,
        "platform": platform.platform(),
        "packages": packages,
    }


def freeze(commands: list[str], changed_inputs: dict[int, Any]) -> tuple[str, str]:
    """Write a new manifest over every covered file. The expectations and the environment are
    saved beside it and are part of it. Earlier manifests stay as they are."""
    number = f"{len(list(checks.MANIFESTS.glob('*.sha256'))) + 1:03d}"
    beside = {
        "expectations": checks.expectations()
        | {
            "defects": {
                name: {
                    "case": case["id"],
                    "must fail": sorted(numbers),
                    "predicted": PREDICTED[name],
                    "changes": changes,
                }
                for name, (case, numbers, changes) in BROKEN.items()
            },
            "changed_inputs": changed_inputs,
        },
        "environment": environment() | {"commands": commands},
    }
    for name, content in beside.items():
        checks.write(checks.MANIFESTS / f"{number}-{name}.json", content)
    repo = checks.BENCHMARK_DIR.parents[1]
    files = [*checks.covered_files(), *(checks.MANIFESTS / f"{number}-{n}.json" for n in beside)]
    text = "".join(f"{checks.sha256(f)}  {f.relative_to(repo).as_posix()}\n" for f in files)
    with (checks.MANIFESTS / f"{number}.sha256").open("xb") as file:
        file.write(text.encode())
    return checks.frozen_manifest()
