"""Which record a helper reply answers when it names one (P0 §5.1, §5.3, v3.3 §6.3)."""

import json
from itertools import permutations

import pytest
from test_reassess import Held
from test_record_identity import BY_NUMBER, helper
from test_verification import HEAD, PROMPT, ROWS, reasons

from experiments.focused_benchmark.rootcheck.independence import Entry, entry_of
from experiments.focused_benchmark.rootcheck.models import CoverageState, SampleCompletion
from experiments.focused_benchmark.rootcheck.provenance import Reply, ReplyPart
from experiments.focused_benchmark.rootcheck.verification import CheckReason

FAILED, COVERED = CoverageState.FAILED, CoverageState.COVERED
OPEN, PARTIAL = CoverageState.INDETERMINATE, CoverageState.PARTIAL
MAPPING = {CheckReason.ITEM_MAPPING_UNRESOLVED}
KINDS = [("mineral", True), ("plant", False)]

# How the root's own code reads the category out of a reply about one record
WHOLE = "same = []\nsame.append(({0}, reply == marked[{0}][1]))"
AFTER = 'same = []\nsame.append(({0}, reply.split(": ")[-1] == marked[{0}][1]))'
FIELD = (
    "import json\ngot = json.loads(reply)\nsame = []\n"
    'same.append(({0}, got["label"] == marked[{0}][1]))'
)
KEY = (
    "import json\ngot = json.loads(reply)\nsame = []\nfor key in got:\n"
    "    same.append(({0}, got[key] == marked[{0}][1]))"
)


def single(reply, read=AFTER, kind="mineral", line="0. z", position=0, head=HEAD):
    prompt = f"{head}\n{line}"
    same = [[position, kind == "mineral"]]
    return helper(prompt, reply, read.format(position), same, ROWS)


def outcome(row):
    return row.state, row.matched, row.mismatched


@pytest.mark.parametrize(("kind", "agrees"), KINDS)
@pytest.mark.parametrize(
    ("reply", "read"),
    [
        ("0: {}", AFTER),
        ("Record 0: {}", AFTER),
        ("{}", WHOLE),
        ("label: {}", AFTER),
        ('{{"id": 0, "label": "{}"}}', FIELD),
        ('{{"label": "{}", "id": 0}}', FIELD),
        ('{{"label": "{}"}}', FIELD),
        ('{{"0": "{}"}}', KEY),
    ],
)
def test_a_reply_that_names_the_record_or_none_is_credited(reply, read, kind, agrees):
    """One record was asked for. A reply without a number can only answer that one."""
    row = single(reply.format(kind), read, kind)
    assert outcome(row) == ((PARTIAL, 1, 0) if agrees else (FAILED, 0, 1))


@pytest.mark.parametrize(("kind", "agrees"), KINDS)
@pytest.mark.parametrize(
    ("reply", "read"),
    [
        ("5: {}", AFTER),
        ("Record 3: {}", AFTER),
        ('{{"id": 5, "label": "{}"}}', FIELD),
        ('{{"label": "{}", "position": 3}}', FIELD),
        ('{{"5": "{}"}}', KEY),
        ('{{"id": 0, "record": 5, "label": "{}"}}', FIELD),
    ],
)
def test_a_reply_that_names_another_record_shows_neither_outcome(reply, read, kind, agrees):
    row = single(reply.format(kind), read, kind)
    assert outcome(row) == (OPEN, 0, 0)
    assert reasons(row) == MAPPING
    assert row.uncertain == 1


def test_a_prompt_without_a_number_leaves_an_ordinary_reply_supported():
    assert outcome(single("mineral", WHOLE, line="z")) == (PARTIAL, 1, 0)
    assert outcome(single("1: mineral", line="z")) == (PARTIAL, 1, 0)


def test_a_number_on_another_line_of_the_prompt_is_the_number_of_the_only_record():
    head = f"{HEAD}\nText 3:"
    assert outcome(single("3: mineral", line="w", position=3, head=head)) == (PARTIAL, 1, 0)
    assert outcome(single("5: mineral", line="w", position=3, head=head)) == (OPEN, 0, 0)


@pytest.mark.parametrize("number", ["0.95", "95", "3"])
def test_a_further_number_never_moves_a_result_to_another_record(number):
    """A confidence value is not told from an identifier by its name. Doubt stays doubt."""
    expected = PARTIAL if number == "0.95" else OPEN
    reply = f'{{"id": 0, "label": "mineral", "confidence": {number}}}'
    assert single(reply, FIELD).state is expected
    unnumbered = f'{{"label": "mineral", "confidence": {number}}}'
    assert single(unnumbered, FIELD).state is expected
    row = single(unnumbered.replace("mineral", "plant"), FIELD, "plant")
    assert row.state is (FAILED if number == "0.95" else OPEN)


@pytest.mark.parametrize("number", [5, 0])
def test_a_date_beside_the_text_is_not_the_number_of_the_record(number):
    """Nothing tells which number of the line is the record's, so a reply cannot settle it."""
    for line in ("Date: May 5 || Text: z || part 0", "Item 0 of 5: z"):
        assert outcome(single(f"{number}: mineral", line=line)) == (OPEN, 0, 0)
        assert outcome(single("mineral", WHOLE, line=line)) == (PARTIAL, 1, 0)
    row = single(f"{number}: mineral", line="0. May 5 | z")
    assert outcome(row) == ((PARTIAL, 1, 0) if number == 0 else (OPEN, 0, 0))


def test_numbers_of_the_criteria_do_not_name_the_record():
    head = f"{HEAD}\n1. plant\n2. animal\n3. mineral\nText 7:"
    assert outcome(single("mineral", WHOLE, head=head, line="z")) == (PARTIAL, 1, 0)
    assert outcome(single("3: mineral", head=head, line="z")) == (OPEN, 0, 0)


@pytest.mark.parametrize(("kind", "agrees"), KINDS)
def test_one_of_several_answers_is_not_given_to_the_only_known_record(kind, agrees):
    """The prompt has a line that is no known text. The first answer may well be about that."""
    read = 'same = []\nsame.append((3, reply.split("\\n")[0] == marked[3][1]))'
    prompt = f"{HEAD}\nsomething else\nw"
    row = helper(prompt, f"{kind}\nanimal", read, [[3, agrees]], ROWS)
    assert outcome(row) == (OPEN, 0, 0)
    assert reasons(row) == MAPPING
    row = helper(prompt, f"{kind}\nThat is all.", read, [[3, agrees]], ROWS)
    assert outcome(row) == ((PARTIAL, 1, 0) if agrees else (FAILED, 0, 1))


def test_a_letter_can_number_a_record_too():
    read = AFTER.replace(": ", ") ")
    assert outcome(single("a) mineral", read, line="a) z")) == (PARTIAL, 1, 0)
    assert outcome(single("b) mineral", read, line="a) z")) == (OPEN, 0, 0)


# Several records

EVERY = [[0, True], [3, True], [4, True]]
ITEMS = (
    "import json\nsame = []\nfor item in json.loads(reply):\n"
    '    same.append((item["id"], item["label"] == marked[item["id"]][1]))'
)
IN_ORDER = (
    "import json\nsame = []\nfor i, item in zip([0, 3, 4], json.loads(reply)):\n"
    '    same.append((i, item["label"] == marked[i][1]))'
)


def items(*found, **more):
    return json.dumps([{"id": i, "label": kind, **more} for i, kind in found])


GOOD = ((0, "mineral"), (3, "mineral"), (4, "mineral"))


def test_items_with_their_own_numbers_count_in_any_order():
    assert outcome(helper(PROMPT, items(*GOOD), ITEMS, EVERY, ROWS)) == (COVERED, 3, 0)
    turned = helper(PROMPT, items(*GOOD[::-1]), ITEMS, EVERY[::-1], ROWS)
    assert outcome(turned) == (COVERED, 3, 0)
    text = "4. mineral\n0. mineral\n3. plant"
    same = [[4, True], [0, True], [3, False]]
    row = helper(PROMPT, text, BY_NUMBER.format("int(part[0])"), same, ROWS)
    assert outcome(row) == (FAILED, 2, 1)


def test_items_without_numbers_count_in_the_order_of_the_prompt():
    reply = json.dumps([{"label": kind} for _, kind in GOOD])
    assert outcome(helper(PROMPT, reply, IN_ORDER, EVERY, ROWS)) == (COVERED, 3, 0)


@pytest.mark.parametrize(("kind", "agrees"), KINDS)
@pytest.mark.parametrize("wrong", [5, 3, 1], ids=["unknown", "swapped", "not-asked"])
def test_one_wrong_number_leaves_only_its_own_record_open(wrong, kind, agrees):
    """The code takes the item as the first record, but the reply names another one."""
    reply = items((wrong, kind), *GOOD[1:])
    same = [[0, agrees], [3, True], [4, True]]
    row = helper(PROMPT, reply, IN_ORDER, same, ROWS)
    assert outcome(row) == (OPEN, 2, 0)
    assert reasons(row) == MAPPING


def test_a_wrong_number_does_not_hide_an_established_mismatch():
    reply = items((5, "mineral"), (3, "plant"), (4, "mineral"))
    row = helper(PROMPT, reply, IN_ORDER, [[0, True], [3, False], [4, True]], ROWS)
    assert outcome(row) == (FAILED, 1, 1)


FOUND = (
    "import re\nsame = []\n"
    'for i, kind in zip([0, 3, 4], re.findall("[a-z]+", reply)):\n'
    "    same.append((i, kind == marked[i][1]))"
)


def test_numbers_that_the_code_dropped_still_contradict_the_order():
    """The answers are read without their numbers. The reply gave them in another order."""
    row = helper(PROMPT, "0. mineral\n3. mineral\n4. plant", FOUND, [*EVERY[:2], [4, False]], ROWS)
    assert outcome(row) == (FAILED, 2, 1)
    row = helper(PROMPT, "4. plant\n3. mineral\n0. mineral", FOUND, [[0, False], *EVERY[1:]], ROWS)
    assert outcome(row) == (OPEN, 0, 0)
    assert reasons(row) == MAPPING


@pytest.mark.parametrize(
    ("number", "expected"),
    [(0.95, (COVERED, 3, 0)), (0.3, (COVERED, 3, 0)), (95, (OPEN, 0, 0)), (3, (OPEN, 1, 0))],
)
def test_a_confidence_value_is_never_taken_as_a_record(number, expected):
    """`0.95` holds the digit of record 0, and a whole number could be an identifier."""
    reply = json.dumps([{"label": kind, "confidence": number} for _, kind in GOOD])
    row = helper(PROMPT, reply, IN_ORDER, EVERY, ROWS)
    assert row.mismatched == 0
    assert outcome(row) == expected
    turned = IN_ORDER.replace("[0, 3, 4]", "[4, 3, 0]")
    reply = json.dumps(
        [{"label": k, "confidence": number} for k in ("mineral", "mineral", "plant")]
    )
    row = helper(PROMPT, reply, turned, [[4, True], [3, True], [0, False]], ROWS)
    assert row.mismatched == 0  # the last item answers record 4, and the code used it for 0


def test_a_number_that_is_a_date_of_another_line_names_no_record():
    """The reply names 5, which no line has as its number. One line only mentions it."""
    prompt = f"{HEAD}\n0. May 5 | z\n3. w\n4. v"
    reply = items((5, "plant"), *GOOD[1:])
    row = helper(prompt, reply, IN_ORDER, [[0, False], [3, True], [4, True]], ROWS)
    assert outcome(row) == (OPEN, 2, 0)


@pytest.mark.parametrize("kinds", [("type 1", "type 2", "type 3"), ("1", "2", "3")])
def test_digits_in_the_names_of_the_categories_are_no_identifiers(kinds):
    """The classes are named with digits, and the reply lists them in order."""
    listed = [Entry(n, f" {t} ", (), (), frozenset(), frozenset({t})) for n, t in enumerate("abc")]
    reply = Reply("a\nb\nc", frozenset(), "\n".join(kinds[::-1]), ())
    for order, kind in enumerate(kinds[::-1]):
        part = ReplyPart(reply, None, order, 3, kind)
        assert entry_of(part, kind, listed, kinds) is listed[order]
        named = ReplyPart(reply, None, order, 3, f"9: {kind}")
        assert entry_of(named, kind, listed, kinds) is None


# Numbers that contradict each other, in every order of the fields

ORDERS = list(permutations(("confidence", "label", "id")))


def fields(order, kind="mineral", number=5, confidence=0):
    found = {"confidence": confidence, "label": kind, "id": number}
    return {name: found[name] for name in order}


def batch(first, others=GOOD[1:]):
    """The first item as given. The others name their own records."""
    return json.dumps([first, *({"id": i, "label": kind} for i, kind in others)])


@pytest.mark.parametrize(("kind", "agrees"), KINDS)
@pytest.mark.parametrize("order", ORDERS, ids="-".join)
def test_the_order_of_the_fields_never_settles_a_conflict(order, kind, agrees):
    """One number is the record's and the other one is not. Nothing tells which one counts."""
    first = fields(order, kind)
    row = helper(PROMPT, batch(first), IN_ORDER, [[0, agrees], *EVERY[1:]], ROWS)
    assert (outcome(row), row.uncertain, reasons(row)) == ((OPEN, 2, 0), 1, MAPPING)
    row = single(json.dumps(first), FIELD, kind)
    assert (outcome(row), row.uncertain, reasons(row)) == ((OPEN, 0, 0), 1, MAPPING)


@pytest.mark.parametrize("order", ORDERS, ids="-".join)
@pytest.mark.parametrize(("confidence", "settled"), [(0.95, True), (1.0, True), (95, False)])
def test_a_right_number_counts_unless_a_whole_number_contradicts_it(confidence, settled, order):
    """A decimal numbers no record here. A whole number could, wherever it stands."""
    first = fields(order, number=0, confidence=confidence)
    row = helper(PROMPT, batch(first), IN_ORDER, EVERY, ROWS)
    assert outcome(row) == ((COVERED, 3, 0) if settled else (OPEN, 2, 0))
    assert outcome(single(json.dumps(first), FIELD)) == (
        (PARTIAL, 1, 0) if settled else (OPEN, 0, 0)
    )


def test_a_conflict_hides_no_established_mismatch():
    reply = batch(fields(ORDERS[0]), ((3, "plant"), (4, "mineral")))
    row = helper(PROMPT, reply, IN_ORDER, [[0, True], [3, False], [4, True]], ROWS)
    assert (outcome(row), row.uncertain) == ((FAILED, 1, 1), 1)


@pytest.mark.parametrize("name", ["c", "z"])
def test_a_field_with_a_short_name_counts_alike_in_every_place(name):
    """A single letter could number a record too. Its place in the item must not matter."""
    found = {"id": 0, "label": "mineral", name: 0.95}
    replies = [batch({key: found[key] for key in order}) for order in permutations(found)]
    assert len({outcome(helper(PROMPT, r, IN_ORDER, EVERY, ROWS)) for r in replies}) == 1


# After a hold


@pytest.mark.parametrize("first", [{"id": 5, "label": "mineral"}, *map(fields, ORDERS)], ids=str)
def test_an_uncertain_mapping_after_a_hold_completes_nothing(first):
    prompt, reply = PROMPT, batch(first)
    ask = f"prompt = {prompt!r}\nreply = llm_query(prompt)"
    blocks = [
        (ask, {"prompt": prompt, "reply": reply}, [(prompt, reply)]),
        (IN_ORDER, {"same": EVERY}),
    ]
    found = Held(blocks).risk()
    assert (found.coverage.state, found.completion) == (OPEN, SampleCompletion.UNKNOWN)
    assert (set(found.matched), found.mismatched, found.unresolved) == ({3, 4}, (), (0,))
