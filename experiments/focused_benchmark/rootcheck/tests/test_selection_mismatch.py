"""When a native choice of None counts as this run's own hold (Step 11, v3.3 §4.1).
Made-up events only. The ledger and its gap stay as they are, and nothing here starts a process.
"""

import ast
import subprocess
import sys
from dataclasses import replace

import native_checks
import pytest
from made_up_trace import POLICY, MadeUpTrace, build

from experiments.focused_benchmark.rootcheck.ledger import GapCode
from experiments.focused_benchmark.rootcheck.mock_intervention import (
    BlockAnswer,
    EvidenceError,
    IntegrityError,
    Intervention,
    Suppression,
    block_answers,
    read_mismatches,
    turns_left,
)

WRITE = 'answer["content"] = "{}"\nanswer["ready"] = True\n'


def held_run(selected=None, first="one", second="two", drop=()):
    """Two answering blocks, a native choice, then a second turn that submits again."""
    trace = MadeUpTrace()
    trace.block(WRITE.format(first), captures=[first])
    trace.block(WRITE.format(second), captures=[second])
    trace.end_turn(selected=selected)
    trace.block(WRITE.format("one"), captures=["one"])
    trace.end_turn(selected="one")
    trace.finish("one")
    for kind, name in drop:
        next(r["event"] for r in trace.rows if r["event"]["kind"] == kind).pop(name)
    return build(trace.rows)


def suppression(ledger, **changes):
    """The evidence that the adapter would have saved for the first turn of this run."""
    found = Suppression(
        run=ledger.run,
        root=ledger.root,
        turn=1,
        iteration_num=0,
        max_iterations=2,
        remaining_turns=1,
        proposal_id="proposal:1",
        capture_id=ledger.blocks[0].capture_ids[-1],
        blocks=block_answers(ledger, 1),
        message="message",
        applied=True,
    )
    return replace(found, **changes)


def test_a_demonstrated_hold_explains_the_gap_and_the_gap_stays():
    ledger = held_run()
    (gap,) = [g for g in ledger.gaps if g.code is GapCode.SELECTION_MISMATCH]
    (reading,) = read_mismatches(ledger, suppression(ledger))
    assert (reading.event_id, reading.authorised, reading.against) == (gap.event_id, True, ())
    assert gap in ledger.gaps


CHANGED = {
    "run": {"run": "other"},
    "root": {"root": "other"},
    "turn": {"turn": 2},
    "proposal": {"proposal_id": "proposal:2"},
    "capture": {"capture_id": "made-up:e00099"},
}


@pytest.mark.parametrize("fact", list(CHANGED))
def test_wrong_identities_are_rejected(fact):
    ledger = held_run()
    (reading,) = read_mismatches(ledger, suppression(ledger, **CHANGED[fact]))
    assert (reading.authorised, reading.against) == (False, (fact,))


@pytest.mark.parametrize("change", ["order", "text", "missing block", "capture of a block"])
def test_changed_originals_are_rejected(change):
    ledger = held_run()
    one, two = block_answers(ledger, 1)
    blocks = {
        "order": (two, one),
        "text": (one, replace(two, answer="")),
        "missing block": (one,),
        "capture of a block": (one, replace(two, capture_id=one.capture_id)),
    }[change]
    (reading,) = read_mismatches(ledger, suppression(ledger, blocks=blocks))
    assert (reading.authorised, reading.against) == (False, ("original answers",))


def test_another_choice_than_none_is_rejected():
    ledger = held_run(selected="two")
    (reading,) = read_mismatches(ledger, suppression(ledger))
    assert (reading.authorised, reading.against) == (False, ("nothing selected",))


def test_a_missing_selection_field_is_no_evidence_of_none():
    ledger = held_run(drop=[("iteration_selection", "selected")])
    (reading,) = read_mismatches(ledger, suppression(ledger))
    assert (reading.authorised, reading.against) == (False, ("nothing selected",))


@pytest.mark.parametrize("proof", [None, "prepared only"])
def test_without_a_proven_suppression_the_gap_stays_unexplained(proof):
    ledger = held_run()
    done = None if proof is None else suppression(ledger, applied=False)
    (reading,) = read_mismatches(ledger, done)
    assert (reading.authorised, reading.against) == (False, ("no suppression is shown",))


def test_a_mismatch_in_another_turn_of_a_held_run_is_not_excused():
    trace = MadeUpTrace()
    for selected in (None, None):
        trace.block(WRITE.format("one"), captures=["one"])
        trace.end_turn(selected=selected)
    ledger = build(trace.rows)
    first, second = read_mismatches(ledger, suppression(ledger))
    assert (first.authorised, second.authorised) == (True, False)
    assert {"turn", "proposal", "capture", "original answers"} == set(second.against)


def test_a_run_without_a_mismatch_has_no_reading():
    ledger = held_run(selected="one")
    assert read_mismatches(ledger, suppression(ledger)) == ()


# Preparation


def test_the_answers_of_a_turn_keep_none_empty_text_and_order():
    trace = MadeUpTrace()
    trace.block("x = 1", x=1)
    trace.block(WRITE.format(""), captures=[""])
    trace.block(WRITE.format("two"), captures=["two"])
    ledger = build(trace.rows)
    ids = [block.id for block in ledger.blocks]
    captures = [block.capture_ids[-1:] for block in ledger.blocks]
    assert block_answers(ledger, 1) == (
        BlockAnswer(ids[0], None, None),
        BlockAnswer(ids[1], "", captures[1][0]),
        BlockAnswer(ids[2], "two", captures[2][0]),
    )


def test_an_answer_without_its_capture_or_record_stops_the_preparation():
    trace = MadeUpTrace()
    start = trace.emit("python_start", code="x = 1", phase="execution")
    trace.result(start, final_answer="one")
    with pytest.raises(EvidenceError, match="no capture"):
        block_answers(build(trace.rows), 1)
    trace.rows[-1]["event"].pop("final_answer")
    with pytest.raises(EvidenceError, match="no recorded answer"):
        block_answers(build(trace.rows), 1)


@pytest.mark.parametrize(
    ("allowance", "index", "left"),
    [
        (5, 3, 1),
        (4, 3, 0),
        (1, 0, 0),
        (30, 0, 29),
        (None, 3, None),
        (True, 0, None),
        ("5", 3, None),
    ],
)
def test_native_turns_left(allowance, index, left):
    assert turns_left(allowance, index) == left


class Refusing:
    """A block result that keeps its cleared answer."""

    final_answer = property(lambda self: None, lambda self, value: None)


def test_a_rollback_that_cannot_be_shown_is_an_integrity_failure():
    ledger = held_run()
    with pytest.raises(IntegrityError):
        Intervention.put_back([Refusing(), Refusing()], suppression(ledger))


def test_an_unknown_allowance_leaves_the_proposal_and_the_hold(monkeypatch):
    """No live case can have an unknown allowance, so the branch is tested by itself."""
    from experiments.focused_benchmark.rootcheck.intervention import HoldState
    from experiments.focused_benchmark.rootcheck.mock_hold import WatchedTurn

    adapter, written = Intervention(POLICY, len, "none"), {}
    adapter.hold = HoldState("made-up")
    adapter.decision = type("Proposed", (), {"proposal_id": "proposal:1"})
    monkeypatch.setattr(adapter, "write", written.__setitem__)
    adapter.carry_out(None, 3, adapter.decision, WatchedTurn(4, 0))
    record = written["hold-not-applied"]
    assert (record["reason"], record["remaining_turns"]) == ("TURNS_UNKNOWN", None)
    assert not adapter.hold.consumed and adapter.suppression is None


def test_loading_the_adapter_loads_no_native_or_provider_module(work_dir):
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "import experiments.focused_benchmark.rootcheck.mock_intervention; "
        "names = {name.partition('.')[0] for name in sys.modules}; "
        "print(sorted(names & {'rlm', 'dotenv', 'openai', 'anthropic', 'google', 'portkey_ai'}))"
    )
    root = str(native_checks.BENCHMARK_DIR.parents[1])
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", code, root],
        env=native_checks.child_environment(work_dir),
        cwd=work_dir,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert ast.literal_eval(done.stdout) == []
