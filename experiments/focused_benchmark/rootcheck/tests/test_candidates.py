"""Classifier candidates, provisional rows, attribution and alignment on made-up traces."""

import pytest
from made_up_trace import SUBMIT, MadeUpTrace, build

from experiments.focused_benchmark.rootcheck.alignment import (
    Alignment,
    AlignmentStatus,
    align_items,
    align_lines,
)
from experiments.focused_benchmark.rootcheck.candidates import (
    AttributionReason,
    AttributionStatus,
    CandidateReason,
    CandidateSet,
    CandidateStatus,
    SetAsideReason,
    extract_candidates,
)
from experiments.focused_benchmark.rootcheck.ledger import proposal_prefix
from experiments.focused_benchmark.rootcheck.lineage import InputKind, Lineage
from experiments.focused_benchmark.rootcheck.trace_reader import TraceReader
from experiments.focused_benchmark.rootcheck.versions import ChangeReason

FAILURE = "\nValueError: made up"
UNSEEN = {"unobserved": "non-builtin value"}
TAG = (
    'def tag(q):\n    if "x" in q:\n        return "one"\n    if "y" in q:\n'
    '        return "two"\n    return "rest"\n'
)
TEXTS = ["x", "y", "z", "w"]
LABELS = ["one", "two", "rest", "rest"]
CLASSIFY = "labels = []\nfor q in texts:\n    labels.append(tag(q))"
USE = "picked = []\nfor kind in labels:\n    picked.append(kind)\ntext = str(picked)"


@pytest.fixture
def trace():
    return MadeUpTrace()


def submit(trace, code=SUBMIT, content="A"):
    trace.block(code, captures=[content])
    trace.end_turn(selected=content)
    trace.finish(content)
    return build(trace.rows)


def extract(trace, code=SUBMIT):
    ledger = submit(trace, code)
    return extract_candidates(proposal_prefix(ledger, ledger.proposals[0]))


def classified(trace, code=CLASSIFY, tag=TAG, **after):
    """Definition, source list and classification in three blocks."""
    trace.block(tag)
    trace.block(f"texts = {TEXTS}", texts=TEXTS)
    trace.block(code, **{"labels": LABELS, "q": "w", **after})


def used(trace, code=USE):
    trace.block(code, picked=LABELS, kind="rest", text="A")


def only_row(found):
    (row,) = found.rows
    return row


# Candidates (P0 §4, conditions 1 to 3)


def test_qualifying_classifier(trace):
    classified(trace)
    used(trace)
    found = extract(trace)
    (candidate,) = found.candidates
    assert (candidate.status, candidate.reasons) == (CandidateStatus.QUALIFIES, ())
    assert found.candidate_set is CandidateSet.FOUND


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (
            'if "x" in q:\n        return "yes"\n    return "no"',
            CandidateReason.FEWER_THAN_TWO_OTHER_CATEGORIES,
        ),
        (
            'if "x" in q:\n        return "a"\n    if "y" in q:\n        return "a"\n    return "b"',
            CandidateReason.FEWER_THAN_TWO_OTHER_CATEGORIES,
        ),
        (
            'if "x" in q:\n        return "a"\n    if "y" in q:\n        return "b"\n'
            '    if "z" in q:\n        return "c"\n    return "c"',
            CandidateReason.DEFAULT_RETURNED_ELSEWHERE,
        ),
        (
            'if "x" in q:\n        return "a"\n    if "y" in q:\n        return "b"\n'
            '    else:\n        return "c"',
            CandidateReason.NO_UNCONDITIONAL_DEFAULT,
        ),
        (
            'if "x" in q:\n        return "a"\n    if "y" in q:\n        return "b"\n    return q',
            CandidateReason.NO_UNCONDITIONAL_DEFAULT,
        ),
        (
            'if "x" in q:\n        return "a"\n    if "y" in q:\n        return "b"\n'
            '    if "z" in q:\n        return q\n    return "c"',
            CandidateReason.OTHER_RETURN_NOT_A_CATEGORY,
        ),
        (
            'yield q\n    if "x" in q:\n        return "a"\n    if "y" in q:\n        return "b"\n'
            '    return "c"',
            CandidateReason.NOT_A_PLAIN_FUNCTION,
        ),
    ],
    ids=["yes-no", "one-other", "default-twice", "no-default", "computed", "mixed", "generator"],
)
def test_other_functions_are_rejected_with_a_reason(trace, body, reason):
    trace.block(f"def tag(q):\n    {body}\nkind = tag('x')", kind="a")
    found = extract(trace)
    (candidate,) = found.candidates
    assert candidate.status is CandidateStatus.REJECTED
    assert reason in candidate.reasons
    assert found.rows == () and found.candidate_set is CandidateSet.EMPTY


def test_function_that_is_never_called_is_not_executed(trace):
    trace.block(TAG)
    found = extract(trace)
    assert found.candidates[0].reasons == (CandidateReason.NOT_EXECUTED,)
    assert found.candidate_set is CandidateSet.EMPTY


def test_call_without_evidence_leaves_the_candidate_uncertain(trace):
    trace.block(f"{TAG}if flag:\n    kind = tag('x')")
    found = extract(trace)
    assert found.candidates[0].status is CandidateStatus.UNCERTAIN
    assert found.candidate_set is CandidateSet.FOUND


def test_classifier_defined_only_in_a_child_block_is_not_a_candidate(trace):
    start = trace.emit("python_start", code="r = llm_query('p')", phase="execution")
    helper = trace.emit(
        "helper_start", action=start, helper="_llm_query", inputs={}, route="", batch=False
    )
    child = trace.emit("node_start", action=helper, parent_node=trace.root, depth=1, inputs={})
    inner = trace.emit("python_start", node=child, code=f"{TAG}k = tag('x')", phase="execution")
    trace.result(inner, node=child)
    trace.emit("helper_return", action=helper, helper="_llm_query", result="r", slots=None)
    trace.result(start, r="r")
    trace.blocks_in_turn += 1
    found = extract(trace)
    assert found.candidates == () and found.rows == ()


def test_empty_set_needs_a_complete_search(trace):
    trace.block("x = sorted(y)", x=[1])
    assert extract(trace).candidate_set is CandidateSet.EMPTY
    other = MadeUpTrace()
    other.block("x = rlm_query('p', 'c')", x="r")
    found = extract(other)
    assert found.candidates == () and found.candidate_set is CandidateSet.INDETERMINATE


# Attribution


def test_default_items_are_attributed_to_the_default_return(trace):
    classified(trace)
    used(trace)
    row = only_row(extract(trace))
    assert (row.status, row.reasons, row.doubts) == (AttributionStatus.ESTABLISHED, (), ())
    assert row.fallback_positions == (2, 3) and row.items == 4
    assert (row.version.binding, row.version.revision) == ("labels", 2)
    assert [step.status for step in row.alignment] == [AlignmentStatus.ALIGNED]


@pytest.mark.parametrize(
    ("store", "path", "stored"),
    [
        ("labels.append((q, tag(q)))", (1,), [[q, k] for q, k in zip(TEXTS, LABELS, strict=True)]),
        (
            "kind = tag(q)\n    labels.append((kind, q))",
            (0,),
            [[k, q] for q, k in zip(TEXTS, LABELS, strict=True)],
        ),
        (
            "pair = (q, tag(q))\n    labels.append((1, pair))",
            (1, 1),
            [[1, [q, k]] for q, k in zip(TEXTS, LABELS, strict=True)],
        ),
        (
            "labels.append({'q': q, 'k': tag(q)})",
            ("k",),
            [{"q": q, "k": k} for q, k in zip(TEXTS, LABELS, strict=True)],
        ),
    ],
    ids=["tuple", "through-a-name", "nested", "dict"],
)
def test_category_is_found_where_it_was_stored(trace, store, path, stored):
    code = f"labels = []\nfor q in texts:\n    {store}"
    classified(trace, code, labels=stored, kind="rest", pair=["w", "rest"])
    used(trace)
    row = only_row(extract(trace))
    assert (row.status, row.path) == (AttributionStatus.ESTABLISHED, path)
    assert row.fallback_positions == (2, 3)


def test_single_result(trace):
    trace.block(f"{TAG}kind = tag('q')", kind="rest")
    trace.block("text = kind.upper()", text="A")
    row = only_row(extract(trace))
    assert row.status is AttributionStatus.ESTABLISHED and row.fallback_positions == (0,)


def test_matching_value_from_another_producer_is_not_attributed(trace):
    classified(trace)
    trace.block('other = ["rest", "rest"]', other=["rest", "rest"])
    used(trace, USE.replace("in labels", "in other"))
    found = extract(trace)
    assert found.rows == ()
    assert [item.reason for item in found.set_aside] == [SetAsideReason.UNUSED]


@pytest.mark.parametrize(
    "code",
    [
        f'{CLASSIFY}\nlabels.append("rest")',
        CLASSIFY.replace("labels = []", 'labels = ["rest"]'),
        CLASSIFY.replace(
            "labels.append(tag(q))", 'labels.append(tag(q))\n    labels.append("rest")'
        ),
    ],
    ids=["added-later", "present-at-start", "same-loop"],
)
def test_mixed_producers_are_indeterminate(trace, code):
    classified(trace, code, labels=[*LABELS, "rest"])
    used(trace)
    row = only_row(extract(trace))
    assert row.status is AttributionStatus.INDETERMINATE
    assert AttributionReason.SEVERAL_PRODUCERS in row.reasons
    assert row.fallback_positions is None


def test_value_the_function_cannot_return_is_indeterminate(trace):
    classified(trace, labels=["one", "two", "rest", "strange"])
    used(trace)
    assert only_row(extract(trace)).reasons == (AttributionReason.VALUE_NOT_RETURNED,)


def test_overwrite_of_the_result_before_use(trace):
    classified(trace)
    trace.block('labels = ["rest", "rest"]', labels=["rest", "rest"])
    used(trace)
    found = extract(trace)
    assert found.rows == ()
    (aside,) = found.set_aside
    assert aside.reason is SetAsideReason.OVERWRITTEN_BEFORE_USE
    assert (aside.version.revision, aside.replaced_by.revision) == (2, 3)


def test_overwrite_of_each_value_before_it_is_stored(trace):
    code = 'labels = []\nfor q in texts:\n    kind = tag(q)\n    kind = "rest"\n    labels.append(kind)'
    classified(trace, code, labels=["rest"] * 4, kind="rest")
    used(trace)
    found = extract(trace)
    row = only_row(found)  # no evidence shows the overwritten values, so the row is kept
    assert (row.status, row.read_by) == (AttributionStatus.INDETERMINATE, ())
    assert row.fallback_positions is None and found.set_aside == ()


def test_possible_override_is_indeterminate(trace):
    code = (
        "labels = []\nfor q in texts:\n    kind = tag(q)\n    if flag:\n"
        '        kind = "rest"\n    labels.append(kind)'
    )
    classified(trace, code, kind="rest")
    used(trace)
    row = only_row(extract(trace))
    assert AttributionReason.SEVERAL_PRODUCERS in row.reasons
    assert ChangeReason.EXECUTION_UNKNOWN in row.doubts


def test_overwrite_after_use_does_not_matter(trace):
    classified(trace)
    used(trace)
    trace.block("labels = []", labels=[])
    row = only_row(extract(trace))
    assert row.status is AttributionStatus.ESTABLISHED and row.version.revision == 2


def test_input_read_at_an_older_revision(trace):
    """The reader saw four items. A later append belongs to a revision nothing read."""
    classified(trace)
    used(trace)
    trace.block('labels.append("rest")', labels=[*LABELS, "rest"])
    row = only_row(extract(trace))
    assert row.version.revision == 2 and row.items == 4
    assert row.fallback_positions == (2, 3)


CHANGED = ["rest", *LABELS[1:]]
MIXED = {
    "element-overwritten": ('labels[0] = "rest"', {"labels": CHANGED}),
    "through-an-alias": (
        'other = labels\nother[0] = "rest"',
        {"labels": CHANGED, "other": CHANGED},
    ),
    "inside-a-function": ('def fix(v):\n    v[0] = "rest"\nfix(labels)', {"labels": CHANGED}),
    "in-a-failed-block": ('labels.append("rest")\nfail()', {"stderr": FAILURE}),
    "generated-code": ("exec(source)", {}),
}


@pytest.mark.parametrize("case", MIXED)
def test_change_between_result_and_use_blocks_attribution(trace, case):
    code, after = MIXED[case]
    classified(trace)
    trace.block(code, **after)
    used(trace)
    row = only_row(extract(trace))
    assert AttributionReason.UNSETTLED_VERSION in row.reasons
    assert row.fallback_positions is None


@pytest.mark.parametrize(
    "store",
    ["labels.append(swap.get(tag(q), 'rest'))", "labels.append(tag(q) or 'rest')"],
    ids=["mapped", "either-value"],
)
def test_value_changed_after_the_call_is_not_attributed(trace, store):
    trace.block("swap = {'one': 'rest'}", swap={"one": "rest"})
    classified(trace, CLASSIFY.replace("labels.append(tag(q))", store))
    used(trace)
    assert AttributionReason.OUTPUT_NOT_STORED in only_row(extract(trace)).reasons


def test_two_classifiers_filling_one_list_are_indeterminate(trace):
    code = f"{CLASSIFY}\nfor q in texts:\n    labels.append(sort(q))"
    classified(trace, code, tag=TAG + TAG.replace("def tag", "def sort"), labels=LABELS * 2)
    used(trace)
    found = extract(trace)
    assert len(found.rows) == 2
    assert all(AttributionReason.SEVERAL_PRODUCERS in row.reasons for row in found.rows)


def test_second_name_is_not_a_use(trace):
    classified(trace)
    trace.block("other = labels", other=LABELS)
    used(trace, USE.replace("in labels", "in other"))
    row = only_row(extract(trace))
    assert row.status is AttributionStatus.ESTABLISHED and len(row.read_by) == 1


def test_two_revisions_read_give_two_rows(trace):
    classified(trace)
    used(trace)
    trace.block('labels.append("rest")', labels=[*LABELS, "rest"])
    trace.block("more = sorted(labels)", more=sorted([*LABELS, "rest"]))
    first, second = extract(trace).rows
    assert (first.version.revision, second.version.revision) == (2, 3)
    assert first.status is AttributionStatus.ESTABLISHED
    assert AttributionReason.SEVERAL_PRODUCERS in second.reasons


def test_revision_without_its_own_snapshot_is_pending(trace):
    """Both changes sit in one block, so no snapshot shows the revision that was read."""
    classified(
        trace, f'{CLASSIFY}\ncopy = sorted(labels)\nlabels.append("rest")', labels=[*LABELS, "rest"]
    )
    trace.block("text = str(copy)", text="A")
    row = only_row(extract(trace))
    assert AttributionReason.PENDING_DERIVATION in row.reasons
    assert row.version.revision == 2 and row.fallback_positions is None


def test_unsettled_change_before_the_snapshot_is_not_read_as_the_revision(trace):
    classified(trace, f"{CLASSIFY}\ncopy = sorted(labels)\nlabels.sort()")
    trace.block("text = str(copy)", text="A")
    assert AttributionReason.PENDING_DERIVATION in only_row(extract(trace)).reasons


def test_unobserved_container_is_pending(trace):
    code = (
        "from collections import defaultdict\nlabels = defaultdict(set)\n"
        "for q in texts:\n    labels[q].add(tag(q))"
    )
    classified(trace, code, labels=UNSEEN)
    trace.block("text = str(labels)", text="A")
    row = only_row(extract(trace))
    assert row.status is AttributionStatus.INDETERMINATE
    assert set(row.reasons) == {AttributionReason.PENDING_DERIVATION}
    assert AttributionReason.PENDING_DERIVATION == "pending Step 4 derivation"


@pytest.mark.parametrize(
    "code",
    [
        "labels = [tag(q) for q in texts]",
        "labels = list(map(tag, texts))",
        'labels = []\nfor q in texts:\n    labels.append(tag(q) == "one")',
        'labels = []\nfor q in texts:\n    if tag(q) == "one":\n        labels.append(q)',
        "def run(rows):\n    out = []\n    for r in rows:\n        out.append(tag(r))\n"
        "    return out\nlabels = run(texts)",
    ],
    ids=["comprehension", "map", "comparison", "condition-only", "inside-a-function"],
)
def test_result_without_a_readable_place_is_indeterminate(trace, code):
    classified(trace, code)
    used(trace)
    row = only_row(extract(trace))
    assert AttributionReason.OUTPUT_NOT_STORED in row.reasons
    assert row.fallback_positions is None


# Versions and doubt


def test_failed_first_attempt_is_not_the_producer(trace):
    trace.block(TAG)
    trace.block(f"texts = {TEXTS}", texts=TEXTS)
    trace.block(f'{CLASSIFY}\nlabels.append("rest")\nfail()', stderr=FAILURE)
    trace.block(CLASSIFY, labels=LABELS, q="w")
    used(trace)
    row = only_row(extract(trace))
    assert row.status is AttributionStatus.ESTABLISHED and row.version.block == 3


def test_stale_result_of_a_failed_attempt_is_ignored(trace):
    classified(trace)
    trace.block("labels = []\nfor q in texts:\n    labels.append(tag(q))\nfail()", stderr=FAILURE)
    used(trace)
    row = only_row(extract(trace))
    assert row.version.block == 2 and row.fallback_positions == (2, 3)


def test_failed_attempt_alone_gives_no_result(trace):
    trace.block(TAG)
    trace.block(f"texts = {TEXTS}", texts=TEXTS)
    trace.block(f"{CLASSIFY}\n{USE}\nfail()", stderr=FAILURE)
    trace.block("text = 'A'", text="A")
    assert extract(trace).rows == ()


def test_replaced_earlier_attempt_is_stale(trace):
    classified(trace)
    trace.block("picked = sorted(labels)", picked=sorted(LABELS))
    trace.block(CLASSIFY)
    used(trace)
    found = extract(trace)
    row = only_row(found)
    assert row.version.block == 4
    assert [(item.reason, item.version.block) for item in found.set_aside] == [
        (SetAsideReason.STALE, 2)
    ]


@pytest.mark.parametrize(
    "code",
    [
        f"text = unknown()\\n{SUBMIT}",
        "def send():\\n    answer['content'] = 'A'\\n    answer['ready'] = True\\nsend()",
    ],
    ids=["opaque-answer", "unclear-submission"],
)
def test_result_is_not_called_stale_when_the_answer_cannot_be_followed(trace, code):
    classified(trace)
    trace.block("picked = sorted(labels)", picked=sorted(LABELS))
    trace.block("labels = []", labels=[])
    assert extract(trace, code).set_aside == ()


def test_redefined_classifier_is_linked_to_its_own_result(trace):
    classified(trace)
    trace.block(TAG.replace('"rest"', '"none"'))
    trace.block(CLASSIFY, labels=["one", "two", "none", "none"])
    used(trace)
    found = extract(trace)
    row = only_row(found)
    assert row.candidate_id == found.candidates[1].definition_id
    assert row.fallback_positions == (2, 3)


def test_doubt_about_an_earlier_version_is_carried_forward(trace):
    trace.block(TAG)
    trace.block(f"texts = {TEXTS}\ntexts.sort()\nrows = sorted(texts)", texts=TEXTS, rows=TEXTS)
    trace.block(CLASSIFY.replace("in texts", "in rows"), labels=LABELS, q="w")
    trace.block(f"texts = {TEXTS}", texts=TEXTS)  # settled now, but not when it was read
    used(trace)
    row = only_row(extract(trace))
    assert row.reasons == (AttributionReason.UNSETTLED_INPUT,)
    assert row.doubts == (ChangeReason.MUTATED_UNRESOLVED,)


def test_classifier_globals_are_read_from_the_defining_block(trace):
    code = TAG.replace('"x" in q', "q in words")
    trace.block(f'words = ["x"]\n{code}', words=["x"])
    trace.block("words = unknown()", words=["q"])
    trace.block(f"texts = {TEXTS}", texts=TEXTS)
    trace.block(CLASSIFY, labels=LABELS, q="w")
    used(trace)
    assert only_row(extract(trace)).status is AttributionStatus.ESTABLISHED

    other = MadeUpTrace()
    other.block(f"words = unknown()\n{code}", words=["x"])
    other.block('words = ["x"]')
    other.block(f"texts = {TEXTS}", texts=TEXTS)
    other.block(CLASSIFY, labels=LABELS, q="w")
    used(other)
    assert only_row(extract(other)).reasons == (AttributionReason.UNSETTLED_INPUT,)


def test_label_based_condition_is_a_control_dependency(trace):
    classified(trace)
    code = 'kept = []\nfor kind in labels:\n    if kind == "one":\n        kept.append(1)'
    trace.block(code, kept=[1], kind="rest")
    trace.block("text = str(kept)", text="A")
    ledger = submit(trace)
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    lineage = Lineage(prefix.ledger)
    store = next(s for s in lineage.sources if s.site.name == "kept" and s.in_place)
    control = [item for item in lineage.inputs(store) if item.kind is InputKind.CONTROL]
    assert [item.name for item in control] == ["kind"]
    # The stored value is a constant, so the labels are reached through the condition alone.
    assert "labels#1" in lineage.trace(control).object_ids
    assert only_row(extract_candidates(prefix)).status is AttributionStatus.ESTABLISHED


# Alignment (P0 §2.3)

SOURCE = "Classify each line below.\n\nid | text\n1 | x\n2 | y\n\n3 | z\n"
PARSE = (
    "import re\nrows = []\nfor line in context.splitlines():\n"
    "    m = re.match(p, line)\n    if m:\n        number, body = m.groups()\n"
    "        rows.append((int(number), body))"
)
LABEL_ROWS = "labels = []\nfor number, body in rows:\n    labels.append((number, tag(body)))"


def parsed(trace, rows, source=SOURCE):
    trace.locals.update(context=source, context_0=source)
    trace.rows[-1]["event"]["locals"].update(context=source, context_0=source)
    trace.block(TAG)
    trace.block('p = "made up"', p="made up")
    trace.block(PARSE, rows=rows, line="", m=UNSEEN, number=3, body="z")
    kinds = {"x": "one", "y": "two"}
    stored = [[number, kinds.get(body, "rest")] for number, body in rows]
    trace.block(LABEL_ROWS, labels=stored)
    trace.block("text = str(labels)", text="A")


def test_headers_and_blank_lines_are_not_records(trace):
    parsed(trace, [[1, "x"], [2, "y"], [3, "z"]])
    row = only_row(extract(trace))
    assert row.status is AttributionStatus.ESTABLISHED and row.fallback_positions == (2,)
    classify, parse = row.alignment
    assert classify == Alignment(AlignmentStatus.ALIGNED, 3, 3)
    assert parse == Alignment(AlignmentStatus.ALIGNED, 3, 3, set_aside=4)


def test_unexplained_loss_while_parsing_is_indeterminate(trace):
    parsed(trace, [[1, "x"], [3, "z"]])
    row = only_row(extract(trace))
    assert row.reasons == (AttributionReason.ALIGNMENT_LOSS,)
    assert row.alignment[1] == Alignment(AlignmentStatus.LOSS, 3, 2, set_aside=4)
    assert row.fallback_positions is None


SKIP = (
    "from datetime import datetime\nlabels = []\nfor q in texts:\n    try:\n"
    '        d = datetime.strptime(q, "%Y")\n    except ValueError:\n        continue\n'
    "    labels.append(tag(q))"
)


@pytest.mark.parametrize(
    "code",
    [
        SKIP,
        SKIP.replace("    labels", '    if q == "z":\n        continue\n    labels'),
        CLASSIFY.replace(
            "    labels.append(tag(q))",
            "    try:\n        labels.append((int(q), tag(q)))\n"
            "    except ValueError:\n        continue",
        ),
    ],
    ids=["after-the-try", "beside-a-filter", "inside-the-try"],
)
def test_skip_that_can_be_rebuilt_is_pending(trace, code):
    stored = [[1, kind] for kind in LABELS] if "int(q)" in code else LABELS
    classified(trace, code, labels=stored[:3], d=UNSEEN)
    used(trace)
    row = only_row(extract(trace))
    assert row.reasons == (AttributionReason.PENDING_DERIVATION,)
    assert row.alignment == (Alignment(AlignmentStatus.PENDING, 4, 3),)
    assert row.fallback_positions is None


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('datetime.strptime(q, "%Y")', "missing(q)"),
        ('datetime.strptime(q, "%Y")', "q + 1"),
        ('datetime.strptime(q, "%Y")', "unsure.index(q)"),
        ("except ValueError:", "except Missing:"),
        ("        continue\n", "        d = 1\n        continue\n"),
    ],
    ids=["unknown-call", "unsupported", "unsettled-input", "unknown-exception", "other-handler"],
)
def test_handler_alone_does_not_make_a_known_skip(trace, old, new):
    """The handler exists, but nothing recorded shows that it explains the missing record."""
    trace.block("unsure = []\nunsure.sort()", unsure=[])
    classified(trace, SKIP.replace(old, new), labels=LABELS[:3], d=UNSEEN)
    used(trace)
    row = only_row(extract(trace))
    assert AttributionReason.ALIGNMENT_LOSS in row.reasons
    assert row.fallback_positions is None


def test_handler_without_a_loss_changes_nothing(trace):
    classified(trace, SKIP, d=UNSEEN)
    used(trace)
    row = only_row(extract(trace))
    assert row.status is AttributionStatus.ESTABLISHED
    assert row.alignment == (Alignment(AlignmentStatus.ALIGNED, 4, 4),)


def test_doubt_about_what_is_tried_reaches_the_result(trace):
    trace.block("unsure = []\nunsure.sort()", unsure=[])
    classified(trace, SKIP.replace('datetime.strptime(q, "%Y")', "unsure.index(q)"), d=1)
    used(trace)
    assert AttributionReason.UNSETTLED_INPUT in only_row(extract(trace)).reasons


def test_records_out_of_order_stay_unresolved_when_some_are_missing():
    records = (("a", 1), ("b", 2), ("c", 3))
    carried = [((1,), (0,))]
    for filtered in (True, False):
        found = align_items(records, ((3, "one"), (1, "two")), carried, filtered)
        assert found.status is AlignmentStatus.UNRESOLVED


def test_explicit_filter_is_not_a_loss(trace):
    code = CLASSIFY.replace("    labels", '    if q == "z":\n        continue\n    labels')
    classified(trace, code, labels=["one", "two", "rest"])
    used(trace)
    row = only_row(extract(trace))
    assert row.status is AttributionStatus.ESTABLISHED
    assert row.alignment == (Alignment(AlignmentStatus.FILTER, 4, 3),)


def test_condition_around_the_whole_loop_does_not_explain_a_loss(trace):
    trace.block("ready = 1", ready=1)
    inner = CLASSIFY.partition("\n")[2].replace("\n", "\n    ")
    classified(trace, f"labels = []\nif ready == 1:\n    {inner}", labels=LABELS[:3])
    used(trace)
    assert AttributionReason.ALIGNMENT_LOSS in only_row(extract(trace)).reasons


def test_unmatched_carried_value_is_unresolved():
    records, items = (("a", 1), ("b", 2)), ((1, "one"), (3, "two"))
    result = align_items(records, items, [((1,), (0,))], filtered=False)
    assert result.status is AlignmentStatus.UNRESOLVED


@pytest.mark.parametrize(
    ("lines", "items", "status"),
    [
        (["a: 1 x", "a: 2 y"], [(1, "x"), (2, "y")], AlignmentStatus.ALIGNED),
        (["", "Read these.", "a: 1 x", "---", "a: 2 y"], [(1, "x"), (2, "y")], "ALIGNED"),
        (["name | kind", "ann | 1", "bob | 2"], [("ann", 1), ("bob", 2)], "ALIGNED"),
        (["cat | 7", "ann | 1", "bob | 2"], [("ann", 1), ("bob", 2)], "LOSS"),
        (["ann | 1", "name | kind", "bob | 2"], [("ann", 1), ("bob", 2)], "LOSS"),
        (["a: 1 | x", "a: 2 | y", "a: broken"], [(1, "x"), (2, "y")], "UNRESOLVED"),
        (["1 x", "2 y", "3 z"], [(1, "x"), (2, "y")], "UNRESOLVED"),
        (["a: 1 x"], [(9, "x")], "UNRESOLVED"),
        (["a: 1 x"], [], "UNRESOLVED"),
    ],
    ids=[
        "plain",
        "instructions",
        "column-header",
        "lost-first-row",
        "header-shape-between-rows",
        "partial-row",
        "no-template",
        "value-not-in-source",
        "nothing-parsed",
    ],
)
def test_text_lines_are_sorted_into_records_and_the_rest(lines, items, status):
    assert align_lines(lines, items).status == status


# Evidence boundary and independence from names


def test_later_same_turn_events_cannot_change_attribution(trace):
    def run(*later, after=""):
        made = MadeUpTrace()
        classified(made)
        used(made)
        made.block(f"{SUBMIT}{after}", captures=["A"], labels=["other"] if after else LABELS)
        for code, new in later:
            made.block(code, **new)
        made.end_turn(selected="A")
        ledger = build(made.rows)
        return extract_candidates(proposal_prefix(ledger, ledger.proposals[0]))

    expected = run()
    assert only_row(expected).status is AttributionStatus.ESTABLISHED
    assert run(after='labels[0] = "other"') == expected
    assert run(('labels = ["rest"]', {"labels": ["rest"]}), ("exec(text)", {})) == expected


def test_result_made_in_the_submitting_block_is_pending(trace):
    """No snapshot inside the prefix shows the list. A later one must not be used."""
    trace.block(TAG)
    trace.block(f"texts = {TEXTS}", texts=TEXTS)
    code = f"{CLASSIFY}\ntext = str(labels)\n{SUBMIT}"
    trace.block(code, captures=["A"], labels=LABELS, q="w", text="A")
    trace.end_turn(selected="A")
    ledger = build(trace.rows)
    row = only_row(extract_candidates(proposal_prefix(ledger, ledger.proposals[0])))
    assert AttributionReason.PENDING_DERIVATION in row.reasons


def test_renaming_gives_the_same_attribution():
    def run(names, categories):
        made = MadeUpTrace()
        code = "\n#\n".join([TAG, "texts = SOURCE", CLASSIFY, USE])
        for old, new in {**names, **{f'"{k}"': f'"{v}"' for k, v in categories.items()}}.items():
            code = code.replace(old, new)
        blocks = code.replace("SOURCE", str(TEXTS)).split("\n#\n")
        stored = [categories.get(kind, kind) for kind in LABELS]
        name = names.get
        made.block(blocks[0])
        made.block(blocks[1], **{name("texts", "texts"): TEXTS})
        made.block(blocks[2], **{name("labels", "labels"): stored, "q": "w"})
        made.block(blocks[3], **{name("picked", "picked"): stored, "kind": "rest", "text": "A"})
        found = extract(made)
        row = only_row(found)
        return (
            [(c.status, c.reasons) for c in found.candidates],
            (row.status, row.reasons, row.path, row.items, row.fallback_positions, row.alignment),
        )

    first = run({}, {})
    second = run(
        {"tag(": "sort_into(", "texts": "lines_in", "labels": "groups", "picked": "chosen"},
        {"one": "red", "two": "blue", "rest": "plain"},
    )
    assert first == second and first[1][0] is AttributionStatus.ESTABLISHED


@pytest.mark.parametrize("run", ["R02-A2", "R06-A2", "R12"])
def test_recorded_candidates_can_be_extracted(run):
    ledger = build(TraceReader().read_trace(run))
    found = extract_candidates(proposal_prefix(ledger, ledger.proposals[0]))
    assert found == extract_candidates(proposal_prefix(ledger, ledger.proposals[0]))
