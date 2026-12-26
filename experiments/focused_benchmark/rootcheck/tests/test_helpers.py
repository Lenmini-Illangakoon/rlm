"""Calls to one-line root helpers (owner ruling of 2026-12-26 on P0 §2.1)."""

import pytest
from made_up_trace import SUBMIT, MadeUpTrace, build

from experiments.focused_benchmark.rootcheck.candidates import (
    AttributionReason,
    AttributionStatus,
    extract_candidates,
)
from experiments.focused_benchmark.rootcheck.ledger import proposal_prefix
from experiments.focused_benchmark.rootcheck.versions import ChangeReason, VersionStatus

FAILURE = "\nValueError: made up"
UNSEEN = {"unobserved": "non-builtin value"}
DATE = "from datetime import datetime"
PARSE = "def parse(q):\n    return datetime.strptime(q, '%Y').date()"
OUTSIDE = (ChangeReason.UNSUPPORTED_OPERATION,)
UNRESOLVED = (ChangeReason.HELPER_UNRESOLVED,)


@pytest.fixture
def trace():
    trace = MadeUpTrace()
    trace.block("x = 'a'\nz = 'b'", x="a", z="b")
    return trace


def result(trace):
    found = build(trace.rows).resolve("y")
    assert (found.status is VersionStatus.NO_RECORDED_CHANGE) == (found.reasons == ())
    return found.reasons


def used(trace, *blocks, call="y = h(x)"):
    for code in blocks:
        trace.block(code)
    trace.block(call, y="A")
    return result(trace)


@pytest.mark.parametrize(
    ("definition", "call"),
    [
        ("def h(q):\n    return q.strip().lower()", "y = h(x)"),
        ("def h(q):\n    return int(q)", "y = h(x)"),
        ("def h(q, w):\n    return (w, q)", "y = h(w=x, q=z)"),
        ("def h(q, w='b'):\n    return q == w", "y = h(x)"),
        ("def h(q, /, *, w):\n    return q in w", "y = h(x, w=z)"),
        ("def h(rows, w):\n    return all(w in r for r in rows)", "y = h(x, z)"),
        ("def h(q):\n    return q.strip()", "y = h(h(x))"),
    ],
    ids=["methods", "built-in", "keywords", "default", "kinds", "generator", "nested-call"],
)
def test_one_line_helper_is_supported(trace, definition, call):
    assert used(trace, definition, call=call) == ()


@pytest.mark.parametrize("blocks", [(f"{DATE}\n{PARSE}",), (DATE, PARSE), (f"{PARSE}\n{DATE}",)])
def test_helper_with_an_established_library_name(trace, blocks):
    assert used(trace, *blocks, call="y = parse(x)") == ()


def test_later_rebinding_elsewhere_does_not_reach_the_helper(trace):
    """A function keeps the names of the block that defined it (local_repl.py:577)."""
    assert used(trace, f"{DATE}\n{PARSE}", "datetime = 5", call="y = parse(x)") == ()


@pytest.mark.parametrize(
    "blocks",
    [
        (PARSE,),
        (f"if z:\n    {DATE}\n{PARSE}",),
        (f"{DATE}\nif z:\n    datetime = z\n{PARSE}",),
        (f"{DATE}\n{PARSE}\ndef swap():\n    global datetime\n    datetime = z",),
        (f"{DATE}\nexec(z)\n{PARSE}",),
        (DATE, "exec(z)", PARSE),
        (f"import datetime as d\nd.datetime = z\n{DATE}\n{PARSE}",),
        (f"from os import *\n{DATE}\n{PARSE}\nfrom os import *",),
    ],
    ids=[
        "never-bound",
        "conditional-import",
        "possible-rebinding",
        "rebound-by-a-function",
        "hidden-code",
        "hidden-code-in-an-earlier-block",
        "changed-module",
        "unknown-star-import",
    ],
)
def test_unresolved_library_name_is_indeterminate(trace, blocks):
    assert ChangeReason.HELPER_UNRESOLVED in used(trace, *blocks, call="y = parse(x)")


def test_rebound_library_name_is_indeterminate(trace):
    assert used(trace, f"{DATE}\ndatetime = z\n{PARSE}", call="y = parse(x)") == OUTSIDE


@pytest.mark.parametrize(
    "definition",
    [
        "def h(q):\n    return (q, z)",
        "def h(q):\n    return (q, tag(q))",
        "def h(q):\n    return h(q)",
        "def h(q):\n    w = q.strip()\n    return w",
        "def h(q):\n    'Text.'\n    return q",
        "def h(q):\n    return print(q)",
        "def h(q):\n    return (q.append(1), 2)",
        "def h(q):\n    return list.append(q, 1)",
        "def h(q):\n    return datetime.now()",
        "def h(q, w=[]):\n    return (q, w)",
        "def h(q, w=z):\n    return (q, w)",
        "def h(*q):\n    return q",
        "def h(q):\n    return q + 'a'",
        "def h(q):\n    return (w := q)",
        "def h(q):\n    return q('a')",
        "def h(q):\n    return (all(z in q for z in q), z)",
        "@staticmethod\ndef h(q):\n    return q",
        "async def h(q):\n    return q",
        "h = lambda q: q.strip()",
        "class h:\n    def __init__(self, q):\n        pass",
    ],
    ids=[
        "another-global",
        "another-function",
        "calls-itself",
        "two-statements",
        "docstring",
        "prints",
        "changes-its-argument",
        "changes-through-a-built-in",
        "reads-the-clock",
        "mutable-default",
        "computed-default",
        "any-arguments",
        "unsupported-operation",
        "binds-a-name",
        "calls-its-argument",
        "one-name-two-meanings",
        "decorated",
        "coroutine",
        "lambda",
        "class",
    ],
)
def test_helper_outside_the_limits_is_rejected(trace, definition):
    trace.block("def tag(q):\n    return q.strip()")
    assert ChangeReason.UNSUPPORTED_OPERATION in used(trace, DATE, definition)


SIMPLE = "def h(q, w='b'):\n    return (q, w)"


@pytest.mark.parametrize(
    ("definition", "call"),
    [
        (f"if z:\n    {SIMPLE.replace(chr(10), chr(10) + '    ')}", "y = h(x)"),
        (f"{SIMPLE}\nif z:\n    def h(q):\n        return q", "y = h(x)"),
        (f"{SIMPLE}\nif z:\n    h = z", "y = h(x)"),
        (SIMPLE, "y = z or h(x)"),
        (SIMPLE, "y = x == z == h(x)"),
        (SIMPLE, "y = h()"),
        (SIMPLE, "y = h(x, z, x)"),
        (SIMPLE, "y = h(x, q=z)"),
        (SIMPLE, "y = h(x, v=z)"),
        (SIMPLE, "y = h(*x)"),
        (SIMPLE, "y = h(**x)"),
    ],
    ids=[
        "conditional-definition",
        "two-definitions",
        "possible-rebinding",
        "call-may-be-skipped",
        "comparison-may-stop",
        "missing-argument",
        "too-many-arguments",
        "argument-given-twice",
        "unknown-keyword",
        "unpacked-list",
        "unpacked-mapping",
    ],
)
def test_unproven_definition_call_or_mapping_is_indeterminate(trace, definition, call):
    assert ChangeReason.HELPER_UNRESOLVED in used(trace, definition, call=call)


def test_definition_from_an_unproven_block_is_indeterminate(trace):
    start = trace.emit("python_start", code=SIMPLE, phase="execution")
    trace.emit("python_result", action=start, phase="execution", locals=dict(trace.locals))
    trace.blocks_in_turn += 1
    assert ChangeReason.HELPER_UNRESOLVED in used(trace)


def test_definition_from_a_failed_block_never_applies(trace):
    trace.block(f"{SIMPLE}\nfail()", stderr=FAILURE)
    assert ChangeReason.UNRESOLVED_CALL in used(trace)


def test_call_without_evidence_is_indeterminate(trace):
    trace.block(SIMPLE)
    trace.block("y = 1", y=1)
    trace.block("if z:\n    y = h(x)", y=1)
    assert ChangeReason.EXECUTION_UNKNOWN in result(trace)


def test_unsupported_argument_is_not_hidden_by_the_helper(trace):
    assert used(trace, "def h(q, w):\n    return q", call="y = h(x, x + z)") == OUTSIDE


def test_name_in_a_helper_is_not_confused_with_one_at_the_call(trace):
    """`r` is the helper's own loop variable and a different value at the call."""
    trace.block("r = missing()", r="b")
    definition = "def h(rows, w):\n    return all(w in r for r in rows)"
    assert used(trace, definition, call="y = h(x, z)") == ()
    ledger = build(trace.rows)
    assert ledger.resolve("y").version.reads == ("x", "z")


# Attribution through a helper

TAG = (
    'def tag(q):\n    if "x" in q:\n        return "one"\n    if "y" in q:\n'
    '        return "two"\n    return "rest"'
)
TEXTS = ["x", "y", "z", "w"]
KINDS = ["one", "two", "rest", "rest"]


def row_for(helper, item, texts=f"texts = {TEXTS}", names=()):
    trace = MadeUpTrace()
    code = [
        TAG,
        f"{DATE}\n{helper}",
        texts,
        f"rows = []\nfor q in texts:\n    rows.append({item})",
        f"text = str(rows)\n{SUBMIT}",
    ]
    for old, new in names:
        code = [part.replace(old, new) for part in code]
    trace.block(code[0])
    trace.block(code[1])
    trace.block(code[2], texts=TEXTS)
    trace.block(code[3], rows=[[UNSEEN, kind] for kind in KINDS], q="w")
    trace.block(code[4], captures=["A"], text="A")
    trace.end_turn(selected="A")
    ledger = build(trace.rows)
    (row,) = extract_candidates(proposal_prefix(ledger, ledger.proposals[0])).rows
    return row


def test_helper_beside_the_category_does_not_block_attribution():
    row = row_for(PARSE, "(parse(q), tag(q))")
    assert (row.status, row.path) == (AttributionStatus.ESTABLISHED, (1,))
    assert row.fallback_positions == (2, 3)


def test_renamed_helper_gives_the_same_result():
    first = row_for(PARSE, "(parse(q), tag(q))")
    names = [("parse(", "read_it("), ("strptime(q", "strptime(v"), ("read_it(q):", "read_it(v):")]
    second = row_for(PARSE, "(parse(q), tag(q))", names=names)
    assert (first.status, first.reasons, first.path, first.fallback_positions) == (
        second.status,
        second.reasons,
        second.path,
        second.fallback_positions,
    )
    # A familiar name with another body is not trusted.
    other = row_for("def parse(q):\n    return (q, tag)", "(parse(q), tag(q))")
    assert other.doubts == OUTSIDE


def test_helper_result_carries_the_doubt_of_its_argument():
    row = row_for(PARSE, "(parse(q), tag(q))", texts=f"texts = {TEXTS}\ntexts.sort()")
    assert AttributionReason.UNSETTLED_INPUT in row.reasons
    assert ChangeReason.MUTATED_UNRESOLVED in row.doubts


def test_category_passed_through_a_helper_is_followed():
    row = row_for("def pair(a, b):\n    return (a, b)", "pair(1, tag(q))")
    assert (row.status, row.path) == (AttributionStatus.ESTABLISHED, (1,))
    changed = row_for("def pair(a, b):\n    return (a, b.upper())", "pair(1, tag(q))")
    assert AttributionReason.OUTPUT_NOT_STORED in changed.reasons
