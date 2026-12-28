"""The owner's rulings on Question C, on made-up traces (P0 §5, v3.3 §3.5 and §6.3)."""

import pytest
from made_up_trace import build
from test_risks import CLASSIFY, TAG, UNSEEN, marked, start
from test_verification import (
    DISAGREES,
    HEAD,
    HEADER,
    PICK,
    PROMPT,
    READ,
    ROWS,
    SECOND,
    add,
    asked,
    assessed,
    audit,
    counted,
    disagreeing,
    finish,
    only,
    reasons,
    run,
    run_directly,
    run_open,
    second,
    second_proposal,
    subset,
    trace_with,
)

from experiments.focused_benchmark.rootcheck import independence, verification
from experiments.focused_benchmark.rootcheck.ledger import proposal_prefix
from experiments.focused_benchmark.rootcheck.models import CoverageState
from experiments.focused_benchmark.rootcheck.verification import (
    CheckReason,
    CheckStatus,
    CoverageReason,
    VersionBasis,
    verify,
)

FAILED, COVERED = CoverageState.FAILED, CoverageState.COVERED
OPEN, PARTIAL = CoverageState.INDETERMINATE, CoverageState.PARTIAL
INCONCLUSIVE, UNCHECKED = CoverageState.INCONCLUSIVE, CoverageState.UNCHECKED


# 1. Shared keywords and predicates


def with_plant(text):
    return "plant" if text == "x" else second(text)


PLANT_BY_X = '    if re.search("x", t):\n        return "plant"\n'


def test_a_shared_keyword_behind_the_judgement_is_indeterminate():
    body = f'{PLANT_BY_X}    if re.fullmatch("[vwxz]", t):\n        return "mineral"\n'
    row = run(*audit(f'{HEADER}{body}    return "unsure"\n', judge=with_plant))
    assert (row.state, row.checked, row.uncertain) == (OPEN, 0, 3)
    assert reasons(row) == {CheckReason.KEYWORDS_SHARED}


def test_shared_words_elsewhere_do_not_undo_an_independent_judgement():
    """`mineral` rests on words that the classifier never tests. Only `plant` shares one."""
    body = f'{PLANT_BY_X}    if re.fullmatch("[vwz]", t):\n        return "mineral"\n'
    row = run(*audit(f'{HEADER}{body}    return "unsure"\n', judge=with_plant))
    assert (row.state, row.matched) == (COVERED, 3)


def test_part_of_a_word_is_no_shared_keyword():
    """The classifier tests "x" and "y". Those letters inside other words mean nothing."""
    row = run(*audit(SECOND.replace("[vwz]", "[vwz]|fox|yew")))
    assert (row.state, row.matched) == (COVERED, 3)


@pytest.mark.parametrize(
    ("first", "other", "shared"),
    [
        ({"art"}, {"party", "cart"}, set()),
        ({"how many"}, {"how man", "anyhow many"}, set()),
        ({"leaf"}, {"leaf"}, {"leaf"}),
        ({"Green Leaf"}, {"leaf"}, {"leaf"}),
        ({"leaf"}, {"green leaf", "leaflet"}, {"green leaf"}),
        ({"?"}, {"!", "a"}, set()),
        ({"?"}, {"?"}, {"?"}),
    ],
)
def test_keywords_are_compared_as_whole_words(first, other, shared):
    assert independence.shared_keywords(first, other) == shared


def test_a_result_without_a_category_needs_an_independent_attempt_to_be_inconclusive():
    body = '    if re.fullmatch("[kxj]", t):\n        return "mineral"\n    return "unsure"\n'
    row = run(*audit(HEADER + body, judge=lambda text: "mineral" if text == "x" else "unsure"))
    assert (row.state, row.inconclusive) == (OPEN, 0)
    assert CheckReason.KEYWORDS_SHARED in reasons(row)


@pytest.mark.parametrize(
    "guards",
    [
        ("not {}.strip()", "not {}"),
        ("len({}) == 0", "len({}) == 0"),
        ('{} == ""', '{}.strip() == ""'),
    ],
)
def test_a_shared_guard_for_an_empty_text_is_preprocessing(guards):
    """Whether there is a text at all says nothing about its category."""
    first, other = guards
    tag = TAG.replace(
        "def tag(q):\n", f'def tag(q):\n    if {first.format("q")}:\n        return "plant"\n'
    )
    function = SECOND.replace(
        "def again(t):\n",
        f'def again(t):\n    if {other.format("t")}:\n        return "unsure"\n',
    )
    row = only(assessed(finish(trace_with(audit(function), tag=tag))))
    assert (row.state, row.matched) == (COVERED, 3)


def test_a_reused_predicate_is_no_check_even_beside_other_tests():
    body = '    if "x" in t.lower():\n        return "plant"\n    if re.fullmatch("[vwz]", t):\n'
    row = run(
        *audit(f'{HEADER}{body}        return "mineral"\n    return "unsure"\n', judge=with_plant)
    )
    assert (row.state, row.checked, reasons(row)) == (
        UNCHECKED,
        0,
        {CheckReason.PREDICATE_REUSED},
    )


# 2. Fallback in other words


@pytest.mark.parametrize(
    ("body", "state", "reason"),
    [
        (
            '    if "fern" in t:\n        return "unsure"\n    return "mineral"\n',
            UNCHECKED,
            CheckReason.SAME_FALLBACK,
        ),
        (
            '    if len(t) < 9:\n        return "mineral"\n    return "unsure"\n',
            OPEN,
            CheckReason.NOT_FROM_CONTENT,
        ),
        (
            '    if "fern" not in t:\n        return "mineral"\n    return "unsure"\n',
            OPEN,
            CheckReason.NOT_FROM_CONTENT,
        ),
    ],
    ids=["own-default", "length", "elimination"],
)
def test_same_fallback_and_unestablished_basis_are_told_apart(body, state, reason):
    row = run(*audit(HEADER + body, judge=lambda text: "mineral"))
    assert (row.state, row.checked, reasons(row)) == (state, 0, {reason})


# 3. Contradictions

TYPED = "for i, kind in [[3, 'plant']]:\n    odd.append((i, kind == marked[i][1]))"


def test_a_possible_mismatch_prevents_covered():
    """Nothing shows where the typed judgement came from, so it may or may not be a mismatch."""
    row = run(*audit(), (f"odd = []\n{TYPED}", {"odd": [[3, False]]}))
    assert (row.state, row.matched, row.mismatched) == (OPEN, 3, 0)
    assert CoverageReason.POSSIBLE_CONTRADICTION in row.reasons


def test_a_mismatch_that_rests_on_a_shared_keyword_is_not_established():
    function = DISAGREES.replace('"w"', '"[wx]"')
    shown = {"w": "plant", "x": "plant"}
    row = run(*audit(function, judge=lambda text: shown.get(text) or second(text)))
    assert (row.state, row.matched, row.mismatched) == (OPEN, 2, 0)
    row = run(*audit(DISAGREES, judge=disagreeing))
    assert (row.state, row.matched, row.mismatched) == (FAILED, 2, 1)


def unknown_input(function, judge):
    """A check of a first result whose classified texts the evidence does not show."""
    trace = start(rows=ROWS)
    trace.block(PICK, hidden=[[who, UNSEEN] for who, _ in ROWS])
    trace.block(CLASSIFY.replace("in rows", "in hidden"), marked=marked(ROWS))
    for block in audit(function, judge=judge):
        add(trace, *block)
    trace.block(CLASSIFY, marked=marked(ROWS))
    for code, shown in audit():
        add(trace, code.replace("again", "third"), shown)
    prefix, extraction, *_ = finish(trace)
    return verify(prefix, [max(extraction.rows, key=lambda row: row.version.event)])[0]


def test_a_mismatch_of_unknown_applicability_prevents_covered():
    row = unknown_input(DISAGREES, disagreeing)
    assert (row.state, row.matched, row.mismatched) == (OPEN, 3, 0)
    assert CoverageReason.POSSIBLE_CONTRADICTION in row.reasons
    assert verification.Uncertainty.UNCERTAIN_VERSION in row.uncertainty
    agreeing = unknown_input(SECOND, second)  # it settles nothing, and contradicts nothing
    assert (agreeing.state, agreeing.matched) == (COVERED, 3)


@pytest.mark.parametrize(
    "block",
    [
        (
            "odd = []\nfor i, (who, t) in enumerate(rows):\n    odd.append((i, t == marked[i][0]))",
            {"odd": [[i, False] for i in range(5)]},
        ),
        (
            "odd = []\nfor i, kind in seen:\n    if marked[i][1] == 'plant':\n"
            "        odd.append((i, kind == marked[i][1]))",
            {"odd": [[1, False]]},
        ),
        ("print(len(kept_out) == 7)", {"kept_out": [], "stdout": "False\n"}),
    ],
    ids=["other-property", "other-records", "other-values"],
)
def test_an_unrelated_mismatch_does_not_invalidate_coverage(block):
    row = run(*audit(), block)
    assert (row.state, row.matched, row.mismatched) == (COVERED, 3, 0)


def test_conflicting_outcomes_keep_their_evidence():
    other = [(code.replace("again", "third"), shown) for code, shown in audit()]
    row = run(*audit(DISAGREES, judge=disagreeing), *other)
    assert (row.state, row.matched, row.mismatched) == (FAILED, 3, 1)
    first, last = counted(row)
    assert 3 in first.outcomes.mismatched and 3 in last.outcomes.matched
    assert set(first.evidence_ids).isdisjoint(last.evidence_ids)
    assert {*first.evidence_ids, *last.evidence_ids} <= set(row.evidence_ids)


# 4. Transfer between versions

GLOBAL_TAG = TAG.replace('"x" in q', "SIGN in q")
HELPER_TAG = TAG.replace('"x" in q', "has(q)")
HAS = 'def has(q):\n    return "x" in q\n'


def classified_twice(first, again, between=()):
    """The first result is checked in full. The second one is the result that is used."""
    trace = start(rows=ROWS, tag=first)
    trace.block(CLASSIFY, marked=marked(ROWS))
    for block in (*audit(), *between):
        add(trace, *block)
    trace.block(f"{again}{CLASSIFY}", marked=marked(ROWS))
    return only(assessed(finish(trace)))


def test_an_unrelated_global_change_does_not_block_transfer():
    row = classified_twice(
        f'SIGN = "x"\nother = 1\n{GLOBAL_TAG}',
        "other = 3\n",
        [("other = 2\nmore = [other]", {"other": 2, "more": [2]})],
    )
    assert (row.state, row.matched) == (COVERED, 3)
    assert counted(row)[0].version_basis == (VersionBasis.TRANSFERRED,)


def test_the_same_text_with_the_same_inputs_transfers():
    source = f'SIGN = "x"\n{GLOBAL_TAG}'
    row = classified_twice(source, source)
    assert (row.state, row.matched) == (COVERED, 3)


def test_the_same_text_and_inputs_transfer_wherever_the_inputs_were_defined():
    """The one-line helper keeps its first block while the classifier moves to a later one."""
    first = f'SIGN = "x"\ndef has(q):\n    return SIGN in q\nLAST = "y"\n{HELPER_TAG}'.replace(
        '"y" in q', "LAST in q"
    )
    again = f'LAST = "y"\n{HELPER_TAG}'.replace('"y" in q', "LAST in q")
    row = classified_twice(first, again)
    assert (row.state, row.matched) == (COVERED, 3)


@pytest.mark.parametrize(
    ("first", "again"),
    [
        (f'SIGN = "x"\n{GLOBAL_TAG}', f'SIGN = "k"\n{GLOBAL_TAG}'),
        (f"{HAS}{HELPER_TAG}", f"{HAS.replace('x', 'k')}{HELPER_TAG}"),
    ],
    ids=["global", "called-function"],
)
def test_the_same_text_with_a_changed_input_does_not_transfer(first, again):
    """Every category and the text of the classifier stay equal. What it reads does not."""
    row = classified_twice(first, again)
    assert (row.state, row.checked, row.unchecked) == (UNCHECKED, 0, 3)
    assert CheckReason.OTHER_VERSION in reasons(row)


def test_a_default_argument_leaves_equivalence_open():
    """Its value was fixed when the function was defined, which the evidence does not show."""
    source = f"def has(q, sign=SIGN):\n    return sign in q\n{HELPER_TAG}"
    row = classified_twice(f'SIGN = "x"\n{source}', f'SIGN = "k"\n{source}')
    assert (row.state, row.checked) == (OPEN, 0)
    assert CheckReason.VERSION_UNRESOLVED in reasons(row, CheckStatus.UNRESOLVED)


# 5. Helper prompts


def ask_with(head=HEAD, tail="", prompt=None, **changes):
    """A helper check whose prompt is typed, with other words around the same records."""
    shown = prompt or "\n".join([head, "0. z", "3. w", "4. v"]) + tail
    ask_block, read = asked(
        prompt=shown, ask=f"prompt = {shown!r}\nreply = llm_query(prompt)", **changes
    )
    ask_block[1].pop("lines")
    return run(ask_block, read)


LONG = (
    f"{HEAD}\nA mineral is a solid. Mineral names often end in -ite.\n"
    "Call salt a mineral, call ice a mineral, and call a crystal a mineral."
)
NUMBERED = "Give each text one of these types.\n1. plant\n2. animal\n3. mineral\nTexts:"


@pytest.mark.parametrize("head", [LONG, NUMBERED], ids=["longer-description", "numbered-list"])
def test_categories_in_the_criteria_are_no_disclosure(head):
    row = ask_with(head)
    assert (row.state, row.matched) == (COVERED, 3)


def test_criteria_after_the_records_are_no_disclosure():
    row = ask_with("Classify each text.", tail="\nmineral\nplant\nanimal")
    assert (row.state, row.matched) == (COVERED, 3)


def test_a_missing_category_is_indeterminate():
    row = ask_with("Classify each text as plant or mineral.")
    assert (row.state, row.checked) == (OPEN, 0)
    assert reasons(row) == {CheckReason.CRITERIA_NOT_SHOWN}
    assert row.uncertainty == (verification.Uncertainty.UNCERTAIN_INDEPENDENCE,)


def helper_run(rows, prompt):
    ask = f"prompt = {prompt!r}\nreply = llm_query(prompt)"
    ask_block, read = asked(prompt=prompt, ask=ask)
    ask_block[1].pop("lines")
    return run(ask_block, read, rows=rows)


def test_a_category_that_only_a_source_text_names_is_missing_from_the_criteria():
    rows = [["a", "animal z"], *ROWS[1:]]
    lines = "0. animal z\n3. w\n4. v"
    row = helper_run(rows, f"Classify each text as plant or mineral.\n{lines}")
    assert (row.state, reasons(row)) == (OPEN, {CheckReason.CRITERIA_NOT_SHOWN})
    assert helper_run(rows, f"{HEAD}\n{lines}").state is COVERED


def test_a_category_inside_the_source_text_is_no_disclosure():
    rows = [["a", "a mineral z"], *ROWS[1:]]
    assert helper_run(rows, f"{HEAD}\n0. a mineral z\n3. w\n4. v").state is COVERED


@pytest.mark.parametrize(
    ("line", "state"),
    [
        ("0. mineral trust: z", COVERED),  # as the source has it
        ("0. z (mineral)", OPEN),  # the source names it too, so either could be meant
    ],
)
def test_a_category_in_the_source_record_is_told_from_a_disclosed_one(line, state):
    trace = start(rows=ROWS)
    for event in trace.rows:
        if "locals" in event["event"]:
            event["event"]["locals"]["context"] = "mineral trust | z\nb | x\nc | y\nd | w\ne | v"
    trace.locals["context"] = "mineral trust | z\nb | x\nc | y\nd | w\ne | v"
    trace.block(CLASSIFY, marked=marked(ROWS))
    prompt = "\n".join([HEAD, line, "3. w", "4. v"])
    ask_block, read = asked(prompt=prompt, ask=f"prompt = {prompt!r}\nreply = llm_query(prompt)")
    ask_block[1].pop("lines")
    for block in (ask_block, read):
        add(trace, *block)
    row = only(assessed(finish(trace)))
    assert row.state is state
    if state is OPEN:
        assert reasons(row) == {CheckReason.DISCLOSURE_UNCLEAR}


def test_disclosing_every_assignment_is_no_check():
    row = ask_with(prompt="\n".join([HEAD, "0. z = mineral", "3. w = mineral", "4. v = mineral"]))
    assert (row.state, row.checked, reasons(row)) == (UNCHECKED, 0, {CheckReason.LABEL_SHOWN})


def test_disclosing_one_assignment_leaves_the_other_records_open():
    row = ask_with(prompt="\n".join([HEAD, "0. z = mineral", "3. w", "4. v"]))
    assert (row.state, row.checked, row.unchecked, row.uncertain) == (OPEN, 0, 1, 2)
    assert reasons(row) == {CheckReason.LABEL_SHOWN, CheckReason.DISCLOSURE_UNCLEAR}


def test_an_example_from_an_undisputed_record_is_no_disclosure():
    row = ask_with(f"{HEAD}\nExample: x = plant")
    assert (row.state, row.matched) == (COVERED, 3)


@pytest.mark.parametrize(
    "prompt",
    [
        f"{HEAD}\n0. z\nNow: mineral\n3. w\nNow: mineral\n4. v\nNow: mineral",
        f"{PROMPT}\nSo far:\n0: mineral\n3: mineral\n4: mineral",
    ],
    ids=["next-line", "table"],
)
def test_assignments_outside_the_line_of_a_record_are_indeterminate(prompt):
    row = ask_with(prompt=prompt)
    assert (row.state, row.checked) == (OPEN, 0)
    assert reasons(row) == {CheckReason.DISCLOSURE_UNCLEAR}


# 6. Visible outcomes

IN_TOTAL = "ok = all(kind == marked[i][1] for i, kind in seen)\nprint(ok)"


def test_an_added_total_does_not_remove_outcomes_by_record():
    total = ("print(all(good for i, good in same))", {"stdout": "True\n"})
    row = run(*audit(), total, (IN_TOTAL, {"ok": False, "stdout": "False\n"}))
    assert (row.state, row.matched) == (COVERED, 3)


@pytest.mark.parametrize(
    ("code", "shown"),
    [
        (IN_TOTAL.replace("in seen", "in seen if marked[i][1] == 'mineral'"), {"ok": True}),
        (
            "for i, kind in seen:\n    if marked[i][1] == 'mineral':\n"
            "        if kind != marked[i][1]:\n            raise ValueError",
            {},
        ),
    ],
    ids=["total", "exception"],
)
def test_a_total_alone_is_indeterminate_and_not_inconclusive(code, shown):
    row = run(audit()[0], (code, {"stdout": "True\n", **shown}))
    assert (row.state, row.checked, row.inconclusive) == (OPEN, 0, 0)


def test_an_established_attempt_without_a_category_is_inconclusive():
    row = run(*audit(SECOND.replace("[vwz]", "[kj]"), judge=lambda text: "unsure"))
    assert (row.state, row.inconclusive, row.uncertainty) == (INCONCLUSIVE, 3, ())


# 7. Evidence window


def ids_of(trace, kind="python_start"):
    return [row["event"]["event_id"] for row in trace.rows if row["event"]["kind"] == kind]


def test_the_window_runs_from_the_result_to_the_capture():
    trace = trace_with(audit())
    row = only(assessed(finish(trace)))
    blocks, window = ids_of(trace), row.window  # the first block loads the context
    assert (window.start_id, window.end_id) == (blocks[2], ids_of(trace, "candidate_capture")[0])
    assert window.searched_from_id == blocks[1]  # the definition of the classifier
    assert [block.id for block in window.blocks] == blocks[1:]
    assert [block.reading for block in window.blocks[:-1]] == ["READ"] * (len(blocks) - 2)
    assert window.blocks[-1].reading == "READ_TO_CAPTURE"
    assert window.candidate_ids == tuple(check.id for check in row.checks)
    assert any(check_id.startswith(blocks[4]) for check_id in window.candidate_ids)
    assert (window.status, window.gaps, window.unresolved_ids) == ("COMPLETE", (), ())
    assert row.state is COVERED


def test_a_check_in_an_earlier_block_is_recognised_and_its_loss_is_noticed():
    """The same check, first recorded and then missing from the evidence."""
    later = [("note = 1", {"note": 1}), ("print(note)", {"stdout": "1\n"})]
    assert run(*audit(), *later).state is COVERED
    trace = trace_with([audit()[0]])
    trace.blocks_in_turn += 1
    trace.end_turn()
    for block in later:
        add(trace, *block)
    row = only(run_open(trace))
    assert (row.state, row.unchecked) == (OPEN, None)
    assert (row.window.status, [gap.reason for gap in row.window.gaps]) == (
        "MISSING_EVIDENCE",
        ["MISSING_BLOCK"],
    )
    assert row.uncertainty == (verification.Uncertainty.INCOMPLETE_VISIBILITY,)


def test_missing_events_before_the_capture_prevent_unchecked():
    trace = trace_with([("print(1)", {"stdout": "1\n"})])
    found = finish(trace)
    assert only(assessed(found)).state is UNCHECKED
    lost = [row for row in trace.rows if row["event"]["event_id"] != ids_of(trace)[3]]
    ledger = build(lost)
    (row,) = verify(proposal_prefix(ledger, ledger.proposals[0]), found[1].rows)
    assert row.state is OPEN and row.window.status == "MISSING_EVIDENCE"
    assert all(gap.event_id is not None for gap in row.window.gaps)


def test_a_gap_before_the_result_counts_while_an_equal_version_could_have_been_checked():
    """The classifier is defined again with the same text, so an earlier check could transfer."""
    trace = trace_with([])
    trace.block('exec("unseen = 1")')
    trace.block(f"{TAG}{CLASSIFY}", marked=marked(ROWS))
    prefix, extraction, *_ = finish(trace)
    current = max(extraction.rows, key=lambda row: row.version.event)
    (row,) = verify(prefix, [current])
    assert row.window.searched_from_id == ids_of(trace)[1] < row.window.start_id
    assert row.state is OPEN
    assert [gap.reason for gap in row.window.gaps] == ["OPAQUE_CODE"]


def test_an_unsettled_operation_is_named_in_the_window():
    (row,) = run_directly(
        audit()[0], ("result = [k == marked[i][1] for i, k in seen]", {"result": UNSEEN})
    )
    assert (row.state, row.window.status) == (OPEN, "UNRESOLVED_OPERATION")
    open_checks = [check.id for check in row.checks if check.status is CheckStatus.UNRESOLVED]
    assert row.window.unresolved_ids == tuple(open_checks) != ()


def test_a_later_check_changes_neither_the_state_nor_the_window():
    first, later = second_proposal()
    before = only(assessed(first))
    (linked,) = verify(later, first[1].rows)
    assert (before.state, linked.state) == (UNCHECKED, COVERED)
    assert only(assessed(first)) == before
    assert before.window.end_id == first[0].capture_id != linked.window.end_id
    assert {block.id for block in before.window.blocks} < {b.id for b in linked.window.blocks}


# Earlier attempts, variables that remain and printed samples

FIRST_PROMPT = f"{HEAD}\nReply as JSON.\n" + "\n".join(f"{i}. {t}" for i, (_, t) in enumerate(ROWS))
ATTEMPT = f"import json\nfirst_prompt = {FIRST_PROMPT!r}\nfirst = llm_query(first_prompt)\n"
FIRST_REPLY = "\n".join(f"{i}. {kind}" for i, (_, kind) in enumerate(marked(ROWS)))
OF_FIRST = READ.replace("reply", "first")


def attempt_then(*blocks, code="parsed = json.loads(first)", shown=None):
    """An earlier helper attempt, then the rule-based result that the answer uses."""
    trace = start(rows=ROWS)
    kept = {"stderr": "\nJSONDecodeError: x"} if shown is None else shown
    add(trace, ATTEMPT + code, kept, [(FIRST_PROMPT, FIRST_REPLY)])
    trace.block(CLASSIFY, marked=marked(ROWS))
    for block in blocks:
        add(trace, *block)
    return only(assessed(finish(trace)))


REMAINS = {"first_prompt": FIRST_PROMPT, "first": FIRST_REPLY}


@pytest.mark.parametrize("shown", [None, REMAINS], ids=["failed", "variables-remain"])
def test_an_earlier_attempt_that_is_never_compared_is_no_check(shown):
    code = "parsed = json.loads(first)" if shown is None else "size = len(first)"
    row = attempt_then(code=code, shown=shown and {**shown, "size": len(FIRST_REPLY)})
    assert (row.state, row.checked) == (UNCHECKED, 0)
    assert reasons(row) == set()


def test_a_remaining_reply_counts_once_it_is_compared():
    """What is decided is the executed comparison, and not which attempt the reply came from."""
    compare = OF_FIRST.replace(
        "    same", "    if marked[int(part[0])][1] == 'mineral':\n        same"
    )
    row = attempt_then(
        (compare, {"same": [[0, True], [3, True], [4, True]]}),
        code="size = len(first)",
        shown={**REMAINS, "size": len(FIRST_REPLY)},
    )
    assert (row.state, row.matched) == (COVERED, 3)
    assert counted(row)[0].method == "HELPER"


def test_a_failed_comparison_is_not_shown_to_have_finished():
    row = attempt_then(
        (OF_FIRST, {"stderr": "\nIndexError: x"}),
        code="size = len(first)",
        shown={**REMAINS, "size": len(FIRST_REPLY)},
    )
    assert (row.state, row.checked) == (OPEN, 0)
    assert row.uncertainty == (verification.Uncertainty.UNSUPPORTED_OPERATION,)


@pytest.mark.parametrize(
    "code",
    [
        "print(marked[:3])",
        "for i in range(3):\n    print(rows[i][1], marked[i][1])",
        "for i in (0, 3):\n    print(i, rows[i], marked[i])",
    ],
)
def test_a_printed_sample_is_observation(code):
    row = run((code, {"stdout": "...\n"}))
    assert (row.state, row.checked, row.unchecked) == (UNCHECKED, 0, 3)
    assert not any(check.status is CheckStatus.UNRESOLVED for check in row.checks)


# 8. Uncertainty


def test_every_reason_is_either_no_check_or_has_one_kind_of_uncertainty():
    no_check = {
        *("PRODUCER_REPEATED", "PREDICATE_REUSED", "SAME_FALLBACK", "LABEL_SHOWN"),
        *("SENT_TO_HELPER", "ONLY_STORED_CATEGORIES", "FIXED_VALUE", "OTHER_VERSION"),
        "NO_CATEGORY_GIVEN",  # an established attempt without a decisive result
    }
    assert {str(reason) for reason in CheckReason} - no_check == set(verification.UNCERTAINTY)


@pytest.mark.parametrize(
    ("blocks", "kind"),
    [
        (
            (("result = [again(t) == marked[i][1] for i, (w, t) in enumerate(rows)]", {}),),
            "UNSUPPORTED_OPERATION",
        ),
        (tuple(asked(recorded=(None,))), "MISSING_EVIDENCE"),
        (
            tuple(
                asked(
                    "0. mineral\n1. mineral\n2. mineral",
                    read=READ.replace("marked[int(part[0])]", "marked[[0, 3, 4][int(part[0])]]"),
                    same=[[0, True], [1, True], [2, True]],
                )
            ),
            "UNRESOLVED_ITEM_MAPPING",
        ),
    ],
    ids=["unsupported", "missing", "mapping"],
)
def test_the_kind_of_uncertainty_is_recorded(blocks, kind):
    row = run(*((SECOND, {}), *blocks))
    assert (row.state, kind in row.uncertainty) == (OPEN, True)


@pytest.mark.parametrize("blocks", [(), tuple(audit()), (audit()[0], subset(0, 3))])
def test_a_settled_state_has_no_uncertainty(blocks):
    row = run(*blocks)
    assert row.state in (UNCHECKED, COVERED, PARTIAL) and row.uncertainty == ()
