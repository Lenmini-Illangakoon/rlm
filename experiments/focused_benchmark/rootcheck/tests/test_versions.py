"""Supported patterns, in-place revisions, aliases, functions and failed blocks (Step 2a)."""

import pytest
from made_up_trace import POLICY, SUBMIT, MadeUpTrace, build

from experiments.focused_benchmark.rootcheck.bindings import Operation, Pattern, read_block
from experiments.focused_benchmark.rootcheck.ledger import proposal_prefix
from experiments.focused_benchmark.rootcheck.names import Catalogue, DefinitionKind
from experiments.focused_benchmark.rootcheck.versions import (
    BlockStatus,
    ChangeReason,
    VersionStatus,
)

FAILURE = "\nValueError: made up"
UNSEEN = {"unobserved": "non-builtin value"}
CLASSIFY = 'def {f}(q):\n    if "{k}" in q:\n        return "{a}"\n    return "{b}"\n'


@pytest.fixture
def trace():
    return MadeUpTrace()


def read(code):
    return read_block(code, "b", Catalogue(POLICY), {})


def revisions(ledger, name):
    return [version.id.revision for version in ledger.versions if version.id.binding == name]


def settled(resolution):
    return resolution.status is VersionStatus.NO_RECORDED_CHANGE


# Supported patterns (P0 §2.1)

PATTERNS = {
    Pattern.DIRECT_BINDING: "users = sorted(set(users))",
    Pattern.REGEX_PARSE: (
        "import re\nm = re.match(p, line)\nwhen, who, text = m.groups()\n"
        "rows.append((when, int(who), text.strip()))"
    ),
    Pattern.FOR_UNPACK: "for who, when, kind, text in rows:\n    pass",
    Pattern.CATEGORY_CALL: CLASSIFY.format(f="sort_it", k="x", a="one", b="two")
    + "kind = sort_it(text)",
    Pattern.TRY_SKIP: (
        "from datetime import datetime\nfor r in rows:\n    try:\n"
        '        d = datetime.strptime(r, "%Y")\n    except ValueError:\n        continue'
    ),
    Pattern.LIST_APPEND: "rows.append((a, b))",
    Pattern.GROUPING: "from collections import defaultdict\ng = defaultdict(set)\ng[a].add(b)",
    Pattern.MEMBERSHIP: 'found = "name" in groups[a]',
    Pattern.CONTINUE_FILTER: "for r in rows:\n    if r != 1:\n        continue\n    kept.append(r)",
    Pattern.GET_DEFAULT: "dates = groups.get(a, [])",
    Pattern.ALL_GENERATOR: "ok = all(d > limit for d in dates)",
    Pattern.DATE_PARSE: "from datetime import date\nlimit = date(2023, 2, 1)",
    Pattern.RANGE_LOOP: (
        "for i in range(len(users)):\n    for j in range(i + 1, len(users)):\n"
        "        pairs.append((users[i], users[j]))"
    ),
    Pattern.FSTRING_LIST: 'lines = [f"({a}, {b})" for a, b in pairs]',
    Pattern.JOIN: 'answer["content"] = "\\n".join(lines)',
}


def test_every_pattern_row_has_a_case():
    assert set(PATTERNS) == set(Pattern) and len(Pattern) == 15


@pytest.mark.parametrize("pattern", PATTERNS, ids=str)
def test_supported_pattern(pattern):
    scope = read(PATTERNS[pattern])
    assert pattern in scope.patterns
    assert scope.unsupported == []


@pytest.mark.parametrize(
    ("code", "name"),
    [
        ("x += 1", "AugAssign"),
        ("while x:\n    pass", "While"),
        ("x = a if b else c", "IfExp"),
        ("x = a + b", "BinOp"),
        ("x = a[1:]", "Slice"),
        ("x = {k: 1 for k in a}", "DictComp"),
        ("x = [k for k in a]", "ListComp"),
        ('x = f"{a}"', "JoinedStr"),
        ("a, b = c", "Unpack"),
        ("if a:\n    b = 1\nelse:\n    b = 2", "If"),
        ("if a:\n    b = 1\nelif c:\n    b = 2", "If"),
        ("for r in a:\n    if r:\n        b.append(r)\n        continue\n    c.append(r)", "If"),
        ("if a:\n    b.sort()", "If"),
        ("if a:\n    b[0] = 1", "If"),
        ("a[0] = 1", "SubscriptWrite"),
        ("a[b][c] = 1", "SubscriptWrite"),
        ('answer["other"] = 1', "SubscriptWrite"),
        ("if a:\n    b.append(c + d)", "If"),
        ("if a[1:]:\n    b.append(1)", "Slice"),
        ("if missing(a):\n    b.append(1)", "UNRESOLVED"),
        ("class A:\n    pass", "ClassDef"),
        ("def f(a):\n    b = a\n    return b\nx = f(1)", "OtherFunctionCall"),
        ("import numpy\nx = numpy.array(a)", "UNRECOGNISED_LIBRARY"),
    ],
)
def test_anything_else_is_named_as_unsupported(code, name):
    scope = read(code)
    problems = [*scope.unsupported, *(p for site in scope.sites for p in site.unsupported)]
    assert name in problems


def test_recognition_comes_from_the_settings():
    policy = POLICY.__class__(**{**vars(POLICY), "recognised_libraries": ("builtins",)})
    scope = read_block("import re\nx = re.match(p, a)", "b", Catalogue(policy), {})
    assert "UNRECOGNISED_LIBRARY" in scope.unsupported


# An unsupported operation matters only where it is needed


def test_unsupported_operation_blocks_only_the_result_it_made(trace):
    trace.block("x = a[1:]\ny = [1]\nwhile False:\n    pass", x=[1], y=[1])
    ledger = build(trace.rows)
    assert ledger.resolve("x").reasons == (ChangeReason.UNSUPPORTED_OPERATION,)
    assert settled(ledger.resolve("y"))


def test_unsupported_filter_affects_what_it_filters(trace):
    code = (
        "kept = []\nother = []\nfor r in rows:\n    if weird(r):\n        break\n    kept.append(r)"
    )
    trace.block("rows = [1]", rows=[1])
    trace.block(code, kept=[1], other=[])
    ledger = build(trace.rows)
    assert ChangeReason.UNSUPPORTED_OPERATION in ledger.resolve("kept").reasons
    assert settled(ledger.resolve("other"))


# In-place changes


@pytest.mark.parametrize(
    ("start", "change", "operation", "before", "after"),
    [
        ("x = []", "x.append(1)", Operation.LIST_APPEND, [], [1]),
        ("x = defaultdict(set)", "x[1].add(2)", Operation.GROUP_ADD, UNSEEN, UNSEEN),
        ("x = defaultdict(list)", "x[1].append(2)", Operation.GROUP_APPEND, UNSEEN, UNSEEN),
    ],
)
def test_supported_change_makes_a_revision(trace, start, change, operation, before, after):
    trace.block(f"from collections import defaultdict\n{start}", x=before)
    trace.block(change, x=after)
    ledger = build(trace.rows)
    resolution = ledger.resolve("x")
    assert revisions(ledger, "x") == [1, 2]
    assert resolution.version.operation is operation
    assert settled(resolution)


@pytest.mark.parametrize(
    ("start", "change"),
    [
        ("x = {}", "x[1].add(2)"),
        ("x = defaultdict(list)", "x[1].add(2)"),
        ("x = make()", "x.append(1)"),
    ],
    ids=["plain-dict", "wrong-group-type", "unknown-type"],
)
def test_change_to_another_container_type_is_unresolved(trace, start, change):
    trace.block(f"from collections import defaultdict\n{start}", x=UNSEEN)
    trace.block(change)
    ledger = build(trace.rows)
    assert revisions(ledger, "x") == [1]
    assert ChangeReason.MUTATED_UNRESOLVED in ledger.resolve("x").reasons


def test_submission_is_the_only_supported_subscript_write(trace):
    trace.block("x = {}\ntext = 'A'", x={}, text="A")
    trace.block(f"x['content'] = text\n{SUBMIT}", captures=["A"], x={"content": "A"})
    trace.end_turn(selected="A")
    ledger = build(trace.rows)
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    answer = prefix.resolve("answer")
    assert settled(answer) and answer.version.operation is Operation.ANSWER_WRITE
    assert prefix.resolve("x").reasons == (ChangeReason.MUTATED_UNRESOLVED,)
    assert revisions(ledger, "x") == [1]


def test_change_in_a_loop_needs_evidence_that_it_ran(trace):
    code = "x = []\ny = []\nfor r in table.values():\n    x.append(r)\n    y.append(r)\n    y.append(r)"
    trace.block(code, x=[1], y=[1, 1], r=1)
    ledger = build(trace.rows)
    assert revisions(ledger, "x") == [1, 2]
    assert settled(ledger.resolve("x")) and ledger.resolve("x").version.in_loop
    # Two sites could explain the growth of y, so neither is proven.
    assert revisions(ledger, "y") == [1]
    assert ChangeReason.MUTATED_UNRESOLVED in ledger.resolve("y").reasons


def test_loop_over_a_filled_list_proves_an_unobserved_change(trace):
    trace.block("rows = [1]", rows=[1])
    trace.block("empty = []", empty=[])
    code = (
        "from collections import defaultdict\na = defaultdict(set)\nb = defaultdict(set)\n"
        "c = defaultdict(set)\nfor r in rows:\n    a[r].add(r)\n    if r > 1:\n        continue\n"
        "    b[r].add(r)\nfor e in empty:\n    c[e].add(e)"
    )
    trace.block(code, a=UNSEEN, b=UNSEEN, c=UNSEEN, r=1)
    ledger = build(trace.rows)
    assert settled(ledger.resolve("a"))
    # After a `continue`, or over an empty list, the change may never have run.
    for name in ("b", "c"):
        assert ChangeReason.MUTATED_UNRESOLVED in ledger.resolve(name).reasons


def test_earlier_unresolved_change_is_not_hidden_by_a_later_revision(trace):
    trace.block("x = [2, 1]\nx.sort()\nx.append(3)", x=[1, 2, 3])
    ledger = build(trace.rows)
    assert ledger.resolve("x").version.operation is Operation.LIST_APPEND
    assert ledger.resolve("x").reasons == (ChangeReason.MUTATED_UNRESOLVED,)


# Conditional changes: `if condition:` with a supported body (owner ruling, 2026-12-26)


def conditional(trace, code, **after):
    trace.block("rows = [1, 5]\nlimit = 3\nkept = []", rows=[1, 5], limit=3, kept=[])
    trace.block(code, **after)
    return build(trace.rows)


FILTER = "for r in rows:\n    if r > limit:\n        kept.append(r)"


def test_conditional_append_that_ran(trace):
    ledger = conditional(trace, FILTER, kept=[5], r=5)
    resolution = ledger.resolve("kept")
    assert settled(resolution)
    assert resolution.version.id.revision == 2
    assert resolution.version.operation is Operation.LIST_APPEND
    assert resolution.version.unsupported == ()
    # The condition decides membership, so its inputs are control dependencies.
    assert resolution.version.controls == ("limit", "r")
    assert ledger.skipped == ()


def test_conditional_append_that_did_not_run(trace):
    ledger = conditional(trace, FILTER, kept=[], r=5)
    resolution = ledger.resolve("kept")
    assert settled(resolution) and resolution.version.id.revision == 1
    # An unchanged list still depends on the condition that kept it so.
    (skipped,) = ledger.skipped
    assert (skipped.binding, skipped.controls) == ("kept", ("limit", "r"))


def test_condition_outside_a_loop(trace):
    ledger = conditional(trace, "if limit > 1:\n    kept.append(limit)", kept=[3])
    assert settled(ledger.resolve("kept"))
    assert ledger.resolve("kept").version.controls == ("limit",)


UNCERTAIN = {
    "two-appends-to-one-list": (
        "for r in rows:\n    if r > limit:\n        kept.append(r)\n    if r == limit:\n"
        "        kept.append(r)",
        {"kept": [5]},
        ChangeReason.MUTATED_UNRESOLVED,
    ),
    "unknown-condition-input": (
        "if flag:\n    kept.append(1)",
        {"kept": [1]},
        ChangeReason.CONTROL_UNRESOLVED,
    ),
    "unknown-input-and-no-growth": (
        "if flag:\n    kept.append(1)",
        {"kept": []},
        ChangeReason.MUTATED_UNRESOLVED,
    ),
    "opaque-condition-input": (
        "reply = rlm_query('p', rows)\nif 'a' in reply:\n    kept.append(1)",
        {"kept": [1], "reply": "a"},
        ChangeReason.CONTROL_UNRESOLVED,
    ),
    "unsupported-condition-input": (
        "low = limit + 1\nif low > 1:\n    kept.append(1)",
        {"kept": [1], "low": 4},
        ChangeReason.CONTROL_UNRESOLVED,
    ),
    "input-changed-later-in-the-loop": (
        "for r in rows:\n    if limit != r:\n        kept.append(r)\n    limit = limit + 1",
        {"kept": [1], "limit": 5, "r": 5},
        ChangeReason.CONTROL_UNRESOLVED,
    ),
    "opaque-condition-call": (
        "for r in rows:\n    if missing(r):\n        kept.append(r)",
        {"kept": [1], "r": 5},
        ChangeReason.UNSUPPORTED_OPERATION,
    ),
    "else-branch": (
        "for r in rows:\n    if r > limit:\n        kept.append(r)\n    else:\n        other = r",
        {"kept": [5], "r": 5, "other": 1},
        ChangeReason.UNSUPPORTED_OPERATION,
    ),
}


@pytest.mark.parametrize("case", UNCERTAIN)
def test_uncertain_conditional_append_is_indeterminate(trace, case):
    code, after, reason = UNCERTAIN[case]
    resolution = conditional(trace, code, **after).resolve("kept")
    assert resolution.status is VersionStatus.INDETERMINATE
    assert reason in resolution.reasons


@pytest.mark.parametrize(
    "code",
    [
        "y = kept\nif limit > 9:\n    kept.append(1)\ny.append(2)",
        "y = [kept]\nif limit > 9:\n    kept.append(1)\ny[0].append(2)",
        "def g():\n    kept.append(2)\nif limit > 9:\n    kept.append(1)\ng()",
        "def g(v):\n    v.append(2)\nif limit > 9:\n    kept.append(1)\ng(kept)",
    ],
    ids=["alias", "holder", "function", "argument"],
)
def test_growth_from_elsewhere_is_not_credited_to_the_branch(trace, code):
    ledger = conditional(trace, code, kept=[2])
    assert not settled(ledger.resolve("kept"))
    assert not any(version.controls for version in ledger.versions)


def test_new_list_is_not_confused_with_an_earlier_shared_one(trace):
    trace.block("kept = []\nold = kept", kept=[], old=[])
    code = f"kept = []\n{FILTER}\nold.append(1)"
    ledger = conditional(trace, code, kept=[5], old=[1], r=5)
    assert settled(ledger.resolve("kept"))
    assert ledger.resolve("kept").version.controls == ("limit", "r")


@pytest.mark.parametrize(
    "code",
    [
        "y = kept\nif limit > 1:\n    kept.append(1)\ny.pop()",
        "def g():\n    kept.clear()\nif limit > 1:\n    kept.append(1)\ng()",
        "y = [kept]\nif limit > 1:\n    kept.append(1)\nfor e in y:\n    e.pop()",
    ],
    ids=["alias", "function", "loop-item"],
)
def test_an_undone_append_is_not_recorded_as_skipped(trace, code):
    ledger = conditional(trace, code, kept=[])
    assert not settled(ledger.resolve("kept"))
    assert ledger.skipped == ()


def test_unobserved_branch_outcome_is_indeterminate(trace):
    trace.block(
        "from collections import defaultdict\ng = defaultdict(set)\nlimit = 3", g=UNSEEN, limit=3
    )
    trace.block("if limit > 1:\n    g[1].add(2)")
    resolution = build(trace.rows).resolve("g")
    assert resolution.reasons == (ChangeReason.MUTATED_UNRESOLVED,)


def test_conditional_append_in_the_submitting_block_is_indeterminate(trace):
    """The prefix ends at the capture, so no snapshot shows which branch ran."""
    conditional(trace, "pass")
    trace.block(
        f"text = 'A'\nif limit > 1:\n    kept.append(1)\n{SUBMIT}", captures=["A"], kept=[1]
    )
    trace.end_turn(selected="A")
    ledger = build(trace.rows)
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    assert prefix.resolve("kept").reasons == (ChangeReason.MUTATED_UNRESOLVED,)
    assert settled(ledger.resolve("kept"))


FOLLOWED = "for r in rows:\n    if r > limit:\n        kept.append(r)\n    seen.append(r)"
SKIPPED = "for r in rows:\n    if not r > limit:\n        continue\n    kept.append(r)\n    seen.append(r)"


def test_statement_after_an_if_block_does_not_depend_on_it(trace):
    ledger = conditional(trace, f"seen = []\n{FOLLOWED}", kept=[5], seen=[1, 5], r=5)
    kept, seen = ledger.resolve("kept"), ledger.resolve("seen")
    assert settled(kept) and settled(seen)
    assert kept.version.controls == ("limit", "r")
    assert seen.version.controls == ()
    assert kept.version.order < seen.version.order


def test_continue_filter_controls_everything_after_it(trace):
    """The same condition as a filter is a different program, so the two are not merged."""
    ledger = conditional(trace, f"seen = []\n{SKIPPED}", kept=[5], seen=[5], r=5)
    for name in ("kept", "seen"):
        assert settled(ledger.resolve(name))
        assert ledger.resolve(name).version.controls == ("limit", "r")


def test_statement_after_the_if_runs_when_the_branch_does_not(trace):
    code = f"from collections import defaultdict\nseen = defaultdict(set)\n{FOLLOWED}"
    code = code.replace("seen.append(r)", "seen[r].add(r)")
    ledger = conditional(trace, code, kept=[], seen=UNSEEN, r=5)
    assert ledger.resolve("seen").version.operation is Operation.GROUP_ADD
    assert settled(ledger.resolve("seen")) and len(ledger.skipped) == 1


def test_body_keeps_statement_order(trace):
    code = "for r in rows:\n    if r > limit:\n        pair = (r, limit)\n        kept.append(pair)"
    ledger = conditional(trace, code, kept=[[5, 3]], pair=[5, 3], r=5)
    pair, kept = ledger.resolve("pair"), ledger.resolve("kept")
    assert settled(pair) and settled(kept)
    assert pair.version.order < kept.version.order
    assert pair.version.controls == kept.version.controls == ("limit", "r")


def test_nested_conditions_add_up(trace):
    code = "for r in rows:\n    if r > limit:\n        if r != 4:\n            kept.append(r)"
    trace.block("top = 9", top=9)
    code = code.replace("r != 4", "r != top")
    ledger = conditional(trace, code, kept=[5], r=5)
    assert ledger.resolve("kept").version.controls == ("limit", "r", "top")


def test_classifier_in_a_condition_is_recorded(trace):
    trace.block(CLASSIFY.format(f="sort_it", k="x", a="one", b="two"))
    code = "for r in rows:\n    if sort_it(r) == 'one':\n        kept.append(r)"
    ledger = conditional(trace, code, kept=[5], r=5)
    kept = ledger.resolve("kept")
    assert settled(kept)
    assert kept.version.control_calls == (ledger.definitions[0].id,)
    assert kept.version.controls == ("r",)


def test_comprehension_variables_are_not_control_inputs(trace):
    ledger = conditional(trace, "if all(v > 0 for v in rows):\n    kept.append(1)", kept=[1])
    assert settled(ledger.resolve("kept"))
    assert ledger.resolve("kept").version.controls == ("rows",)


def test_condition_on_text_the_repl_supplies(trace):
    ledger = conditional(trace, "if 'a' in context:\n    kept.append(1)", kept=[1])
    assert settled(ledger.resolve("kept"))


# Aliases


def test_direct_binding_is_a_proven_alias(trace):
    trace.block("x = []\ny = x\nz = []", x=[], y=[], z=[])
    trace.block("y.append(1)", x=[1], y=[1])
    ledger = build(trace.rows)
    x, y, z = (ledger.resolve(name) for name in "xyz")
    assert settled(x) and settled(y) and settled(z)
    assert x.version.object_id == y.version.object_id != z.version.object_id
    assert x.version.operation is y.version.operation is Operation.LIST_APPEND
    assert z.version.operation is None


def test_rebinding_ends_an_alias(trace):
    trace.block("x = []\ny = x\ny = []\ny.append(1)", x=[], y=[1])
    ledger = build(trace.rows)
    assert ledger.resolve("x").version.operation is None
    assert settled(ledger.resolve("x"))


@pytest.mark.parametrize(
    "link",
    ["y = x or z", "y = x if z else z", "y = [x]", "y = pick(x)", "z = {}\nz['k'] = x\ny = z"],
    ids=["or", "if", "inside-list", "function-result", "inside-dict"],
)
def test_other_sharing_is_indeterminate(trace, link):
    setup = f"def pick(v):\n    return v\nx = []\nz = []\n{link}"
    trace.block(setup, x=[], y=[], z=[])
    trace.block("x.append(1)", x=[1])
    ledger = build(trace.rows)
    assert ChangeReason.POSSIBLE_ALIAS in ledger.resolve("y").reasons


@pytest.mark.parametrize(
    "link", ["y = len(x)", "y = sorted(x)", 'y = ", ".join(x)', "y = set(x)", "y = str(x)"]
)
def test_new_object_is_not_an_alias(trace, link):
    trace.block(f"x = []\n{link}", x=[], y=1)
    trace.block("x.append(1)", x=[1])
    assert settled(build(trace.rows).resolve("y"))


def test_change_to_an_element_reaches_its_container(trace):
    trace.block("x = [[1]]\ne = x[0]", x=[[1]], e=[1])
    trace.block("e.append(2)", x=[[1, 2]], e=[1, 2])
    assert ChangeReason.POSSIBLE_ALIAS in build(trace.rows).resolve("x").reasons


# Functions


def test_definitions_include_nested_functions_and_returns(trace):
    code = (
        'def outer(q):\n    def inner(r):\n        return r\n    if q:\n        return "a"\n'
        '    return "b"\npick = lambda v: v'
    )
    trace.block(code)
    outer, inner, pick = build(trace.rows).definitions
    assert (outer.name, inner.name, inner.owner) == ("outer", "inner", outer.id)
    assert [(item.text, item.unconditional) for item in outer.returns] == [
        ("a", False),
        ("b", True),
    ]
    assert outer.returns_category and not inner.returns_category
    assert pick.kind is DefinitionKind.LAMBDA


def test_visible_definition_is_not_an_execution(trace):
    trace.block(CLASSIFY.format(f="sort_it", k="x", a="one", b="two"))
    ledger = build(trace.rows)
    assert len(ledger.definitions) == 1 and ledger.calls == ()


def test_call_is_resolved_with_separate_evidence(trace):
    trace.block(CLASSIFY.format(f="sort_it", k="x", a="one", b="two"))
    trace.block('kind = sort_it("x")\nif flag:\n    other = sort_it("y")', kind="one")
    ledger = build(trace.rows)
    first, second = ledger.calls
    assert first.definition_ids == second.definition_ids == (ledger.definitions[0].id,)
    assert (first.assigned_to, first.evidenced) == (("kind",), True)
    assert (second.assigned_to, second.evidenced) == (("other",), False)
    assert settled(ledger.resolve("kind"))


def test_function_keeps_the_globals_of_its_defining_block(trace):
    first = trace.block("rules = []\ndef use():\n    return rules", rules=[])
    trace.block("rules.append(1)", rules=[1])
    trace.block("rules = [5]\nrules.append(6)", rules=[5, 6])
    ledger = build(trace.rows)
    seen = ledger.resolve_global(ledger.definitions[0].id, "rules")
    now = ledger.resolve("rules")
    # It sees the change to the shared object, but neither the rebinding nor what followed.
    assert seen.version.object_id == "rules#1"
    assert seen.version.id.revision == 2 and settled(seen)
    assert now.version.object_id == "rules#3" and now.version.id.revision == 4
    assert ledger.versions[0].id.event == first


GLOBAL = "def use():\n    return rules\n"


def seen_by_call(ledger, index=-1):
    return ledger.resolve_global(ledger.definitions[0].id, "rules", ledger.calls[index])


def test_function_sees_the_latest_value_at_call_time(trace):
    """(a) Defined, reassigned and called in one block. A later rebinding is not seen."""
    code = f"rules = [1]\n{GLOBAL}rules = [2]\na = use()\nrules = [3]\nb = use()"
    trace.block(code, rules=[3], a=[2], b=[3])
    ledger = build(trace.rows)
    seen = [seen_by_call(ledger, index) for index in (0, 1)]
    assert [item.version.object_id for item in seen] == ["rules#2", "rules#3"]
    assert all(settled(item) for item in seen)


def test_function_can_be_defined_before_its_global(trace):
    trace.block(f"{GLOBAL}rules = [1]\na = use()", rules=[1], a=[1])
    assert seen_by_call(build(trace.rows)).version.object_id == "rules#1"


def test_function_ignores_a_rebinding_in_a_later_block(trace):
    """(b) The defining block's value stays, also when the later block makes the call."""
    trace.block(f"rules = [1]\n{GLOBAL}", rules=[1])
    trace.block("rules = [2]\na = use()", rules=[2], a=[1])
    ledger = build(trace.rows)
    assert seen_by_call(ledger).version.object_id == "rules#1" and settled(seen_by_call(ledger))
    assert ledger.resolve("rules").version.object_id == "rules#2"


def test_function_sees_a_later_change_to_the_shared_object(trace):
    """(c) Visible to a call after the change, not to one before it, and not after a rebinding."""
    trace.block(f"rules = [1]\n{GLOBAL}", rules=[1])
    trace.block("a = use()\nrules.append(2)\nb = use()", rules=[1, 2], a=[1, 2], b=[1, 2])
    trace.block("rules = [5]\nrules.append(6)\nc = use()", rules=[5, 6], c=[1, 2])
    ledger = build(trace.rows)
    seen = [seen_by_call(ledger, index) for index in range(3)]
    assert [item.version.id.revision for item in seen] == [1, 2, 2]
    assert {item.version.object_id for item in seen} == {"rules#1"}
    assert all(settled(item) for item in seen)


def test_function_keeps_names_the_repl_drops(trace):
    trace.block("_rules = [1]\ndef use():\n    return _rules")
    trace.block("a = use()", a=[1])
    ledger = build(trace.rows)
    seen = ledger.resolve_global(ledger.definitions[0].id, "_rules", ledger.calls[0])
    assert settled(seen) and seen.version.object_id == "_rules#1"


@pytest.mark.parametrize("later", ["rules = [n]", "rules.append(n)"])
def test_call_in_a_loop_that_changes_the_global_is_indeterminate(trace, later):
    trace.block("rows = [1, 2]", rows=[1, 2])
    trace.block(
        f"rules = []\n{GLOBAL}for n in rows:\n    a = use()\n    {later}", rules=[2], n=2, a=[]
    )
    seen = seen_by_call(build(trace.rows))
    assert ChangeReason.EXECUTION_UNKNOWN in seen.reasons


def test_function_changes_the_object_it_sees_at_call_time(trace):
    code = "def add():\n    rules.append(1)\nrules = []\nold = rules\nadd()\nrules = []"
    trace.block(code, rules=[], old=[1])
    ledger = build(trace.rows)
    assert settled(ledger.resolve("rules"))
    assert ledger.resolve("old").reasons == (ChangeReason.CALL_EFFECT_UNKNOWN,)


def test_call_inside_a_function_uses_the_defining_block(trace):
    trace.block(
        CLASSIFY.format(f="helper", k="x", a="one", b="two") + "def outer(q):\n    return helper(q)"
    )
    trace.block("def helper(q):\n    return unknown(q)")
    trace.block('kind = outer("x")', kind="one")
    ledger = build(trace.rows)
    old_helper, outer, new_helper = (item.id for item in ledger.definitions)
    assert set(ledger.program.reachable([outer])) == {outer, old_helper}
    assert new_helper not in ledger.program.reachable([outer])


@pytest.mark.parametrize(
    ("body", "changes"),
    [
        ("return len(items)", False),
        ("found = []\n    found.append(items)\n    return found", False),
        ("items.append(1)", True),
        ("same = items\n    same.append(1)", True),
        ("missing(items)", True),
        ("rows.append(1)", True),
    ],
    ids=["reads", "own-list", "argument", "argument-alias", "unknown-call", "global"],
)
def test_effect_of_a_root_function(trace, body, changes):
    trace.block(f"rows = [0]\ndef act(items):\n    {body}", rows=[0])
    trace.block("act(rows)")
    reasons = build(trace.rows).resolve("rows").reasons
    assert reasons == ((ChangeReason.CALL_EFFECT_UNKNOWN,) if changes else ())


# Changes that reach an object by an indirect route

HIDDEN_CHANGES = {
    "chained-assignment": ("x = y = []", "y.append(1)"),
    "augmented-alias": ("x = []\ny = x", "y += [1]"),
    "names-unpacked": ("x = []\ny, z = x, 1", "y.append(1)"),
    "loop-over-holder": ("x = []\ny = [x]", "for e in y:\n    e.append(1)"),
    "loop-over-items": ("x = []\ny = {'a': x}", "for k, e in y.items():\n    e.append(1)"),
    "loop-over-zip": ("x = []\ny = [x]", "for a, e in zip(y, y):\n    e.append(1)"),
    "two-levels": ("x = []\ny = [[x]]", "e = y[0]\nfor f in e:\n    f.append(1)"),
    "nested-write": ("x = []\ny = {}\ny['a'] = {}\ny['a']['b'] = x", "y['a']['b'].append(1)"),
    "shallow-copy": ("import copy\nx = []\ny = copy.copy([x])", "y[0].append(1)"),
    "unbound-method": ("x = []", "list.append(x, 1)"),
    "saved-method": ("x = []\nadd = x.append", "add(1)"),
    "method-callback": ("x = []", "z = list(map(x.append, rows))"),
    "function-callback": ("x = []\ndef f(r):\n    x.append(r)", "z = sorted(rows, key=f)"),
    "default-argument": ("x = []\ndef f(v=x):\n    v.append(1)", "f()"),
    "nested-function": ("x = []\ndef f(q):\n    def g():\n        q.append(1)\n    g()", "f(x)"),
    "closure": (
        "x = []\ndef f(v):\n    def g():\n        v.append(1)\n    return g\nh = f(x)",
        "h()",
    ),
    "passed-global": (
        "x = []\ndef g(v):\n    v.append(1)\ndef f():\n    g(x)",
        "f()",
    ),
    "stored-function": ("x = []\ndef f():\n    x.append(1)\nt = {'a': f}", "t['a']()"),
    "held-in-own-list": ("x = []\ndef f(v):\n    r = [v]\n    r[0].append(1)", "f(x)"),
    "class-attribute": ("x = []\nclass A:\n    v = x", "A.v.append(1)"),
    "object-attribute": ("x = []\nclass A:\n    pass\na = A()\na.v = x", "a.v.append(1)"),
}


@pytest.mark.parametrize("case", HIDDEN_CHANGES)
def test_indirect_change_is_never_settled(trace, case):
    first, second = HIDDEN_CHANGES[case]
    trace.block("rows = [1]", rows=[1])
    trace.block(first, x=[])
    trace.block(second, x=[1])
    resolution = build(trace.rows).resolve("x")
    assert not settled(resolution)
    assert set(resolution.reasons) <= {
        ChangeReason.POSSIBLE_ALIAS,
        ChangeReason.CALL_EFFECT_UNKNOWN,
        ChangeReason.MUTATED_UNRESOLVED,
    }


@pytest.mark.parametrize(
    "second",
    [
        "for r in rows:\n    kept.append(r)",
        "for r in rows:\n    kept.append((r, len(x)))",
        "kept.append(x)",
        "y = [x]\ny.append(1)",
        "y = sorted(x)\ny.append(1)",
        "def f(v):\n    r = []\n    for i in v:\n        r.append(i)\n    return r\nf(x)",
        "def f(v):\n    r = [v]\n    r.append(1)\nf(x)",
        "z = sorted(rows, key=len)",
        "z = min(x, default=0)",
    ],
)
def test_reading_or_storing_an_object_does_not_change_it(trace, second):
    trace.block("rows = [1]\nkept = []\nx = [1]", rows=[1], kept=[], x=[1])
    trace.block(second)
    ledger = build(trace.rows)
    assert settled(ledger.resolve("x")) and settled(ledger.resolve("rows"))


# Failed blocks


def test_failed_block_changes_are_unproven(trace):
    trace.block("x = [1]\ny = [1]", x=[1], y=[1])
    trace.block("x.append(2)\nx = []\ny = [3]\nfail()", stderr=FAILURE)
    ledger = build(trace.rows)
    assert ledger.blocks[1].status is BlockStatus.FAILED
    assert revisions(ledger, "x") == [1] and revisions(ledger, "y") == [1]
    # The shared list may have changed. The new bindings are lost either way.
    assert ledger.resolve("x").reasons == (ChangeReason.MUTATED_UNRESOLVED,)
    assert settled(ledger.resolve("y"))


def test_failed_block_that_rebinds_first_leaves_the_old_object_alone(trace):
    trace.block("x = [1]\ny = [1]", x=[1], y=[1])
    trace.block("x = []\nx.append(2)\nif flag:\n    y = []\ny.append(2)\nfail()", stderr=FAILURE)
    ledger = build(trace.rows)
    assert settled(ledger.resolve("x"))
    # The rebinding of `y` was conditional, so the append may have reached the old list.
    assert ledger.resolve("y").reasons == (ChangeReason.MUTATED_UNRESOLVED,)


def test_failed_block_rebinding_then_changing_leaves_the_old_object_settled(trace):
    trace.block("x = [1]", x=[1])
    trace.block("x = []\nx.append(2)\nfail()", stderr=FAILURE)
    ledger = build(trace.rows)
    assert settled(ledger.resolve("x")) and revisions(ledger, "x") == [1]


@pytest.mark.parametrize(
    "code",
    ["x.append(2)\nfail()", "y = x\ny.append(2)\nfail()", "y = x\ny[0] = 2\nfail()"],
    ids=["direct", "through-an-alias", "unsupported-write-through-an-alias"],
)
def test_failed_block_that_may_have_changed_an_existing_object(trace, code):
    trace.block("x = [1]", x=[1])
    trace.block(code, stderr=FAILURE)
    ledger = build(trace.rows)
    assert ledger.blocks[1].status is BlockStatus.FAILED
    assert ledger.resolve("x").reasons == (ChangeReason.MUTATED_UNRESOLVED,)


def test_failed_block_change_shown_by_the_snapshot_is_a_new_version(trace):
    trace.block("x = [1]", x=[1])
    block = trace.block("x.append(2)\nfail()", stderr=FAILURE, x=[1, 2])
    ledger = build(trace.rows)
    found = ledger.resolve("x")
    assert settled(found)
    assert (found.version.id.event, found.version.id.revision) == (block, 2)


@pytest.mark.parametrize(
    "code",
    ["x.append(2)\nx.append(3)\nfail()", "y = x\ny.append(2)\nfail()", "x += [2]\nfail()"],
    ids=["two-statements", "through-an-alias", "unsupported"],
)
def test_failed_block_change_that_cannot_be_placed_stays_indeterminate(trace, code):
    trace.block("x = [1]", x=[1])
    trace.block(code, stderr=FAILURE, x=[1, 2])
    assert not settled(build(trace.rows).resolve("x"))


def test_failed_block_with_a_capture(trace):
    trace.block("x = [1]\ntext = 'old'", x=[1], text="old")
    code = f"text = 'A'\nx.append(2)\n{SUBMIT}x.append(3)\nfail()"
    block = trace.block(code, captures=["A"], stderr=FAILURE)
    trace.end_turn(selected="A")
    ledger = build(trace.rows)
    # The native loop can still select this answer, so it is a proposal.
    assert ledger.proposals[0].candidate.block_id == block
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    # Statements before the ready write ran, because the write itself is recorded.
    assert prefix.resolve("text").version.id.revision == 2
    assert prefix.resolve("x").version.id.revision == 2 and settled(prefix.resolve("x"))
    # Whether the later append ran is unknown, and the new `text` never reached the REPL.
    assert ChangeReason.MUTATED_UNRESOLVED in ledger.resolve("x").reasons
    assert ledger.resolve("text").version.id.revision == 1


def test_only_a_compile_error_shows_that_nothing_ran(trace):
    trace.block("x = [1]", x=[1])
    broken = trace.block("x.append(1)\nx = = 2", stderr="\nSyntaxError: made up")
    ledger = build(trace.rows)
    assert ledger.not_run == (broken,)
    assert settled(ledger.resolve("x"))


# Independence from names


PIPELINE = """from collections import defaultdict
{rows} = []
for {line} in {source}:
    {label} = {f}({line})
    {rows}.append(({line}, {label}))
{groups} = defaultdict(set)
for {line}, {label} in {rows}:
    {groups}[{line}].add({label})
"""


def pipeline(names, categories):
    trace = MadeUpTrace()
    a, b = categories
    trace.block(CLASSIFY.format(f=names["f"], k="x", a=a, b=b))
    trace.block(f"{names['source']} = ['x', 'y']", **{names["source"]: ["x", "y"]})
    observed = {
        names["rows"]: [["x", a], ["y", b]],
        names["groups"]: UNSEEN,
        names["line"]: "y",
        names["label"]: b,
    }
    trace.block(PIPELINE.format(**names), **observed)
    ledger = build(trace.rows)
    keys = ("source", "rows", "groups", "label")
    outcome = [ledger.resolve(names[key]) for key in keys]
    calls = [(call.evidenced, len(call.assigned_to)) for call in ledger.calls]
    return [(r.status, r.version.id.revision, r.reasons) for r in outcome], calls


def test_renamed_variables_functions_and_categories_give_the_same_result():
    keys = ("f", "source", "rows", "groups", "line", "label")
    first = pipeline(dict(zip(keys, ("tag", "src", "out", "by", "s", "t"), strict=True)), "pq")
    second = pipeline(
        dict(zip(keys, ("kind_of", "texts", "table", "index", "item", "kind"), strict=True)),
        ("red", "blue"),
    )
    assert first == second
    assert all(status is VersionStatus.NO_RECORDED_CHANGE for status, _, _ in first[0])
    assert first[1] == [(True, 1)]
