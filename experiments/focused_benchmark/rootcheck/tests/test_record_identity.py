"""Which record a check covers, and what a helper prompt withholds (P0 §5, v3.3 §3.5 and §6.3)."""

from dataclasses import replace

import pytest
from test_risks import CLASSIFY, marked, start
from test_verification import (
    HEAD,
    ROWS,
    SECOND,
    add,
    asked,
    assessed,
    audit,
    counted,
    finish,
    only,
    reasons,
    run,
    subset,
)
from test_verification_rulings import ask_with

from experiments.focused_benchmark.rootcheck.candidates import AttributionStatus
from experiments.focused_benchmark.rootcheck.models import CoverageState
from experiments.focused_benchmark.rootcheck.verification import (
    CheckReason,
    CheckStatus,
    VersionBasis,
    verify,
)

COVERED, PARTIAL = CoverageState.COVERED, CoverageState.PARTIAL
OPEN, UNCHECKED = CoverageState.INDETERMINATE, CoverageState.UNCHECKED
TWINS = [["a", "z"], ["b", "x"], ["c", "y"], ["d", "z"], ["e", "v"]]  # 0 and 3 share a text


def direct(code, same, rows=TWINS):
    return run((SECOND, {}), (f"same = []\n{code}", {"same": same, "one": "mineral"}), rows=rows)


# (a) Within one version


def test_one_comparison_is_credited_to_its_own_record_only():
    code = "one = again(rows[0][1])\nsame.append((0, one == marked[0][1]))"
    row = direct(code, [[0, True]])
    assert (row.state, row.checked, row.matched, row.unchecked) == (PARTIAL, 1, 1, 2)
    (check,) = counted(row)
    assert check.outcomes.matched == {0}


def test_twins_that_are_each_judged_and_compared_both_count():
    row = run(*audit(rows=TWINS), rows=TWINS)
    assert (row.state, row.matched) == (COVERED, 3)


@pytest.mark.parametrize(
    "code",
    [
        "one = again(rows[0][1])\nsame.append((3, one == marked[3][1]))",
        "for i in [0]:\n    t = rows[i][1]\n    one = again(t.strip())\n"
        "    same.append((3, one == marked[3][1]))",
    ],
    ids=["subscript", "loop"],
)
def test_a_judgement_on_the_twin_is_not_credited(code):
    """The comparison names record 3, but the judgement was made for record 0."""
    row = direct(code, [[3, True]])
    assert (row.state, row.checked, row.uncertain) == (OPEN, 0, 1)
    assert reasons(row) == {CheckReason.ITEM_MAPPING_UNRESOLVED}
    (check,) = [c for c in row.checks if c.status is CheckStatus.UNRESOLVED]
    assert check.outcomes.uncertain == {3}


def test_a_judgement_on_a_typed_text_is_linked_only_when_the_text_is_unique():
    code = 'one = again("{0}")\nsame.append(({1}, one == marked[{1}][1]))'
    row = direct(code.format("v", 4), [[4, True]])
    assert (row.state, row.matched) == (PARTIAL, 1)
    row = direct(code.format("z", 0), [[0, True]])
    assert (row.state, row.checked) == (OPEN, 0)
    assert reasons(row) == {CheckReason.ITEM_MAPPING_UNRESOLVED}


TWIN_PROMPT = "\n".join([HEAD, "0. z", "3. z", "4. v"])


def helper(prompt, reply, read, same, rows=TWINS):
    ask, compare = asked(
        reply,
        prompt=prompt,
        ask=f"prompt = {prompt!r}\nreply = llm_query(prompt)",
        read=read,
        same=same,
    )
    ask[1].pop("lines")
    return run(ask, compare, rows=rows)


BY_NUMBER = (
    "same = []\nfor line in reply.splitlines():\n    part = line.split('. ')\n"
    "    same.append((int(part[0]), part[1] == marked[{}][1]))"
)
REPLY = "0. mineral\n3. mineral\n4. mineral"


def test_helper_replies_to_twins_count_by_the_number_of_their_line():
    same = [[0, True], [3, True], [4, True]]
    row = helper(TWIN_PROMPT, REPLY, BY_NUMBER.format("int(part[0])"), same)
    assert (row.state, row.matched) == (COVERED, 3)


def test_a_helper_reply_for_the_twin_is_not_credited():
    swapped = BY_NUMBER.format("{0: 3, 3: 0, 4: 4}[int(part[0])]")
    row = helper(TWIN_PROMPT, REPLY, swapped, [[0, True], [3, True], [4, True]])
    assert (row.state, row.checked, row.uncertain) == (OPEN, 1, 2)
    assert reasons(row) == {CheckReason.ITEM_MAPPING_UNRESOLVED}


def test_an_unnumbered_line_does_not_say_which_twin_it_is():
    prompt = "\n".join([HEAD, "z"])
    read = "same = []\nsame.append((3, reply == marked[3][1]))"
    row = helper(prompt, "mineral", read, [[3, True]])
    assert (row.state, row.checked) == (OPEN, 0)
    assert reasons(row) == {CheckReason.ITEM_MAPPING_UNRESOLVED}


# (b) Across versions


def twice(between, again=CLASSIFY, rows=ROWS, now=None, fallbacks=None, check=None):
    """A check of a first result. Then `between` runs and the used result is made.

    `fallbacks` gives an attribution that A or B leaves open, to test the rule of C alone.
    """
    now = rows if now is None else now
    trace = start(rows=rows)
    trace.block(CLASSIFY, marked=marked(rows))
    for block in (*(check or audit(rows=rows)), *between):
        add(trace, *block)
    trace.block(again, marked=marked(now))
    found = finish(trace, now)
    if fallbacks is None:
        return only(assessed(found))
    current = max(found[1].rows, key=lambda row: (row.version.event, row.version.revision))
    known = {
        "status": AttributionStatus.ESTABLISHED,
        "path": (1,),
        "items": len(now),
        "fallback_positions": fallbacks,
    }
    (row,) = verify(found[0], [replace(current, **known)])
    return row


def test_the_same_source_records_transfer_even_with_equal_texts():
    row = twice([], rows=TWINS)
    assert (row.state, row.matched) == (COVERED, 3)
    assert counted(row)[0].version_basis == (VersionBasis.TRANSFERRED,)


UPPER = "fresh = []\nfor who, q in rows:\n    fresh.append(({}, {}))"
FROM_FRESH = CLASSIFY.replace("in rows", "in fresh")


def test_an_unrelated_metadata_change_keeps_the_check():
    """The new list is built record by record from the old one. Only the writer changes."""
    now = [[who.upper(), text] for who, text in ROWS]
    row = twice([(UPPER.format("who.upper()", "q"), {"fresh": now})], FROM_FRESH, now=now)
    assert (row.state, row.matched) == (COVERED, 3)
    assert counted(row)[0].version_basis == (VersionBasis.TRANSFERRED,)


def test_a_changed_text_of_a_known_record_does_not_transfer():
    now = [[who, text.replace("w", "j")] for who, text in ROWS]
    made = UPPER.format("who", 'q.replace("w", "j")')
    row = twice([(made, {"fresh": now})], FROM_FRESH, now=now)
    assert (row.state, row.matched, row.unchecked, row.uncertain) == (PARTIAL, 2, 1, 0)
    assert CheckReason.OTHER_VERSION in reasons(row)


def test_a_known_record_whose_text_became_that_of_another_is_not_covered():
    """Record 3 now holds the text that record 0 was checked with."""
    now = [[who, text.replace("w", "z")] for who, text in ROWS]
    made = UPPER.format("who", 'q.replace("w", "z")')
    row = twice([(made, {"fresh": now})], FROM_FRESH, now=now)
    assert (row.state, row.matched, row.unchecked) == (PARTIAL, 2, 1)


@pytest.mark.parametrize(
    "now",
    [ROWS, [["q", "z"], *ROWS[1:]], [ROWS[3], *ROWS[1:3], ROWS[0], ROWS[4]]],
    ids=["equal-values", "other-writer", "other-order"],
)
def test_a_retyped_source_leaves_the_records_unknown(now):
    """Equal texts, names and snapshots do not show that these are the same records."""
    row = twice([(f"rows = {now}", {"rows": now})], now=now)
    assert (row.state, row.checked, row.uncertain) == (OPEN, 0, 3)
    assert reasons(row) == {CheckReason.RECORD_UNRESOLVED}
    assert row.uncertainty == ("UNRESOLVED_ITEM_MAPPING",)


def test_records_followed_through_another_order_keep_their_checks():
    now = TWINS[::-1]
    code = "fresh = []\nfor i in [4, 3, 2, 1, 0]:\n    fresh.append(rows[i])"
    row = twice([(code, {"fresh": now})], FROM_FRESH, TWINS, now, (0, 1, 4))
    assert (row.state, row.matched) == (COVERED, 3)


def test_a_check_of_a_twin_that_the_result_left_out_is_known_to_concern_another_record():
    """Only record 0 was compared. The used result starts at record 1 and holds its twin."""
    check = (audit(rows=TWINS)[0], subset(0, 0))
    now = TWINS[1:]
    code = "fresh = []\nfor i in [1, 2, 3, 4]:\n    fresh.append(rows[i])"
    row = twice([(code, {"fresh": now})], FROM_FRESH, TWINS, now, (2, 3), check)
    assert (row.state, row.checked, row.uncertain) == (UNCHECKED, 0, 0)
    assert CheckReason.OTHER_VERSION in reasons(row)


def test_a_record_added_to_the_same_source_is_the_only_one_left():
    now = [*ROWS, ["f", "u"]]
    row = twice([('rows.append(["f", "u"])', {"rows": now})], now=now)
    assert (row.state, row.matched, row.unchecked) == (PARTIAL, 3, 1)


def test_a_source_changed_in_a_way_that_is_not_followed_leaves_the_records_unknown():
    now = [["q", "z"], *ROWS[1:]]
    row = twice([('rows[0] = ["q", "z"]', {"rows": now})], now=now, fallbacks=(0, 3, 4))
    assert (row.state, row.checked) == (OPEN, 0)
    assert reasons(row) == {CheckReason.RECORD_UNRESOLVED}


CONTEXT = "a|z\nb|x\nc|y\nd|z\ne|v"
PARSE = (
    'rows = []\nfor line in context.split("\\n"):\n    part = line.split("|")\n'
    "    rows.append((part[0], part[1]))"
)


def test_parsing_the_same_source_again_shows_the_same_records():
    trace = start(rows=TWINS)
    for event in trace.rows:
        if "locals" in event["event"]:
            event["event"]["locals"]["context"] = CONTEXT
    trace.locals["context"] = CONTEXT
    trace.block(PARSE, rows=TWINS, line="e|v", part=["e", "v"])
    trace.block(CLASSIFY, marked=marked(TWINS))
    for block in audit(rows=TWINS):
        add(trace, *block)
    trace.block(PARSE, rows=TWINS, line="e|v", part=["e", "v"])
    trace.block(CLASSIFY, marked=marked(TWINS))
    row = only(assessed(finish(trace, TWINS)))
    assert (row.state, row.matched) == (COVERED, 3)


# Helper prompts

KEYED = (
    "Give each text one of these types.\nplant: living and green\nanimal: living and moving\n"
    "mineral: a solid. Mineral names often end in -ite. Salt is a mineral, and so is ice."
)


def test_criteria_by_category_are_no_disclosure():
    row = ask_with(KEYED)
    assert (row.state, row.matched) == (COVERED, 3)


@pytest.mark.parametrize(
    "extra",
    [
        "\nmineral: 0, 3, 4",
        "\nBefore (0, 3 and 4): 0, 3: mineral, 4: mineral",
        "\n0: mineral (sure)\n3: mineral (sure)",
        '\nSo far {"0": "mineral", "3": "mineral"}',
    ],
)
def test_a_record_number_beside_its_category_leaves_withholding_open(extra):
    """It may be an assignment or an example. Its meaning is not interpreted."""
    row = ask_with(f"{HEAD} {extra}")
    assert (row.state, row.checked) == (OPEN, 0)
    assert reasons(row) == {CheckReason.DISCLOSURE_UNCLEAR}


@pytest.mark.parametrize(
    "extra",
    ["\nplant: 0, 3", "\n1. plant 2. animal 3. mineral", "\nAn example: 7: mineral"],
    ids=["another-category", "choices-in-one-line", "another-number"],
)
def test_other_numbers_beside_a_category_are_not_material(extra):
    row = ask_with(f"{HEAD}{extra}")
    assert (row.state, row.matched) == (COVERED, 3)


@pytest.mark.parametrize(
    "extra", ["They were all taken for mineral before.", "The usual answer applies to all."]
)
def test_known_limitation_disclosure_in_running_text_is_not_recognised(extra):
    """This coverage is false. No rule tells such a sentence from criteria without its meaning."""
    row = ask_with(f"{HEAD} {extra}")
    assert (row.state, row.matched) == (COVERED, 3)


def test_a_disclosed_assignment_is_no_check():
    row = ask_with(
        prompt="\n".join([HEAD, "0. z -> mineral", "3. w -> mineral", "4. v -> mineral"])
    )
    assert (row.state, row.checked, reasons(row)) == (UNCHECKED, 0, {CheckReason.LABEL_SHOWN})
