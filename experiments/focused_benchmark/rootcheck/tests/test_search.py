"""When a search for classification producers is complete, and when it is not (P0 §2.2)."""

import pytest
from made_up_trace import SUBMIT, MadeUpTrace, build

from experiments.focused_benchmark.rootcheck.ledger import proposal_prefix
from experiments.focused_benchmark.rootcheck.search import SearchGapReason, search_window
from experiments.focused_benchmark.rootcheck.trace_reader import TraceReader
from experiments.focused_benchmark.rootcheck.versions import ChangeReason, VersionStatus

CLASSIFIER = 'def tag(q):\n    if "x" in q:\n        return "a"\n    return "b"\n'


@pytest.fixture
def trace():
    return MadeUpTrace()


def search(trace):
    return search_window(build(trace.rows))


def gap_reasons(result):
    return {gap.reason for gap in result.gaps}


# Complete searches


@pytest.mark.parametrize(
    "code",
    [
        CLASSIFIER + 'kind = tag("x")',
        "def outer(q):\n    def inner(r):\n        return r\n    return inner(q)\nx = outer(1)",
        "import re, json, math\nx = re.findall(p, json.dumps(a))\ny = math.floor(z)",
        "pick = lambda q: q\nx = sorted(rows, key=pick)",
        CLASSIFIER + "x = list(map(tag, rows))",
        'x = llm_query("p")\nSHOW_VARS()',
        "class A:\n    def run(self, q):\n        return self.step(q)\n"
        "    def step(self, q):\n        return q\nx = A().run(1)",
        "from math import *\nx = floor(y)",
        'import re\nx = re.sub(p, "", text)',
    ],
    ids=[
        "resolved-call",
        "nested",
        "libraries",
        "callback",
        "function-callback",
        "harness",
        "methods",
        "library-star-import",
        "replacement-text",
    ],
)
def test_complete_search(trace, code):
    trace.block(code)
    result = search(trace)
    assert result.gaps == () and result.complete


@pytest.mark.parametrize(
    "code",
    [
        "while x:\n    x -= 1",
        "x = {k: v for k, v in a.items() if v} if b else a[1:]",
        "import time\nstart = time.time()",
        'rlm_query("p", "c")',
    ],
    ids=["loop", "expressions", "library-without-data", "unused-reply"],
)
def test_unrelated_unsupported_code_keeps_the_search_complete(trace, code):
    trace.block(code)
    assert search(trace).complete


def test_definition_that_nothing_uses_is_listed_but_adds_no_gap(trace):
    trace.block("def spare(q):\n    return unknown(q)")
    result = search(trace)
    assert result.complete
    assert len(result.definitions) == 1 and result.reachable_ids == ()


def test_definition_in_a_failed_block_is_still_listed(trace):
    trace.block(CLASSIFIER + "fail()", stderr="\nNameError: made up")
    result = search(trace)
    assert [item.returns_category for item in result.definitions] == [True]


# Incomplete searches


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ("exec(text)", SearchGapReason.OPAQUE_CODE),
        ("x = eval(text)", SearchGapReason.OPAQUE_CODE),
        ("run = exec\nrun(text)", SearchGapReason.OPAQUE_CODE),
        ("import builtins\nbuiltins.exec(text)", SearchGapReason.OPAQUE_CODE),
        ("m = __import__(name)", SearchGapReason.OPAQUE_CODE),
        ("def f(t):\n    return eval(t)\nx = f(text)", SearchGapReason.OPAQUE_CODE),
        ("x = missing(rows)", SearchGapReason.UNRESOLVED_CALL),
        ("x = table[0](rows)", SearchGapReason.UNRESOLVED_CALL),
        ("def f(g, q):\n    return g(q)\nx = f(h, rows)", SearchGapReason.UNRESOLVED_CALL),
        ("import sklearn\nx = sklearn.predict(rows)", SearchGapReason.UNRECOGNISED_LIBRARY),
        ("from other import tag\nx = tag(rows)", SearchGapReason.UNRECOGNISED_LIBRARY),
        ("from other import tag\nx = map(tag, rows)", SearchGapReason.UNRECOGNISED_LIBRARY),
        ("x = llm_query_batched(prompts)", SearchGapReason.UNRECOGNISED_HARNESS),
        ('x = rlm_query("p", rows)', SearchGapReason.UNRECOGNISED_HARNESS),
        ("x = rlm_query_batched(prompts)", SearchGapReason.UNRECOGNISED_HARNESS),
        ("x = map(rlm_query, prompts)", SearchGapReason.UNRECOGNISED_HARNESS),
        ("ask = rlm_query\nx = ask(rows)", SearchGapReason.UNRECOGNISED_HARNESS),
        ("def f(q):\n    return rlm_query(q)\nx = f(rows)", SearchGapReason.UNRECOGNISED_HARNESS),
        ("import re\nx = re.sub(p, missing, text)", SearchGapReason.UNRESOLVED_CALL),
        ("fn = table[0]\nx = list(map(fn, rows))", SearchGapReason.UNRESOLVED_CALL),
        ("x = max(rows, key=missing)", SearchGapReason.UNRESOLVED_CALL),
        ("from other import *\nx = tag(rows)", SearchGapReason.UNRESOLVED_CALL),
        (CLASSIFIER + "from other import *\nx = tag(rows)", SearchGapReason.REBOUND_NAME),
        (CLASSIFIER + "from other import *\nx = sorted(rows)", SearchGapReason.REBOUND_NAME),
    ],
)
def test_incomplete_search(trace, code, reason):
    trace.block(code)
    result = search(trace)
    assert reason in gap_reasons(result)
    assert not result.complete


@pytest.mark.parametrize(
    ("rebinding", "reason"),
    [
        ("tag = table[0]", SearchGapReason.UNRESOLVED_CALL),
        ("if flag:\n    tag = other[0]", SearchGapReason.REBOUND_NAME),
        ("for tag in tools:\n    pass", SearchGapReason.REBOUND_NAME),
    ],
    ids=["replaced", "conditional", "loop"],
)
def test_reassigned_name_is_not_relied_on(trace, rebinding, reason):
    trace.block(CLASSIFIER)
    trace.block(rebinding, tag={"unobserved": "non-builtin value"})
    trace.block("x = tag(rows)")
    result = search(trace)
    assert gap_reasons(result) == {reason}


def test_missing_block_is_a_gap(trace):
    trace.block("x = 1", x=1)
    trace.blocks_in_turn = 2
    trace.end_turn()
    assert gap_reasons(search(trace)) == {SearchGapReason.MISSING_BLOCK}


def test_missing_events_are_a_gap(trace):
    trace.block("x = 1", x=1)
    trace.block("y = 1", y=1)
    del trace.rows[3:5]
    assert SearchGapReason.MISSING_BLOCK in gap_reasons(search(trace))


def test_parse_failure_is_a_gap_unless_nothing_ran(trace):
    trace.block("x = = 1", stderr="\nSyntaxError: made up")
    assert search(trace).complete
    trace.block("y = = 1")
    assert gap_reasons(search(trace)) == {SearchGapReason.PARSE_FAILURE}


def test_missing_helper_result_is_a_gap(trace):
    start = trace.emit("python_start", code='x = llm_query("p")', phase="execution")
    trace.emit("helper_start", action=start, helper="_llm_query", inputs={}, route="", batch=False)
    trace.result(start, x="reply")
    assert gap_reasons(search(trace)) == {SearchGapReason.MISSING_HELPER_RESULT}


# Opaque replies used as labels


@pytest.mark.parametrize("reply", ["a, b", "Error: RLM query failed - made up"])
def test_child_reply_used_as_labels_proves_nothing(trace, reply):
    """An error string from a failed child is treated exactly like any other reply."""
    trace.block('labels = rlm_query("label these", rows)', labels=reply)
    trace.block("kept = []\nkept.append(labels)", kept=[reply])
    ledger = build(trace.rows)
    resolution = ledger.resolve("labels")
    assert resolution.status is VersionStatus.INDETERMINATE
    assert ChangeReason.UNRESOLVED_CALL in resolution.reasons
    assert ledger.resolve("kept").status is VersionStatus.INDETERMINATE
    result = search_window(ledger)
    assert gap_reasons(result) == {SearchGapReason.UNRECOGNISED_HARNESS}
    assert not result.complete


@pytest.mark.parametrize(
    "code",
    [
        "labels = list(map(rlm_query, rows))",
        "labels = [r for r in rlm_query_batched(rows)]",
        "def ask(q):\n    return rlm_query(q)\nlabels = ask(rows)",
        "ask = llm_query_batched\nlabels = ask(rows)",
        "reply = rlm_query(rows)\nlabels = reply",
    ],
)
def test_child_reply_is_followed_through_other_forms(trace, code):
    trace.block(code, labels=["a"])
    ledger = build(trace.rows)
    assert ledger.resolve("labels").status is VersionStatus.INDETERMINATE
    assert not search_window(ledger).complete


# The proposal window


def test_code_after_the_capture_is_outside_the_window(trace):
    trace.block(f"text = 'A'\n{SUBMIT}exec(text)", captures=["A"], text="A")
    trace.end_turn(selected="A")
    ledger = build(trace.rows)
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    assert search_window(prefix.ledger).complete
    assert not search_window(ledger).complete


@pytest.mark.parametrize("run", ["R02-A2", "R06-A2", "R12"])
def test_recorded_window_can_be_searched(run):
    ledger = build(TraceReader().read_trace(run))
    result = search_window(proposal_prefix(ledger, ledger.proposals[0]).ledger)
    assert len(result.definitions) > 0, "no definitions were read"
