"""A check covers the text it really read (P0 §5.2, §6, v3.3 §3.5). Similar words are not enough."""

import re

import pytest
from made_up_trace import POLICY
from test_feasibility import make
from test_record_identity import helper
from test_risks import category
from test_verification import HEAD, READ, audit, reasons, run

from experiments.focused_benchmark.rootcheck.decide import decide
from experiments.focused_benchmark.rootcheck.dependence import Slice
from experiments.focused_benchmark.rootcheck.feasibility import (
    HELPER_AUDIT,
    Condition,
    ConditionStatus,
    FeasibilityReason,
)
from experiments.focused_benchmark.rootcheck.feedback import Describer
from experiments.focused_benchmark.rootcheck.models import Action, CoverageState, FeasibilityState
from experiments.focused_benchmark.rootcheck.verification import CheckReason

FAILED, COVERED = CoverageState.FAILED, CoverageState.COVERED
OPEN, PARTIAL = CoverageState.INDETERMINATE, CoverageState.PARTIAL
UNMATCHED = {CheckReason.TEXT_NOT_MATCHED, CheckReason.ITEM_MAPPING_UNRESOLVED}
AGAIN = (
    "import re\ndef again(t):\n"
    '    if re.search("language|york|us|v|w", t.lower()):\n        return "mineral"\n'
    '    return "unsure"\n'
)


def source(first="C++ language", other="w"):
    """Five records. 0, 3 and 4 fall back, and none of the made-up tests names their words."""
    return [["a", first], ["b", "x"], ["c", "y"], ["d", other], ["e", "v"]]


def second(text):
    return "mineral" if re.search("language|york|us|v|w", text.lower()) else "unsure"


def by_function(given, rows, position=0, kind="mineral"):
    """One typed text is judged and compared with one record."""
    function = AGAIN.replace('return "mineral"', f'return "{kind}"')
    code = f"same = []\none = again({given!r})\nsame.append(({position}, one == marked[{position}][1]))"
    shown = {"one": kind, "same": [[position, kind == "mineral"]]}
    return run((function, {}), (code, shown), rows=rows)


def by_helper(given, rows, kind="mineral", lines="0. {}\n3. w\n4. v"):
    """A helper judges three records, the first one from the given text."""
    prompt = f"{HEAD}\n{lines.format(given)}"
    reply = f"0. {kind}\n3. mineral\n4. mineral"
    return helper(prompt, reply, READ, [[0, kind == "mineral"], [3, True], [4, True]], rows)


# Pairs that share all or most of their words but are different source texts
DIFFERENT = [
    ("C++ language", "C language"),
    ("C language", "C++ language"),
    ("C language", "Objective-C language"),
    ("New York", "NewYork"),
    ("NewYork", "New York"),
    ("C language", "C language (old)"),
    ("v+", "v-"),
]


@pytest.mark.parametrize("kind", ["mineral", "plant"], ids=["agrees", "disagrees"])
@pytest.mark.parametrize(("original", "given"), DIFFERENT)
def test_a_judgement_of_another_text_gives_neither_credit_nor_failure(original, given, kind):
    row = by_function(given, source(original), kind=kind)
    assert (row.state, row.checked, row.uncertain) == (OPEN, 0, 1)
    assert reasons(row) <= UNMATCHED
    row = by_helper(given, source(original), kind)
    assert (row.state, row.matched, row.mismatched, row.uncertain) == (OPEN, 2, 0, 1)
    assert reasons(row) <= UNMATCHED


@pytest.mark.parametrize("given", ["C++ language", "  c++   LANGUAGE ", "C++\tlanguage"])
def test_case_and_spacing_make_no_other_text(given):
    row = by_function(given, source())
    assert (row.state, row.matched) == (PARTIAL, 1)
    row = by_function(given, source(), kind="plant")
    assert (row.state, row.mismatched) == (FAILED, 1)
    if "\t" not in given:
        assert by_helper(given, source()).state is COVERED
        assert by_helper(given, source(), "plant").state is FAILED


def test_an_unrelated_text_is_no_evidence_for_a_record():
    row = by_function("w and v", source())
    assert (row.state, row.checked, reasons(row)) == (OPEN, 0, {CheckReason.TEXT_NOT_MATCHED})


@pytest.mark.parametrize(
    ("change", "state"),
    [("t.strip().lower()", COVERED), ('t.replace("++", "")', OPEN)],
    ids=["preprocessing", "altered"],
)
def test_a_known_record_is_covered_only_when_its_text_was_not_altered(change, state):
    """The loop shows which record was judged. That does not show what was read of it."""
    judge, compare = audit(AGAIN, source(), second)
    row = run(
        (judge[0].replace("again(t))", f"again({change}))"), judge[1]), compare, rows=source()
    )
    assert row.state is state
    assert row.mismatched == 0


# Two records that look alike

PAIRS = {
    "punctuation": ("C++ language", "C language"),
    "symbols": ("v+", "v-"),
    "case": ("US", "us"),
    "equal": ("US", "US"),
}


@pytest.mark.parametrize("name", PAIRS)
def test_records_that_look_alike_never_share_a_check(name):
    """Without numbers, only a text of its own tells a record from the other one."""
    first, other = PAIRS[name]
    rows, told_apart = source(first, other), name in ("punctuation", "symbols")
    row = by_function(first, rows)
    assert (row.state, row.matched) == ((PARTIAL, 1) if told_apart else (OPEN, 0))
    row = by_function(first, rows, position=3)
    assert (row.state, row.checked, row.uncertain) == (OPEN, 0, 1)
    in_order = (
        "same = []\nfor i, kind in zip([0, 3, 4], reply.splitlines()):\n"
        "    same.append((i, kind == marked[i][1]))"
    )
    same = [[0, True], [3, True], [4, True]]
    prompt = f"{HEAD}\n{first}\n{other}\nv"
    row = helper(prompt, "mineral\nmineral\nmineral", in_order, same, rows)
    assert (row.state, row.matched) == ((COVERED, 3) if told_apart else (OPEN, 1))


@pytest.mark.parametrize("name", PAIRS)
def test_records_that_look_alike_count_when_their_identity_is_shown(name):
    first, other = PAIRS[name]
    rows = source(first, other)
    assert run(*audit(AGAIN, rows, second), rows=rows).state is COVERED
    lines = f"0. {{}}\n3. {other}\n4. v"
    assert by_helper(first, rows, lines=lines).state is COVERED
    row = by_helper(first, rows, "plant", lines)
    assert (row.state, row.mismatched, row.matched) == (FAILED, 1, 2)


# Structure around the text


@pytest.mark.parametrize(
    "line",
    [
        "0. {}",
        "0: {}",
        "(0) {}",
        "[0] {}",
        "Record 0: {}",
        "0 - {}",
        "0 | {}",
        "0\t{}",
        "0. | a | {} |",
        "Date: 1 May || Record: 0 || Text: {}",
        '"0": "{}",',
        '{{"id": 0, "text": "{}"}},',
    ],
)
def test_the_structure_around_a_text_is_not_part_of_it(line):
    numbers = "3. w\n4. v"
    row = by_helper("C++ language", source(), lines=f"{line}\n{numbers}")
    assert row.mismatched == 0 and row.matched in (2, 3)
    assert not reasons(row) & {CheckReason.TEXT_NOT_MATCHED}
    row = by_helper("Objective-C++ language", source(), lines=f"{line}\n{numbers}")
    assert (row.state, row.matched) == (OPEN, 2)


@pytest.mark.parametrize("line", ["0. {} is a text", "0. see {}", "0. the {} (old)", "0. pre{}"])
def test_a_text_inside_other_words_is_not_shown_to_be_the_record(line):
    row = by_helper("C++ language", source(), lines=f"{line}\n3. w\n4. v")
    assert (row.state, row.matched, row.mismatched) == (OPEN, 2, 0)


def test_a_label_beside_an_altered_text_leaves_the_record_open():
    """The label was shown for a text that may be another record, so neither outcome is known."""
    row = by_helper("C language (mineral)", source())
    assert (row.state, row.checked) == (OPEN, 0)
    row = by_helper("C++ language (mineral)", source())
    assert row.checked == 0 and CheckReason.LABEL_SHOWN in reasons(row)


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        *(("0. {} (mineral)", True), ("0. {} -> mineral", True), ("0. {} | mineral", True)),
        *(("0. [mineral] {}", True), ("0. {} - mineral", True)),
        *(("0. {} mineral stone", False), ("0. {}-mineral", False), ("0. {}, mineral", False)),
    ],
)
def test_a_label_counts_as_shown_only_when_signs_set_it_apart(line, shown):
    """Otherwise the category may be a word of another, longer text."""
    row = by_helper("C++ language", source(), lines=f"{line}\n3. w\n4. v")
    assert (CheckReason.LABEL_SHOWN in reasons(row)) is shown
    assert (row.matched, row.mismatched, row.unchecked) == (0, 0, 1 if shown else 0)


def test_shared_words_are_named_as_the_reason_for_the_doubt():
    assert reasons(by_helper("C language", source())) == {CheckReason.TEXT_NOT_MATCHED}


def test_a_label_beside_a_similar_text_rules_no_other_check_out():
    """The one line of the prompt is no known record, so its label settles nothing."""
    prompt = f"{HEAD}\n0. C language (mineral)"
    read = "same = []\nsame.append((3, reply == marked[3][1]))"
    row = helper(prompt, "mineral", read, [[3, True]], source())
    assert (row.state, reasons(row)) == (OPEN, {CheckReason.DISCLOSURE_UNCLEAR})


# Question D and the message


def replaced(first, given, kept=False, loaded=None):
    """After the answer, the variable of the texts holds one other text."""
    rows, now = source(first), source(given)
    before = [("saved = list(rows)", {"saved": rows})] if kept else []
    later = [(f"rows = {now}", {"rows": now})]
    return make(rows=rows, before=before, later=later, loaded=loaded)


@pytest.mark.parametrize(("original", "given"), DIFFERENT[:6])
def test_a_similar_text_at_the_end_of_the_turn_is_not_the_source(original, given):
    row = replaced(original, given).row()
    status = row.conditions[Condition.SOURCE_AVAILABLE]
    assert row.state is not FeasibilityState.YES
    assert decide(replaced(original, given).ledger, len).action is Action.ALLOW
    if re.findall(r"\w+", original) == re.findall(r"\w+", given):  # it could still be the source
        assert (row.state, status.reasons) == (
            FeasibilityState.INDETERMINATE,
            (FeasibilityReason.SOURCE_NOT_SHOWN,),
        )


def test_a_source_that_is_gone_keeps_its_known_outcome():
    row = replaced("C++ language", "nothing like it").row()
    assert (row.state, row.reasons) == (FeasibilityState.NO, (FeasibilityReason.SOURCE_GONE,))


def count_words(text):
    return len(text.split())


@pytest.mark.parametrize(("original", "given"), [*DIFFERENT[:4], ("US", "us")])
def test_the_message_names_the_variable_that_holds_the_originals(original, given):
    found = decide(replaced(original, given, kept=True).ledger, count_words)
    assert found.action is Action.HOLD
    assert "same positions in `saved`" in found.message and "`rows`" not in found.message


@pytest.mark.parametrize(
    ("line", "state"),
    [
        ("a | C++ language", FeasibilityState.YES),
        ("Text: C++ language || a", FeasibilityState.YES),
        ("a | C language", FeasibilityState.INDETERMINATE),
        ("a | Objective-C++ language", FeasibilityState.INDETERMINATE),
    ],
)
def test_the_loaded_text_counts_where_the_record_stands_alone(line, state):
    loaded = f"{line}\nb | x\nc | y\nd | w\ne | v"
    case = make(rows=source(), loaded=loaded, later=[("rows = []", {"rows": []})])
    assert case.row().state is state
    found = decide(case.ledger, count_words)
    assert found.action is (Action.HOLD if state is FeasibilityState.YES else Action.ALLOW)
    if found.message:
        assert re.search(r"find them in `context\w*` by these words", found.message)
        assert '0 "C++ language"' in found.message


def test_a_search_by_words_leads_to_the_right_record_only():
    """Both texts are loaded. The words that are shown must not lead to the other record."""
    rows = source("C language", "Objective-C language")
    loaded = "\n".join(f"{who} | {text}" for who, text in rows)
    case = make(rows=rows, loaded=loaded, later=[("rows = []", {"rows": []})])
    found = decide(case.ledger, count_words)
    assert '0 "C language"' not in (found.message or "")
    rows = source("US", "us")
    loaded = "\n".join(f"{who} | {text}" for who, text in rows)
    case = make(rows=rows, loaded=loaded, later=[("rows = []", {"rows": []})])
    assert decide(case.ledger, count_words).action is Action.ALLOW


# Two known records, and one of them is gone

RIVALS = {
    "longer": ("London", "Destination: London"),
    "prose": ("C language", "Note: C language"),
    "case": ("US", "us"),
    "spacing": ("New York", "New  York"),
}
YES, UNKNOWN = FeasibilityState.YES, ConditionStatus.UNKNOWN
LOADED = "b | x\nc | y\n{}\ne | v"


def left(rows, loaded=None, now=(), before=()):
    """After the answer, `rows` holds only `now`. The loaded text stays."""
    return make(rows=rows, loaded=loaded, before=before, later=[(f"rows = {now}", {"rows": now})])


def locator(case):
    """The variable that the message would name for the texts, whatever Question D says."""
    found, answer = case.assess(), Slice(case.prefix, case.deriver)
    parts = case.extraction.rows[0], case.a.rows[0], case.b.rows[0], found.rows[0]
    return Describer(found.turn_state, 0, *parts, answer, HELPER_AUDIT).text_holder("marked")


@pytest.mark.parametrize("place", ["loaded", "variable", "same-position"])
@pytest.mark.parametrize("name", RIVALS)
def test_the_text_of_one_record_is_no_source_for_another(name, place):
    """Only the second of the two records is left. It cannot stand for the first one."""
    rows = source(*RIVALS[name])
    if place == "loaded":
        case = left(rows, LOADED.format(f"d | {rows[3][1]}"))
    else:
        first = [["a", rows[3][1]]] if place == "same-position" else []
        case = left(rows, now=[*first, ["b", "x"], ["c", "y"], rows[3], ["e", "v"]])
    row = case.row()
    status = row.conditions[Condition.SOURCE_AVAILABLE]
    assert (row.state, status.status) == (FeasibilityState.INDETERMINATE, UNKNOWN)
    assert status.reasons == (FeasibilityReason.SOURCE_NOT_SHOWN,)
    assert locator(case) is None
    found = decide(case.ledger, count_words)
    assert (found.action, found.message) == (Action.ALLOW, None)


def test_a_line_of_a_longer_record_is_no_source_for_another():
    """The other record runs over two lines, and its second one holds the words of the first."""
    rows = source("London", "w\nDestination: London")
    case = left(rows, LOADED.format(f"d | {rows[3][1]}"), before=[("d = rows[3]", {"d": rows[3]})])
    assert case.row().conditions[Condition.SOURCE_AVAILABLE].status is UNKNOWN
    assert locator(case) is None


@pytest.mark.parametrize("name", RIVALS)
def test_another_variable_with_both_originals_is_used(name):
    rows = source(*RIVALS[name])
    loaded = LOADED.format(f"d | {rows[3][1]}")
    case = left(rows, loaded, before=[("saved = list(rows)", {"saved": rows})])
    assert (case.row().state, locator(case)) == (YES, ("saved", True))
    found = decide(case.ledger, count_words)
    assert found.action is Action.HOLD
    assert "same positions in `saved`" in found.message


@pytest.mark.parametrize("name", RIVALS)
def test_two_originals_that_both_remain_are_both_available(name):
    """Each has a line of its own. The words shown could still lead to both, so nothing is held."""
    rows = source(*RIVALS[name])
    both = f"a | {rows[0][1]}\nd | {rows[3][1]}"
    case = left(rows, LOADED.format(both))
    assert case.row().state is YES
    assert locator(case)[1] is False
    assert decide(case.ledger, count_words).action is Action.ALLOW
    assert make(rows=rows).row().state is YES  # `rows` still holds both


def test_a_text_of_its_own_counts_beside_the_longer_one_on_the_same_line():
    first, longer = RIVALS["longer"]
    line = f'{{"id": 3, "text": "{longer}"}}, {{"id": 0, "text": "{first}"}}'
    case = left(source(first, longer), LOADED.format(line))
    assert (case.row().state, locator(case)[1]) == (YES, False)


@pytest.mark.parametrize("line", ["Text: {} || a", "a | {}", '0. "{}"', "a |  us"])
def test_signs_case_and_spacing_still_count_without_another_such_record(line):
    case = left(source("US"), LOADED.format(f"{line.format('US')}\nd | w"))
    assert (case.row().state, locator(case)[1]) == (YES, False)
    assert decide(case.ledger, count_words).action is Action.HOLD


def test_a_value_in_other_case_still_counts_without_another_such_record():
    case = left(source("US"), now=source(" us"))
    assert (case.row().state, locator(case)) == (YES, ("rows", True))


def test_space_at_the_ends_of_a_text_is_not_read_from_a_line():
    """The space could as well belong to the line. Only a whole value tells the two apart."""
    rows = source("US", "US ")
    case = left(rows, LOADED.format("d | US "))
    assert (case.row().state, locator(case)) == (FeasibilityState.INDETERMINATE, None)
    assert make(rows=rows).row().state is YES


def test_equal_texts_share_a_copy_but_no_credit():
    """The one copy holds the original of both records. A check still counts for its own only."""
    rows = source("US", "US")
    case = left(rows, LOADED.format("d | US"))
    row = case.row()
    assert (row.state, locator(case)[1]) == (YES, False)
    assert row.conditions[Condition.VERSION_IDENTIFIABLE].status is ConditionStatus.ESTABLISHED
    found = decide(case.ledger, count_words)
    assert found.action is Action.HOLD
    assert '0 "US"' in found.message and '3 "US"' in found.message
    code = "same = []\none = again(rows[0][1])\nsame.append(({0}, one == marked[{0}][1]))"
    for position, expected in [(0, (PARTIAL, 1)), (3, (OPEN, 0))]:
        shown = {"one": "mineral", "same": [[position, True]]}
        row = run((AGAIN, {}), (code.format(position), shown), rows=rows)
        assert (row.state, row.matched) == expected


def test_the_made_up_texts_fall_back_as_described():
    for texts in [*DIFFERENT, *PAIRS.values(), *RIVALS.values()]:
        assert {category(text) for text in texts} == {"mineral"}
    assert POLICY.sample_size_cap >= 3
