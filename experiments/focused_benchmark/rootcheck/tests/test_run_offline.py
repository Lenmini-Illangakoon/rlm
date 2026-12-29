"""The offline entry point on made-up traces, from a listed input to a saved report.
Checks that it repeats the shared analyser, keeps the report's sections apart, gives stable
bytes, refuses bad inputs, never replaces a file and holds no case logic.
"""

import _winapi
import ast
import hashlib
import json
import re
from dataclasses import replace

import pytest
from made_up_trace import POLICY, SUBMIT, MadeUpTrace, build
from test_decide import count_words
from test_feasibility import make
from test_verification import SECOND, audit

from experiments.focused_benchmark.rootcheck import run_offline as module
from experiments.focused_benchmark.rootcheck.decide import decide
from experiments.focused_benchmark.rootcheck.reuse import find_reuse
from experiments.focused_benchmark.rootcheck.trace_reader import (
    HashMismatchError,
    InputError,
    InputKind,
    MalformedTraceError,
    ManifestError,
    MissingInputError,
    TraceReader,
)

REVISION = "0" * 40
PATHS = {
    "recorded_trace": ".local/evidence/made-up/trace.jsonl",
    "constructed_trace": ".local/rootcheck/constructed/made-up/trace.jsonl",
}


def as_lines(rows):
    return "".join(json.dumps(row) + "\n" for row in rows).encode()


def listed(base, rows, kind="recorded_trace", raw=None, sha256=None):
    """A reader for one made-up trace and a made-up tokenizer entry."""
    raw = as_lines(rows) if raw is None else raw
    path = base.joinpath(*PATHS[kind].split("/"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    digest = sha256 or hashlib.sha256(raw).hexdigest()
    entries = [
        {"id": "made-up", "kind": kind, "path": PATHS[kind], "sha256": digest},
        {
            "id": "tokenizer",
            "kind": "tokenizer",
            "path": ".local/tokenizer/" + "0" * 40,
            "sha256": "1" * 64,
        },
    ]
    manifest = base / "manifest.json"
    manifest.write_text(json.dumps({"inputs": entries}), encoding="utf-8")
    return TraceReader(base, manifest)


def report(reader, input_id="made-up", policy=POLICY):
    return module.build_report(input_id, REVISION, reader, policy, count_words)


def rows_of(**options):
    return make(**options).trace.rows


# Shared analyser
# The adapter adds no judgement, so an offline report speaks for the shared code.


def test_the_report_repeats_the_shared_decision(work_dir):
    rows = rows_of()
    found = report(listed(work_dir, rows))["assessed_turn"]
    expected = decide(build(rows), count_words)
    (row,) = expected.rows
    action = found["proposed_action"]
    assert (action["action"], action["reasons"]) == ("HOLD", ["QUALIFYING_RISK"])
    assert action["message"] == expected.message
    assert action["message_tokens"] == expected.selection.plan.tokens
    assert action["selected"] == [row.record.risk_id]
    (shown,) = found["derived_assessment"]["rows"]
    assert shown["record"]["exposure"] == module.plain(row.record.exposure)
    assert shown["question_c"] == module.plain(row.coverage)
    (later,) = found["simulated_feasibility"]
    assert later["question_d"] == module.plain(row.feasibility)


def test_decision_and_reuse_come_only_from_the_shared_functions(work_dir, monkeypatch):
    calls = []

    def seen(name):
        original = getattr(module, name)

        def call(*args, **options):
            calls.append(name)
            return original(*args, **options)

        monkeypatch.setattr(module, name, call)

    for name in ("build_ledger", "decide", "proposal_prefix", "find_reuse"):
        seen(name)
    report(listed(work_dir, rows_of()))
    assert calls == ["build_ledger", "decide", "proposal_prefix", "find_reuse"]


def test_the_adapter_imports_no_single_question():
    """It may read records and call the decision. The questions stay behind `decide`."""
    tree = ast.parse(open(module.__file__, encoding="utf-8").read())
    imported = {
        node.module: {name.name for name in node.names}
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.level == 1
    }
    assert imported == {
        "decide": {"AssessedRow", "Decision", "Qualified", "decide", "effective_proposal"},
        "ledger": {"Ledger", "build_ledger", "proposal_prefix"},
        "models": {"SETTINGS_PATH", "Policy", "load_policy"},
        "reuse": {"Reuse", "find_reuse"},
        "tokens": {"INPUT_ID", "CountTokens", "load_counter"},
        "trace_reader": {"BENCHMARK_DIR", "TRACE_KINDS", "InputError", "InputKind", "TraceReader"},
    }


def test_possible_reuse_is_the_shared_search(work_dir):
    trace = MadeUpTrace()
    trace.block("print('green')", stdout="green\n")
    trace.end_turn()
    trace.block('text = "green"\n' + SUBMIT, captures=["green"], text="green")
    trace.end_turn(selected="green")
    trace.finish("green")
    found = report(listed(work_dir, trace.rows))["assessed_turn"]["derived_assessment"]
    ledger = build(trace.rows)
    expected = find_reuse(module.proposal_prefix(ledger, ledger.proposals[0]))
    assert expected.status == "POSSIBLE_REUSE"
    assert found["possible_reuse"] == module.plain(expected)


# Sections
# Observed facts, derived answers, simulated Question D and the proposal must stay apart.


def keys_in(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from keys_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from keys_in(item)


def test_recorded_simulated_and_proposed_parts_are_separate(work_dir):
    found = report(listed(work_dir, rows_of()))
    turn = found["assessed_turn"]
    simulated = {"margin", "remaining", "reserve", "simulated", "budget_snapshot"}
    for section in ("recorded_evidence", "derived_assessment"):
        assert not simulated & set(keys_in(turn[section]))
        assert not {"action", "message", "d"} & set(keys_in(turn[section]))
    (row,) = turn["simulated_feasibility"]
    assert row["question_d"]["resources"] and all(
        item["simulated"] is True for item in row["question_d"]["resources"]
    )
    bases = {item["basis"] for item in row["question_d"]["conditions"].values()}
    assert bases == {"EXECUTION_EVIDENCE", "SIMULATED_RESOURCES"}
    assert found["intervention"] == {
        "performed": False,
        "answers_suppressed": 0,
        "messages_sent": 0,
    }


def test_the_answer_is_named_by_digest_and_not_repeated(work_dir):
    rows = rows_of()
    found = report(listed(work_dir, rows))["assessed_turn"]["recorded_evidence"]
    content = build(rows).proposals[0].candidate.content
    assert found["answer"] == {
        "sha256": hashlib.sha256(content.encode()).hexdigest(),
        "characters": len(content),
    }
    assert found["capture_id"] != found["last_event_before_cp5"]


def test_earlier_turns_without_a_proposal_stay_visible(work_dir):
    trace = MadeUpTrace()
    trace.end_turn(response="I will look first.")
    trace.block("x = 1", x=1)
    trace.end_turn()
    trace.block('text = "green"\n' + SUBMIT, captures=["green"], text="green")
    trace.end_turn(selected="green")
    trace.finish("green")
    found = report(listed(work_dir, trace.rows))
    assert [turn["turn"] for turn in found["earlier_turns"]] == [1, 2]
    for turn in found["earlier_turns"]:
        assert turn["eligible_proposal"] is False and turn["proposal_id"] is None
        assert turn["proposed_action"]["action"] == "NATIVE"
        assert turn["proposed_action"]["reasons"] == ["NO_ROOT_PROPOSAL"]
        assert turn["derived_assessment"]["candidate_set"] is None  # nothing was searched
    (said,) = found["earlier_turns"][0]["recorded_evidence"]["non_proposals"]
    assert said["kind"] == "PLAIN_TEXT"
    last = found["assessed_turn"]
    assert (last["turn"], last["eligible_proposal"]) == (3, True)
    assert last["derived_assessment"]["candidate_set"] == "EMPTY"
    assert last["proposed_action"]["reasons"] == ["NO_SUPPORTED_RISK_FOUND"]


def test_an_empty_set_a_negative_and_an_uncertain_result_differ(work_dir):
    """A covered risk and an unreadable check must not be reported in the same way."""
    checked = report(listed(work_dir, rows_of(before=audit())))["assessed_turn"]
    assert checked["derived_assessment"]["candidate_set"] == "FOUND"
    assert checked["derived_assessment"]["rows"][0]["question_c"]["state"] == "COVERED"
    assert checked["simulated_feasibility"][0]["state"] == "NOT_EVALUATED"
    assert checked["proposed_action"]["reasons"] == ["CHECK_COVERED"]
    unread = (f"{SECOND}found = [again(t) == k for (w, t), (n, k) in zip(rows, marked)]", {})
    open_row = report(listed(work_dir, rows_of(before=[unread])))["assessed_turn"]
    assert open_row["derived_assessment"]["rows"][0]["question_c"]["state"] == "INDETERMINATE"
    assert open_row["proposed_action"]["reasons"] == ["EVIDENCE_UNCERTAIN"]


def test_a_trace_without_turns_has_no_proposal(work_dir):
    found = report(listed(work_dir, MadeUpTrace().rows))
    assert found["assessed_turn"]["turn"] is None and found["earlier_turns"] == []
    assert found["assessed_turn"]["proposed_action"]["action"] == "NATIVE"


# Stable output
# Saved reports are hashed and judged later, so a second run must give the same bytes.


def test_the_same_input_gives_the_same_bytes(work_dir):
    rows = rows_of()
    first = module.report_bytes(report(listed(work_dir / "one", rows)))
    second = module.report_bytes(report(listed(work_dir / "two", rows)))
    assert first == second and first.endswith(b"}\n") and b"\r" not in first
    text = first.decode()
    assert str(work_dir) not in text and work_dir.name not in text
    assert not re.search(r"[A-Za-z]:\\\\|monotonic|20\d\d-\d\d-\d\d", text)


@pytest.fixture(autouse=True)
def folders(work_dir):
    """Two base folders, to show that a report does not depend on where it was made."""
    for name in ("one", "two"):
        (work_dir / name).mkdir()


def test_only_exact_values_reach_the_report():
    """Floats and unknown types are refused: they have no exact or stable JSON form."""
    assert module.plain({"a": (1, None, True), "b": frozenset({2, 1})}) == {
        "a": [1, None, True],
        "b": [1, 2],
    }
    for value in (0.1, object()):
        with pytest.raises(TypeError):
            module.plain(value)


def test_the_identity_of_code_and_settings_is_reported(work_dir):
    found = report(listed(work_dir, rows_of()))["analyser"]
    assert found["stated_source_revision"] == REVISION
    assert found["policy_revision"] == POLICY.revision
    source = open(module.__file__, "rb").read()
    assert found["modules"]["run_offline.py"] == hashlib.sha256(source).hexdigest()
    assert "decide.py" in found["modules"] and not any("test" in name for name in found["modules"])
    with pytest.raises(ValueError, match="revision"):
        module.build_report("made-up", "HEAD", None, POLICY, count_words)


def test_another_policy_is_visible(work_dir):
    other = replace(POLICY, revision="2" * 64)
    found = report(listed(work_dir, rows_of()), policy=other)
    assert found["analyser"]["policy_revision"] == "2" * 64


# Inputs
# Marks of a constructed trace are reported but must not change the assessment.


MARK = {"status": "inserted", "synthetic": ["result"]}


def marked_rows():
    rows = [dict(row) for row in rows_of()]
    rows[4][module.MARK] = MARK
    return rows


def test_a_constructed_input_is_named_and_its_marks_stay_out_of_the_analysis(work_dir):
    rows = marked_rows()
    found = report(listed(work_dir, rows, "constructed_trace"))
    assert found["input"]["kind"] == "constructed_trace"
    (shown,) = found["constructed_evidence"]["marked_events"]
    assert shown == {
        "event": rows[4]["event"]["event_id"],
        "kind": rows[4]["event"]["kind"],
        **MARK,
    }
    assert found["constructed_evidence"]["unmarked_events"] == len(rows) - 1
    recorded = report(listed(work_dir, rows_of()))
    assert recorded["constructed_evidence"] is None
    assert recorded["assessed_turn"] == found["assessed_turn"]


def test_marks_and_kind_have_to_agree(work_dir):
    with pytest.raises(module.ConstructedMarkError):
        report(listed(work_dir, rows_of(), "constructed_trace"))
    with pytest.raises(module.ConstructedMarkError):
        report(listed(work_dir, marked_rows()))


@pytest.mark.parametrize("input_id", ["unlisted", "tokenizer", "../made-up"])
def test_an_input_that_is_no_listed_trace_is_refused(work_dir, input_id):
    with pytest.raises(ManifestError):
        report(listed(work_dir, rows_of()), input_id)


def test_an_unverified_or_unreadable_input_is_refused_before_analysis(work_dir, monkeypatch):
    monkeypatch.setattr(module, "build_ledger", lambda *_: pytest.fail("analysed"))
    with pytest.raises(HashMismatchError):
        report(listed(work_dir, rows_of(), sha256="3" * 64))
    with pytest.raises(MalformedTraceError):
        report(listed(work_dir, [], raw=b"not json\n"))
    gone = listed(work_dir, rows_of())
    gone.resolve_path(gone.entry("made-up", InputKind.RECORDED_TRACE)).unlink()
    with pytest.raises(MissingInputError):
        report(gone)
    assert issubclass(module.ConstructedMarkError, InputError)


# Files
# Saved reports are evidence and stay inside the report folder.


def test_a_report_is_written_once_and_never_replaced(work_dir):
    path = module.write_report("made-up", "a/b", b"{}\n", work_dir)
    assert path == work_dir / "a" / "b" / "made-up.json" and path.read_bytes() == b"{}\n"
    with pytest.raises(FileExistsError):
        module.write_report("made-up", "a/b", b"[]\n", work_dir)
    assert path.read_bytes() == b"{}\n"


@pytest.mark.parametrize(
    ("input_id", "folder"),
    [
        ("../x", "a"),
        ("a/b", "a"),
        ("", "a"),
        ("x", ".."),
        ("x", "a/../.."),
        ("x", "C:/a"),
        ("x", ""),
    ],
)
def test_a_report_cannot_leave_its_folder(work_dir, input_id, folder):
    with pytest.raises(ValueError):
        module.write_report(input_id, folder, b"{}", work_dir)


def test_a_report_never_goes_through_a_link(work_dir):
    _winapi.CreateJunction(str(work_dir / "one"), str(work_dir / "linked"))
    with pytest.raises(ValueError, match="link"):
        module.write_report("x", "linked", b"{}", work_dir)
    assert not list((work_dir / "one").iterdir())


# No case logic
# Guards against fitting production code to the cases that later judge it.


def test_the_adapter_holds_no_case_logic():
    source = open(module.__file__, encoding="utf-8").read()
    assert not re.search(r"\b[TR]\d{2}\w*", source)  # case and run names
    assert not re.search(r"expected|reference|gold|accept", source, re.IGNORECASE)
    numbers = {
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and type(node.value) is int
    }
    assert numbers == {0, 1, 2}  # empty counts, one more row and the JSON indentation


def test_production_code_never_uses_tests_or_reference_files():
    folder = module.Path(module.__file__).parent
    for path in folder.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert not re.search(
            r"build_fixtures|test_acceptance|reference_values|import conftest", source
        )
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom):
                assert "tests" not in (node.module or "").split(".")
