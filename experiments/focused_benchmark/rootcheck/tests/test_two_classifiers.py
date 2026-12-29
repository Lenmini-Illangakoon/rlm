"""Two classifiers that fill one list are two risks with their own records (P0 §7, v3.3 §3.6)."""

from dataclasses import replace

import pytest
from made_up_trace import POLICY, MadeUpTrace
from test_risks import FILTER, PAIR, SEND, TAG, UNSEEN
from test_verification import pairs_of

from experiments.focused_benchmark.rootcheck.decide import FitReason, decide
from experiments.focused_benchmark.rootcheck.intervention import HoldState
from experiments.focused_benchmark.rootcheck.ledger import build_ledger
from experiments.focused_benchmark.rootcheck.models import (
    Action,
    CoverageState,
    SampleCompletion,
)
from experiments.focused_benchmark.rootcheck.reassess import reassess
from experiments.focused_benchmark.rootcheck.tokens import load_counter

# Each text is classified twice, by type and by state. The two lists share no category.
TASK = (
    "Each text has one of three types: plant, animal, mineral. "
    "Each text also has one of three kinds: solid, gas, fluid. List every pair of writers."
)
TAG2 = (
    'def tag2(q):\n    if "z" in q:\n        return "solid"\n    if "y" in q:\n'
    '        return "gas"\n    return "fluid"\n'
)
ROWS = [["a", "z"], ["b", "x"], ["c", "y"], ["d", "w"], ["e", "v"]]
FILL = "marked = []\nfor who, q in rows:\n    marked.append((who, tag(q), tag2(q)))"
KEEP = (
    "kept = []\nfor who, kind, other in marked:\n"
    '    if kind == "animal" or other == "gas":\n        continue\n    kept.append(who)'
)


def first(text):
    return "plant" if "x" in text else "animal" if "y" in text else "mineral"


def second(text):
    return "solid" if "z" in text else "gas" if "y" in text else "fluid"


MARKED = [[who, first(text), second(text)] for who, text in ROWS]
KEPT = ["a", "b", "d", "e"]


def count_words(text):
    return len(text.split())


def answer(trace):
    pairs = [[a, b] for i, a in enumerate(KEPT) for b in KEPT[i + 1 :]]
    lines = pairs_of(KEPT)
    trace.block(f"{PAIR}\n{SEND}", captures=[lines], pairs=pairs, lines=lines.split("\n"))
    trace.end_turn(selected=lines)


def run(policy=POLICY, after=None):
    trace = MadeUpTrace({"args": ["data"], "kwargs": {"root_prompt": TASK}})
    trace.block(f"{TAG}{TAG2}rows = {ROWS}", rows=ROWS)
    trace.block(FILL, marked=MARKED)
    trace.block(KEEP, kept=KEPT)
    answer(trace)
    if after is not None:
        after(trace)
    return build_ledger(trace.rows, policy)


@pytest.fixture(scope="module")
def held():
    return decide(run(), count_words)


def test_both_classifiers_of_one_list_are_ranked_and_get_their_own_point(held):
    assert held.action is Action.HOLD
    assert [row.qualifies for row in held.rows] == [True, True]
    assert held.rows[0].result.version == held.rows[1].result.version
    assert held.selection.duplicates == ()
    assert len(held.selection.ranked) == len(held.selected) == 2
    assert "\n1. " in held.message and "\n2. " in held.message
    assert "`tag`" in held.message and "`tag2`" in held.message


def test_the_risks_share_the_type_and_the_version_but_not_the_identity(held):
    first_row, other = (row.record for row in held.rows)
    assert first_row.version == other.version
    assert first_row.risk_type == other.risk_type
    assert first_row.risk_id != other.risk_id
    assert [item.key.risk_id for item in held.selection.ranked] == [
        row.record.risk_id for row in held.selected
    ]


def test_each_risk_keeps_its_own_population_sample_and_place(held):
    samples = [row.feasibility.sample for row in held.selected]
    assert [row.result.fallback_positions for row in held.selected] == [(0, 3, 4), (1, 3, 4)]
    for item, row, sample in zip(held.selection.ranked, held.selected, samples, strict=True):
        assert sample.candidate_id == item.key.classifier_id == row.record.classifier_id
        assert set(sample.positions) == set(row.result.fallback_positions)
        assert tuple(r.position for r in item.concern.records) == sample.positions
    assert [i.concern.label_place for i in held.selection.ranked] == [
        "marked[i][1]",
        "marked[i][2]",
    ]
    again = decide(run(), count_words, planned=reversed(samples))
    assert [row.feasibility.sample for row in again.selected] == samples
    assert all(row.feasibility.sample_reused for row in again.selected)


def test_the_words_of_one_point_do_not_show_a_label_of_the_other():
    found = decide(many(3, "fluid mineral note number {} of mine"), count_words)
    assert len(found.selected) == 2
    for item in found.selection.ranked:
        assert item.concern.records[0].excerpt.startswith("note number")
    assert "fluid" not in found.message and "mineral" not in found.message


def test_no_label_of_either_risk_is_shown(held):
    for category in ("plant", "animal", "mineral", "solid", "gas", "fluid"):
        assert category not in held.message
    assert held.message.count("How to check.") == 1


# A check of one classifier only

CHECK = (
    "import re\ndef again(t):\n"
    '    if re.fullmatch("[vwz]", t):\n        return "mineral"\n    return "unsure"\n'
    "seen = []\nfor i, (who, t) in enumerate(rows):\n    seen.append((i, again(t)))"
)
COMPARE = (
    'same = []\nfor i, kind in seen:\n    if marked[i][1] == "mineral":\n'
    "        same.append((i, kind == marked[i][1]))"
)
SEEN = [[i, "mineral" if text in "vwz" else "unsure"] for i, (_, text) in enumerate(ROWS)]


def checked(trace):
    trace.block(CHECK, seen=SEEN)
    trace.block(COMPARE, same=[[0, True], [3, True], [4, True]])
    answer(trace)


def follow_up(policy=POLICY):
    ledger = run(policy, after=checked)
    decision = decide(ledger, count_words, turn=1)
    hold = HoldState(ledger.run).after_suppression(decision.proposal_id)
    return decision, reassess(decision, ledger, hold)


def test_a_check_of_one_classifier_gives_no_credit_to_the_other():
    decision, found = follow_up()
    own, other = found.risks
    assert [risk.risk_id for risk in found.risks] == [r.record.risk_id for r in decision.selected]
    assert own.version == other.version
    assert (own.coverage.state, own.completion) == (CoverageState.COVERED, SampleCompletion.YES)
    assert (other.coverage.state, other.completion) == (
        CoverageState.UNCHECKED,
        SampleCompletion.NO,
    )
    assert (own.matched, other.matched) == (own.sample.positions, ())
    assert found.others == ()


def test_a_check_before_the_answer_covers_its_own_classifier_only():
    trace = MadeUpTrace({"args": ["data"], "kwargs": {"root_prompt": TASK}})
    trace.block(f"{TAG}{TAG2}rows = {ROWS}", rows=ROWS)
    trace.block(FILL, marked=MARKED)
    trace.block(CHECK, seen=SEEN)
    trace.block(COMPARE, same=[[0, True], [3, True], [4, True]])
    trace.block(KEEP, kept=KEPT)
    answer(trace)
    found = decide(build_ledger(trace.rows, POLICY), count_words)
    assert [row.record.c for row in found.rows] == [
        CoverageState.COVERED,
        CoverageState.UNCHECKED,
    ]
    assert found.selected == (found.rows[1],)


def test_a_risk_left_out_for_its_length_stays_on_record_without_credit(held):
    """Only the first one fits. A check of it says nothing about the one that was left out."""
    limit = held.selection.plan.tokens - 1
    decision, found = follow_up(replace(POLICY, message_limit_tokens=limit))
    ((left_out, why),) = decision.selection.omitted
    assert why == (FitReason.MESSAGE_TOO_LONG,)
    assert [row.qualifies for row in decision.rows] == [True, True]
    assert left_out.key.risk_id == decision.rows[1].record.risk_id
    assert decision.rows[1].record.c is CoverageState.UNCHECKED
    assert "`tag2`" not in decision.message
    (own,) = found.risks
    assert (own.risk_id, own.coverage.state) == (
        decision.rows[0].record.risk_id,
        CoverageState.COVERED,
    )
    assert left_out.key.risk_id not in {risk.risk_id for risk in found.risks}
    assert found.others == ()  # it is no new result either


# One name, two definitions


def test_two_definitions_with_one_name_stay_apart():
    """The function is written again under its name, and both lists decide the answer."""
    first_rows, more = ROWS[:3], ROWS[3:]
    trace = MadeUpTrace({"args": ["data"], "kwargs": {"root_prompt": TASK}})
    trace.block(f"{TAG}rows = {first_rows}\nmore = {more}", rows=first_rows, more=more)
    fill = "marked = []\nfor who, q in rows:\n    marked.append((who, tag(q)))"
    trace.block(fill, marked=[[who, first(text)] for who, text in first_rows])
    second_tag = TAG.replace('if "x" in q', 'if "x" in q or "k" in q')
    again = fill.replace("marked", "marked2").replace("rows", "more")
    trace.block(f"{second_tag}{again}", marked2=[[who, first(text)] for who, text in more])
    group = (
        "from collections import defaultdict\ngroups = defaultdict(set)\n"
        "for who, kind in marked:\n    groups[who].add(kind)\n"
        "for who, kind in marked2:\n    groups[who].add(kind)"
    )
    trace.block(group, groups=UNSEEN)
    trace.block(FILTER, kept=KEPT)
    answer(trace)
    found = decide(build_ledger(trace.rows, POLICY), count_words)
    rows = [row.record for row in found.rows]
    assert len({row.classifier_id for row in rows}) == len({row.risk_id for row in rows}) == 2
    assert found.action is Action.HOLD
    assert len(found.selected) == 2 and found.selection.duplicates == ()
    assert "an earlier definition of `tag`" in found.message


# Plans under the frozen settings


def many(count, note="plain note number {} here"):
    """A run in which each classifier falls back more often than the sample may hold."""
    rows = [[f"p{i}", note.format(i)] for i in range(count)] + [["c", "y"]]
    kept = [who for who, _ in rows[:-1]]
    trace = MadeUpTrace({"args": ["data"], "kwargs": {"root_prompt": TASK}})
    trace.block(f"{TAG}{TAG2}rows = {rows}", rows=rows)
    trace.block(FILL, marked=[[who, first(text), second(text)] for who, text in rows])
    trace.block(KEEP, kept=kept)
    pairs = [[a, b] for i, a in enumerate(kept) for b in kept[i + 1 :]]
    lines = pairs_of(kept)
    trace.block(f"{PAIR}\n{SEND}", captures=[lines], pairs=pairs, lines=lines.split("\n"))
    trace.end_turn(selected=lines)
    return build_ledger(trace.rows, POLICY)


def test_no_plan_asks_for_more_than_the_frozen_sample():
    count = load_counter(POLICY.tokenizer)
    ledger = many(13)
    found = decide(ledger, count)
    assert found.action is Action.HOLD
    for item in found.selection.ranked:
        assert len(item.concern.records) == POLICY.sample_size_cap == 10
    assert found.selection.plan.tokens <= POLICY.message_limit_tokens
    sample = found.selected[0].feasibility.sample
    larger = replace(sample, positions=tuple(range(11)))
    with pytest.raises(ValueError, match="does not fit"):
        decide(ledger, count, planned=[larger])


@pytest.mark.parametrize(
    ("size", "selected", "tokens"), [(6, 2, 597), (7, 1, 444), (10, 1, 474), (13, 1, 474)]
)
def test_a_smaller_leading_group_is_tried_when_both_do_not_fit(size, selected, tokens):
    """Plans that `decide` made from whole runs, with their measured sizes.

    The sizes hold for these made-up names and texts only.
    """
    found = decide(many(size), load_counter(POLICY.tokenizer))
    assert found.action is Action.HOLD
    records = min(size, POLICY.sample_size_cap)
    assert [len(item.concern.records) for item in found.selection.ranked] == [records, records]
    assert found.selected == found.rows[:selected]
    reasons = [why for _, why in found.selection.omitted]
    assert reasons == [(FitReason.MESSAGE_TOO_LONG,)] * (2 - selected)
    assert found.selection.plan.tokens == tokens <= POLICY.message_limit_tokens
