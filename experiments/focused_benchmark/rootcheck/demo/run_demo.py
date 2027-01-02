"""Repeatable demonstration of RootCheck on the command line (Step 12, v3.3 §8.2).
It runs the accepted analyser and the accepted scripted intervention again and shows what this
run produced. It adds no rule and decides nothing. No scored result ever reads its output.
"""

import argparse
import hashlib
import io
import json
import subprocess
import sys
import textwrap
import traceback
from contextlib import redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOTCHECK = Path(__file__).resolve().parents[1]
BENCHMARK = ROOTCHECK.parent
REPO = BENCHMARK.parents[1]
PRIVATE = BENCHMARK / ".local" / "rootcheck"
RUNS = PRIVATE / "step12" / "demo"
# The accepted code, tests, settings, tokenizer and drivers. This script is not one of them.
MANIFEST = PRIVATE / "step11" / "manifests" / "003.sha256"
MANIFEST_SHA256 = "b32c4974ac732a6f23dab9795c75433cf1ce6cae67cd2e582ef5622b654f4f0b"

Facts = dict[str, Any]


class Refused(RuntimeError):
    """The demonstration may not start: something is missing or is not the accepted version."""


class Incomplete(RuntimeError):
    """A part started and did not give complete evidence, so no outcome is shown for it."""


@dataclass(frozen=True)
class Part:
    """What is known about a part before it runs. It says nothing about the outcome."""

    title: str
    input: str
    method: str
    question: str
    listed_input: str | None = None  # only for the offline parts


OFFLINE = "Offline analysis, done now. Question D uses simulated resources."
SCRIPTED = (
    "The real native RLM loop, run now in separate processes with prepared replies. "
    "No live model. Question D uses simulated resources."
)
PARTS = {
    "T01": Part(
        "Recorded development case",
        "RECORDED. One earlier run. It is the case that shaped the rules.",
        OFFLINE,
        "Does the answer rest on default labels that nothing in the run checked?",
        "R02-A2",
    ),
    "T04": Part(
        "Constructed contrast",
        "CONSTRUCTED. The run of T01 with one check added. The replies in it are synthetic.",
        OFFLINE,
        "Does RootCheck stay silent when the same labels were checked independently?",
        "T04",
    ),
    "T20a": Part(
        "Scripted native intervention, feedback followed",
        "SCRIPTED. Synthetic notes. The script makes the root do the requested check.",
        SCRIPTED,
        "Can RootCheck hold an answer once, ask for a check and let the run go on?",
    ),
    "T20b": Part(
        "Scripted native intervention, feedback ignored",
        "SCRIPTED. The notes of T20a. The script makes the root submit again without a check.",
        SCRIPTED,
        "Does RootCheck still release the next answer, and does it report that nothing was checked?",
    ),
}

# Plain English for the states of the analyser. The states themselves come from the run.
MEANINGS = {
    "A": {
        "YES": "the answer uses the result, at or above the exposure threshold",
        "NO_PATH": "the answer is shown not to use the result",
        "NO_BELOW_THRESHOLD": "the answer uses the result, below the exposure threshold",
        "INDETERMINATE": "the evidence cannot settle it",
        "NOT_EVALUATED": "not asked",
    },
    "B": {
        "YES": "a default branch in the code assigned a meaningful category to records",
        "NO": "this risk is shown to be absent",
        "INDETERMINATE": "the evidence cannot settle it",
        "NOT_EVALUATED": "not asked, because an earlier question ended the sequence",
    },
    "C": {
        "FAILED": "an independent check disagrees with a label",
        "COVERED": "independent checks matched every affected label",
        "INDETERMINATE": "the evidence cannot settle it",
        "PARTIAL": "some labels were checked and match, the rest are unchecked",
        "INCONCLUSIVE": "a check ran and gave no decisive result",
        "UNCHECKED": "no independent check of these labels is recorded",
        "NOT_EVALUATED": "not asked, because an earlier question ended the sequence",
    },
    "D": {
        "YES": "a check is possible, on simulated resource amounts",
        "NO": "a check is shown not to be possible",
        "INDETERMINATE": "the evidence cannot settle it",
        "NOT_EVALUATED": "not asked, because an earlier question ended the sequence",
    },
}
QUESTIONS = {
    "A": "A  Does it matter?",
    "B": "B  Is there a risk?",
    "C": "C  Was it checked?",
    "D": "D  Can it be checked?",
}
REASONS = {
    "QUALIFYING_RISK": "all four questions meet the hold condition",
    "CHECK_COVERED": "the risk was checked in full. This does not show that the answer is correct",
    "ALREADY_HELD": "the one permitted hold is used, so the answer passes without a new analysis",
}
COMPLETION = {
    "YES": "every requested record was compared",
    "NO": "requested records are known to lack a comparison",
    "UNKNOWN": "the evidence cannot tell",
    "NOT_APPLICABLE": "no sample was requested",
}
ANSWER_CHANGED = {
    True: "another text than the held one",
    False: "same text as the held one",
    None: "not known whether its text changed",
}


# Before anything runs


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_listed_files() -> None:
    """Every file of the frozen manifest, before any of that code is imported."""
    if not (sys.flags.isolated and sys.flags.dont_write_bytecode):
        raise Refused("start Python with -I -B, as shown in README.md")
    if not MANIFEST.is_file():
        raise Refused("manifest 003 is missing. The private local evidence is required")
    if sha256(MANIFEST) != MANIFEST_SHA256:
        raise Refused("manifest 003 is not the accepted one")
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        digest, _, name = line.partition("  ")
        if not (REPO / name).is_file():
            raise Refused(f"a required file is missing: {name}")
        if sha256(REPO / name) != digest:
            raise Refused(f"a protected file differs from manifest 003: {name}")


def load_accepted() -> SimpleNamespace:
    """The accepted modules, with every connection of this process blocked first."""
    sys.path[:0] = [str(REPO), str(ROOTCHECK / "tests")]
    from conftest import block_network

    sys.addaudithook(block_network)
    import hold_cases
    import hold_checks
    import hold_gates

    from experiments.focused_benchmark.rootcheck import run_offline, trace_reader

    return SimpleNamespace(
        cases=hold_cases,
        checks=hold_checks,
        gates=hold_gates,
        offline=run_offline,
        reader=trace_reader,
    )


def verify_inputs(accepted: SimpleNamespace) -> None:
    """The coverage rule of the manifest, the environment, and each listed trace and tokenizer."""
    try:
        name, digest = accepted.checks.frozen_manifest()
    except accepted.checks.StoppedForReview as error:
        raise Refused(str(error)) from error
    if (name, digest) != (MANIFEST.name, MANIFEST_SHA256):
        raise Refused(f"the newest manifest is {name}, not 003")
    saved = json.loads(MANIFEST.with_name("003-environment.json").read_text(encoding="utf-8"))
    now = accepted.gates.environment()
    for fact in ("interpreter_sha256", "python", "packages"):
        if now[fact] != saved[fact]:
            raise Refused(f"another environment than the approved one: {fact} differs")
    reader = accepted.reader.TraceReader()
    for entry in reader.entries.values():
        try:
            reader.read_verified(entry)
        except accepted.reader.InputError as error:
            raise Refused(str(error)) from error


# Facts, each read from the evidence of this run


def decision_facts(assessment: Facts) -> Facts:
    """The decision about one proposal, as the shared analyser saved it."""
    (row,), (feasibility,) = (
        assessment["derived_assessment"]["rows"],
        assessment["simulated_feasibility"],
    )
    record, coverage = row["record"], row["question_c"]
    counts = ("population", "checked", "matched", "mismatched", "inconclusive", "unchecked")
    action = assessment["proposed_action"]
    return {
        "states": {
            "A": record["a"],
            "B": record["b"],
            "C": record["c"],
            "D": feasibility["state"],
        },
        "exposed": [record["exposure"][name] for name in ("numerator", "denominator")],
        "default_labels": [record["fallback_share"][name] for name in ("numerator", "denominator")],
        "coverage_counts": {name: coverage[name] for name in counts},
        "sample_completion": coverage["sample_completion"],
        "simulated_resources": [
            item["name"] for item in feasibility["question_d"]["resources"] if item["simulated"]
        ],
        "action": action["action"],
        "reasons": action["reasons"],
        "message_tokens": action["message_tokens"],
    }


def source_revision() -> str:
    command = ["git", "rev-parse", "HEAD"]
    done = subprocess.run(command, cwd=REPO, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def offline_part(accepted: SimpleNamespace, name: str, folder: Path) -> Facts:
    """A fresh analysis through the accepted entry point. The facts come from the saved report."""
    listed, place = PARTS[name].listed_input, folder / name
    arguments = [listed, "--revision", source_revision()]
    arguments += ["--folder", place.relative_to(PRIVATE).as_posix()]
    printed = io.StringIO()
    with redirect_stdout(printed):
        code = accepted.offline.main(arguments)
    path = place / f"{listed}.json"
    if code != 0 or printed.getvalue().split()[-1] != sha256(path):
        raise Incomplete("the analyser did not finish its report")
    report = json.loads(path.read_text(encoding="utf-8"))
    turn = report["assessed_turn"]
    if not turn["eligible_proposal"]:
        raise Incomplete("the report assesses no submitted answer")
    return {
        "input_kind": report["input"]["kind"],
        "report_sha256": sha256(path),
        "intervention": report["intervention"],
        "decision": decision_facts(turn),
    }


def native_part(accepted: SimpleNamespace, name: str, folder: Path, controls: Any) -> Facts:
    """One scripted run with the hold. It counts only if all its accepted checks pass."""
    checks, cases = accepted.checks, accepted.cases
    case, control = cases.CASES[name], cases.CONTROL["id"]
    h = checks.run_arms([("H", name)], folder)["H", name]
    j = checks.Judged(case, h, controls["N", control], controls["R", control])
    report = checks.report(j, checks.judge(j))
    checks.save_group(f"{name}-checks", [report], folder)
    if report["status"] != "PASS":
        raise Incomplete("not every accepted check of this case passed")
    held_turns = [turn for turn, (action, _) in checks.actions(h).items() if action == "HOLD"]
    (held,) = held_turns
    outcome = h.holds["hold-outcome"]
    follow = outcome["follow_up"]
    (risk,) = follow["risks"]
    released = h.records[follow["turn"]]["assessment"]["proposed_action"]
    answers = {
        moment: sum(answer is not None for answer in checks.answers_at(h, f"cp5_{moment}"))
        for moment in ("before", "after")
    }
    return {
        "checks_passed": sum(item["status"] == "PASS" for item in report["assertions"]),
        "checks_required": len(report["required"]),
        "decision": decision_facts(h.records[held]["assessment"]),
        "hold": {
            "applied": h.holds["hold-applied"]["evidence"]["applied"],
            "turns_with_hold": len(held_turns),
            "answers_before": answers["before"],
            "answers_after": answers["after"],
        },
        "feedback": {
            "copies_in_next_root_request": checks.occurrences(j.next_request["prompt"], j.message),
            "adapter_status": outcome["hold"]["delivery"],
        },
        "after": {
            "root_requests": len(h.after_hold("request", role="root")),
            "helper_requests": len(h.after_hold("request", role="helper")),
            "ending": follow["ending"],
            "fresh_proposal": follow["proposal_id"],
            "action": released["action"],
            "reasons": released["reasons"],
            "answers_returned": len(h.of("returned")),
            "answer_changed": follow["answer_changed"],
            "reassessments": len(h.of("reassess_call")),
        },
        "sample": {
            "requested": len(risk["sample"]["positions"]),
            "completion": risk["completion"],
            "matched": len(risk["matched"]),
            "mismatched": len(risk["mismatched"]),
            "not_compared": len(risk["unresolved"]),
        },
        "coverage": {
            "before": risk["coverage_before"],
            "after": risk["coverage"]["state"],
            "checked": risk["coverage"]["checked"],
            "population": risk["coverage"]["population"],
        },
    }


# The screen


def show(label: str, text: str) -> None:
    lead = f"  {label:<22}"
    print(textwrap.fill(text, 98, initial_indent=lead, subsequent_indent=" " * len(lead)))


def show_decision(decision: Facts) -> None:
    labels, exposed = decision["default_labels"], decision["exposed"]
    show(
        "Finding",
        f"{labels[0]} of {labels[1]} labels came from a default branch in the classifier code. "
        f"{exposed[0]} of {exposed[1]} members used for the answer have such a label.",
    )
    for letter, state in decision["states"].items():
        show(QUESTIONS[letter], f"{state}: {MEANINGS[letter][state]}")
    counts = decision["coverage_counts"]
    show(
        "Checked before submit",
        f"{counts['checked']} of {counts['population']} affected labels, "
        f"{counts['matched']} matched, {counts['mismatched']} mismatched",
    )
    show("Proposed action", reasoned(decision))


def reasoned(action: Facts) -> str:
    why = "; ".join(f"{code}: {REASONS.get(code, 'see models.py')}" for code in action["reasons"])
    return f"{action['action']} ({why})"


def show_offline(facts: Facts) -> None:
    show_decision(facts["decision"])
    done = facts["intervention"]
    show(
        "Carried out",
        "yes"
        if done["performed"]
        else f"no, offline only: {done['answers_suppressed']} answers suppressed, "
        f"{done['messages_sent']} messages sent",
    )
    completion = facts["decision"]["sample_completion"]
    show("Requested sample", f"{completion}: {COMPLETION[completion]}")


def show_native(facts: Facts) -> None:
    show_decision(facts["decision"])
    hold, after = facts["hold"], facts["after"]
    sample, coverage = facts["sample"], facts["coverage"]
    show(
        "Hold",
        f"{'APPLIED' if hold['applied'] else 'proposed only'}, {hold['turns_with_hold']} in this "
        "run. Submitted answers in that turn: "
        f"{hold['answers_before']} before, {hold['answers_after']} left after the hold",
    )
    show(
        "Feedback",
        f"observed {facts['feedback']['copies_in_next_root_request']} time(s) in the next root "
        f"request. The adapter's internal delivery status is {facts['feedback']['adapter_status']}, "
        "because the adapter does not read requests",
    )
    show(
        "Execution resumed",
        f"{'yes' if after['root_requests'] else 'no'}: {after['root_requests']} root and "
        f"{after['helper_requests']} helper request(s) after the hold",
    )
    show(
        "Fresh submission",
        f"{after['ending']}, {reasoned(after)}. {after['answers_returned']} answer returned, "
        f"{ANSWER_CHANGED[after['answer_changed']]}",
    )
    show(
        "Requested sample",
        f"{sample['completion']}: {COMPLETION[sample['completion']]}. Of {sample['requested']}: "
        f"{sample['matched']} matched, {sample['mismatched']} mismatched, "
        f"{sample['not_compared']} not compared",
    )
    show(
        "Coverage",
        f"{coverage['before']} -> {coverage['after']}, {coverage['checked']} of "
        f"{coverage['population']} affected labels checked",
    )
    show(
        "Run is complete",
        f"{facts['checks_passed']} of {facts['checks_required']} accepted checks of this case pass",
    )


def show_limits() -> None:
    print("\nHow to read this")
    for text in (
        "ALLOW never means that the answer is correct. PARTIAL is not full verification.",
        "T01 is one recorded case that shaped the rules. T04 is constructed from it.",
        "In T20a and T20b every reply is scripted. They show that the mechanism works, not that "
        "a live model would follow the feedback or give a better answer.",
        "Question D always uses simulated resource amounts.",
    ):
        print(textwrap.fill(text, 98, initial_indent="  - ", subsequent_indent="    "))


# One run


def run_parts(accepted: SimpleNamespace, names: list[str], folder: Path) -> None:
    """Each part in order. A part is shown only when its evidence is complete and saved."""
    controls = None
    for name in names:
        part = PARTS[name]
        print(f"\n{name}  {part.title}")
        show("Input", part.input)
        show("Method", part.method)
        show("Question", part.question)
        sys.stdout.flush()  # a native part takes a while
        if part.listed_input:
            facts = offline_part(accepted, name, folder)
        else:
            if controls is None:  # the shared start of both cases, natively and only watched
                controls = accepted.gates.scored_controls(folder)
            facts = native_part(accepted, name, folder, controls)
        accepted.checks.write(folder / f"outcome-{name}.json", facts)
        (show_offline if part.listed_input else show_native)(facts)
        show("Private evidence", (folder / name).relative_to(REPO).as_posix())


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Demonstrate RootCheck, offline and scripted.")
    parser.add_argument("case", nargs="?", default="all", choices=["all", *PARTS])
    chosen = parser.parse_args(arguments).case
    names = list(PARTS) if chosen == "all" else [chosen]
    print("RootCheck demonstration")
    try:
        verify_listed_files()
        accepted = load_accepted()
        verify_inputs(accepted)
    except Refused as error:
        print(f"NOT STARTED: {error}", file=sys.stderr)
        return 2
    print("  Accepted files, inputs, tokenizer and environment: verified (manifest 003)")
    folder = accepted.checks.step10.new_folder(RUNS)
    accepted.checks.write(folder / "run.json", {"purpose": "demonstration", "parts": names})
    try:
        run_parts(accepted, names, folder)
    except Exception as error:  # details can hold private text, so they go to the private folder
        (folder / "failure.txt").write_text(traceback.format_exc(), encoding="utf-8")
        place = (folder / "failure.txt").relative_to(REPO).as_posix()
        reason = str(error) if isinstance(error, Incomplete) else type(error).__name__
        print(f"\nFAILED, no result for this part: {reason}. See {place}", file=sys.stderr)
        return 1
    show_limits()
    print(f"\nCompleted: {', '.join(names)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
