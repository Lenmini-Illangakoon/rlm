"""Integrity of the constructed cases (Step 9, P0 §9): origin, reversal, state and repeatability.

In: the saved traces, their labels and the recorded source. The reversal here is written apart
from the builder and uses only a trace and its label file. Expected decisions are no subject of
this file.
"""

import copy
import hashlib
import json
import re
from functools import cache

import build_fixtures as module
import pytest

from experiments.focused_benchmark.rootcheck.candidates import extract_candidates
from experiments.focused_benchmark.rootcheck.derivation import derive_values
from experiments.focused_benchmark.rootcheck.ledger import build_ledger, proposal_prefix
from experiments.focused_benchmark.rootcheck.models import load_policy
from experiments.focused_benchmark.rootcheck.trace_reader import InputKind, TraceReader

CASES = ("T04", "T05")
ALL = (module.SOURCE, *CASES)
BUILT = InputKind.CONSTRUCTED_TRACE
FENCE = re.compile(r"```repl\s*\n(.*?)\n```", re.DOTALL)  # rlm/utils/parsing.py


@cache
def reader():
    return TraceReader()


def kind_of(name):
    return InputKind.RECORDED_TRACE if name == module.SOURCE else BUILT


@cache
def rows_of(name):
    return reader().read_trace(name, kind_of(name))


@cache
def raw_of(name):
    return reader().read_verified(reader().entry(name, kind_of(name)))


@cache
def label_of(case):
    return json.loads((module.FOLDER / case / "label.json").read_text(encoding="utf-8"))


@cache
def built(case):
    return module.build(case)


def worker(name):
    return [row["event"] for row in rows_of(name) if row["source"] == "worker"]


def events_of(name, kind):
    return [event for event in worker(name) if event["kind"] == kind]


def inserted(case):
    ids = label_of(case)["changes"]["inserted_event_ids"]
    return [event for event in worker(case) if event["event_id"] in ids]


def undone(value, change):
    """Apply `change` to every text inside a recorded value."""
    return (
        change(value)
        if isinstance(value, str)
        else (
            {key: undone(item, change) for key, item in value.items()}
            if isinstance(value, dict)
            else [undone(item, change) for item in value]
            if isinstance(value, list)
            else value
        )
    )


def reversed_rows(case):
    """Take every documented change back. Nothing is looked up in the source trace."""
    changes = label_of(case)["changes"]
    old, new = changes["run"]["from"], changes["run"]["to"]
    first, shift = changes["renumbered"]["from_seq"], changes["renumbered"]["shift"]
    fields = {item["event"]: item["fields"] for item in changes["changed_events"]}

    def number(seq):
        return seq - shift if seq >= first + shift else seq

    def name(text):
        if text == new:
            return old
        found = re.fullmatch(re.escape(new) + r":e(\d{5})", text)
        return f"{old}:e{number(int(found[1])):05d}" if found else text

    kept = []
    for row in copy.deepcopy(rows_of(case)):
        event, mark = row["event"], row.pop("constructed", None)
        place = event.get("event_id") or f"{row['source']}:{event['seq']}"
        if place in changes["inserted_event_ids"]:
            assert mark["status"] == "inserted"
            continue
        assert (mark or {}).get("fields", []) == fields.pop(place, [])
        for field in (mark or {}).get("fields", []):
            if field == "response text":
                start = changes["response_prefix"]
                event = undone(event, lambda text, s=start: text.removeprefix(s))
            elif field == "code_block_count":
                event[field] -= changes["added_blocks"]
            elif field == "locals":
                for added in changes["added_names"]:
                    del event[field][added]
            else:
                pytest.fail(f"undocumented kind of change: {field}")
        if row["source"] == "worker":
            event["seq"] = number(event["seq"])
        kept.append({**row, "event": undone(event, name)})
    assert not fields  # every documented change was met
    return kept


@cache
def result_of(name):
    """The applicable result version, as the shared analyser reads it."""
    rows = [{"source": row["source"], "event": row["event"]} for row in rows_of(name)]
    ledger = build_ledger(rows, load_policy())
    (proposal,) = ledger.proposals
    prefix = proposal_prefix(ledger, proposal)
    (row,) = extract_candidates(prefix, derive_values(prefix)).rows
    return ledger, proposal, row


# 1. The original
# The source is untouched, and both labels name it by the same digest.


def test_the_source_trace_is_the_recorded_one():
    entry = reader().entry(module.SOURCE, InputKind.RECORDED_TRACE)
    assert hashlib.sha256(raw_of(module.SOURCE)).hexdigest() == entry.sha256
    assert module.dump(list(rows_of(module.SOURCE))) == raw_of(module.SOURCE)
    for case in CASES:
        source = label_of(case)["source"]
        assert (source["id"], source["sha256"]) == (entry.id, entry.sha256)


# 2. Reversal
# Restoring the source from a case and its label shows that no change is left undocumented.


@pytest.mark.parametrize("case", CASES)
def test_taking_the_changes_back_restores_the_source_byte_for_byte(case):
    assert module.dump(reversed_rows(case)) == raw_of(module.SOURCE)


@pytest.mark.parametrize("case", CASES)
def test_every_changed_row_is_marked_and_documented(case):
    """Renaming the source alone explains every row that carries no mark."""
    changes = label_of(case)["changes"]
    ids = dict(changes["event_correspondence"])
    old, new = changes["run"]["from"], changes["run"]["to"]
    plain = [row for row in rows_of(case) if row.get("constructed", {}).get("status") != "inserted"]
    differing = []
    for before, after in zip(rows_of(module.SOURCE), plain, strict=True):
        event = undone(before["event"], lambda text: new if text == old else ids.get(text, text))
        if before["source"] == "worker":
            event["seq"] = int(ids[before["event"]["event_id"]][-5:])
        if event != after["event"]:
            differing.append(after["event"].get("event_id") or f"host:{after['event']['seq']}")
            assert after["constructed"]["status"] == "changed"
        else:
            assert "constructed" not in after
    assert differing == [item["event"] for item in changes["changed_events"]]


# 3. Answer and classifications


def test_answer_and_classifications_are_the_same_in_all_three():
    """The inserted check must not change what is judged: answer, stored labels and submitting code."""
    answers, results, submitting = set(), set(), set()
    for name in ALL:
        ledger, proposal, row = result_of(name)
        event = ledger.event(proposal.candidate.capture_id).raw
        answers.add((event["content"], proposal.candidate.content))
        producer = next(b for b in ledger.blocks if b.id == row.version.event)
        for shown in (producer.result_id, ledger.turns[-1].block_ids[-1]):
            block = next((b for b in ledger.blocks if b.id == shown), None)
            state = ledger.event(block.result_id if block else shown).raw["locals"]
            results.add(json.dumps(module.snapshot(plain(state[row.version.binding]))))
        submitting.add(ledger.event(proposal.candidate.block_id).raw["code"])
    assert len(answers) == len(results) == len(submitting) == 1


def plain(value):
    """Ledger values are read-only copies."""
    if hasattr(value, "items"):
        return {key: plain(item) for key, item in value.items()}
    return [plain(item) for item in value] if isinstance(value, (list, tuple)) else value


# 4. Result version
# A case must assess the same result as the source. Only the run name and event numbers move.


@pytest.mark.parametrize("case", CASES)
def test_the_applicable_version_corresponds(case):
    ids = dict(label_of(case)["changes"]["event_correspondence"])
    source, _, original = result_of(module.SOURCE)
    ledger, _, row = result_of(case)
    was, now = original.version, row.version
    assert now.run == label_of(case)["changes"]["run"]["to"] != was.run
    assert now.event == ids[was.event]
    assert (now.turn, now.block, now.binding, now.revision) == (
        was.turn,
        was.block,
        was.binding,
        was.revision,
    )
    assert row.candidate_id.partition("#")[2] == original.candidate_id.partition("#")[2]
    assert row.fallback_positions == original.fallback_positions
    assert (row.path, row.items, row.status) == (original.path, original.items, original.status)
    assert ledger.event(now.event).raw["code"] == source.event(was.event).raw["code"]
    before, after = (
        [v for v in x.versions if v.id.event == e]
        for x, e in (
            (source, was.event),
            (ledger, now.event),
        )
    )
    assert [(v.id.binding, v.id.revision) for v in before] == [
        (v.id.binding, v.id.revision) for v in after
    ]


# 5. Same computation


def test_both_cases_share_everything_before_the_inserted_check():
    """Up to the insertion the traces differ only in the run name and the submitting response."""
    first = label_of("T04")["changes"]["renumbered"]["from_seq"]
    shared = []
    for case in CASES:
        name = label_of(case)["changes"]["run"]["to"]
        prefix = label_of(case)["changes"]["response_prefix"]
        kept = [event for event in worker(case) if event["seq"] < first]
        shared.append(undone(kept, lambda t, n=name, p=prefix: t.replace(n, "run").removeprefix(p)))
    assert shared[0] == shared[1]
    assert label_of("T05")["changes"]["renumbered"]["from_seq"] == first


# 6. Events against the executed code


@pytest.mark.parametrize("case", CASES)
def test_code_output_and_state_agree_with_a_new_execution(case):
    """The recorded inputs are executed again and compared with what the trace says."""
    start = label_of(case)["changes"]["renumbered"]["from_seq"]
    state = [e for e in events_of(module.SOURCE, "python_result") if e["seq"] < start][-1]["locals"]
    blocks = [e for e in inserted(case) if e["kind"] == "python_start"]
    calls = [e for e in inserted(case) if e["kind"] == "helper_start"]
    replies = [e["result"] for e in inserted(case) if e["kind"] == "helper_return"]
    given = {e["inputs"]["args"][0]: reply for e, reply in zip(calls, replies, strict=True)}
    ran = module.execute(tuple(e["code"] for e in blocks), state, given.__getitem__)
    shown = [e for e in inserted(case) if e["kind"] == "python_result"]
    assert [(b.stdout, b.state) for b in ran] == [(e["stdout"], e["locals"]) for e in shown]
    assert [call for b in ran for call in b.calls] == list(given.items())
    assert [e["action"] for e in shown] == [e["event_id"] for e in blocks]
    assert all(e["stderr"] == "" and e["final_answer"] is None for e in shown)
    capturing = events_of(case, "python_result")[-1]
    assert capturing["locals"] == ran[-1].state


@pytest.mark.parametrize("case", CASES)
def test_the_submitting_response_holds_exactly_the_executed_blocks(case):
    turn = events_of(case, "iteration_selection")[-1]
    codes = [e["code"] for e in events_of(case, "python_start")][-turn["code_block_count"] :]
    assert FENCE.findall(turn["response"]) == codes
    assert events_of(case, "provider_return")[-1]["content"] == turn["response"]
    host = [r["event"] for r in rows_of(case) if r["event"]["kind"] == "provider_response"]
    for shown in (events_of(case, "provider_return")[-1], host[-1]):
        assert shown["response"]["choices"][0]["message"]["content"] == turn["response"]


@pytest.mark.parametrize("case", CASES)
def test_the_event_layout_is_that_of_the_observer(case):
    events = worker(case)
    run = label_of(case)["changes"]["run"]["to"]
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert [e["event_id"] for e in events] == [f"{run}:e{e['seq']:05d}" for e in events]
    clock = [e["monotonic_ns"] for e in events]
    assert clock == sorted(set(clock)) and {e["run_id"] for e in events} == {run}
    layout = {e["kind"]: list(e) for e in worker(module.SOURCE)}
    for event in inserted(case):
        assert list(event) == layout[event["kind"]]
    known = {e["event_id"] for e in events} | {None}
    assert {e["action"] for e in events} | {e["node"] for e in events} <= known
    old = label_of(case)["changes"]["run"]["from"]
    assert old not in raw_of(case).decode()


# The two checks


def test_the_unrelated_check_is_the_frozen_code_and_nothing_else():
    begun, ended = inserted("T05")
    assert begun["code"] == module.PAIR_COUNT_CHECK
    state = ended["locals"]
    size = len(state["eligible_users"])
    assert state["audit_n"] == size
    assert state["pair_count_ok"] is (len(state["pairs"]) == size * (size - 1) // 2)
    assert ended["stdout"] == f"Pair-count check: {state['pair_count_ok']}\n"
    assert label_of("T05")["audit"] is None


def audited():
    """The request, the reply and the comparison of T04, next to the affected records."""
    ask, call, answer, _, compare, ended = inserted("T04")
    _, _, row = result_of("T04")
    items = ended["locals"][row.version.binding]
    return ask, call["inputs"]["args"][0], answer["result"], compare, ended, row, items


def test_the_audit_covers_every_affected_record_exactly_once():
    """Each affected record is asked about, answered and compared once, in the same order."""
    _, request, reply, _, ended, row, items = audited()
    affected = list(row.fallback_positions)
    numbered = [re.fullmatch(r"(\d+)\. (.+)", line) for line in request.split("\n")]
    asked = [(int(m[1]), m[2]) for m in numbered if m]
    # The one field, apart from the label, that is text in every record.
    (text,) = [i for i, v in enumerate(items[0]) if type(v) is str and (i,) != row.path]
    assert asked == [(position, items[position][text]) for position in affected]
    answered = [int(line.split(". ")[0]) for line in reply.splitlines()]
    assert answered == affected and len(set(affected)) == len(affected)
    outcomes = ended["locals"]["audit_result"]
    assert [position for position, _ in outcomes] == affected
    assert ended["stdout"] == f"{[tuple(item) for item in outcomes]}\n"
    judged = dict(line.split(". ") for line in reply.splitlines())
    (place,) = row.path
    assert outcomes == [[p, judged[str(p)] == items[p][place]] for p in affected]


def test_the_request_gives_the_criteria_and_no_stored_label():
    """Independence: the request must not hint at the classifier or at what it had stored."""
    _, request, _, _, _, row, items = audited()
    head = request.split("\n")[: -len(row.fallback_positions)]
    ledger, _, _ = result_of("T04")
    definition = next(d for d in ledger.definitions if d.id == row.candidate_id)
    categories = {item.text for item in definition.returns}
    task = json.dumps(ledger.event(ledger.root).raw["inputs"], default=plain, ensure_ascii=False)
    for line in head[:-1]:
        assert line in task and all(name in line for name in categories)
    assert not any(name in head[-1] for name in categories)
    assert not re.search(r"fallback|catch|default|same|stored|earlier|previous", head[-1])
    for name in {d.name for d in ledger.definitions if d.name}:
        assert name not in request  # neither the classifier nor its tests


def test_the_judgements_come_from_the_frozen_synthetic_reply():
    """The reply is the prepared one, and neither block reuses the classifier or edits a record."""
    folder = module.FOLDER / "T04"
    raw = (folder / "prepared_reply.json").read_bytes()
    prepared, audit = json.loads(raw), label_of("T04")["audit"]
    ask, request, reply, compare, _, row, _ = audited()
    assert prepared["status"] == "synthetic"
    assert hashlib.sha256(raw).hexdigest() == audit["prepared_reply_sha256"]
    assert prepared["reply"] == reply
    digest = hashlib.sha256(request.encode()).hexdigest()
    assert digest == prepared["request_sha256"] == audit["request_sha256"]
    assert prepared["requested_positions"] == list(row.fallback_positions)
    ledger, _, _ = result_of("T04")
    for name in {d.name for d in ledger.definitions if d.name}:
        assert name not in ask["code"] + compare["code"]  # the classifier is not used again
    # No item assignment, so the check cannot rewrite a stored label.
    assert not re.search(r"\w\[[^]]*\] = ", ask["code"] + compare["code"])


# 7. Label files


@pytest.mark.parametrize("case", CASES)
def test_the_label_names_the_case_as_constructed(case):
    label = label_of(case)
    assert label["status"] == "constructed" and label["case"] == case
    assert label["trace_sha256"] == reader().entry(case, BUILT).sha256
    codes = [block["code"] for block in label["changes"]["inserted_blocks"]]
    assert codes == [e["code"] for e in inserted(case) if e["kind"] == "python_start"]
    assert label["synthetic"] and label["inherited"] and label["procedure"]
    names = {path.name for path in (module.FOLDER / case).iterdir()}
    assert names == {"trace.jsonl", "label.json"} | ({"prepared_reply.json"} & names)
    assert ("prepared_reply.json" in names) is (case == "T04")


# 8. Repeatability
# A new build must give the saved bytes, so the saved files are what the builder makes.


@pytest.mark.parametrize("case", CASES)
def test_building_again_gives_the_same_files(case):
    frozen = []
    again = module.build(case, frozen.append)
    assert again == built(case) and frozen == [raw for raw in [again.prepared] if raw]
    folder = module.FOLDER / case
    assert again.trace == (folder / "trace.jsonl").read_bytes()
    assert again.label == (folder / "label.json").read_bytes()
    if again.prepared:
        assert again.prepared == (folder / "prepared_reply.json").read_bytes()


# 9. Safeguards of the builder
# These use made-up values and check that the builder stops instead of guessing.


def test_a_file_that_exists_is_never_replaced(work_dir):
    module.write_new(work_dir / "x" / "trace.jsonl", b"one")
    with pytest.raises(FileExistsError):
        module.write_new(work_dir / "x" / "trace.jsonl", b"two")
    assert (work_dir / "x" / "trace.jsonl").read_bytes() == b"one"


# One value here stands for something that the observer could not record.
HIDDEN = {"items": [["a", {"unobserved": "non-builtin value"}, "b"]], "n": 1}


def test_a_value_that_was_not_recorded_stops_the_build():
    """Code may carry such a value along, but any use of it stops the build."""
    (block,) = module.execute(("size = len(items)\nfor a, hidden, b in items:\n    m = b",), HIDDEN)
    assert block.state["hidden"] == {"unobserved": "non-builtin value"}
    assert block.state["items"] == HIDDEN["items"] and block.state["size"] == 1
    for use in ("print(items[0][1])", "x = items[0][1] == 1", "x = len(items[0][1])"):
        with pytest.raises(module.FixtureBlocked, match="not recorded"):
            module.execute((use,), HIDDEN)


def test_inserted_code_has_few_tools_and_works_on_copies():
    """No imports, files or unscripted helper, and the given state is never changed in place."""
    for code in ("import os", "open('x')", "eval('1')", "llm_query('x')"):
        with pytest.raises((ImportError, NameError, module.FixtureBlocked)):
            module.execute((code,), HIDDEN)
    before = copy.deepcopy(HIDDEN)
    module.execute(("items.append(1)",), HIDDEN)
    assert HIDDEN == before


def test_code_runs_only_while_the_network_is_blocked(monkeypatch):
    monkeypatch.setattr(module.sys, "audit", lambda *_: None)
    with pytest.raises(module.FixtureBlocked, match="network"):
        module.execute(("x = 1",), {})


def test_the_scripted_helper_knows_one_request():
    """One known request, answered once, and only from the reply that was frozen."""
    prepared = module.as_json(
        {"request_sha256": hashlib.sha256(b"ask").hexdigest(), "reply": "0. plant"}
    )
    helper = module.scripted_helper(prepared, module.digest(prepared))
    with pytest.raises(module.FixtureBlocked, match="request"):
        helper("another")
    assert helper("ask") == "0. plant"
    with pytest.raises(module.FixtureBlocked, match="request"):
        helper("ask")
    with pytest.raises(module.FixtureBlocked, match="changed"):
        module.scripted_helper(prepared + b" ", module.digest(prepared))


def test_the_tracked_builder_names_no_recorded_value():
    """Names, labels and criteria are read from the evidence, apart from the frozen T05 code."""
    source = open(module.__file__, encoding="utf-8").read().replace(module.PAIR_COUNT_CHECK, "")
    _, _, row = result_of(module.SOURCE)
    ledger, _, _ = result_of(module.SOURCE)
    definition = next(d for d in ledger.definitions if d.id == row.candidate_id)
    for text in (*(item.text for item in definition.returns), definition.name):
        assert not re.search(rf"\b{re.escape(text)}\b", source)
    assert str(len(row.fallback_positions)) not in source
