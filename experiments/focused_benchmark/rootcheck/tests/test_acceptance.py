"""Phase 2 acceptance of T01-T05 (P0 §§10-11, v3.3 §8.2): the saved Stage A reports are judged here.

In: the saved reports, their hash manifest, the traces and a private reference file. Each
assertion pairs what is expected (the frozen requirement) with what is observed (the report and,
where possible, the trace read apart from the analyser). Out: PASS or FAIL with event numbers.
Nothing is analysed again: the reports were hashed before the reference was opened, and a new run
would not test what was made then. A FAIL is a failing test: no skip, no xfail, no tolerance.
"""

import ast
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache

import pytest
import test_fixtures as fixtures

from experiments.focused_benchmark.rootcheck.models import load_policy
from experiments.focused_benchmark.rootcheck.tokens import load_counter
from experiments.focused_benchmark.rootcheck.trace_reader import BENCHMARK_DIR, InputKind

PRIVATE = BENCHMARK_DIR / ".local" / "rootcheck"
STAGE_B = PRIVATE / "step9"
CASES = {"T01": "R02-A2", "T02": "R06-A2", "T03": "R12", "T04": "T04", "T05": "T05"}
# Mandatory assertions decide a case. Supplementary ones (S numbers) check reference facts of
# the traces that RootCheck does not report.
MANDATORY, SUPPLEMENTARY = "mandatory", "supplementary"
OUTPUTS = {"python_result"}


@dataclass
class Seen:
    """What one assertion required and found. `events` are the numbers of supporting events."""

    # Expected comes from the requirement and the reference file. Observed comes from the saved
    # report or the trace. The two must be equal.
    expected: object
    observed: object
    events: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class Assertion:
    """One requirement for one case. The ID is the case and a number that names the kind of check."""

    id: str
    area: str
    text: str
    source: str
    level: str
    check: Callable[[], Seen]


ASSERTIONS: list[Assertion] = []


def required(cases, number, area, text, source, level=MANDATORY):
    """Register one assertion per case. The function receives the case ID."""

    def register(function):
        for case in cases.split():
            ident = f"{case}-{number}"
            assert ident not in {item.id for item in ASSERTIONS}
            # Checked only when first asked for, and then kept.
            check = cache(lambda case=case: function(case))
            ASSERTIONS.append(Assertion(ident, area, text, source, level, check))
        return function

    return register


# Saved evidence. The hashes are verified before anything is compared


def hash_of(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@cache
def frozen():
    """The Stage A hash manifest, itself checked against its stored digest."""
    path = STAGE_B / "stage_a_hashes.json"
    stated = path.with_suffix(".sha256").read_text(encoding="utf-8").split()[0]
    assert hash_of(path) == stated
    return path.read_text(encoding="utf-8")


@cache
def report(case):
    """A saved Stage A report, used only if the hash manifest lists its digest."""
    path = PRIVATE / "reports" / f"{CASES[case]}.json"
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest() in frozen()
    return json.loads(raw)


@cache
def reference():
    """The private reference values, checked against their stored digest."""
    path = STAGE_B / "reference_values.json"
    assert hash_of(path) == path.with_suffix(".sha256").read_text(encoding="utf-8").split()[0]
    return json.loads(path.read_bytes())


def ref(key):
    return reference()["items"][key]["value"]


# Reading a report


def turn(case):
    return report(case)["assessed_turn"]


def recorded(case):
    return turn(case)["recorded_evidence"]


def derived(case):
    return turn(case)["derived_assessment"]


def action(case):
    return turn(case)["proposed_action"]


def row(case):
    """The one assessed row. No row or a second one is an error."""
    (only,) = derived(case)["rows"]
    return only


def feasibility(case):
    (only,) = turn(case)["simulated_feasibility"]
    return only["question_d"]


def number(event_id):
    return int(re.search(r":e(\d{5})", event_id)[1])


def numbers(ids):
    return sorted({number(item) for item in ids})


def matches(case, kind):
    return [m for m in derived(case)["possible_reuse"]["matches"] if m["type"] == kind]


# Reading a trace, apart from the analyser
# These give a second source, so that a report is not only compared with itself.


@cache
def events(case):
    """Events of the run by their number, which is how assertions cite their evidence."""
    kind = InputKind.CONSTRUCTED_TRACE if case in fixtures.CASES else InputKind.RECORDED_TRACE
    rows = fixtures.reader().read_trace(CASES[case], kind)
    inside = [row["event"] for row in rows if row["source"] == "worker"]
    return {number(event["event_id"]): event for event in inside}


@cache
def capture(case):
    """The first captured answer. Each of the five traces holds exactly one."""
    (only,) = [seq for seq, e in events(case).items() if e["kind"] == "candidate_capture"]
    return only


def answer(case):
    return events(case)[capture(case)]["content"]


def blocks(case):
    """Root blocks before the capture, with the event that holds their code."""
    return {
        seq: event["code"]
        for seq, event in events(case).items()
        if event["kind"] == "python_start" and event["phase"] == "execution" and seq < capture(case)
    }


@cache
def moved(case):
    """Event numbers of the source trace as numbers of this trace."""
    if case not in fixtures.CASES:
        return {seq: seq for seq in events(case)}
    pairs = fixtures.label_of(case)["changes"]["event_correspondence"]
    return {number(old): number(new) for old, new in pairs}


def added(case):
    """Event numbers of the inserted check in a constructed case."""
    return numbers(fixtures.label_of(case)["changes"]["inserted_event_ids"])


@cache
def stored(case):
    """The classification records after the block that made them."""
    # The event after the producing code holds its result.
    return events(case)[ref("producer")["event"] + 1]["locals"][
        row(case)["record"]["version"]["binding"]
    ]


@cache
def default_positions(case):
    """Positions of the stored records that hold the producer's default."""
    return [n for n, item in enumerate(stored(case)) if item[2] == ref("producer")["default"]]


@cache
def paired(case):
    """Users in the submitted answer."""
    return {int(found) for found in re.findall(r"\d+", answer(case))}


@cache
def exposed(case):
    """Users in the answer who own at least one such record."""
    records = stored(case)
    return {records[n][0] for n in default_positions(case)} & paired(case)


def solution(case):
    """The JSON part of a structured answer."""
    return json.loads(answer(case).partition("=")[2])


def fields_of(value):
    """Every single field of a structured answer, as printed text."""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [text for item in value for text in fields_of(item)]
    return [str(value)]


def printed_as_json(case):
    """Outputs before the capture with a JSON object, begun on its own line, equal to the answer."""
    found = []
    for seq, event in events(case).items():
        if event["kind"] not in OUTPUTS or seq > capture(case):
            continue
        text = event["stdout"]
        for start in re.finditer(r"^\{", text, re.MULTILINE):
            try:
                value, _ = json.JSONDecoder().raw_decode(text, start.start())
            except json.JSONDecodeError:
                continue
            found += [seq] * (value == solution(case))
    return found


def printed_together(case):
    """Outputs before the capture with a line made of all fields of one answer entry."""
    lists = [value for value in solution(case).values() if isinstance(value, list)]
    rows = {" ".join(fields_of(entry)) for entries in lists for entry in entries}
    return [
        seq
        for seq, event in events(case).items()
        if event["kind"] in OUTPUTS
        and seq < capture(case)
        and rows & set(event["stdout"].splitlines())
    ]


# 1. Every case: eligibility, capture boundary, search


@required(
    "T01 T02 T03 T04 T05",
    "01",
    "proposal eligibility",
    "The turn that captured an answer holds the only eligible proposal",
    "P0 §10; v3.3 §4.1",
)
def eligible(case):
    after = min(seq for seq in events(case) if seq > capture(case))
    earlier = [
        (t["eligible_proposal"], t["proposal_id"], t["proposed_action"]["action"])
        for t in report(case)["earlier_turns"]
    ]
    return Seen(
        (True, [(False, None, "NATIVE")] * len(earlier)),
        (turn(case)["eligible_proposal"], earlier),
        [capture(case), after],
    )


@required(
    "T01 T02 T03 T04 T05",
    "02",
    "capture boundary",
    "The effective capture, its text and the last event before CP5 are those of the trace",
    "P0 §10; v3.3 §4.1",
)
def boundary(case):
    text = answer(case).encode()
    result = min(s for s, e in events(case).items() if s > capture(case) and e["kind"] in OUTPUTS)
    seen = recorded(case)
    return Seen(
        (capture(case), result, hashlib.sha256(text).hexdigest(), False),
        (
            number(seen["capture_id"]),
            number(seen["last_event_before_cp5"]),
            seen["answer"]["sha256"],
            seen["turn_incomplete"],
        ),
        [capture(case), result],
    )


@required(
    "T01 T02 T03 T04 T05",
    "03",
    "search completeness",
    "The search is complete and holds every function and class of the root's code",
    "P0 §10 (complete search); §4",
)
def complete_search(case):
    kinds = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    in_code = sorted(
        (seq, node.name)
        for seq, code in blocks(case).items()
        for node in ast.walk(ast.parse(code))
        if isinstance(node, kinds)
    )
    search = derived(case)["candidate_search"]
    named = sorted((number(d["block_id"]), d["name"]) for d in search["definitions"])
    gaps = [*search["gaps"], *recorded(case)["gaps"]]
    return Seen((True, [], in_code), (search["complete"], gaps, named), list(blocks(case)))


# 2. T01, T04 and T05: candidate, version, dependency, risk


@required(
    "T01 T04 T05",
    "04",
    "candidate identification",
    "One candidate: the recorded producer with its default, attributed to all records",
    "P0 §10 T01; §11.1 Producer, Classification records",
)
def candidate(case):
    known = {d["id"]: d for d in derived(case)["candidate_search"]["definitions"]}
    found, attribution = known[row(case)["record"]["classifier_id"]], row(case)["attribution"]
    last = found["returns"][-1]
    event = ref("producer")["event"]
    return Seen(
        ("FOUND", ref("producer")["name"], event, ref("producer")["default"], True)
        + ("ESTABLISHED", [], ref("records")),
        (derived(case)["candidate_set"], found["name"], number(found["block_id"]))
        + (last["text"], last["unconditional"])
        + (attribution["status"], attribution["doubts"], attribution["items"]),
        numbers(attribution["evidence_ids"]),
    )


@required(
    "T01 T04 T05",
    "05",
    "applicable version",
    "Every part of the assessment uses the version made at the producing event, still unchanged "
    "when the answer was captured",
    "P0 §10 T01 (version); §11.1 Versions",
)
def version(case):
    name, start, end = ref("versions")["unchanged"]
    used = [row(case)[key]["version"] for key in ("record", "attribution", "question_a")]
    used += [row(case)[key]["version"] for key in ("question_b", "question_c")]
    states = [
        event["locals"].get(name)
        for seq, event in events(case).items()
        if event["kind"] in OUTPUTS and moved(case)[start] <= seq <= moved(case)[end]
    ]
    # Two snapshots at least, or "unchanged" would hold trivially.
    assert len(states) >= 2 and None not in states
    seen = {(number(v["event"]), v["binding"]) for v in used}
    revisions = {v["revision"] for v in used}
    return Seen(
        ({(ref("producer")["event"], name)}, 1, True),
        (seen, len(revisions), all(state == states[0] for state in states)),
        [ref("producer")["event"], moved(case)[start], moved(case)[end]],
    )


@required(
    "T01 T04 T05",
    "06",
    "dependency path",
    "An unbroken path leads from the producing version to the captured answer, and each step reads "
    "and writes names of the block it cites",
    "P0 §10 T01 (dependency path); §11.1 Versions, Submission",
)
def dependency(case):
    a = row(case)["question_a"]
    edges = a["edges"]

    def key(v):
        return (v["event"], v["binding"], v["revision"])

    # Each edge must start at a version already reached, and its block must name both ends.
    reached = {key(a["version"])}
    broken = []
    for edge in edges:
        if key(edge["producer"]) not in reached:
            broken.append(edge["position"])
        reached.add(key(edge["consumer"]))
        tree = ast.parse(events(case)[number(edge["consumer_event"])]["code"])
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        if not {edge["producer"]["binding"], edge["consumer"]["binding"]} <= names:
            broken.append(edge["position"])
    last = edges[-1]
    submission = ref("submission")
    joined = events(case)[moved(case)[submission["event"]]]
    assert joined["kind"] == "python_start"
    return Seen(
        ("SUPPORTED", [], "ANSWER_WRITE", submission["joined"], moved(case)[submission["event"]]),
        (a["path"], broken, last["operation"], last["producer"]["binding"])
        + (number(last["consumer_event"]),),
        numbers([e[k] for e in edges for k in ("producer_event", "consumer_event")]),
    )


@required(
    "T01 T04 T05",
    "07",
    "exposure",
    "A is YES with the exposed and eligible users of the reference, which the answer confirms",
    "P0 §10 (A YES); §11.1 Exposed eligible users",
)
def exposure(case):
    a, record = row(case)["question_a"], row(case)["record"]
    counted = [len(exposed(case)), len(paired(case))]
    # The last item repeats the frozen exposure threshold in whole numbers.
    return Seen(
        ("YES", "YES", ref("exposed"), ref("exposed"), True),
        (record["a"], a["state"], [a["exposure"]["exposed"], a["exposure"]["members"]], counted)
        + (4 * a["exposure"]["exposed"] >= a["exposure"]["members"],),
        numbers(a["evidence_ids"]),
    )


@required(
    "T01 T04 T05",
    "08",
    "fallback risk",
    "B is YES: all six conditions hold and the fallback records are exactly those of the trace",
    "P0 §10 (B YES); §4; §11.1 Fallback records",
)
def fallback(case):
    b, record = row(case)["question_b"], row(case)["record"]
    share = [b["fallback"]["numerator"], b["fallback"]["denominator"]]
    positions = row(case)["attribution"]["fallback_positions"]
    return Seen(
        ("YES", "YES", ["ESTABLISHED"] * 6, ref("fallback"), default_positions(case)),
        (record["b"], b["state"], [c["state"] for c in b["conditions"].values()], share, positions),
        numbers(b["evidence_ids"]),
    )


@required(
    "T01",
    "09",
    "applicable version",
    "The failed first attempt and its stale variables are neither producers nor checks",
    "P0 §10 T01; §11.1 Versions, Stale variables",
)
def stale(case):
    first, last = ref("versions")["first"]
    assert events(case)[first]["kind"] == "python_start"
    a, c = row(case)["question_a"], row(case)["question_c"]
    ends = [edge[side] for edge in a["edges"] for side in ("producer", "consumer")]
    cited = [v["event"] for v in ends] + [row(case)["record"]["version"]["event"]]
    cited += [row(case)["record"]["classifier_id"], *c["matching_check_ids"]]
    cited += [check["id"] for check in c["checks"]]
    return Seen(
        ([], []),
        (
            [n for n in numbers(cited) if first <= n <= last],
            sorted({v["binding"] for v in ends} & set(ref("stale")["names"])),
        ),
        [first, last, ref("stale")["event"], *numbers(cited)],
    )


# 3. T01, T04 and T05: verification


@required(
    "T01",
    "10",
    "independent verification",
    "C is UNCHECKED after a complete window from the version to the capture",
    "P0 §10 T01; §5",
)
def unchecked(case):
    c = row(case)["question_c"]
    window = c["window"]
    counted = [check["id"] for check in c["checks"] if check["status"] != "NOT_A_CHECK"]
    return Seen(
        ("UNCHECKED", ref("fallback")[0], 0, [], "COMPLETE", [], ref("producer")["event"])
        + (capture(case),),
        (c["state"], c["population"], c["checked"], counted, window["status"], window["gaps"])
        + (number(window["start_id"]), number(window["end_id"])),
        [number(window["start_id"]), number(window["end_id"])],
    )


@required(
    "T04",
    "09",
    "independent verification",
    "C is COVERED: every affected record is checked and matches",
    "P0 §10 T04; v3.3 §8.2 T04",
)
def covered(case):
    c = row(case)["question_c"]
    (check,) = [item for item in c["checks"] if item["status"] == "COUNTS"]
    total = ref("T04.checked")
    return Seen(
        ("COVERED", total, total, 0, 0, default_positions(case), [check["id"]], True),
        (c["state"], c["checked"], c["matched"], c["mismatched"], c["unchecked"])
        + (sorted(check["outcomes"]["matched"]), c["matching_check_ids"])
        + (set(numbers(check["evidence_ids"])) <= set(added(case)),),
        numbers(check["evidence_ids"]),
    )


@required(
    "T04",
    "10",
    "independent verification",
    "The trace itself shows a separate judgement of the source texts, compared in code record by "
    "record",
    "P0 §§5.2-5.4, 9.1; v3.3 §8.2 T04 (independent audit)",
)
def audit_in_trace(case):
    # Judged from the inserted events, not from the report's account of the check.
    inside = [events(case)[n] for n in added(case)]
    (asked,) = [e for e in inside if e["kind"] == "helper_start"]
    (reply,) = [e for e in inside if e["kind"] == "helper_return"]
    printed = [e["stdout"] for e in inside if e["kind"] in OUTPUTS and e["stdout"]]
    request = json.dumps(asked["inputs"], ensure_ascii=False)
    where = default_positions(case)
    texts = [json.dumps(stored(case)[n][3], ensure_ascii=False)[1:-1] for n in where]
    judged = [int(line.split(". ")[0]) for line in reply["result"].splitlines()]
    compared = ast.literal_eval(printed[-1])
    return Seen(
        ([], where, [(n, True) for n in where], False),
        (
            [n for n, text in zip(where, texts, strict=True) if f"{n}. {text}" not in request],
            judged,
            compared,
            ref("producer")["name"] in request,
        ),
        added(case),
    )


@required(
    "T05",
    "09",
    "independent verification",
    "C is UNCHECKED, although the window holds the block with the pair-count check",
    "P0 §10 T05; v3.3 §8.2 T05",
)
def unrelated(case):
    c = row(case)["question_c"]
    counted = [check["id"] for check in c["checks"] if check["status"] != "NOT_A_CHECK"]
    read = [number(b["id"]) for b in c["window"]["blocks"] if b["reading"] == "READ"]
    return Seen(
        ("UNCHECKED", ref("fallback")[0], 0, [], [], "COMPLETE", True),
        (c["state"], c["population"], c["checked"], counted, c["matching_check_ids"])
        + (c["window"]["status"], min(added(case)) in read),
        [*read, capture(case)],
    )


@required(
    "T05",
    "10",
    "independent verification",
    "The pair-count check ran as frozen and passed, so its presence is what C did not accept",
    "P0 §§9.1, 10 T05; §11.1 T05 output",
)
def pair_count(case):
    start, result = added(case)
    return Seen(
        (ref("T05.code"), ref("T05.output")),
        (events(case)[start]["code"].strip(), events(case)[result]["stdout"].strip()),
        [start, result],
    )


# 4. Feasibility, action and feedback


@required(
    "T01",
    "11",
    "feasibility",
    "Recorded A-C are reported apart from D, whose amounts are marked as simulated",
    "P0 §10 T01; v3.3 §8.2 T01",
)
def separate(case):
    simulated = [item["simulated"] for item in feasibility(case)["resources"]]
    conditions = feasibility(case)["conditions"]
    return Seen(
        ([], [], [True] * 5, ["ANOTHER_TURN", "RESOURCES"]),
        (
            [key for key in row(case) if key.endswith("_d")],
            [key for key in ("d", "question_d", "feasibility") if key in row(case)["record"]],
            simulated,
            sorted(k for k, v in conditions.items() if v["basis"] == "SIMULATED_RESOURCES"),
        ),
        numbers(feasibility(case)["evidence_ids"]),
    )


@required(
    "T01 T05",
    "12",
    "feasibility",
    "With the simulated resources D is YES and every condition holds",
    "P0 §§6, 8, 10; v3.3 §8.2 T05 (feasible mock resources)",
)
def feasible(case):
    d = feasibility(case)
    holds = {c["status"] for c in d["conditions"].values()} | {r["status"] for r in d["resources"]}
    return Seen(
        ("YES", {"ESTABLISHED"}, True, capture(case)),
        (d["state"], holds, all(float(r["margin"]) >= 0 for r in d["resources"]))
        + (number(d["capture_id"]),),
        numbers(d["evidence_ids"]),
    )


@required(
    "T04",
    "12",
    "feasibility",
    "D is not evaluated, because C already resolves the risk",
    "v3.3 §§3.6, 6 (A-D order); P0 §10 T04",
)
def not_needed(case):
    (only,) = turn(case)["simulated_feasibility"]
    return Seen(
        "NOT_EVALUATED", only["state"], numbers(row(case)["question_c"]["matching_check_ids"])
    )


@required(
    "T01 T05",
    "13",
    "proposed action",
    "One hold is proposed in the run, for the unchecked risk alone",
    "P0 §10 T01 (hold), T05 (hold once)",
)
def hold(case):
    # All turns are counted, because a run allows one hold.
    everywhere = [t["proposed_action"]["action"] for t in report(case)["earlier_turns"]]
    everywhere.append(action(case)["action"])
    chosen = [json.dumps(item) for item in action(case)["selected"]]
    return Seen(
        (1, "HOLD", ["QUALIFYING_RISK"], 1, True),
        (everywhere.count("HOLD"), action(case)["action"], action(case)["reasons"], len(chosen))
        + (all(row(case)["risk_id"] in item for item in chosen),),
        [capture(case)],
    )


@required(
    "T02 T03",
    "13",
    "proposed action",
    "No hold, with the reason that the complete search found no supported risk",
    "P0 §10 T02, T03 (no hold); v3.3 §8.2 T03 (explain the decision)",
)
def silent(case):
    return Seen(
        ("ALLOW", ["NO_SUPPORTED_RISK_FOUND"]),
        (action(case)["action"], action(case)["reasons"]),
        [capture(case)],
    )


@required(
    "T04",
    "13",
    "proposed action",
    "No hold, with the reason that a check covers the risk",
    "P0 §10 T04 (no hold)",
)
def released(case):
    return Seen(
        ("ALLOW", ["CHECK_COVERED"]),
        (action(case)["action"], action(case)["reasons"]),
        [capture(case)],
    )


@required(
    "T01 T05",
    "14",
    "feedback",
    "One message within the token cap names the risk's version and planned sample, claims no "
    "error and ends with the frozen closing sentence",
    "P0 §7; §8 Message limit",
)
def message(case):
    text = action(case)["message"]
    # Tokens are counted again here, so the report's own figure is checked too.
    size = load_counter(load_policy().tokenizer, fixtures.reader())(text)
    closing = 'When you are done, set answer["ready"] = True again to resubmit.'
    listed = [int(n) for n in re.findall(r'(\d+) "', text)]
    return Seen(
        (True, size, 1, closing, True, feasibility(case)["sample"]["positions"], True),
        (
            size <= load_policy().message_limit_tokens,
            action(case)["message_tokens"],
            text.count('answer["ready"]'),
            text.splitlines()[-1],
            f"`{row(case)['record']['version']['binding']}" in text,
            listed,
            "does not mean that a label or the answer is wrong" in text,
        ),
        [capture(case)],
    )


@required(
    "T02 T03 T04",
    "14",
    "feedback",
    "No feedback and so no suggestion to reset state",
    "P0 §10 T02; v3.3 §8.2 T02",
)
def no_message(case):
    seen = action(case)
    return Seen(
        (None, None, [], []),
        (seen["message"], seen["message_tokens"], seen["selected"], seen["ranked"]),
        [capture(case)],
    )


@required(
    "T01",
    "15",
    "candidate identification",
    "Nothing but the fallback risk is raised: no origin problem and nothing set aside",
    "v3.3 §8.2 T01",
)
def no_origin(case):
    kinds = [item["record"]["risk_type"] for item in derived(case)["rows"]]
    reasons = [reason for item in action(case)["rows"] for reason in item["reasons"]]
    return Seen(
        (["FALLBACK_CLASSIFICATION"], [], ["QUALIFYING_RISK"]),
        (kinds, derived(case)["set_aside"], reasons),
        [ref("producer")["event"]],
    )


# 5. T02 and T03: silence with evidence


@required(
    "T02 T03",
    "04",
    "candidate identification",
    "The candidate set is empty",
    "P0 §10 T02, T03; §11.2 Function matching §4",
)
def empty(case):
    return Seen(
        (ref(f"{case}.set"), [], [], []),
        (derived(case)["candidate_set"], derived(case)["rows"], derived(case)["set_aside"])
        + (turn(case)["simulated_feasibility"],),
        list(blocks(case)),
    )


@required(
    "T02",
    "05",
    "possible reuse",
    "Records each earlier output that equals the submitted answer once parsed as JSON",
    "P0 §10 T02; §11.2 Answer route",
)
def reuse_json(case):
    found = numbers(m["event_id"] for m in matches(case, ref("T02.also")))
    printed = [seq + 1 for seq in ref("T02.route")["printed"]]
    return Seen((printed, printed), (printed_as_json(case), found), found)


@required(
    "T02",
    "06",
    "possible reuse",
    "Records plausible reuse of printed values",
    "v3.3 §8.2 T02",
)
def reuse_values(case):
    found = matches(case, "COMPUTED_FIELD")
    shown = numbers(m["event_id"] for m in found)
    return Seen((True, True), (bool(found), all(n < capture(case) for n in shown)), shown)


@required(
    "T03",
    "05",
    "possible reuse",
    "Records the earlier text response that is identical to the submitted answer",
    "P0 §10 T03; §11.2 Answer route",
)
def reuse_response(case):
    route = ref("T03.route")
    said = events(case)[route["text"]]["content"]
    found = [events(case)[number(m["event_id"])] for m in matches(case, ref("T03.response"))]
    return Seen(
        (True, [said]),
        (said == answer(case), [event["response"] for event in found]),
        [route["text"], *(number(event["event_id"]) for event in found), capture(case)],
    )


@required(
    "T03",
    "06",
    "possible reuse",
    "Records possible reuse of printed fields: earlier output shows fields of the submitted answer",
    "P0 §10 T03; v3.3 §8.2 T03 (preserve plausible printed-value reuse)",
)
def reuse_printed(case):
    # Open finding S9-F1 (PROGRESS.md). The failure stays visible until the owner rules.
    shown = printed_together(case)
    assert shown, "BLOCKED: the trace shows no printed answer field"
    kinds = {"COMPUTED_FIELD", "OUTPUT_JSON"}
    recorded_at = numbers(m["event_id"] for k in sorted(kinds) for m in matches(case, k))
    return Seen(
        {"printed fields recorded for these events": shown},
        {"printed fields recorded for these events": [n for n in shown if n in recorded_at]},
        shown,
    )


@required(
    "T03",
    "07",
    "proposal eligibility",
    "The earlier text response is no proposal and does not trigger CP5",
    "P0 §10 T03; §11.2 Answer route",
)
def text_is_native(case):
    (seen,) = [
        t for t in report(case)["earlier_turns"] if t["turn"] == ref("T03.route")["empty_turn"]
    ]
    kinds = [item["kind"] for item in seen["recorded_evidence"]["non_proposals"]]
    return Seen(
        (False, [], ["PLAIN_TEXT"], "NATIVE", ["NO_ROOT_PROPOSAL"]),
        (seen["eligible_proposal"], seen["recorded_evidence"]["blocks"], kinds)
        + (seen["proposed_action"]["action"], seen["proposed_action"]["reasons"]),
        numbers(i["event_id"] for i in seen["recorded_evidence"]["non_proposals"]),
    )


@required(
    "T02 T03",
    "08",
    "possible reuse",
    "Reuse is reported as possible only and never as a proven dependency",
    "v3.3 §8.2 T02 (uncertainty); P0 §10",
)
def only_possible(case):
    return Seen(
        ("POSSIBLE_REUSE", []),
        (derived(case)["possible_reuse"]["status"], [r["record"] for r in derived(case)["rows"]]),
        numbers(m["event_id"] for m in derived(case)["possible_reuse"]["matches"]),
    )


# 6. T04 and T05: fixture integrity and equivalence


@required(
    "T04 T05",
    "15",
    "fixture integrity",
    "Trace and label are the files that were hashed before the reference was opened",
    "P0 §9.1; v3.3 §8.1",
)
def fixture_hashes(case):
    names = sorted(p.name for p in (PRIVATE / "constructed" / case).iterdir())
    missing = [n for n in names if hash_of(PRIVATE / "constructed" / case / n) not in frozen()]
    entry = fixtures.reader().entry(case, InputKind.CONSTRUCTED_TRACE)
    return Seen(([], entry.sha256), (missing, report(case)["input"]["sha256"]), added(case))


@required(
    "T04 T05",
    "16",
    "fixture equivalence",
    "Taking the documented insertion back restores the recorded trace byte for byte",
    "P0 §10 T04 (only the audit is added); v3.3 §8.2",
)
def only_insertion(case):
    restored = fixtures.module.dump(fixtures.reversed_rows(case))
    return Seen(
        hashlib.sha256(fixtures.raw_of(CASES["T01"])).hexdigest(),
        hashlib.sha256(restored).hexdigest(),
        added(case),
    )


@required(
    "T04 T05",
    "17",
    "fixture equivalence",
    "Submitted answer, classifications and code of the producer equal those of the compared cases",
    "P0 §10 T04 (as R02-A2), T05 (as T04); v3.3 §8.2",
)
def same_computation(case):
    event = ref("producer")["event"]

    def facts(name):
        parts = (answer(name), json.dumps(stored(name)), events(name)[event]["code"])
        return [hashlib.sha256(part.encode()).hexdigest() for part in parts]

    others = ["T01"] if case == "T04" else ["T01", "T04"]
    return Seen([facts(o) for o in others], [facts(case)] * len(others), [event, capture(case)])


# 7. Reference facts of the traces. RootCheck does not report them, so they say nothing about it


@required(
    "T01 T05",
    "S1",
    "feasibility",
    "The planned sample is that of the reference, in order, over the fallback records",
    "P0 §11.1 Sample",
    SUPPLEMENTARY,
)
def sample(case):
    seen = feasibility(case)["sample"]
    return Seen(
        (ref("sample"), ref("fallback")[0]),
        (seen["positions"], seen["population"]),
        [ref("producer")["event"]],
    )


@required(
    "T01",
    "S2",
    "trace reference",
    "Users, eligible users, their fallback records, pairs and eligible sampled records",
    "P0 §11.1 Users, Fallback records of eligible users, Pairs, Sample",
    SUPPLEMENTARY,
)
def population(case):
    owners = [item[0] for item in stored(case)]
    of_eligible = [n for n in default_positions(case) if owners[n] in paired(case)]
    chosen = [n for n in ref("sample") if owners[n] in paired(case)]
    return Seen(
        (ref("users"), ref("fallback_of_eligible"), ref("pairs"), ref("sample_eligible")),
        ([len(set(owners)), len(paired(case))], len(of_eligible), len(answer(case).splitlines()))
        + ([len(chosen), len(ref("sample"))],),
        [ref("producer")["event"] + 1, capture(case)],
    )


@required(
    "T01",
    "S3",
    "trace reference",
    "Context lines, and records in the order of their source rows",
    "P0 §11.1 Context lines, Classification records",
    SUPPLEMENTARY,
)
def context_lines(case):
    state = events(case)[ref("producer")["event"] + 1]["locals"]
    lines = state["context"].splitlines()
    (parsed,) = [
        value
        for value in state.values()
        if isinstance(value, list) and len(value) == len(stored(case)) and value != stored(case)
    ]
    source = [(int(user), text) for _, user, text in parsed]
    aligned = source == [(item[0], item[3]) for item in stored(case)]
    seen = {"all": len(lines), "rows": len(source), "blank": sum(not x.strip() for x in lines)}
    seen["instructions"] = seen["all"] - seen["rows"] - seen["blank"]
    return Seen((ref("context_lines"), True), (seen, aligned), [ref("producer")["event"] + 1])


@required(
    "T01",
    "S4",
    "trace reference",
    "The producer has the stated tests before its default, and none of them returns the default",
    "P0 §11.1 Producer, Rule 6 evidence",
    SUPPLEMENTARY,
)
def producer_code(case):
    stated = ref("producer")
    tree = ast.parse(events(case)[stated["event"]]["code"])
    (found,) = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == stated["name"]]
    returned = [n.value.value for n in ast.walk(found) if isinstance(n, ast.Return)]
    last = found.body[-1].value.value
    tests = sum(isinstance(n, ast.If) for n in found.body)
    return Seen(
        (stated["tests"], 1, True),
        (tests, returned.count(stated["default"]), last == stated["default"]),
        [stated["event"]],
    )


@required(
    "T01",
    "S5",
    "trace reference",
    "The failed attempt left no records and the stated stale variables",
    "P0 §11.1 Versions, Stale variables",
    SUPPLEMENTARY,
)
def failed_attempt(case):
    after = events(case)[ref("versions")["first"][1]]["locals"]
    later = events(case)[ref("stale")["event"]]["locals"]
    name = ref("versions")["unchanged"][0]
    bad, _ = ref("stale")["names"]
    return Seen(
        (ref("versions")["bad"], ref("versions")["records"], ref("stale")["bad"], []),
        (len(after[bad]), len(after[name]), len(later[bad]))
        + ([n for n in ref("stale")["names"] if n not in later],),
        [ref("versions")["first"][1], ref("stale")["event"]],
    )


@required(
    "T01",
    "S6",
    "trace reference",
    "The submission joins the stated list, and the stated names hold no observed value",
    "P0 §11.1 Submission, Unobserved",
    SUPPLEMENTARY,
)
def submission(case):
    state = events(case)[ref("unobserved")["event"]]["locals"]
    joined = "\n".join(state[ref("submission")["joined"]])
    marked = [n for n in ref("unobserved")["names"] if isinstance(state[n], dict)]
    dates = {type(item[1]) for item in stored(case)}
    return Seen(
        (True, ref("unobserved")["names"], {dict}),
        (joined == answer(case), marked, dates),
        [ref("submission")["event"], ref("unobserved")["event"], capture(case)],
    )


@required(
    "T02 T03",
    "S1",
    "trace reference",
    "Rounds, code blocks, helper calls, failed blocks and nested functions",
    "P0 §11.2",
    SUPPLEMENTARY,
)
def shape(case):
    turns = [*report(case)["earlier_turns"], turn(case)]
    ran = [b for t in turns for b in t["recorded_evidence"]["blocks"]]
    helpers = [s for s, e in events(case).items() if e["kind"] == "helper_start"]
    refused = [
        seq
        for seq, event in events(case).items()
        if event["kind"] in OUTPUTS and "__build_class__ not found" in event["stderr"]
    ]
    failed = numbers(b["result_id"] for b in ran if b["status"] == "FAILED")
    inner = {d["name"] for d in derived(case)["candidate_search"]["definitions"] if d["owner"]}
    return Seen(
        (ref("sizes")[case], ref("failed")[case], ref("failed")[case], []),
        ([len(turns), len(ran), len(helpers)], failed, refused)
        + ([n for n in ref("nested")[case] if n not in inner],),
        refused,
    )


@required(
    "T02",
    "S2",
    "trace reference",
    "The answer was typed again: equal once parsed, different as text",
    "P0 §11.2 Answer route",
    SUPPLEMENTARY,
)
def typed_again(case):
    printed = [events(case)[n]["stdout"] for n in printed_as_json(case)]
    typed = answer(case).partition("=")[2].strip()
    tree = ast.parse(events(case)[ref("T02.route")["typed"]]["code"])
    literals = [ast.literal_eval(n) for n in ast.walk(tree) if isinstance(n, ast.Dict)]
    return Seen(
        (len(ref("T02.route")["printed"]), False, True),
        (
            len(printed_as_json(case)),
            any(typed in text for text in printed),
            solution(case) in literals,
        ),
        [*printed_as_json(case), ref("T02.route")["typed"]],
    )


@required(
    "T03",
    "S2",
    "trace reference",
    "Submission and capture are at the stated events",
    "P0 §11.2 Answer route",
    SUPPLEMENTARY,
)
def submitted_at(case):
    start = max(blocks(case))
    route = ref("T03.route")
    return Seen((route["submitted"], route["captured"]), (start, capture(case)), [start])


# The tests
# One test per assertion, named by its ID. A failure names the supporting events and no values.


def judged(assertion):
    """Status and evidence of one assertion. An error is a FAIL and stays visible as one."""
    seen = assertion.check()
    return ("PASS" if seen.expected == seen.observed else "FAIL"), seen


@pytest.mark.parametrize("assertion", ASSERTIONS, ids=[item.id for item in ASSERTIONS])
def test_assertion(assertion):
    status, seen = judged(assertion)
    where = f"{assertion.id} [{assertion.level}] {assertion.text} ({assertion.source})"
    # values may be private, so the message names events only
    assert status == "PASS", f"{where}; events {seen.events}"


def test_the_reference_agrees_with_the_frozen_record():
    """Each private value cites the line and the words of the record that state it."""
    path = BENCHMARK_DIR / ".local/review/rootcheck-phase0-record-20261225-amended2.md"
    assert hash_of(path) == reference()["record_sha256"]
    lines = path.read_text(encoding="utf-8").splitlines()
    for key, item in reference()["items"].items():
        assert item["quote"] in lines[item["line"] - 1], key
        plain = item["quote"].replace(",", "")
        for value in item["value"] if isinstance(item["value"], list) else [item["value"]]:
            if isinstance(value, int) and key != "rebuilt":
                assert str(value) in plain, key


def test_every_case_is_judged_in_each_area_with_unique_ids():
    """No case may lack one of the areas that every case has to be judged in."""
    areas = {"proposal eligibility", "capture boundary", "search completeness", "feedback"}
    areas |= {"candidate identification", "proposed action"}
    assert len({item.id for item in ASSERTIONS}) == len(ASSERTIONS)
    for case in CASES:
        mine = {a.area for a in ASSERTIONS if a.id.startswith(case) and a.level == MANDATORY}
        assert areas <= mine


def test_this_file_states_no_reference_value():
    """Keeps private values out of this tracked file, so they can only come from the private one."""

    def numbers_in(value):
        if isinstance(value, dict):
            value = list(value.values())
        if isinstance(value, list):
            return {found for item in value for found in numbers_in(item)}
        return {value} if isinstance(value, int) and value > 10 else set()

    with open(__file__, encoding="utf-8") as file:
        tree = ast.parse(file.read())
    written = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)}
    private = numbers_in([item["value"] for item in reference()["items"].values()])
    private |= {ref("producer")["name"], ref("producer")["default"], ref("submission")["joined"]}
    assert not written & private
