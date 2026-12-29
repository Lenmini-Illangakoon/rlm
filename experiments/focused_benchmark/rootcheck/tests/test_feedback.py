"""The feedback message on made-up concerns and traces (P0 §7, v3.3 §7.1)."""

import json
import re
from dataclasses import replace

import pytest
from made_up_trace import POLICY, build
from test_feasibility import make, renamed
from test_risks import CLASSIFY, GROUP, TAG, category
from test_verification import ROWS

from experiments.focused_benchmark.rootcheck.decide import CLOSING, FitReason, decide
from experiments.focused_benchmark.rootcheck.exposure import UNIT
from experiments.focused_benchmark.rootcheck.feedback import (
    Concern,
    FeedbackGap,
    RequestedRecord,
    excerpts,
    reveals,
    write_message,
)
from experiments.focused_benchmark.rootcheck.ledger import build_ledger
from experiments.focused_benchmark.rootcheck.models import Action, ReasonCode, Share
from experiments.focused_benchmark.rootcheck.tokens import load_counter

# Names that belong to RootCheck and mean nothing to the root.
INTERNAL = re.compile(
    r"question [a-d]\b|unchecked|indeterminate|not_evaluated|partial|inconclusive|prefix"
    r"|exposure|attribut|proposal|candidate|provenance|reason code|coverage|rootcheck|CP5"
    r"|scope|ledger|feasib|threshold|simulated|policy|\bhold\b|\bheld\b",
    re.IGNORECASE,
)


@pytest.fixture(scope="module")
def count():
    return load_counter(POLICY.tokenizer)


@pytest.fixture(scope="module")
def plain(count):
    return decide(make().ledger, count)


def concern(records=3, **changes):
    """A made-up concern that asks for some records."""
    asked = tuple(RequestedRecord(i * 7, f"made up words number {i}") for i in range(records))
    return replace(
        Concern(
            function="tag",
            replaced=False,
            labels="marked",
            label_place="marked[i][1]",
            fallback=Share(4, 9, "labels"),
            exposure=Share(2, 5, UNIT),
            members="kept",
            texts="rows",
            same_positions=True,
            records=asked,
        ),
        **changes,
    )


def message(*concerns):
    return write_message(concerns, "llm_query", CLOSING)


# Content


def test_every_required_part_is_present(plain):
    text = plain.message
    (row,) = plain.selected
    assert plain.action is Action.HOLD
    assert (
        "3 of the 5 labels stored as `marked[i][1]` came from the catch-all branch of `tag`" in text
    )
    assert "3 of the 4 distinct members of `kept`" in text
    assert (row.record.fallback_share.numerator, row.record.exposure.numerator) == (3, 3)
    assert "no independent check" in text
    assert "zero-based positions in `marked`" in text
    assert "same positions in `rows`" in text
    assert "report disagreements" in text and "every category that the task allows" in text


def test_the_planned_sample_is_reused_in_its_own_order(plain):
    (row,) = plain.selected
    asked = re.search(r"from the text\): (.*?)\. Full texts", plain.message)[1]
    found = [part.split(" ", 1) for part in asked.split("; ")]
    assert tuple(int(position) for position, _ in found) == row.feasibility.sample.positions
    assert {int(p): json.loads(text) for p, text in found} == {
        p: ROWS[p][1] for p in row.feasibility.sample.positions
    }


def test_no_stored_label_and_no_category_is_shown(plain):
    names = {category(text) for _, text in ROWS}
    assert len(names) == 3
    assert not any(name in plain.message.casefold() for name in names)


@pytest.mark.parametrize("size", [1, 2, 3])
def test_plain_words_and_no_claim_of_an_error(size):
    text = message(*[concern()] * size)
    assert INTERNAL.search(text) is None
    assert "does not mean that a label or the answer is wrong" in text
    assert not re.search(r"\b(incorrect|mistake|error|fix|should be|correct answer)\b", text)
    assert text.count("wrong") == 1
    assert "Do not redo the entire task" in text
    assert "How you respond is your decision." in text
    assert "will change" not in text and "would change" not in text


def test_the_judgement_comes_before_the_comparison(plain):
    text = plain.message
    judge, hidden = text.index("an independent judgement"), text.index("Do not give it the stored")
    assert judge < hidden < text.index("Only then compare each new label") < text.index(CLOSING)


@pytest.mark.parametrize("size", [1, 2, 3])
def test_the_closing_sentence_is_exact_last_and_single(size):
    text = message(*[concern()] * size)
    assert CLOSING == 'When you are done, set answer["ready"] = True again to resubmit.'
    assert text.endswith(CLOSING) and text.count(CLOSING) == 1
    assert text.count(CLOSING[:20]) == 1


def test_each_concern_has_one_point_and_the_request_is_not_repeated():
    text = message(concern(), concern(labels="other"), concern(labels="third"))
    assert re.findall(r"^(\d)\. ", text, re.MULTILINE) == ["1", "2", "3"]
    assert text.count("How to check.") == 1


def test_a_message_needs_a_concern_and_a_known_unit():
    with pytest.raises(ValueError, match="at least one"):
        message()
    with pytest.raises(ValueError, match="unit"):
        message(concern(exposure=Share(1, 2, "another unit")))


def test_a_concern_without_safe_names_is_still_described():
    text = message(concern(function=None, members=None, same_positions=False))
    assert "catch-all branch of your classifying function" in text
    assert "members of the list your filter kept" in text
    assert "Full texts: find them in `rows` by these words." in text


def test_the_same_evidence_gives_the_same_message(plain, count):
    assert decide(make().ledger, count).message == plain.message


def test_renamed_code_gives_the_same_message_in_the_new_names(plain, count):
    other = decide(make(name=renamed).ledger, count)
    assert other.action is Action.HOLD
    assert "`store`" in other.message and "`marked`" not in other.message
    assert other.message == renamed(plain.message)


# Labels are never shown


@pytest.mark.parametrize(
    ("name", "label", "expected"),
    [
        ("minerals_kept", "mineral", True),
        ("kept_mineral", "Mineral", True),
        ("human_being_ids", "human being", True),
        ("marked", "mineral", False),
        ("answers", "a", False),
        ("a_list", "a", True),
        ("marked", "", False),
    ],
)
def test_names_that_contain_a_label_are_recognised(name, label, expected):
    assert reveals(name, label) is expected


REVEALING = [
    *("mineral", "minerals", "mineral_records", "my_mineral", "myMineral", "myMinerals"),
    *("MyMineral", "mineralRecords", "XMLMineralRecords", "MINERAL_LIST", "top2Minerals"),
    *("marked[i]['mineralKind']", "marked[i]['myMineral']"),
]


@pytest.mark.parametrize("name", REVEALING)
def test_a_label_is_recognised_as_a_part_of_any_kind_of_name(name):
    assert reveals(name, "mineral") and reveals(name, "Mineral")


@pytest.mark.parametrize(
    ("name", "label"),
    [
        *(("human_being_ids", "human being"), ("humanBeingIds", "human being")),
        *(("HumanBeings", "human_being"), ("allHumanBeing", "humanBeing")),
        *(("myGas", "gas"), ("GASList", "gas"), ("type2Rows", "type 2")),
    ],
)
def test_labels_of_several_words_and_short_labels_are_recognised(name, label):
    assert reveals(name, label)


@pytest.mark.parametrize(
    ("name", "label"),
    [
        *(("demineralised", "mineral"), ("minerva", "mineral"), ("minedRally", "mineral")),
        *(("marked", "mineral"), ("gasketList", "gas")),
        *(("megaStore", "gas"), ("humanRecords", "human being"), ("implantRows", "plant")),
        *(("answers", "a"), ("dataRows", "at")),
    ],
)
def test_similar_letters_in_other_names_are_no_label(name, label):
    assert not reveals(name, label)


def test_words_of_a_text_leave_the_stored_label_out():
    text = "a mineral is what I found here today"
    assert next(excerpts(text, ["mineral"], 3)) == "is what I"
    assert next(excerpts(text, ["plant"], 3)) == "a mineral is"
    assert next(excerpts("mineral", ["mineral"], 3), None) is None
    assert next(excerpts("one  two", [], 5)) == "one two"


def test_a_text_that_only_repeats_the_label_prevents_the_message(count):
    rows = [["a", "mineral"], *ROWS[1:]]
    found = decide(make(rows=rows).ledger, count)
    assert (found.action, found.reasons) == (Action.ALLOW, (ReasonCode.NO_CONFIRMED_FIT,))
    (attempt,) = found.selection.attempts
    assert attempt.reasons == (FitReason.FEEDBACK_INCOMPLETE,)
    assert attempt.feedback_gaps == (FeedbackGap.RECORD_NOT_DESCRIBED,)
    assert (attempt.message, attempt.tokens, found.message) == (None, None, None)


def rename(old, new):
    return lambda text: re.sub(rf"\b{old}\b", new, text)


def test_a_label_in_the_name_of_the_label_list_prevents_the_message(count):
    found = decide(make(name=rename("marked", "minerals")).ledger, count)
    assert found.selection.attempts[-1].feedback_gaps == (FeedbackGap.LABELS_NOT_NAMED,)
    assert found.reasons == (ReasonCode.NO_CONFIRMED_FIT,)


@pytest.mark.parametrize("new", ["mineral_part", "myMineral", "MyMinerals"])
@pytest.mark.parametrize("name", ["kept", "tag"])
def test_other_names_that_contain_a_label_are_left_out(count, name, new):
    found = decide(make(name=rename(name, new)).ledger, count)
    assert found.action is Action.HOLD
    assert "mineral" not in found.message.casefold()


@pytest.mark.parametrize(("name", "gap"), [("marked", "LABELS"), ("rows", "TEXTS")])
def test_a_needed_name_in_mixed_case_that_shows_a_label_prevents_the_message(count, name, gap):
    found = decide(make(name=rename(name, "myMinerals")).ledger, count)
    assert found.reasons == (ReasonCode.NO_CONFIRMED_FIT,)
    assert found.selection.attempts[-1].feedback_gaps == (FeedbackGap(f"{gap}_NOT_NAMED"),)


def test_a_safe_variable_is_named_in_place_of_one_that_shows_a_label(count):
    copies = [("plainCopy = list(myMinerals)", {"plainCopy": ROWS})]
    found = decide(make(name=rename("rows", "myMinerals"), before=copies).ledger, count)
    assert found.action is Action.HOLD
    assert "same positions in `plainCopy`" in found.message
    assert "mineral" not in found.message.casefold()


# Where the texts are


def without_rows(texts, loaded):
    """The list of rows is emptied after the answer, so only the loaded text keeps the records."""
    rows = [[who, text] for (who, _), text in zip(ROWS, texts, strict=True)]
    return make(rows=rows, loaded=loaded, later=[("rows = []", {"rows": []})]).ledger


def test_texts_in_the_loaded_context_are_found_by_their_words(count):
    """Texts that begin alike are shown by words that tell them apart."""
    texts = [f"one two three four five {text}" for _, text in ROWS]
    found = decide(without_rows(texts, "\n".join(texts)), count)
    assert found.action is Action.HOLD
    assert re.search(r"find them in `context\w*` by these words\.", found.message)
    (row,) = found.selected
    for position in row.feasibility.sample.positions:
        words = texts[position].removeprefix("one ")
        assert f"{position} {json.dumps(words)}" in found.message


def test_a_list_without_the_labels_is_preferred_for_the_texts(count):
    """The labelled list also holds the texts, but another variable has them alone."""
    code = CLASSIFY.replace("(who, tag(q))", "(who, tag(q), q)")
    group = GROUP.replace("who, kind in", "who, kind, q in")

    def change(text):
        return text.replace(CLASSIFY, code).replace(GROUP, group)

    marked = [[who, category(text), text] for who, text in ROWS]
    trace = make().trace
    rows = trace.rows
    for row in rows:
        event = row["event"]
        if "code" in event:
            event["code"] = change(event["code"])
        if "marked" in event.get("locals", {}):
            event["locals"]["marked"] = marked
    assert "same positions in `rows`" in decide(build(rows), count).message
    for row in rows:
        if "marked" in row["event"].get("locals", {}) and "pairs" in row["event"]["locals"]:
            row["event"]["locals"]["rows"] = []
        if "code" in row["event"] and "pairs = []" in row["event"]["code"]:
            row["event"]["code"] = "rows = []\n" + row["event"]["code"]
    assert "same positions in `marked`" in decide(build(rows), count).message


# Size


def test_the_limit_itself_passes_and_one_token_more_fails(count, plain):
    size = plain.selection.plan.tokens
    assert size == count(plain.message)
    for limit, action in ((size, Action.HOLD), (size - 1, Action.ALLOW)):
        policy = replace(POLICY, message_limit_tokens=limit)
        found = decide(build_ledger(make().trace.rows, policy), count)
        assert found.action is action
    (attempt,) = found.selection.attempts
    assert found.reasons == (ReasonCode.MESSAGE_TOO_LONG,)
    assert str(found.reasons[0]) == "message_too_long"
    assert attempt.reasons == (FitReason.MESSAGE_TOO_LONG,)
    assert attempt.message == plain.message  # counted whole, never cut
    assert found.message is None


# The representative example. Its choices were fixed before its tokens were counted for the
# first time, and they may not be changed to make a message fit.
NOTES = (
    "The river path floods after heavy rain near the mill",
    "Our baker starts work before the first bus arrives",
    "Three lanterns were missing from the garden shed today",
    "She repaired the old radio with borrowed kitchen tools",
    "Nobody expected the choir to sing without a piano",
    "The library keeps its oldest maps behind frosted glass",
    "A grey cat sleeps under the station clock daily",
    "Fresh paint made the narrow hallway look much wider",
    "The ferry leaves late whenever the captain drinks tea",
    "Every autumn the school collects chestnuts for the horses",
)
REPRESENTATIVE = Concern(
    function="classify_note",
    replaced=False,
    labels="labelled_notes",
    label_place="labelled_notes[i][1]",
    fallback=Share(42, 120, "labels"),
    exposure=Share(9, 31, UNIT),
    members="active_writers",
    texts="note_texts",
    same_positions=True,
    records=tuple(
        RequestedRecord(position, " ".join(note.split()[:5]))
        for position, note in zip((71, 8, 103, 26, 55, 90, 14, 117, 39, 62), NOTES, strict=True)
    ),
)


def test_the_representative_message_fits(count):
    """A built example that no decision run made. It promises nothing about other messages."""
    assert len(REPRESENTATIVE.records) == POLICY.sample_size_cap == 10
    assert all(len(record.excerpt.split()) == 5 for record in REPRESENTATIVE.records)
    text = message(REPRESENTATIVE)
    assert all(f'{r.position} "{r.excerpt}"' in text for r in REPRESENTATIVE.records)
    assert count(text) == 474 <= POLICY.message_limit_tokens


def test_synthetic_capacity_is_apart_from_the_policy(count):
    """How many artificial records one message can hold, for these made-up names and words.

    The counts above the cap of ten are not valid plans: no real plan can ask for them.
    """

    def size(concerns, records):
        return count(message(*[concern(records)] * concerns))

    limit = POLICY.message_limit_tokens
    fits = {k: [n for n in range(1, 60) if size(k, n) <= limit] for k in (1, 2, 3)}
    assert {k: max(sizes, default=None) for k, sizes in fits.items()} == {1: 22, 2: 6, 3: None}


# The requested procedure


def test_the_check_is_asked_for_as_an_independent_one():
    text = message(concern(), concern(labels="other"))
    for part in (
        "For each numbered point, make one `llm_query` call.",
        "the listed positions with their full original texts",
        "every category that the task allows with the task's criteria",
        "an independent judgement of each record, returned with its position",
        "Do not give it the stored labels, the rules of your function or any hint",
        "Do not use your function or its tests for this second judgement.",
        "Only then compare each new label with the stored one in code.",
        "Print the result for every position and report disagreements.",
        "Use new variable names.",
        "Keep the original records, the labels and your answer's inputs unchanged.",
        "Do not redo the entire task.",
    ):
        assert text.count(part) == 1  # said once, however many concerns there are


def test_two_code_blocks_of_one_reply_are_asked_for():
    text = message(concern())
    assert "If possible, use one reply with two code blocks." in text
    assert text.index("Block 1, the check") < text.index("Block 2, after it: resubmit.")
    assert "You write both blocks before either one runs" in text
    assert "you will not see the printed results in between" in text
    assert "the code of block 2 can use the results of block 1" in text


def test_the_message_does_not_say_which_category_the_function_falls_back_to(plain):
    assert "every category that the task allows" in plain.message
    assert "mineral" not in plain.message.casefold()


def test_a_function_name_that_was_used_again_is_described_as_the_earlier_one(count):
    again = TAG.replace("plant", "tree")
    found = decide(make(later=[(again, {})]).ledger, count)
    assert found.action is Action.HOLD
    assert "catch-all branch of an earlier definition of `tag`" in found.message


def test_a_label_of_another_concern_is_kept_out_as_well():
    """Two risks can share a message, so their labels are hidden together."""
    assert next(excerpts("fluid gold is heavy", ["mineral", "fluid"], 2)) == "gold is"
