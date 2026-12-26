"""Question B on made-up traces: the six conditions and the outcomes (P0 §4, v3.3 §6.2)."""

import re
from dataclasses import replace

import pytest
from made_up_trace import MadeUpTrace, build

from experiments.focused_benchmark.rootcheck.candidates import (
    CandidateReason,
    CandidateStatus,
    extract_candidates,
)
from experiments.focused_benchmark.rootcheck.dependence import (
    RelevanceReason,
    Slice,
    assess_relevance,
)
from experiments.focused_benchmark.rootcheck.derivation import derive_values
from experiments.focused_benchmark.rootcheck.ledger import proposal_prefix
from experiments.focused_benchmark.rootcheck.models import RelevanceState, RiskState
from experiments.focused_benchmark.rootcheck.risks import (
    Condition,
    ConditionState,
    assess_risks,
    attribution,
    judge,
    structure,
)
from experiments.focused_benchmark.rootcheck.usage import category_use

YES, NO = ConditionState.ESTABLISHED, ConditionState.DISPROVEN
OPEN, SKIPPED = ConditionState.INDETERMINATE, ConditionState.NOT_EVALUATED
UNSEEN = {"unobserved": "non-builtin value"}
TASK = "Each text has one of three types: plant, animal, mineral. List every pair of writers."
TAG = (
    'def tag(q):\n    if "x" in q:\n        return "plant"\n    if "y" in q:\n'
    '        return "animal"\n    return "mineral"\n'
)
CLASSIFY = "marked = []\nfor who, q in rows:\n    marked.append((who, tag(q)))"
GROUP = (
    "from collections import defaultdict\ngroups = defaultdict(set)\n"
    "for who, kind in marked:\n    groups[who].add(kind)"
)
TEST = '"animal" in groups[who]'
FILTER = f"kept = []\nfor who in groups:\n    if {TEST}:\n        continue\n    kept.append(who)"
PAIR = (
    "pairs = []\nfor i in range(len(kept)):\n    for j in range(i + 1, len(kept)):\n"
    "        pairs.append((kept[i], kept[j]))"
)
SEND = (
    'lines = [f"({a}, {b})" for a, b in pairs]\n'
    'answer["content"] = "\\n".join(lines)\nanswer["ready"] = True\n'
)
WRITE = 'answer["content"] = {}\nanswer["ready"] = True\n'
ROWS = [["a", "z"], ["b", "x"], ["c", "y"], ["d", "x"]]  # `a` falls back, `c` is filtered out
KEPT = ["a", "b", "d"]
PAIRS = "(a, b)\n(a, d)\n(b, d)"


def category(text):
    return "plant" if "x" in text else "animal" if "y" in text else "mineral"


def marked(rows):
    return [[who, category(text)] for who, text in rows]


def start(task=TASK, tag=TAG, rows=ROWS, **given):
    trace = MadeUpTrace({"args": ["data"], "kwargs": {"root_prompt": task, **given}})
    trace.block(f"{tag}rows = {rows}", rows=rows)
    return trace


def parts(trace, content=PAIRS, code=f"{PAIR}\n{SEND}"):
    """Everything up to Question B for the first proposal."""
    trace.block(code, captures=[content])
    trace.end_turn(selected=content)
    ledger = build(trace.rows)
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    deriver = derive_values(prefix)
    found = extract_candidates(prefix, deriver)
    return prefix, found, assess_relevance(prefix, found, deriver), deriver


def full_run(task=TASK, test=TEST, rows=ROWS, kept=KEPT, content=PAIRS, before=(), **given):
    trace = start(task, rows=rows, **given)
    trace.block(CLASSIFY, marked=marked(rows))
    for code, shown in before:
        trace.block(code, **shown)
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER.replace(TEST, test), kept=kept)
    return assess_risks(*parts(trace, content))


def only(found):
    (row,) = found.rows
    return row


def states(row):
    return [row.conditions[condition].state for condition in Condition]


def reasons(row, condition):
    return row.conditions[condition].reasons


# All six conditions


def test_all_six_conditions_give_yes():
    row = only(full_run())
    assert (row.state, states(row)) == (RiskState.YES, [YES] * 6)
    assert row.stopped_by is None
    assert [f.reasons for f in row.conditions.values()] == [()] * 5 + [("LISTED_AS_A_PEER",)]


def test_fallback_count_is_over_classifications_and_apart_from_the_exposure():
    rows = [["a", "z"], ["a", "w"], ["a", "x"], ["b", "x"], ["b", "x"], ["d", "x"]]
    trace = start(rows=rows)
    trace.block(CLASSIFY, marked=marked(rows))
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=KEPT)
    found = parts(trace)
    row = only(assess_risks(*found))
    exposure = found[2].rows[0].exposure
    assert (row.fallback.numerator, row.fallback.denominator) == (2, 6)
    assert (exposure.exposed, exposure.members) == (1, 3)
    assert row.fallback.unit != exposure.unit


def test_every_finding_names_recorded_events():
    trace = start()
    trace.block(CLASSIFY, marked=marked(ROWS))
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=KEPT)
    prefix, *rest = parts(trace)
    row = only(assess_risks(prefix, *rest))
    known = {event.id for event in prefix.ledger.events}
    assert row.evidence_ids and set(row.evidence_ids) <= known
    for condition in Condition:
        ids = row.conditions[condition].evidence_ids
        assert ids and set(ids) <= set(row.evidence_ids)
    assert row.conditions[Condition.SUBSTANTIVE_CATEGORY].evidence_ids == (trace.root,)


# Each condition on its own


@pytest.mark.parametrize("condition", list(Condition))
def test_outcome_when_one_condition_fails_or_is_open(condition):
    every = dict.fromkeys(Condition, YES)
    assert judge(every, complete=True) is RiskState.YES
    assert judge(every | {condition: NO}, complete=True) is RiskState.NO
    assert judge(every | {condition: NO}, complete=False) is RiskState.INDETERMINATE
    assert judge(every | {condition: OPEN}, complete=True) is RiskState.INDETERMINATE
    with pytest.raises(ValueError, match="all six"):
        judge(every | {condition: SKIPPED}, complete=True)


@pytest.mark.parametrize(
    "tag",
    [
        TAG.replace('    return "mineral"\n', "    return q\n"),
        TAG.replace('return "animal"', 'return "plant"'),
        TAG.replace('return "animal"', 'return "mineral"'),
    ],
    ids=["condition-1", "condition-2", "condition-3"],
)
def test_function_that_fails_conditions_1_to_3_leaves_no_risk_row(tag):
    trace = start(tag=tag)
    trace.block(CLASSIFY, marked=marked(ROWS))
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=KEPT)
    found = assess_risks(*parts(trace))
    assert (found.rows, found.state) == ((), RiskState.NOT_EVALUATED)
    assert found.reason is RelevanceReason.EMPTY_CANDIDATE_SET


def test_reasons_of_step_3_disprove_their_own_condition_only():
    for number, reason in enumerate(
        [
            CandidateReason.NO_UNCONDITIONAL_DEFAULT,
            CandidateReason.FEWER_THAN_TWO_OTHER_CATEGORIES,
            CandidateReason.DEFAULT_RETURNED_ELSEWHERE,
        ]
    ):
        found = [finding.state for finding in structure((reason,), ("e1",)).values()]
        assert found == [NO if index == number else YES for index in range(3)]


def test_condition_5_is_never_disproven_by_uncertain_evidence():
    trace = start()
    trace.block(CLASSIFY, marked=[["a", "odd"], *marked(ROWS)[1:]])  # it cannot return this
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=KEPT)
    found = parts(trace)
    (row,) = found[1].rows
    finding = attribution(row, CandidateStatus.QUALIFIES)
    assert finding.state is OPEN and "VALUE_NOT_RETURNED" in finding.reasons
    assert only(assess_risks(*found)).state is RiskState.NOT_EVALUATED


def test_condition_5_needs_a_shown_execution():
    trace = start()
    trace.block(CLASSIFY, marked=marked(ROWS))
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=KEPT)
    (row,) = parts(trace)[1].rows
    assert attribution(row, CandidateStatus.QUALIFIES).state is YES
    assert attribution(row, CandidateStatus.UNCERTAIN).state is OPEN
    assert attribution(replace(row, version=None), CandidateStatus.QUALIFIES).state is OPEN


# Condition 4


def use_of(code, submit, content, **shown):
    trace = start()
    trace.block(CLASSIFY, marked=marked(ROWS))
    trace.block(code, stdout="mineral", **shown)
    prefix, found, _, deriver = parts(trace, content, submit)
    (row,) = found.rows
    use = category_use(Slice(prefix, deriver), row)
    return use.established, use.possible


@pytest.mark.parametrize(
    ("code", "submit", "content"),
    [
        ("kept = []\nfor who, kind in marked:\n    kept.append(kind)", WRITE.format("'x'"), "x"),
        ("print(marked)", WRITE.format("'x'"), "x"),
        ("print('yes' if marked[0][1] == 'plant' else 'no')", WRITE.format("'x'"), "x"),
        ("word = 'early'\nif len(marked) > 3:\n    word = 'late'", WRITE.format("word"), "late"),
        ("word = marked[0][1]", WRITE.format("word"), "mineral"),
        (
            'word = [f"{who}: {kind}" for who, kind in marked]',
            WRITE.format('", ".join(word)'),
            "a: mineral, b: plant, c: animal, d: plant",
        ),
    ],
    ids=["stored", "printed", "test-in-a-print", "counted", "displayed", "displayed-in-a-text"],
)
def test_storing_printing_counting_or_displaying_is_no_use(code, submit, content):
    kept = [kind for _, kind in marked(ROWS)]
    word = content.split(", ") if "[f" in code else content
    shown = {"kept": kept} if "kept" in code else {"word": word} if "word" in code else {}
    assert use_of(code, submit, content, **shown) == (False, False)


@pytest.mark.parametrize(
    "test",
    [
        "marked[0][1] == 'mineral'",
        "marked[0][1] in ('mineral', 'plant')",
        "marked[0][1] != 'animal' and len(marked) > 1",
    ],
    ids=["comparison", "membership", "next-to-a-count"],
)
def test_comparison_or_membership_that_decides_the_answer_is_a_use(test):
    code = f"word = 'early'\nif {test}:\n    word = 'late'"
    established, _ = use_of(code, WRITE.format("word"), "late", word="late")
    assert established


@pytest.mark.parametrize(
    "test",
    [
        "'mineral' in [kind for who, kind in marked]",
        "len([kind for who, kind in marked if kind == 'mineral']) > 0",
    ],
)
def test_use_in_code_outside_the_supported_forms_stays_open(test):
    code = f"word = 'early'\nif {test}:\n    word = 'late'"
    assert use_of(code, WRITE.format("word"), "late", word="late") == (False, True)


@pytest.mark.parametrize(
    "test",
    [
        'not all(kind != "animal" for kind in sorted(groups[who]))',
        'len(groups[who]) > 5 or "animal" in groups.get(who, [])',
    ],
)
def test_use_through_supported_expressions_of_the_filter(test):
    row = only(full_run(test=test))
    assert (row.state, states(row)) == (RiskState.YES, [YES] * 6)


def test_use_through_an_intermediate_name():
    choose = (
        'kept = []\nfor who in groups:\n    known = groups[who]\n    bad = "animal" in known\n'
        "    if bad:\n        continue\n    kept.append(who)"
    )
    trace = start()
    trace.block(CLASSIFY, marked=marked(ROWS))
    trace.block(GROUP, groups=UNSEEN)
    trace.block(choose, kept=KEPT)
    assert only(assess_risks(*parts(trace))).state is RiskState.YES


def test_counting_the_different_categories_is_no_use_and_gives_no():
    rows = [["a", "z"], ["b", "x"], ["d", "x"], ["e", "x"], ["e", "y"]]
    row = only(full_run(test="len(groups[who]) > 1", rows=rows))
    assert row.state is RiskState.NO
    assert states(row) == [YES, YES, YES, NO, YES, NO]
    assert reasons(row, Condition.CATEGORY_USE) == ("NO_CATEGORY_TEST",)


def test_use_that_cannot_be_read_is_indeterminate():
    """Whether a member has any category at all is no comparison of categories."""
    rows = [["a", "z"], ["b", "x"], ["d", "x"]]
    row = only(full_run(test="not groups[who]", rows=rows))
    assert row.state is RiskState.INDETERMINATE
    assert states(row) == [YES, YES, YES, OPEN, YES, OPEN]
    assert reasons(row, Condition.CATEGORY_USE) == ("USE_NOT_SETTLED",)


# Condition 6

LISTED = "Each text has one of three types: plant, animal, mineral."


@pytest.mark.parametrize(
    "task",
    [
        "Classify each text as one of these types:\n- plant: anything that grows\n"
        "- animal: anything that moves\n- mineral: anything else",
        f"{LISTED} Use mineral only when none of the other types fit.",
        f"{LISTED} If you are unsure, choose mineral.",
        f"{LISTED} Everything else is mineral.",
        "The labels are: 'plant' (it grows), 'animal' (it moves), 'mineral' (placeholder).",
        f"{LISTED}\nmineral: for display only",
    ],
    ids=["definition", "instruction", "uncertainty", "inverse", "placeholder", "display-only"],
)
def test_documented_residual_uncertain_or_placeholder_category_gives_no(task):
    row = only(full_run(task))
    assert (row.state, states(row)) == (RiskState.NO, [YES] * 5 + [NO])
    assert reasons(row, Condition.SUBSTANTIVE_CATEGORY) == ("DOCUMENTED_EXCLUSION",)


@pytest.mark.parametrize(
    ("task", "reason"),
    [
        (f"{LISTED} Do not use mineral for anything else.", "CONTRADICTORY_ROLE"),
        (f"{LISTED} Few texts of type mineral are missing.", "SUSPECT_WORDING"),
        (f"{LISTED} Use mineral when it is about no plant.", "DESCRIBED_BY_OTHER_CATEGORIES"),
        (f"{LISTED} Use mineral if the text is not about life.", "SUSPECT_WORDING"),
        ("The types are: plant (grows), animal (moves), mineral.", "DESCRIBED_UNLIKE_THE_OTHERS"),
        (f"{LISTED} The labels are: plant, animal.", "LISTS_DISAGREE"),
        (f"{LISTED} Give mineral when you have given up.", "DESCRIBED_UNLIKE_THE_OTHERS"),
        ("The types are: plant, animal. Some say mineral.", "MAPPING_NOT_SETTLED"),
        ("The types are: plant, animal, metal.", "MAPPING_NOT_SETTLED"),
        ("The types are: plant, animal, minerals.", "MAPPING_NOT_SETTLED"),
        ("Each text has one of four types: plant, animal, mineral.", "LIST_NOT_COMPLETE"),
        ("Some types are: plant, animal, mineral.", "LIST_NOT_COMPLETE"),
        ("The types are: plant, animal, mineral, etc.", "LIST_NOT_COMPLETE"),
        ("Types were seen before: plant, animal, mineral.", "LIST_NOT_COMPLETE"),
        (f"{LISTED} You may add other types.", "LIST_NOT_COMPLETE"),
        ("The types include: plant, animal.", "LIST_NOT_COMPLETE"),
        ("The types are: plant, animal. Anything else gets its own word.", "LIST_NOT_COMPLETE"),
        ("Label plant, animal and mineral texts as you like.", "NO_CATEGORY_LIST"),
        ("List every pair of writers.", "NO_CATEGORY_LIST"),
    ],
)
def test_role_that_the_task_leaves_open_is_indeterminate(task, reason):
    row = only(full_run(task))
    assert (row.state, states(row)) == (RiskState.INDETERMINATE, [YES] * 5 + [OPEN])
    assert reasons(row, Condition.SUBSTANTIVE_CATEGORY) == (reason,)


def relabelled(value, name):
    """The same case with another default."""
    if isinstance(value, str):
        return value.replace("mineral", name)
    return [relabelled(item, name) for item in value]


def run_with_default(name, task):
    trace = start(task, tag=relabelled(TAG, name))
    trace.block(CLASSIFY, marked=relabelled(marked(ROWS), name))
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=KEPT)
    return only(assess_risks(*parts(trace)))


@pytest.mark.parametrize("name", ["other", "Unknown", "misc", "not_specified_else"])
def test_label_that_only_looks_residual_is_indeterminate(name):
    """The name raises doubt, but only the task could document the role."""
    row = run_with_default(name, relabelled(TASK, name))
    assert row.state is RiskState.INDETERMINATE
    assert reasons(row, Condition.SUBSTANTIVE_CATEGORY) == ("SUSPECT_NAME",)


def test_default_that_the_task_never_names_is_no_category_of_it():
    task = "Each text has one of two types: plant, animal."
    for name in ("mineral", "-", ""):  # a display-only placeholder may have no letters
        row = run_with_default(name, task)
        assert row.state is RiskState.NO
        assert reasons(row, Condition.SUBSTANTIVE_CATEGORY) == ("NOT_NAMED_BY_THE_TASK",)


def test_default_that_resembles_a_listed_category_may_stand_for_it():
    row = run_with_default("animals", "Each text has one of two types: plant, animal.")
    assert row.state is RiskState.INDETERMINATE
    assert reasons(row, Condition.SUBSTANTIVE_CATEGORY) == ("MAPPING_NOT_SETTLED",)


def test_input_that_was_not_recorded_cannot_show_absence():
    row = only(full_run("Each text has one of two types: plant, animal.", extra=UNSEEN))
    assert row.state is RiskState.INDETERMINATE
    assert reasons(row, Condition.SUBSTANTIVE_CATEGORY) == ("INPUT_NOT_RECORDED",)


@pytest.mark.parametrize(
    "code",
    ["names = {'mineral': 'animal'}", "note = 'mineral stands for animal'"],
    ids=["mapping", "text"],
)
def test_mapping_in_the_code_of_the_root_keeps_an_unlisted_default_open(code):
    """The default may be translated into a category of the task."""
    task = "Each text has one of two types: plant, animal."
    assert only(full_run(task)).state is RiskState.NO
    row = only(full_run(task, before=[(code, {})]))
    assert row.state is RiskState.INDETERMINATE
    assert reasons(row, Condition.SUBSTANTIVE_CATEGORY) == ("MAPPING_NOT_SETTLED",)


@pytest.mark.parametrize(
    ("task", "reason"),
    [
        (f"{LISTED} The mineral type is an ordinary type.", "STATED_AS_ORDINARY"),
        (f"{LISTED} mineral is not a fallback.", "STATED_AS_ORDINARY"),
        (
            "The types are: plant (it grows), animal (it moves), mineral (rocks and metals).",
            "DEFINED_LIKE_THE_OTHERS",
        ),
    ],
)
@pytest.mark.parametrize("name", ["mineral", "other", "unknown"])
def test_documented_substantive_role_comes_before_a_residual_looking_name(task, reason, name):
    row = run_with_default(name, relabelled(task, name))
    assert (row.state, states(row)) == (RiskState.YES, [YES] * 6)
    assert reasons(row, Condition.SUBSTANTIVE_CATEGORY) == (reason,)


def test_category_named_only_in_a_prompt_written_by_the_root_is_not_enough():
    ask = f"prompt = {LISTED!r}\nreply = llm_query(prompt)"
    before = [(ask, {"prompt": LISTED, "reply": "ok"})]
    row = only(full_run("List every pair of writers.", before=before))
    assert row.state is RiskState.INDETERMINATE
    assert reasons(row, Condition.SUBSTANTIVE_CATEGORY) == ("NO_CATEGORY_LIST",)


# Versions, several rows and order


def test_label_overwritten_before_its_use_is_assessed_at_the_version_used():
    """A second classifier replaces every label before the filter reads them."""
    second = TAG.replace("def tag", "def again").replace('"z"', '"w"')
    trace = start()
    trace.block(CLASSIFY, marked=marked(ROWS))
    trace.block(second)
    trace.block(CLASSIFY.replace("tag(q)", "again(q)"), marked=marked(ROWS))
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=KEPT)
    found = parts(trace)
    row = only(assess_risks(*found))
    assert row.state is RiskState.YES
    assert row.version.block == 3 and row.version == found[2].rows[0].version
    assert row.candidate_id != found[1].candidates[0].definition_id


def test_label_replaced_by_other_values_before_its_use_is_not_a_risk():
    trace = start()
    trace.block(CLASSIFY, marked=marked(ROWS))
    trace.block("print(marked)", stdout="mineral")
    trace.block(f"marked = {marked(ROWS)}", marked=marked(ROWS))
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=KEPT)
    row = only(assess_risks(*parts(trace)))
    assert (row.state, row.stopped_by) == (RiskState.NOT_EVALUATED, RelevanceState.NO_PATH)


SIZE = (
    'def size(q):\n    if "x" in q:\n        return "big"\n    if "y" in q:\n'
    '        return "small"\n    return "average"\n'
)
TWO = (
    "Each text has one of three types: plant, animal, mineral. "
    "It also has one of three size classes: big, small, average."
)


@pytest.mark.parametrize(
    ("note", "second", "reason"),
    [
        ("If unsure, choose mineral.", RiskState.YES, ("LISTED_AS_A_PEER",)),
        (
            "If unsure, choose mineral. The average type is described elsewhere, or missing.",
            RiskState.INDETERMINATE,
            ("SUSPECT_WORDING",),
        ),
    ],
)
def test_each_row_keeps_its_own_assessment(note, second, reason):
    trace = start(f"{TWO} {note}")
    trace.block(CLASSIFY, marked=marked(ROWS))
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER.replace("kept", "good"), good=KEPT)
    names = {"plant": "big", "animal": "small", "mineral": "average"}
    trace.block(
        SIZE + CLASSIFY.replace("marked", "sized").replace("tag(q)", "size(q)"),
        sized=[[who, names[kind]] for who, kind in marked(ROWS)],
    )
    trace.block(GROUP.replace("groups", "sizes").replace("marked", "sized"), sizes=UNSEEN)
    choose = FILTER.replace("in groups:", "in good:").replace(TEST, '"small" in sizes[who]')
    trace.block(choose, kept=KEPT)
    first, other = assess_risks(*parts(trace)).rows
    assert (first.state, first.version.binding) == (RiskState.NO, "marked")
    assert (other.state, other.version.binding) == (second, "sized")
    assert reasons(other, Condition.SUBSTANTIVE_CATEGORY) == reason


@pytest.mark.parametrize(
    ("rows", "test", "stopped"),
    [
        ([["a", "x"], ["b", "x"], ["d", "x"]], TEST, RelevanceState.NO_BELOW_THRESHOLD),
        ([["a", "z"], ["b", "x"], ["d", "x"]], "len(groups) > 9", RelevanceState.NO_PATH),
        (
            [["a", "z"], ["b", "x"], ["d", "x"]],
            "limit in groups[who]",
            RelevanceState.INDETERMINATE,
        ),
    ],
)
def test_question_b_is_skipped_unless_a_is_yes(rows, test, stopped):
    row = only(full_run(test=test, rows=rows))
    assert (row.state, row.stopped_by) == (RiskState.NOT_EVALUATED, stopped)
    assert states(row) == [SKIPPED] * 6


def test_incomplete_search_cannot_show_absence():
    note = [("note = rlm_query('p', 'c')", {"note": "r"})]
    task = f"{LISTED} If you are unsure, choose mineral."
    row = only(full_run(task, before=note))
    assert row.state is RiskState.INDETERMINATE
    assert row.conditions[Condition.SUBSTANTIVE_CATEGORY].state is NO
    assert only(full_run(before=note)).state is RiskState.YES  # a supported risk stays one


def test_parts_of_different_proposals_are_refused():
    trace = start()
    trace.block(CLASSIFY, marked=marked(ROWS))
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=KEPT)
    prefix, found, relevance, deriver = parts(trace)
    with pytest.raises(ValueError, match="different proposals"):
        assess_risks(prefix, found, replace(relevance, proposal_id="other"), deriver)
    row = replace(relevance.rows[0], candidate_id="other")
    with pytest.raises(ValueError, match="other rows"):
        assess_risks(prefix, found, replace(relevance, rows=(row,)), deriver)


# Independence from names


RENAMED = {
    **{"tag": "f1", "q": "t", "rows": "source", "marked": "v1", "who": "k", "kind": "c"},
    **{"groups": "m", "kept": "z9", "pairs": "out", "lines": "s", "plant": "red wine"},
    **{"animal": "tea", "mineral": "cold_milk", "i": "left", "j": "right"},
}


def renamed(value):
    if isinstance(value, str):
        return re.sub(r"\b(" + "|".join(RENAMED) + r")\b", lambda m: RENAMED[m.group()], value)
    return [renamed(item) for item in value]


@pytest.mark.parametrize(
    "note", ["", " If you are unsure, choose mineral.", " Say mineral, or no other."]
)
def test_renaming_categories_and_functions_changes_nothing(note):
    trace = start(renamed(TASK + note), tag=renamed(TAG).replace("def f1", "rows = 0\ndef f1"))
    trace.block(f"source = {ROWS}", source=ROWS)
    trace.block(renamed(CLASSIFY), v1=renamed(marked(ROWS)))
    trace.block(renamed(GROUP), m=UNSEEN)
    trace.block(renamed(FILTER), z9=KEPT)
    other = only(assess_risks(*parts(trace, code=renamed(f"{PAIR}\n{SEND}"))))
    row = only(full_run(TASK + note))
    assert (other.state, states(other), other.fallback) == (row.state, states(row), row.fallback)
