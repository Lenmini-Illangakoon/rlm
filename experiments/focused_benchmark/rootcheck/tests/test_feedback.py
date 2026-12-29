"""The feedback message on made-up concerns and traces (P0 §7, v3.3 §7.1)."""

import json
import re
from dataclasses import replace

import pytest
from made_up_trace import POLICY, build
from test_feasibility import make, renamed
from test_risks import CLASSIFY, GROUP, category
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
    assert "3 of the 5 labels in `marked` came from the catch-all branch of `tag`" in text
    assert "3 of the 4 distinct members of `kept`" in text
    assert (row.record.fallback_share.numerator, row.record.exposure.numerator) == (3, 3)
    assert "no independent check" in text
    assert "zero-based positions in `marked`" in text
    assert "same positions in `rows`" in text and "`marked[i][1]`" in text
    assert "report every disagreement" in text and "category definitions" in text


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
    assert "do not redo the rest of the task" in text
    assert "your decision" in text
    assert "will change" not in text and "would change" not in text


def test_the_judgement_comes_before_the_comparison(plain):
    text = plain.message
    judge, hidden = text.index("First judge each listed"), text.index("without the stored labels")
    assert judge < hidden < text.index("Then compare each new label") < text.index(CLOSING)


@pytest.mark.parametrize("size", [1, 2, 3])
def test_the_closing_sentence_is_exact_last_and_single(size):
    text = message(*[concern()] * size)
    assert CLOSING == 'When you are done, set answer["ready"] = True again to resubmit.'
    assert text.endswith(CLOSING) and text.count(CLOSING) == 1
    assert text.count("resubmit.") == 2  # the opening mentions it once


def test_each_concern_has_one_point_and_the_request_is_not_repeated():
    text = message(concern(), concern(labels="other"), concern(labels="third"))
    assert re.findall(r"^(\d)\. ", text, re.MULTILINE) == ["1", "2", "3"]
    assert text.count("How to check:") == 1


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


def test_words_of_a_text_leave_the_stored_label_out():
    text = "a mineral is what I found here today"
    assert next(excerpts(text, "mineral", 3)) == "is what I"
    assert next(excerpts(text, "plant", 3)) == "a mineral is"
    assert next(excerpts("mineral", "mineral", 3), None) is None
    assert next(excerpts("one  two", "x", 5)) == "one two"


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


@pytest.mark.parametrize("name", ["kept", "tag"])
def test_other_names_that_contain_a_label_are_left_out(count, name):
    found = decide(make(name=rename(name, "mineral_part")).ledger, count)
    assert found.action is Action.HOLD
    assert "mineral" not in found.message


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


def test_the_largest_messages_that_fit_with_made_up_records(count):
    """Observed with five-word excerpts and short names. It is no general maximum."""

    def size(concerns, records):
        return count(message(*[concern(records)] * concerns))

    limit = POLICY.message_limit_tokens
    assert size(1, POLICY.sample_size_cap) <= limit
    assert size(2, POLICY.sample_size_cap) <= limit
    assert size(3, POLICY.sample_size_cap) > limit
    largest = {k: max(n for n in range(60) if size(k, n) <= limit) for k in (1, 2, 3)}
    assert largest == {1: 32, 2: 10, 3: 3}
