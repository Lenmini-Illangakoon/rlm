"""Question A on made-up traces: paths, exposure and outcomes (P0 §3, v3.3 §6.1)."""

import re
from dataclasses import replace
from itertools import combinations

import pytest
from made_up_trace import MadeUpTrace, build

from experiments.focused_benchmark.rootcheck.candidates import (
    AttributionStatus,
    extract_candidates,
)
from experiments.focused_benchmark.rootcheck.dependence import (
    Basis,
    PathStatus,
    RelevanceReason,
    assess_relevance,
    outcome,
)
from experiments.focused_benchmark.rootcheck.derivation import derive_values
from experiments.focused_benchmark.rootcheck.exposure import KNOWN_LIMIT, UNIT, Exposure
from experiments.focused_benchmark.rootcheck.ledger import proposal_prefix
from experiments.focused_benchmark.rootcheck.lineage import InputKind
from experiments.focused_benchmark.rootcheck.models import RelevanceState, Threshold, load_policy
from experiments.focused_benchmark.rootcheck.reuse import ReuseStatus, find_reuse

UNSEEN = {"unobserved": "non-builtin value"}
TAG = (
    'def tag(q):\n    if "x" in q:\n        return "one"\n    if "y" in q:\n'
    '        return "two"\n    return "rest"\n'
)
CLASSIFY = "marked = []\nfor who, q in rows:\n    marked.append((who, tag(q)))"
GROUP = (
    "from collections import defaultdict\ngroups = defaultdict(set)\n"
    "for who, kind in marked:\n    groups[who].add(kind)"
)
FILTER = (
    'kept = []\nfor who in groups:\n    if "never" in groups[who]:\n        continue\n'
    "    kept.append(who)\nkept = sorted(set(kept))"
)
PAIR = (
    "pairs = []\nfor i in range(len(kept)):\n    for j in range(i + 1, len(kept)):\n"
    "        pairs.append((kept[i], kept[j]))"
)
SEND = (
    'lines = [f"({a}, {b})" for a, b in pairs]\n'
    'answer["content"] = "\\n".join(lines)\nanswer["ready"] = True\n'
)
ROWS = [["a", "z"], ["b", "x"], ["c", "y"], ["d", "x"]]  # one of four falls back
UNRELATED = "names = []\nfor who, q in rows:\n    names.append(who)\nkept = sorted(set(names))"
LOOK = "seen = []\nfor who, kind in marked:\n    seen.append(kind)"


def category(text):
    return "one" if "x" in text else "two" if "y" in text else "rest"


def marked(rows):
    return [[who, category(text)] for who, text in rows]


def answer_for(members):
    return "\n".join(f"({a}, {b})" for a, b in combinations(sorted(set(members)), 2))


def classified(rows=ROWS, trace=None, code=CLASSIFY):
    trace = trace or MadeUpTrace()
    trace.block(f"{TAG}rows = {rows}", rows=rows)
    trace.block(code, marked=marked(rows), who=rows[-1][0], q=rows[-1][1])
    return trace


def assess(trace, content, code=f"{PAIR}\n{SEND}"):
    trace.block(code, captures=[content])
    trace.end_turn(selected=content)
    ledger = build(trace.rows)
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    deriver = derive_values(prefix)
    return assess_relevance(prefix, extract_candidates(prefix, deriver), deriver)


def only(found):
    (row,) = found.rows
    return row


def full_run(rows=ROWS, group=GROUP, choose=FILTER, members=None, **shown):
    members = sorted({who for who, _ in rows}) if members is None else members
    trace = classified(rows)
    trace.block(group, groups=UNSEEN, dates=UNSEEN)
    trace.block(choose, kept=members, **shown)
    return only(assess(trace, answer_for(members)))


def counts(row):
    return row.state, row.exposure.exposed, row.exposure.members


# Supported paths


def test_path_through_grouping_filter_pairs_and_join():
    row = full_run()
    assert (row.path, row.reasons, row.doubts) == (PathStatus.SUPPORTED, (), ())
    assert counts(row) == (RelevanceState.YES, 1, 4)
    steps = {(edge.kind, edge.operation) for edge in row.edges}
    assert {
        (InputKind.DATA, "GROUP_ADD"),
        (InputKind.CONTROL, "LIST_APPEND"),
        (InputKind.DATA, "LIST_APPEND"),
        (InputKind.DATA, "ANSWER_WRITE"),
    } <= steps
    assert (row.exposure.unit, row.exposure.known_limit) == (UNIT, KNOWN_LIMIT)


def test_every_edge_links_a_producing_version_to_its_reader():
    row = full_run()
    made = {row.version} | {edge.consumer for edge in row.edges}
    assert all(edge.producer in made for edge in row.edges)
    assert any(edge.producer == row.version for edge in row.edges)
    assert [e.consumer.binding for e in row.edges if e.operation == "ANSWER_WRITE"] == ["answer"]
    for edge in row.edges:
        assert edge.producer.event == edge.producer_event
        assert {edge.producer_event, edge.consumer_event} <= set(edge.evidence_ids)
        assert set(edge.evidence_ids) <= set(row.evidence_ids)


def test_loop_variables_and_groupings_never_count_as_observed():
    bases = {}
    for edge in full_run().edges:
        bases.setdefault(edge.producer.binding, set()).add(edge.basis)
    assert bases["marked"] == {Basis.OBSERVED}
    assert bases["groups"] == bases["kind"] == bases["i"] == {Basis.EXECUTED_PATH}


BY_CONDITION = (
    "from collections import defaultdict\ndates = defaultdict(list)\n"
    'for who, kind in marked:\n    if kind == "rest":\n        dates[who].append(1)'
)


def test_control_dependency_through_a_condition_on_the_category():
    """The grouping stores only constants, so the category decides but never flows as data."""
    choose = (
        "kept = []\nfor who, q in rows:\n    if dates.get(who, []):\n        continue\n"
        "    kept.append(who)\nkept = sorted(set(kept))"
    )
    row = full_run(group=BY_CONDITION, choose=choose, members=["b", "c", "d"])
    grouped = [edge.kind for edge in row.edges if edge.operation == "GROUP_APPEND"]
    assert row.path is PathStatus.SUPPORTED and grouped == [InputKind.CONTROL]
    assert counts(row) == (RelevanceState.NO_BELOW_THRESHOLD, 0, 3)  # `a` was excluded


@pytest.mark.parametrize("wanted", ["rest", "two"], ids=["taken", "not-taken"])
def test_condition_decides_a_value_whether_or_not_its_branch_ran(wanted):
    trace = classified()
    word = "late" if wanted == "rest" else "early"
    trace.block(
        f'word = "early"\nif marked[0][1] == "{wanted}":\n    word = "late"',
        word=word,
    )
    row = only(assess(trace, word, 'answer["content"] = word\nanswer["ready"] = True\n'))
    assert row.path is PathStatus.SUPPORTED
    assert (row.state, row.reasons) == (
        RelevanceState.INDETERMINATE,
        (RelevanceReason.NO_COMPARABLE_UNIT,),
    )


# Unresolved evidence


@pytest.mark.parametrize(
    "test",
    ["len(groups[who]) % 2 == 7", "limit in groups[who]"],
    ids=["unsupported-operation", "unknown-value"],
)
def test_membership_condition_that_cannot_be_resolved(test):
    trace = classified()
    trace.block(GROUP, groups=UNSEEN)
    choose = FILTER.replace('"never" in groups[who]', test)
    members = ["a", "b", "c", "d"]
    trace.block(choose, kept=members)
    row = only(assess(trace, answer_for(members)))
    assert counts(row) == (RelevanceState.INDETERMINATE, None, None)
    assert row.path is PathStatus.UNRESOLVED and row.doubts and row.edges == ()
    assert row.exposure.unknown


def test_possible_change_before_the_filter_leaves_the_path_unresolved():
    """The filter is shown to have run, but what its condition read is not settled."""
    trace = classified()
    trace.block(GROUP, groups=UNSEEN)
    trace.block("import other\nother.change(groups)")
    trace.block(FILTER.replace("\nkept = sorted(set(kept))", ""), kept=list("abcd"))
    row = only(assess(trace, answer_for("abcd")))
    assert (row.path, row.edges) == (PathStatus.UNRESOLVED, ())
    assert counts(row) == (RelevanceState.INDETERMINATE, None, None)
    assert "CALL_EFFECT_UNKNOWN" in row.doubts


def test_unsupported_step_behind_the_answer_prevents_a_claim_of_absence():
    trace = classified()
    trace.block(LOOK, seen=["rest", "one", "two", "one"])
    trace.block(UNRELATED, names=list("abcd"), kept=list("abcd"))
    trace.block("kept = [who for who in kept]", kept=list("abcd"))  # outside P0 §2.1
    row = only(assess(trace, answer_for("abcd")))
    assert (row.state, row.reasons) == (
        RelevanceState.INDETERMINATE,
        (RelevanceReason.DEFINITION_UNRESOLVED,),
    )
    assert row.doubts == ("UNSUPPORTED_OPERATION",)


def test_unknown_f_is_reported_next_to_a_known_u():
    trace = MadeUpTrace()
    trace.block(f"{TAG}rows = {ROWS}", rows=ROWS)
    impossible = [["a", "odd"], ["b", "one"], ["c", "two"], ["d", "one"]]
    trace.block(CLASSIFY, marked=impossible)  # a value that the classifier never returns
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=["a", "b", "c", "d"])
    row = only(assess(trace, answer_for("abcd")))
    assert counts(row) == (RelevanceState.INDETERMINATE, None, 4)
    assert row.path is PathStatus.SUPPORTED
    assert row.reasons == (RelevanceReason.ATTRIBUTION_UNRESOLVED,) and row.exposure.unknown


def test_unknown_members_are_not_counted_as_zero():
    rows = [[UNSEEN, "z"], [UNSEEN, "x"]]
    trace = MadeUpTrace()
    trace.block(f"{TAG}rows = load()", rows=rows)
    trace.block(CLASSIFY, marked=[[UNSEEN, "rest"], [UNSEEN, "one"]])
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=[UNSEEN, UNSEEN])
    row = only(assess(trace, "(p, q)"))
    assert counts(row) == (RelevanceState.INDETERMINATE, None, None)
    assert row.exposure.unknown


def test_evidence_after_the_proposal_is_refused():
    """The filter of the submitting block is shown only by a snapshot after the capture."""
    trace = classified()
    trace.block(GROUP, groups=UNSEEN)
    choose = FILTER.replace('"never" in groups[who]', "len(groups[who]) % 2 == 7")
    content = answer_for("abcd")
    start = trace.emit("python_start", code=f"{choose}\n{PAIR}\n{SEND}", phase="execution")
    trace.write(start, "content", content)
    trace.write(start, "ready", True)
    trace.capture(start, content)
    trace.result(start, final_answer=content, kept=["a", "b", "c", "d"])
    trace.blocks_in_turn += 1
    trace.end_turn(selected=content)
    ledger = build(trace.rows)
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    deriver = derive_values(prefix)
    found = extract_candidates(prefix, deriver)
    row = only(assess_relevance(prefix, found, deriver))
    assert counts(row) == (RelevanceState.INDETERMINATE, None, None)

    later = replace(prefix, ledger=ledger)
    with pytest.raises(ValueError, match="after the proposal"):
        assess_relevance(later, found, derive_values(later))


# Versions


def test_overwritten_intermediate_is_traced_at_the_version_consumed():
    """The grouping made from the result is replaced before the filter reads that name."""
    trace = classified()
    trace.block(GROUP, groups=UNSEEN)
    again = GROUP.replace("who, kind in marked", "who, kind in rows")
    trace.block(again, groups=UNSEEN)
    trace.block(FILTER, kept=["a", "b", "c", "d"])
    row = only(assess(trace, answer_for("abcd")))
    assert (row.state, row.path, row.edges) == (RelevanceState.NO_PATH, PathStatus.ABSENT, ())


def test_replacing_the_result_after_its_use_keeps_the_version_that_was_read():
    trace = classified()
    trace.block(GROUP, groups=UNSEEN)
    trace.block("marked = []", marked=[])
    trace.block(FILTER, kept=["a", "b", "c", "d"])
    row = only(assess(trace, answer_for("abcd")))
    assert counts(row) == (RelevanceState.YES, 1, 4)
    assert (row.version.binding, row.version.revision) == ("marked", 2)


def test_replaced_result_does_not_pass_its_attribution_on():
    trace = classified()
    replaced = [["a", "rest"], ["b", "rest"]]
    trace.block(f"marked = {replaced}", marked=replaced)
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=["a", "b"])
    found = assess(trace, answer_for("ab"))
    assert (found.rows, found.state) == ((), RelevanceState.NOT_EVALUATED)
    assert found.reason is RelevanceReason.NO_CURRENT_RESULT


def test_stale_earlier_version_is_not_counted():
    """The first attempt fell back for every member, the one behind the answer for none."""
    stale = [[who, "z"] for who in "abcd"]
    trace = classified(stale)
    trace.block(GROUP, groups=UNSEEN)
    current = [[who, "x"] for who in "abcd"]
    trace.block(f"rows = {current}", rows=current)
    trace.block(CLASSIFY, marked=marked(current))
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=["a", "b", "c", "d"])
    row = only(assess(trace, answer_for("abcd")))
    assert counts(row) == (RelevanceState.NO_BELOW_THRESHOLD, 0, 4)
    assert row.version.revision == 4


def test_revisions_of_one_list_are_assessed_separately():
    """Only the later revision is behind the answer. The earlier one was just looked at."""
    trace = classified()
    trace.block(LOOK, seen=["rest", "one", "two", "one"])
    more = [["e", "z"]]
    trace.block(f"extra = {more}", extra=more)
    add = "for who, q in extra:\n    marked.append((who, tag(q)))"
    trace.block(add, marked=marked([*ROWS, *more]), who="e", q="z")
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=list("abcde"))
    found = {row.version.revision: row for row in assess(trace, answer_for("abcde")).rows}
    assert {number: row.state for number, row in found.items()} == {
        2: RelevanceState.NO_PATH,
        3: RelevanceState.INDETERMINATE,
    }
    assert found[3].path is PathStatus.SUPPORTED and found[2].edges == ()
    assert counts(found[3])[1:] == (None, 5)  # two loops fill it, so attribution stays open


def test_derivation_that_disagrees_supports_no_edge():
    trace = classified()
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=["a", "b", "c"])  # the filter keeps four members
    row = only(assess(trace, answer_for("abc")))
    assert counts(row) == (RelevanceState.INDETERMINATE, None, None)
    assert (row.path, row.edges) == (PathStatus.UNRESOLVED, ())
    assert "DERIVATION_DISAGREES" in row.doubts


# No path


def test_unused_result_has_no_path_after_a_complete_search():
    everything = [[who, "z"] for who in "abcd"]  # frequency alone creates no dependency
    trace = classified(everything)
    trace.block(LOOK, seen=["rest"] * 4)
    trace.block(UNRELATED, names=list("abcd"), kept=list("abcd"))
    row = only(assess(trace, answer_for("abcd")))
    assert (row.state, row.path) == (RelevanceState.NO_PATH, PathStatus.ABSENT)
    assert (row.edges, row.reasons) == ((), ())


def test_unused_result_is_indeterminate_after_an_incomplete_search():
    trace = classified()
    trace.block(LOOK, seen=["rest", "one", "two", "one"])
    trace.block("note = rlm_query('p', 'c')", note="r")
    trace.block(UNRELATED, names=list("abcd"), kept=list("abcd"))
    row = only(assess(trace, answer_for("abcd")))
    assert (row.state, row.path) == (RelevanceState.INDETERMINATE, PathStatus.UNRESOLVED)
    assert (row.reasons, row.edges) == ((RelevanceReason.SEARCH_INCOMPLETE,), ())


def test_reading_another_field_of_the_items_does_not_use_the_category():
    trace = classified()
    use = "names = []\nfor who, kind in marked:\n    names.append(who)\nkept = sorted(set(names))"
    trace.block(use, names=list("abcd"), kept=list("abcd"))
    assert only(assess(trace, answer_for("abcd"))).state is RelevanceState.NO_PATH


def test_number_of_keys_does_not_depend_on_the_category():
    choose = FILTER.replace('"never" in groups[who]', "len(groups) > 9")
    assert full_run(choose=choose).state is RelevanceState.NO_PATH


def test_number_of_different_categories_depends_on_the_category():
    """A set keeps each category once, so its size changes with them."""
    rows = [["a", "z"], ["a", "z"], ["b", "x"], ["b", "y"]]
    choose = FILTER.replace('"never" in groups[who]', "len(groups[who]) > 1")
    assert counts(full_run(rows, choose=choose, members=["a"])) == (RelevanceState.YES, 1, 1)


def test_equal_values_do_not_create_a_dependency():
    trace = classified()
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=list("abcd"))
    trace.block("copy = sorted(['d', 'c', 'b', 'a'])", copy=list("abcd"))
    row = only(assess(trace, answer_for("abcd"), f"{PAIR.replace('kept', 'copy')}\n{SEND}"))
    assert (row.state, row.edges) == (RelevanceState.NO_PATH, ())


@pytest.mark.parametrize("shown", [True, False])
def test_typed_answer_claims_no_dependency(shown):
    """A printed match is only possible reuse. It leaves absence open and adds no edge."""
    trace = classified()
    show = "\nprint(seen)" if shown else ""
    trace.block(LOOK + show, seen=["rest", "one", "two", "one"], stdout="rest" if shown else "")
    trace.end_turn()
    trace.block('answer["content"] = "rest"\nanswer["ready"] = True', captures=["rest"])
    trace.end_turn(selected="rest")
    ledger = build(trace.rows)
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    deriver = derive_values(prefix)
    row = only(assess_relevance(prefix, extract_candidates(prefix, deriver), deriver))
    expected = ReuseStatus.POSSIBLE_REUSE if shown else ReuseStatus.NO_MATCH
    assert find_reuse(prefix).status is expected
    assert (row.edges, row.exposure.exposed, row.exposure.members) == ((), None, None)
    if shown:
        assert row.state is RelevanceState.INDETERMINATE
        assert row.reasons == (RelevanceReason.SHOWN_BEFORE_TYPED_ANSWER,)
    else:
        assert row.state is RelevanceState.NO_PATH


def test_no_candidate_leaves_the_question_unevaluated():
    trace = MadeUpTrace()
    trace.block(f"rows = {ROWS}", rows=ROWS)
    trace.block(UNRELATED, names=list("abcd"), kept=list("abcd"))
    found = assess(trace, answer_for("abcd"))
    assert (found.rows, found.state) == ((), RelevanceState.NOT_EVALUATED)
    assert found.reason is RelevanceReason.EMPTY_CANDIDATE_SET


@pytest.mark.parametrize(
    "body",
    [
        'if "x" in q:\n        return "one"\n    return "rest"',
        'if "x" in q:\n        return "one"\n    if "y" in q:\n        return "two"\n    return q',
        'if "x" in q:\n        return "one"\n    if "y" in q:\n        return "rest"\n'
        '    if "z" in q:\n        return "two"\n    return "rest"',
    ],
    ids=["condition-2", "condition-1", "condition-3"],
)
def test_function_that_is_no_fallback_classifier_gets_no_row(body):
    """Case (a) of the owner ruling: P0 §4 conditions 1 to 3 fail."""
    trace = MadeUpTrace()
    trace.block(f"def tag(q):\n    {body}\nkind = tag('x')\nword = kind", kind="one", word="one")
    found = assess(trace, "one", 'answer["content"] = word\nanswer["ready"] = True\n')
    assert (found.rows, found.state) == ((), RelevanceState.NOT_EVALUATED)
    assert found.reason is RelevanceReason.EMPTY_CANDIDATE_SET


IMPOSSIBLE = [["a", "odd"], ["b", "one"], ["c", "two"], ["d", "one"]]
WRITE = 'answer["content"] = {}\nanswer["ready"] = True\n'


@pytest.mark.parametrize(
    ("blocks", "submit", "state"),
    [
        ([(CLASSIFY, {"marked": IMPOSSIBLE})], '"rest"', RelevanceState.NO_PATH),
        ([("if flag:\n    kind = tag('q')", {})], '"rest"', RelevanceState.INDETERMINATE),
        (
            [(CLASSIFY, {"marked": marked(ROWS)}), ("import other\nother.change(marked)", {})],
            '"rest"',
            RelevanceState.INDETERMINATE,
        ),
        ([("print(tag('q'))", {})], '"rest"', RelevanceState.INDETERMINATE),
        ([], "tag('q')", RelevanceState.INDETERMINATE),
    ],
    ids=["attribution", "execution", "version", "never-stored", "submitted-directly"],
)
def test_uncertain_result_keeps_its_row_although_nothing_reads_it(blocks, submit, state):
    """Case (b) of the owner ruling: the candidate qualifies, so it is always assessed."""
    trace = MadeUpTrace()
    trace.block(f"{TAG}rows = {ROWS}", rows=ROWS)
    for code, shown in blocks:
        trace.block(code, **shown)
    found = assess(trace, "rest", WRITE.format(submit))
    assert (found.state, found.reason) == (None, None)
    row = only(found)
    assert counts(row) == (state, None, None) and row.edges == ()


# Results that are only printed


PRINT = "print(marked)"
PRINT_EACH = "for who, kind in marked:\n    print(who, kind)"
TYPED = 'answer["content"] = "rest"\nanswer["ready"] = True\n'
EACH_VALUE = (
    "marked = []\nfor who, q in rows:\n    kind = tag(q)\n    print(kind)\n    marked.append(kind)"
)
COPY = (RelevanceState.INDETERMINATE, (RelevanceReason.SHOWN_BEFORE_TYPED_ANSWER,))
ABSENT = (RelevanceState.NO_PATH, ())


def printed(blocks, submit=TYPED, content="rest", same_turn=False, code=CLASSIFY):
    trace = MadeUpTrace()
    trace.block(f"{TAG}rows = {ROWS}", rows=ROWS)
    kinds = [kind for _, kind in marked(ROWS)]
    trace.block(code, marked=kinds if code == EACH_VALUE else marked(ROWS), kind=kinds[-1])
    for block, shown in blocks:
        trace.block(block, stdout="rest", **shown)
    if not same_turn:
        trace.end_turn()
    return assess(trace, content, submit)


@pytest.mark.parametrize("show", [PRINT, PRINT_EACH], ids=["whole", "each-item"])
@pytest.mark.parametrize("replaced", [False, True])
def test_printed_result_is_assessed_for_a_typed_answer(show, replaced):
    """The owner ruling: the row stays, whether or not the result was replaced afterwards."""
    after = [("marked = []", {"marked": []})] if replaced else []
    row = only(printed([(show, {}), *after]))
    assert (row.state, row.reasons) == COPY
    assert (row.path, row.edges) == (PathStatus.UNRESOLVED, ())  # printing is no dependency
    assert row.version.revision == 2


def test_printed_result_has_no_path_to_an_answer_computed_without_it():
    use = (UNRELATED, {"names": list("abcd"), "kept": list("abcd")})
    row = only(printed([(PRINT, {}), use], f"{PAIR}\n{SEND}", answer_for("abcd")))
    assert (row.state, row.reasons, row.path) == (*ABSENT, PathStatus.ABSENT)


def test_printed_result_is_open_after_an_incomplete_search():
    use = (UNRELATED, {"names": list("abcd"), "kept": list("abcd")})
    blocks = [(PRINT, {}), ("note = rlm_query('p', 'c')", {"note": "r"}), use]
    row = only(printed(blocks, f"{PAIR}\n{SEND}", answer_for("abcd")))
    assert (row.state, row.reasons) == (
        RelevanceState.INDETERMINATE,
        (RelevanceReason.SEARCH_INCOMPLETE,),
    )


def test_output_of_the_submitting_turn_cannot_be_copied_into_its_answer():
    """The response was written before any of its blocks ran."""
    row = only(printed([(PRINT, {})], same_turn=True))
    assert (row.state, row.reasons) == ABSENT


def test_only_the_printed_revision_is_kept():
    add = "for who, q in rows:\n    marked.append((who, 'x'))"
    after = {"marked": [*marked(ROWS), *([who, "x"] for who, _ in ROWS)]}
    row = only(printed([(PRINT, {}), (add, after)]))
    assert row.version.revision == 2 and (row.state, row.reasons) == COPY


def test_printing_each_value_before_it_is_stored_keeps_that_value():
    row = only(printed([], code=EACH_VALUE))
    assert row.version.binding == "kind" and (row.state, row.reasons) == COPY


def test_printing_the_list_before_it_was_filled_shows_no_result():
    code = CLASSIFY.replace("marked = []", "marked = []\nprint(marked)")
    found = printed([], code=code)
    assert (found.rows, found.reason) == ((), RelevanceReason.NO_CURRENT_RESULT)


# Output of a block that then failed


FAILURE = "\nValueError: made up"
IN_ONE = f"{CLASSIFY}\n{PRINT}\nfail()"
LINE = "[('a', 'rest')]\n"


def after_failure(code, stdout, submit=TYPED, content="rest", same_turn=False, use=None):
    """The classifier is defined earlier. Its result may exist only in the failed block."""
    trace = MadeUpTrace()
    trace.block(f"{TAG}rows = {ROWS}", rows=ROWS)
    trace.block(code, stderr=FAILURE, stdout=stdout)
    if use:
        trace.block(use, names=list("abcd"), kept=list("abcd"))
    if not same_turn:
        trace.end_turn()
    return assess(trace, content, submit)


@pytest.mark.parametrize(
    "code",
    [
        IN_ONE,
        f"{CLASSIFY}\n{PRINT_EACH}\nfail()",
        "kind = tag('q')\nprint(kind)\nfail()",
        "print(tag('q'))\nfail()",
        "def show(q):\n    print(tag(q))\nshow('q')\nfail()",
    ],
    ids=["whole", "each-item", "single", "never-stored", "inside-a-function"],
)
def test_result_printed_before_an_exception_is_assessed(code):
    row = only(after_failure(code, "rest\n"))
    assert (row.state, row.reasons) == COPY
    assert (row.path, row.edges, row.version) == (PathStatus.UNRESOLVED, (), None)
    assert row.evidence_ids  # the failed block is named


def test_attribution_of_failed_output_stays_uncertain():
    trace = MadeUpTrace()
    trace.block(f"{TAG}rows = {ROWS}", rows=ROWS)
    trace.block(IN_ONE, stderr=FAILURE, stdout=LINE)
    trace.end_turn()
    trace.block(TYPED, captures=["rest"])
    trace.end_turn(selected="rest")
    ledger = build(trace.rows)
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    (row,) = extract_candidates(prefix, derive_values(prefix)).rows
    assert row.status is AttributionStatus.INDETERMINATE and row.reasons
    assert (row.version, row.fallback_positions, row.lost) == (None, None, True)
    assert len(row.printed_by) == 1


@pytest.mark.parametrize(
    ("code", "stdout"),
    [
        (IN_ONE, ""),
        (f"print('start')\n{IN_ONE}", "start\n"),
        (f"print('start')\n{CLASSIFY}\nprint('go')\nfail()\n{PRINT}", "start\ngo\n"),
        ("print(tag('q'))\nfail()", ""),
    ],
    ids=["no-output", "earlier-line-only", "print-after-the-error", "never-stored"],
)
def test_print_that_was_never_reached_shows_nothing(code, stdout):
    found = after_failure(code, stdout)
    assert all(row.state is RelevanceState.NO_PATH for row in found.rows)
    assert found.rows or found.reason is RelevanceReason.NO_CURRENT_RESULT


@pytest.mark.parametrize(
    ("code", "stdout"),
    [
        (f"print('start')\n{IN_ONE}", "start\n[]\n"),
        (f"print('start', end='')\n{IN_ONE}", "start[]\n"),
        (f"if rows:\n    print('start')\n{IN_ONE}", "start\n"),
        (f"import sys\nold = sys.stdout\nprint('start')\n{IN_ONE}", "start\n"),
    ],
    ids=["enough-lines", "no-line-break", "conditional-line", "redirected"],
)
def test_print_that_may_have_been_reached_is_kept(code, stdout):
    row = only(after_failure(code, stdout))
    assert row.state is RelevanceState.INDETERMINATE


def test_failed_output_of_the_submitting_turn_cannot_be_copied():
    row = only(after_failure(IN_ONE, LINE, same_turn=True))
    assert (row.state, row.reasons) == ABSENT


def test_failed_output_does_not_touch_an_answer_computed_without_it():
    """Printing alone is no dependency. The bindings of the failed block are gone."""
    found = after_failure(IN_ONE, LINE, f"{PAIR}\n{SEND}", answer_for("abcd"), use=UNRELATED)
    assert (only(found).state, only(found).edges) == (RelevanceState.NO_PATH, ())


def test_failed_block_that_changed_something_behind_the_answer_stays_open():
    code = f"{CLASSIFY}\nrows.append(marked[0])\n{PRINT}\nfail()"
    found = after_failure(code, LINE, f"{PAIR}\n{SEND}", answer_for("abcd"), use=UNRELATED)
    assert only(found).state is RelevanceState.INDETERMINATE


def test_earlier_result_printed_by_a_failed_block_keeps_its_version():
    trace = classified()
    trace.block(f"{PRINT}\nfail()", stderr=FAILURE, stdout=LINE)
    trace.end_turn()
    row = only(assess(trace, "rest", TYPED))
    assert (row.state, row.reasons) == COPY and row.version.revision == 2


# Exposure


@pytest.mark.parametrize(
    ("exposed", "members", "state"),
    [
        (0, 4, RelevanceState.NO_BELOW_THRESHOLD),
        (1, 4, RelevanceState.YES),
        (2, 4, RelevanceState.YES),
        (1, 5, RelevanceState.NO_BELOW_THRESHOLD),
    ],
)
def test_threshold_boundaries(exposed, members, state):
    rows = [[who, "z" if n < exposed else "x"] for n, who in enumerate("abcdefgh"[:members])]
    assert counts(full_run(rows)) == (state, exposed, members)


def test_cutoff_comes_from_the_policy_and_is_compared_in_whole_numbers():
    assert load_policy().exposure_threshold == full_run().exposure.cutoff == Threshold(1, 4)
    for exposed, state in ((332, RelevanceState.NO_BELOW_THRESHOLD), (333, RelevanceState.YES)):
        exposure = Exposure(exposed, 999, UNIT, Threshold(1, 3))
        assert outcome(exposure, exposure.cutoff) is state


def test_no_members_is_indeterminate():
    choose = FILTER.replace('"never" in', '"never" not in')
    row = full_run(choose=choose, members=[])
    assert counts(row) == (RelevanceState.INDETERMINATE, 0, 0)
    assert row.reasons == (RelevanceReason.NO_MEMBERS,)


def test_member_with_several_fallback_items_counts_once():
    rows = [["a", "z"], ["a", "w"], ["a", "x"], ["b", "x"], ["b", "x"], ["c", "x"]]
    assert counts(full_run(rows)) == (RelevanceState.YES, 1, 3)


def test_excluded_member_is_not_counted():
    rows = [["a", "z"], ["b", "x"], ["c", "x"]]
    choose = FILTER.replace('"never"', '"rest"')
    row = full_run(rows, choose=choose, members=["b", "c"])
    assert counts(row) == (RelevanceState.NO_BELOW_THRESHOLD, 0, 2)


DIRECT = (
    "kept = []\nfor who, n, kind in marked:\n    if {test}:\n        continue\n"
    "    kept.append(who)\nkept = sorted(set(kept))"
)


@pytest.mark.parametrize(
    ("test", "exposed"),
    [('kind == "never"', 2), ('n > 5 or kind == "never"', 1), ('kind == "never" or n > 5', 2)],
    ids=["always-read", "not-reached", "read-first"],
)
def test_only_items_whose_category_was_read_count(test, exposed):
    """`b` has two items. With the number first, its fallback item is dropped unread."""
    rows = [["a", 1, "z"], ["b", 9, "z"], ["b", 1, "x"], ["c", 1, "x"]]
    trace = MadeUpTrace()
    trace.block(f"{TAG}rows = {rows}", rows=rows)
    trace.block(
        "marked = []\nfor who, n, q in rows:\n    marked.append((who, n, tag(q)))",
        marked=[[who, n, category(q)] for who, n, q in rows],
    )
    trace.block(DIRECT.format(test=test), kept=["a", "b", "c"])
    row = only(assess(trace, answer_for("abc")))
    assert row.exposure.exposed == exposed and row.exposure.members == 3


CHAINED = (
    f"{FILTER.replace('kept', 'good')}\nkept = []\nfor who in good:\n"
    "    if who == 'd':\n        continue\n    kept.append(who)"
)
LISTED = (
    f"{FILTER.replace('kept', 'good')}\nkept = []\nfor who, q in rows:\n"
    "    if who not in good:\n        continue\n    kept.append(who)\nkept = sorted(set(kept))"
)
BY_KEY = "kept = []\nfor who in dates:\n    kept.append(who)"


@pytest.mark.parametrize(
    ("group", "choose", "members", "expected"),
    [
        (GROUP, CHAINED, "abc", (RelevanceState.YES, 1, 3)),
        (GROUP, LISTED, "abcd", (RelevanceState.YES, 1, 4)),
        (BY_CONDITION, BY_KEY, "a", (RelevanceState.YES, 1, 1)),
    ],
    ids=["filter-of-a-filter", "member-of-a-filtered-list", "key-made-by-a-condition"],
)
def test_membership_decided_in_several_steps(group, choose, members, expected):
    last = "a" if choose is BY_KEY else "d"  # the loop variable that the snapshot shows
    row = full_run(group=group, choose=choose, members=list(members), who=last)
    assert counts(row) == expected


def test_intermediate_names_of_the_condition_are_followed():
    choose = (
        "kept = []\nfor who in groups:\n"
        '    fine = "one" in groups[who] or "rest" in groups[who]\n'
        "    if not fine:\n        continue\n    known = groups.get(who, [])\n"
        '    if all(kind != "two" for kind in sorted(known)):\n        kept.append(who)\n'
        "kept = sorted(set(kept))"
    )
    rows = [*ROWS, ["d", "y"]]
    row = full_run(rows, choose=choose, members=["a", "b"])
    assert counts(row) == (RelevanceState.YES, 1, 2)


@pytest.mark.parametrize(
    ("choose", "pair"),
    [
        (FILTER.replace("groups[who]", "groups['a']"), PAIR),
        (FILTER.replace('"never" in groups[who]', "str(groups) == 'x'"), PAIR),
        (FILTER, PAIR.replace("range(len(kept))", "range(1, len(kept))")),
        (FILTER, "pairs = []\nfor who in kept:\n    pairs.append((who, 1))"),
        (
            UNRELATED,
            PAIR.replace(
                "        pairs", '        if "never" not in groups[kept[i]]:\n            pairs'
            ),
        ),
    ],
    ids=["entry-of-another", "whole-grouping", "part-of-the-list", "no-pairing", "not-a-filter"],
)
def test_other_patterns_define_no_unit(choose, pair):
    trace = classified()
    trace.block(GROUP, groups=UNSEEN)
    trace.block(choose, kept=list("abcd"))
    if "who in kept" in pair:
        content = "\n".join(f"({who}, 1)" for who in "abcd")
    else:
        content = answer_for("bcd" if "range(1" in pair else "abcd")
    row = only(assess(trace, content, f"{pair}\n{SEND}"))
    assert row.path is PathStatus.SUPPORTED and row.edges
    assert counts(row) == (RelevanceState.INDETERMINATE, None, None)
    assert row.reasons == (RelevanceReason.NO_COMPARABLE_UNIT,) and row.exposure.unknown


# Independence from names


RENAMED = {
    **{"tag": "f1", "q": "t", "rows": "source", "marked": "v1", "who": "k", "kind": "c"},
    **{"groups": "m", "kept": "z9", "pairs": "out", "lines": "s", "one": "cat", "two": "dog"},
    **{"rest": "bird", "never": "fish", "i": "left", "j": "right"},
}


def renamed(value):
    if isinstance(value, str):
        return re.sub(r"\b(" + "|".join(RENAMED) + r")\b", lambda m: RENAMED[m.group()], value)
    return [renamed(item) for item in value]


def test_renaming_everything_changes_nothing():
    trace = MadeUpTrace()
    trace.block(renamed(TAG) + f"source = {ROWS}", source=ROWS)
    trace.block(renamed(CLASSIFY), v1=renamed(marked(ROWS)))
    trace.block(renamed(GROUP), m=UNSEEN)
    trace.block(renamed(FILTER), z9=list("abcd"))
    other = only(assess(trace, answer_for("abcd"), renamed(f"{PAIR}\n{SEND}")))
    row = full_run()
    assert counts(other) == counts(row) and other.path is row.path

    def shape(found):
        return [(e.kind, e.operation, e.basis, e.position, e.evidence_ids) for e in found.edges]

    assert sorted(shape(other)) == sorted(shape(row))
