"""Derivation of unobserved values and the limits of the evaluator (P0 §2.4)."""

import ast
from pathlib import Path

import pytest
from made_up_trace import SUBMIT, MadeUpTrace, build

from experiments.focused_benchmark.rootcheck import evaluator
from experiments.focused_benchmark.rootcheck.alignment import Alignment, AlignmentStatus
from experiments.focused_benchmark.rootcheck.candidates import (
    AttributionReason,
    AttributionStatus,
    extract_candidates,
)
from experiments.focused_benchmark.rootcheck.derivation import (
    Comparison,
    DerivationStatus,
    derive_values,
)
from experiments.focused_benchmark.rootcheck.evaluator import Evaluator, Refused, Unresolved
from experiments.focused_benchmark.rootcheck.ledger import proposal_prefix
from experiments.focused_benchmark.rootcheck.program import Program

FAILURE = "\nValueError: made up"
UNSEEN = {"unobserved": "non-builtin value"}
ROWS = [[1, "one"], [2, "two"], [1, "rest"], [3, "one"]]
GROUP = (
    "from collections import defaultdict\ngroups = defaultdict(set)\n"
    "for uid, kind in rows:\n    groups[uid].add(kind)"
)
FILTER = (
    'kept = []\nfor uid in users:\n    if "one" not in groups[uid]:\n        continue\n'
    "    kept.append(uid)"
)
SETTLED = (DerivationStatus.DERIVED, None)


@pytest.fixture
def trace():
    trace = MadeUpTrace()
    trace.block(f"rows = {ROWS}\nusers = ['a']", rows=ROWS, users=["a"])
    return trace


def prefix_of(trace, code=SUBMIT, content="A"):
    trace.block(code, captures=[content])
    trace.end_turn(selected=content)
    ledger = build(trace.rows)
    return proposal_prefix(ledger, ledger.proposals[0])


def derived(trace, name, code=SUBMIT, content="A"):
    found = derive_values(prefix_of(trace, code, content)).derivations()
    return [item for item in found if item.name == name][-1]


# What can be derived


def test_unobserved_grouping(trace):
    block = trace.block(GROUP, groups=UNSEEN, uid=3, kind="one")
    found = derived(trace, "groups")
    assert (found.status, found.reason) == SETTLED
    assert found.comparison is Comparison.NO_VISIBLE_VALUE
    assert found.value == {1: {"one", "rest"}, 2: {"two"}, 3: {"one"}}
    assert found.object_id == "groups#1" and "rows#1" in found.inputs
    assert block in found.evidence_ids and len(found.evidence_ids) == 4  # both blocks


def test_unobserved_filter_result(trace):
    """The list is built in the submitting block, so no snapshot shows it before the capture."""
    trace.block("users = [1, 2, 3]", users=[1, 2, 3])
    trace.block(GROUP, groups=UNSEEN, uid=3, kind="one")
    found = derived(trace, "kept", f"{FILTER}\n{SUBMIT}")
    assert (found.status, found.reason, found.value) == (*SETTLED, (1, 3))
    assert found.comparison is Comparison.NO_VISIBLE_VALUE


def test_derived_submission_is_checked_against_the_recorded_write(trace):
    code = (
        'pairs = [(1, 2), (1, 3)]\nlines = [f"({a}, {b})" for a, b in pairs]\n'
        'answer["content"] = "\\n".join(lines)\nanswer["ready"] = True\n'
    )
    found = derived(trace, "answer", code, "(1, 2)\n(1, 3)")
    assert (found.status, found.comparison) == (DerivationStatus.DERIVED, Comparison.AGREES)
    other = derived(MadeUpTrace(), "answer", code, "(1, 2)")
    assert (other.status, other.comparison) == (
        DerivationStatus.INDETERMINATE,
        Comparison.DISAGREES,
    )


def test_whole_chain_of_supported_forms():
    trace = MadeUpTrace()
    source = "id | when\n1 | 2020\n2 | bad\n3 | 2024\n"
    trace.rows[-1]["event"]["locals"].update(context=source, context_0=source)
    trace.locals.update(context=source, context_0=source)
    trace.block(
        "import re\nfrom datetime import datetime, date\nfound = []\n"
        "def year(v):\n    return datetime.strptime(v, '%Y').date()\n"
        "for line in context.splitlines():\n    m = re.match(r'(\\d+) \\| (\\w+)', line)\n"
        "    if not m:\n        continue\n    number, when = m.groups()\n    try:\n"
        "        d = year(when)\n    except ValueError:\n        continue\n"
        "    found.append((int(number), d))",
        found=[[1, UNSEEN], [3, UNSEEN]],
    )
    trace.block(
        "late = [f'{n}' for n, d in found if d > date(2022, 1, 1)]\n"
        "span = []\nfor i in range(len(found)):\n    for j in range(i + 1, len(found)):\n"
        "        span.append((found[i][0], found[j][0]))\n"
        "best = {'a': [1]}.get('b', [])\nfine = all(n > 0 for n, d in found)",
        late=["3"],
        span=[[1, 3]],
        best=[],
        fine=True,
    )
    found = derive_values(prefix_of(trace)).derivations()
    checks = {item.name: (item.status, item.comparison) for item in found}
    for name in ("found", "late", "span", "best", "fine"):
        assert checks[name] == (DerivationStatus.DERIVED, Comparison.AGREES), name


def test_input_is_read_at_its_own_version(trace):
    trace.block(GROUP, groups=UNSEEN)
    trace.block("rows = []", rows=[])
    trace.block("seen = sorted(groups[1])", seen=["one", "rest"])
    found = derived(trace, "seen")
    assert (found.status, found.comparison) == (DerivationStatus.DERIVED, Comparison.AGREES)


# What cannot be derived


def test_disagreement_with_a_visible_value_is_indeterminate(trace):
    trace.block("first = []\nfor uid, kind in rows:\n    first.append(uid)", first=[1, 2, 1, 9])
    trace.block("again = sorted(first)\ntotal = {1: again}", again=[1, 1, 2, 9], total={})
    items = derive_values(prefix_of(trace)).derivations()
    found = {item.name: item for item in items}
    assert found["first"].comparison is Comparison.DISAGREES
    for name in ("first", "again", "total"):  # everything built from it as well
        assert found[name].status is DerivationStatus.INDETERMINATE
        assert found[name].reason == "a snapshot shows another value"


@pytest.mark.parametrize(
    "code",
    [
        "groups = {uid: kind for uid, kind in rows}",
        f"{GROUP}\ngroups.update(rows)",
        GROUP.replace("(kind)", "(missing(kind))"),
        GROUP.replace("in rows", "in rows[1:]"),
        f"exec(rows)\n{GROUP.replace('rows', 'other')}",
        f"{GROUP}\nfor kind in groups[1]:\n    last = kind\ngroups[last].add(1)",
    ],
    ids=["comprehension", "update", "unknown-call", "slice", "hidden-code", "order-of-a-set"],
)
def test_unsupported_operation_is_indeterminate(trace, code):
    trace.block(code, groups=UNSEEN)
    found = derived(trace, "groups")
    assert found.status is DerivationStatus.INDETERMINATE
    assert found.comparison is Comparison.NO_VISIBLE_VALUE


def test_doubt_reaches_what_is_built_from_it(trace):
    trace.block("groups = {uid: kind for uid, kind in rows}", groups=UNSEEN)
    trace.block("size = {'n': (len(groups), 1)}\nbox = [groups]", size=UNSEEN, box=[UNSEEN])
    assert derived(trace, "box").status is DerivationStatus.INDETERMINATE


def test_reading_a_group_in_unsupported_code_is_not_ignored(trace):
    """`groups[9]` adds a key, although nothing in the ledger calls that a change."""
    trace.block(GROUP, groups=UNSEEN)
    trace.block("size = len(groups[9]) + 1", size=1)
    trace.block("count = len(groups)")
    assert derived(trace, "count").status is DerivationStatus.INDETERMINATE


def test_change_through_another_name_is_followed_or_unknown(trace):
    trace.block(f"{GROUP}\nother = groups\nother[7].add('x')", groups=UNSEEN, other=UNSEEN)
    trace.block("size = len(groups)", size=4)
    found = derived(trace, "size")
    assert (found.status, found.comparison) == (DerivationStatus.DERIVED, Comparison.AGREES)


def test_names_recovered_from_a_snapshot_keep_sharing_their_object(trace):
    trace.block("first = missing()\nsecond = first", first=[1], second=[1])
    found = derived(trace, "size", f"second.append(2)\nsize = len(first)\n{SUBMIT}")
    assert (found.status, found.value) == (DerivationStatus.DERIVED, 2)


def test_failed_block_proves_no_new_value(trace):
    trace.block(GROUP, groups=UNSEEN)
    trace.block("groups[5].add('x')\nfail()", stderr=FAILURE)
    trace.block("size = len(groups)")
    assert derived(trace, "size").status is DerivationStatus.INDETERMINATE


def test_mapping_in_a_snapshot_is_not_taken_as_complete(trace):
    """observation.py:31 drops keys that are not text, so this could be missing some."""
    trace.block("sizes = missing()", sizes={"a": 1})
    trace.block("count = len(sizes)")
    assert derived(trace, "count").status is DerivationStatus.INDETERMINATE


def test_later_events_are_not_used(trace):
    trace.block(GROUP, groups=UNSEEN)
    code = f"size = len(groups)\n{SUBMIT}size = 'later'"
    trace.block(code, captures=["A"], size="later")
    trace.block("groups = 5", groups=5)
    trace.end_turn(selected="A")
    ledger = build(trace.rows)
    items = derive_values(proposal_prefix(ledger, ledger.proposals[0])).derivations()
    found = {item.name: item.value for item in items}
    assert found["size"] == 3 and found["groups"] != 5


# The evaluator


def run(code):
    trace = MadeUpTrace()
    trace.block(code)
    program = build(trace.rows).program
    machine = Evaluator(program)
    (block_id,) = program.blocks
    machine.start_block(block_id)
    for statement in program.blocks[block_id].tree.body:
        machine.run(statement)
    return machine.names


@pytest.mark.parametrize(
    "code",
    [
        "x = 1 + 2",
        "x = [1, 2][0:1]",
        "x = [a for a in [1]]",
        "x = {a: 1 for a in [1]}",
        "x = 1 if 2 else 3",
        "x = f'{1}'",
        "x = (y := 1)",
        "x = lambda: 1",
        "x = 'a'.__class__",
        "x = 'a'.__class__()",
        "x = '{0.x}'.format(1)",
        "x, y = 1, 2",
        "x = [1]\nx[0] = 2",
        "x = [1]\nx.extend([2])",
        "x = [1]\nx.pop()",
        "x = 1\nx += 1",
        "while 1:\n    pass",
        "for a in [1]:\n    break",
        "if 1:\n    x = 1\nelse:\n    x = 2",
        "with x:\n    pass",
        "assert 1",
        "class A:\n    pass",
        "def f(v):\n    w = v\n    return w\nx = f(1)",
        "import os\nx = os.getcwd()",
        "import random\nx = random.random()",
        "import socket\nx = socket.socket()",
        "x = eval('1')",
        "exec('x = 1')",
        "x = compile('1', 'a', 'eval')",
        "x = __import__('os')",
        "x = open('a')",
        "x = input()",
        "print(1)",
        "x = getattr('a', 'upper')",
        "import sys\nx = len(sys.modules)",
        "import datetime\nx = datetime.datetime.now()",
        "from datetime import date\nx = date.today()",
        "import datetime\nx = datetime.datetime.fromtimestamp(0)",
        "import json\nx = json.load('a')",
        "import re\nx = re.sub('a', str, 'a')",
        "x = hash('a')",
        "x = llm_query('a')",
        "from collections import *",
    ],
)
def test_evaluator_refuses_other_operations(code):
    with pytest.raises((Refused, Unresolved)):
        run(code)


def test_evaluator_refuses_unlimited_work():
    with pytest.raises(Unresolved, match="too many steps"):
        run("for a in range(9000000):\n    pass")


def test_order_of_a_set_is_never_assumed():
    for code in ("x = list({1, 2})", "x = ','.join({'a', 'b'})", "x = str([{1, 2}])"):
        with pytest.raises(Unresolved, match="order"):
            run(code)
    assert run("x = sorted({2, 1})\ny = len({1, 2})\nz = 1 in {1, 2}")["x"] == [1, 2]


def test_evaluator_source_has_no_way_to_run_code_or_reach_outside():
    tree = ast.parse(Path(evaluator.__file__).read_text(encoding="utf-8"))
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert called.isdisjoint({"eval", "exec", "compile", "open", "__import__", "input"})
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    outside = {"importlib", "os", "random", "secrets", "socket", "subprocess", "sys", "time"}
    assert imported.isdisjoint(outside)


def test_evaluator_uses_the_libraries_in_the_settings():
    libraries = set(Program(build(MadeUpTrace().rows).policy).catalogue.libraries)
    assert set(evaluator.MODULES) <= libraries


# Items that Step 3 left pending

TAG = (
    'def tag(q):\n    if "7" in q:\n        return "one"\n    if "8" in q:\n'
    '        return "two"\n    return "rest"'
)
TEXTS = ["2017", "bad", "2018", "2020"]
STORED = ["one", "two", "rest"]
SKIP = (
    "from datetime import datetime\nlabels = []\nfor q in texts:\n    try:\n"
    '        d = datetime.strptime(q, "%Y")\n    except ValueError:\n        continue\n'
    "    labels.append(tag(q))"
)
USE = "text = str(labels)"


def both(code, texts=TEXTS, use=USE, submit=SUBMIT, **after):
    """The one row before and after derivation."""
    trace = MadeUpTrace()
    trace.block(TAG)
    trace.block(f"texts = {texts}", texts=texts)
    trace.block(code, **after)
    trace.block(use, text="A")
    prefix = prefix_of(trace, submit)
    (before,) = extract_candidates(prefix).rows
    (row,) = extract_candidates(prefix, derive_values(prefix)).rows
    return before, row


def test_skipped_records_are_identified():
    before, row = both(SKIP, labels=STORED, d=UNSEEN)
    assert before.reasons == (AttributionReason.PENDING_DERIVATION,)
    assert (row.status, row.reasons) == (AttributionStatus.ESTABLISHED, ())
    assert row.alignment == (Alignment(AlignmentStatus.SKIPPED, 4, 3, skipped=(1,)),)
    assert row.fallback_positions == (2,)


def test_skip_beside_a_filter_is_identified():
    code = SKIP.replace("    labels", '    if q == "2018":\n        continue\n    labels')
    _, row = both(code, labels=["one", "rest"], d=UNSEEN)
    assert row.status is AttributionStatus.ESTABLISHED
    assert row.alignment == (Alignment(AlignmentStatus.SKIPPED, 4, 2, skipped=(1,)),)


def test_skip_that_does_not_account_for_the_loss_stays_indeterminate():
    """The derivation skips one record, but the snapshot misses two."""
    before, row = both(SKIP, labels=["one", "two"], d=UNSEEN)
    assert before.reasons == (AttributionReason.PENDING_DERIVATION,)
    assert row.status is AttributionStatus.INDETERMINATE
    assert AttributionReason.DERIVATION_UNRESOLVED in row.reasons
    assert AttributionReason.DERIVATION_DISAGREES in row.reasons
    assert row.fallback_positions is None


def test_skip_that_an_unknown_call_could_cause_stays_indeterminate():
    """The classifier is not replayed, so an error inside it cannot be excluded."""
    code = (
        "labels = []\nfor q in texts:\n    try:\n        labels.append((int(q), tag(q)))\n"
        "    except ValueError:\n        continue"
    )
    stored = [[2017, "one"], [2018, "two"], [2020, "rest"]]
    before, row = both(code, labels=stored)
    assert before.reasons == (AttributionReason.PENDING_DERIVATION,)
    assert row.reasons == (AttributionReason.DERIVATION_UNRESOLVED,)


def test_earlier_revision_in_one_block_is_filled_from_the_snapshot():
    code = f'{SKIP}\ncopy = [labels]\nlabels.append("rest")'
    before, row = both(
        code,
        texts=["2017", "2018", "2020"],
        use="text = str(copy)",
        labels=[*STORED, "rest"],
        copy=[[*STORED, "rest"]],
    )
    assert AttributionReason.PENDING_DERIVATION in before.reasons
    assert AttributionReason.DERIVATION_UNRESOLVED not in row.reasons
    assert row.items == 3


def test_category_that_no_snapshot_shows_stays_indeterminate():
    trace = MadeUpTrace()
    trace.block(TAG)
    trace.block(f"texts = {TEXTS}", texts=TEXTS)
    prefix = prefix_of(trace, f"{SKIP}\n{USE}\n{SUBMIT}")
    (row,) = extract_candidates(prefix, derive_values(prefix)).rows
    assert row.status is AttributionStatus.INDETERMINATE
    assert AttributionReason.DERIVATION_UNRESOLVED in row.reasons


def test_contradicted_result_is_not_attributed():
    before, row = both(SKIP, texts=["2017", "2018"], labels=STORED, d=UNSEEN)
    assert before.status is AttributionStatus.INDETERMINATE
    assert AttributionReason.DERIVATION_DISAGREES in row.reasons
