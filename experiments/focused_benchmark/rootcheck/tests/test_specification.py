"""Reading categories and their documented roles from the task (P0 §4 condition 6)."""

import pytest
from made_up_trace import MadeUpTrace, build

from experiments.focused_benchmark.rootcheck.specification import (
    Role,
    RoleReason,
    read_specification,
)

OTHERS = {"red", "blue"}


def read(*texts):
    trace = MadeUpTrace({"args": list(texts), "kwargs": {}})
    trace.block("x = 1", x=1)
    trace.end_turn()
    return read_specification(build(trace.rows))


def role(*texts):
    return read(*texts).role("green", OTHERS)


@pytest.mark.parametrize(
    "text",
    [
        "Each item has one of three labels: red, blue, green.",
        "Each item has one of three labels: red, blue, and green. Count them.",
        "Each item has one of three labels: red, blue or green",
        "Each item has one of three labels: 'red', 'blue', 'green'.",
        'Classify each item as "red", "blue" or "green".',
        "Classify the item (see below) into a category (as judged by you): red; blue; green",
        "The class is one of: red | blue | green",
        "Categories:\n- red\n- blue\n- green\n\nCount them.",
        "Categories:\n\n1. **red**: warm\n2. **blue**: cold\n3. **green**: calm\n   and fresh",
        "Categories:\n* red - warm\n* blue - cold\n* green - calm",
        "Labels: red (warm, bright), blue (cold), green (calm, fresh).",
        "Labels: red: warm; blue: cold; green: calm",
        "Labels: 'red': warm, 'blue': cold, 'green': calm.",
    ],
)
def test_listed_category_without_a_special_role_is_ordinary(text):
    found, reason = role(text)
    assert found is Role.ORDINARY
    assert reason in (RoleReason.LISTED_AS_A_PEER, RoleReason.DEFINED_LIKE_THE_OTHERS)


def test_names_and_notes_are_taken_from_the_text():
    (found,) = read("Labels: red wine (warm, bright), tea (cold), milk (calm).").lists
    assert found.closed and [(item.name, item.note) for item in found.items] == [
        ("red wine", "(warm, bright)"),
        ("tea", "(cold)"),
        ("milk", "(calm)"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Bring these: red, blue, green.",  # nothing says that they are categories
        "Red or blue or green, as you like.",
        "Each item has a label that you choose.",
        "Labels: red.",
    ],
)
def test_text_without_a_category_list_settles_nothing(text):
    assert role(text) == (Role.UNCLEAR, RoleReason.NO_CATEGORY_LIST)


LIST = "Labels: red, blue, green."


@pytest.mark.parametrize(
    "note",
    [
        "Use green for anything else.",
        "Use 'green' if the item doesn't fit any other label.",
        "Use green only if it does not belong to any of the above.",
        "Choose green when none of the labels apply.",
        "If you cannot decide, answer green.",
        "If the label is unclear, then use green.",
        "green: catch-all category",
        "Green = everything else",
        "All other items are green.",
        "Everything else should be labelled green.",
        "green is a placeholder.",
    ],
)
def test_documented_exclusion(note):
    assert role(f"{LIST} {note}") == (Role.EXCLUDED, RoleReason.DOCUMENTED_EXCLUSION)
    assert role(LIST, note) == (Role.EXCLUDED, RoleReason.DOCUMENTED_EXCLUSION)


@pytest.mark.parametrize(
    "note",
    [
        "Use green for grass and anything else edible.",
        "green: neither red nor blue",
        "green: not a warm one",
        "Never use green for anything else.",
        "The label green may be a default.",
        "What remains, or anything else, may be green too.",
        "Some 'green' items are ambiguous.",
        "The last one is a catch-all.",
        "It is chosen when nothing else fits.",
    ],
)
def test_wording_alone_raises_doubt_but_never_decides(note):
    found, reason = role(f"{LIST} {note}")
    assert found is Role.UNCLEAR and reason is not None


@pytest.mark.parametrize(
    "text",
    [
        "There are labels here: red, blue, green.",  # a list, but no statement that it is the set
        "Labels such as these: red, blue, green.",
        "Example labels: red, blue, green.",
        "Each item has one of 5 labels: red, blue, green.",
        "Labels: red, blue, green...",
        "Labels: red, blue, green. Further labels may follow.",
        "Labels: red, blue, green. This is not a complete list.",
    ],
)
def test_no_residual_wording_is_no_evidence_of_a_substantive_role(text):
    assert role(text) == (Role.UNCLEAR, RoleReason.LIST_NOT_COMPLETE)


def test_statement_that_closes_the_list_raises_no_doubt():
    assert role(f"{LIST} There are no other labels.")[0] is Role.ORDINARY


def test_lists_that_differ_leave_the_membership_open():
    second = "The labels are: red, blue, green, pink."
    assert role(LIST, second) == (Role.UNCLEAR, RoleReason.LISTS_DISAGREE)


def test_clear_statement_comes_before_wording_that_is_only_near():
    near = "The label green may be a default."
    assert role(LIST, near) == (Role.UNCLEAR, RoleReason.SUSPECT_WORDING)
    clear = "green is a regular label."
    assert role(LIST, near, clear) == (Role.ORDINARY, RoleReason.STATED_AS_ORDINARY)
    residual = "Use green for anything else."
    assert role(LIST, near, residual) == (Role.EXCLUDED, RoleReason.DOCUMENTED_EXCLUSION)
    assert role(LIST, clear, residual) == (Role.UNCLEAR, RoleReason.CONTRADICTORY_ROLE)


@pytest.mark.parametrize(
    "note",
    [
        "green is not a real label.",
        "green is a real label for everything else.",
        "green is an ordinary label, but not always.",
    ],
)
def test_qualified_statement_does_not_establish_the_role(note):
    assert role(LIST, note)[0] is Role.UNCLEAR


def test_a_word_in_other_text_is_not_a_statement_about_the_category():
    data = "Who painted the green house near the empty lake?"
    assert role(LIST, data) == (Role.ORDINARY, RoleReason.LISTED_AS_A_PEER)


def test_text_from_the_root_is_never_read():
    trace = MadeUpTrace({"args": ["Count the items."], "kwargs": {}})
    trace.block(f"prompt = {LIST!r}", prompt=LIST)
    trace.end_turn(response=LIST)
    found = read_specification(build(trace.rows))
    assert found.lists == () and found.texts == ("Count the items.",)
    assert found.evidence_ids == (trace.root,)
