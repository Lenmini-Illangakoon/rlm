"""What is observed after a hold, on made-up follow-up evidence (v3.3 §6.8, P0 §7)."""

from dataclasses import replace
from functools import cache

import pytest
from made_up_trace import POLICY
from test_decide import count_words
from test_feasibility import kept_of, make, write_answer
from test_risks import CLASSIFY, FILTER, GROUP, PAIR, SEND, TAG, UNSEEN, marked
from test_verification import COMPARE, HEAD, ROWS, SECOND, add, audit, judged, pairs_of

from experiments.focused_benchmark.rootcheck.decide import decide
from experiments.focused_benchmark.rootcheck.intervention import Delivery, HoldState
from experiments.focused_benchmark.rootcheck.ledger import build_ledger
from experiments.focused_benchmark.rootcheck.models import (
    Action,
    CoverageState,
    ReasonCode,
    SampleCompletion,
)
from experiments.focused_benchmark.rootcheck.reassess import (
    Correspondence,
    Ending,
    Link,
    reassess,
)

COVERED, FAILED = CoverageState.COVERED, CoverageState.FAILED
PARTIAL, UNCHECKED = CoverageState.PARTIAL, CoverageState.UNCHECKED
OPEN = CoverageState.INDETERMINATE
SMALL = replace(POLICY, sample_size_cap=2)  # smaller than the three affected records
RUN = "made-up"


def resubmit(trace, content=None, code=None, **shown):
    """A new root answer in the current turn."""
    if code is None:
        write_answer(trace, **shown)
        content = pairs_of(kept_of(ROWS))
    else:
        trace.block(code, captures=[content], **shown)
    trace.end_turn(selected=content)
    trace.finish(content)


class Held:
    """A first proposal that was held, and what the root did afterwards."""

    def __init__(self, later, policy=POLICY, end=resubmit, delivery=Delivery.UNKNOWN):
        def after(trace):
            for block in later:
                add(trace, *block)
            if end is not None:
                end(trace)

        self.ledger = build_ledger(make(after=after).trace.rows, policy)
        self.decision = decide(self.ledger, count_words, turn=1)
        assert self.decision.action is Action.HOLD
        self.state = HoldState(RUN).after_suppression("proposal:1").after_delivery(delivery)

    def follow(self, **options):
        return reassess(self.decision, self.ledger, self.state, **options)

    def risk(self):
        (found,) = self.follow().risks
        return found


def sampled_audit(positions):
    """A check of some records only, by a second function."""
    chosen = f"if i in {list(positions)}:"
    code = f"{SECOND}seen = []\nfor i, (who, t) in enumerate(rows):\n    {chosen}\n"
    code += "        seen.append((i, again(t)))"
    seen = [item for item in judged() if item[0] in positions]
    same = [[i, kind == "mineral"] for i, kind in seen]
    return [(code, {"seen": seen}), (COMPARE, {"same": same})]


# Sample and coverage


def test_a_full_independent_check_covers_the_risk():
    found = Held(audit()).risk()
    assert (found.coverage_before, found.coverage.state) == (UNCHECKED, COVERED)
    assert (found.completion, found.link) == (SampleCompletion.YES, Link.STILL_USED)
    assert found.matched == found.sample.positions and not found.mismatched
    assert found.coverage.matching_check_ids


def test_a_completed_sample_of_a_larger_population_is_partial():
    positions = Held((), SMALL).decision.selected[0].feasibility.sample.positions
    assert len(positions) == 2
    found = Held(sampled_audit(positions), SMALL).risk()
    assert (found.completion, found.coverage.state) == (SampleCompletion.YES, PARTIAL)
    assert (found.matched, found.unresolved) == (positions, ())
    assert found.coverage.unchecked == 1


def test_a_disagreement_fails_although_the_sample_is_complete():
    second = (
        "import re\ndef again(t):\n"
        '    if re.fullmatch("[w]", t):\n        return "plant"\n'
        '    if re.fullmatch("[vz]", t):\n        return "mineral"\n    return "unsure"\n'
    )
    blocks = audit(
        second, judge=lambda t: {"w": "plant", "v": "mineral", "z": "mineral"}.get(t, "unsure")
    )
    case = Held(blocks)
    found = case.risk()
    assert (found.completion, found.coverage.state) == (SampleCompletion.YES, FAILED)
    assert (found.mismatched, set(found.matched)) == ((3,), {0, 4})
    after = decide(case.ledger, count_words, turn=2, hold=case.state)
    assert (after.action, after.reasons) == (Action.ALLOW, (ReasonCode.ALREADY_HELD,))
    assert case.decision == Held(()).decision


def test_a_part_of_the_sample_is_not_a_completed_sample():
    found = Held(sampled_audit([0])).risk()
    assert (found.completion, found.coverage.state) == (SampleCompletion.NO, PARTIAL)
    assert (found.matched, set(found.unresolved)) == ((0,), {3, 4})


def test_ignored_feedback_stays_unchecked_and_is_still_released():
    case = Held([("note = 1", {"note": 1})])
    follow = case.follow()
    (found,) = follow.risks
    assert (found.coverage.state, found.completion) == (UNCHECKED, SampleCompletion.NO)
    assert (follow.ending, follow.answer_changed) == (Ending.RESUBMITTED, False)
    after = decide(case.ledger, count_words, turn=2, hold=case.state)
    assert (after.action, after.reasons) == (Action.ALLOW, (ReasonCode.ALREADY_HELD,))


def test_a_check_that_cannot_be_read_is_uncertain_and_not_unchecked():
    blocks = [
        (f"{SECOND}found = [again(t) == k for (w, t), (n, k) in zip(rows, marked)]", {"found": []})
    ]
    found = Held(blocks).risk()
    assert found.coverage.state is OPEN
    assert found.completion is SampleCompletion.UNKNOWN


def test_the_helper_check_that_the_message_asks_for_can_cover_the_risk():
    """Following the message step by step gives a check that Question C can read."""
    positions = [r.position for r in Held(()).decision.selection.ranked[0].concern.records]
    lines = [f"{p}. {ROWS[p][1]}" for p in positions]
    prompt = "\n".join([HEAD, *lines])
    ask = (
        f'chosen = {positions}\nlines2 = [f"{{i}}. {{rows[i][1]}}" for i in chosen]\n'
        f'prompt = "\\n".join(["{HEAD}", "\\n".join(lines2)])\nreply = llm_query(prompt)'
    )
    read = (
        "audit_result = []\nfor line in reply.splitlines():\n    part = line.split('. ')\n"
        "    audit_result.append((int(part[0]), part[1] == marked[int(part[0])][1]))\n"
        "print(audit_result)"
    )
    reply = "\n".join(f"{p}. mineral" for p in positions)
    result = [[p, True] for p in positions]
    shown = {"chosen": positions, "lines2": lines, "prompt": prompt, "reply": reply}
    case = Held([(ask, shown, [(prompt, reply)]), (read, {"audit_result": result})])
    found = case.risk()
    assert (found.completion, found.coverage.state) == (SampleCompletion.YES, COVERED)
    assert case.follow().helper_calls == 1


# Which block and which turn the check ran in


def test_a_check_in_an_earlier_block_of_the_answering_turn_is_read():
    case = Held(audit())
    found = case.follow()
    assert (found.turn, found.risks[0].coverage.state) == (2, COVERED)
    first, second = [e.seq for e in case.ledger.events if e.kind == "iteration_selection"]
    ids = found.risks[0].coverage.matching_check_ids
    checks = [e.seq for e in case.ledger.events if any(i.startswith(f"{e.id}#") for i in ids)]
    assert checks and all(first < seq < second for seq in checks)


def test_a_check_in_the_capturing_block_stays_uncertain():
    """Its outcome is only shown once the block has ended, which is after the capture."""
    (judge, seen), (compare, same) = audit()
    pairs = [[a, b] for i, a in enumerate(kept_of(ROWS)) for b in kept_of(ROWS)[i + 1 :]]
    lines = pairs_of(kept_of(ROWS))

    def end(trace):
        code = f"{judge}\n{compare}\n{PAIR}\n{SEND}"
        resubmit(trace, lines, code, pairs=pairs, lines=lines.split("\n"), **seen, **same)

    found = Held((), end=end).risk()
    assert found.coverage.state is OPEN
    assert found.completion is SampleCompletion.UNKNOWN


@pytest.mark.parametrize("turns", [1, 2])
def test_a_check_in_one_turn_and_an_answer_in_a_later_one_is_read_as_well(turns):
    """The message asks for one reply. It is guidance, and nothing depends on it."""

    def end(trace):
        for _ in range(turns):
            trace.end_turn()
        resubmit(trace)

    case = Held(audit(), end=end)
    found = case.follow()
    assert (found.turn, found.ending) == (2 + turns, Ending.RESUBMITTED)
    assert (found.risks[0].coverage.state, found.risks[0].completion) == (
        COVERED,
        SampleCompletion.YES,
    )
    after = decide(case.ledger, count_words, turn=2 + turns, hold=case.state)
    assert after.action is Action.ALLOW


# Versions and dependency


def redone(trace, name="marked", rows=ROWS):
    """The classifier runs again and the answer is rebuilt from the new list."""
    trace.block(CLASSIFY.replace("marked", name), **{name: marked(rows)})
    trace.block(GROUP.replace("marked", name), groups=UNSEEN)
    trace.block(FILTER, kept=kept_of(rows))
    resubmit(trace)


def test_a_changed_version_is_assessed_for_itself():
    case = Held(audit(), end=redone)
    follow = case.follow()
    (found,) = follow.risks
    assert found.version == case.decision.selected[0].record.version
    assert found.coverage.state is COVERED  # of the old version only
    assert found.link is Link.NO_LONGER_USED
    (other,) = follow.others
    ((risk, version, relation),) = other.relations
    assert (risk, version) == (found.risk_id, found.version)
    assert relation is Correspondence.LATER_REVISION
    assert other.version != found.version
    assert (str(other.a), str(other.b)) == ("YES", "YES")


def test_another_variable_of_the_same_function_is_only_related_by_it():
    follow = Held((), end=lambda trace: redone(trace, "again_marked")).follow()
    (other,) = follow.others
    assert other.relations[0][2] is Correspondence.SAME_CLASSIFIER
    assert (follow.risks[0].link, other.c) == (Link.NO_LONGER_USED, UNCHECKED)


def test_another_definition_that_fills_the_same_variable_is_another_risk():
    """Also when the function is written again under its old name."""

    def end(trace):
        trace.block(TAG.replace('if "x" in q', 'if "x" in q or "k" in q'))
        redone(trace)

    follow = Held(audit(), end=end).follow()
    (other,) = follow.others
    ((risk, version, relation),) = other.relations
    assert (risk, version) == (follow.risks[0].risk_id, follow.risks[0].version)
    assert relation is Correspondence.SAME_VARIABLE
    assert other.candidate_id != follow.risks[0].candidate_id


def test_a_removed_dependency_is_no_verification():
    code = "answer['content'] = str(len(rows))\nanswer['ready'] = True"
    follow = Held((), end=lambda trace: resubmit(trace, "5", code)).follow()
    (found,) = follow.risks
    assert (found.link, found.coverage.state) == (Link.NO_LONGER_USED, UNCHECKED)
    assert (follow.answer_changed, found.completion) == (True, SampleCompletion.NO)


def test_an_unknown_link_stays_unknown():
    """The new answer was typed after the old result had been printed."""
    show = [("print(marked)", {"stdout": "...\n"})]

    def typed(trace):
        trace.end_turn()
        resubmit(trace, "(a, b)", "answer['content'] = '(a, b)'\nanswer['ready'] = True")

    follow = Held(show, end=typed).follow()
    assert follow.risks[0].link is Link.UNKNOWN
    assert (follow.turn, follow.turns, follow.answer_changed) == (3, 2, True)


# No new answer


def default_answer(trace):
    trace.end_turn()
    trace.emit("finalization_path", path="_default_answer")
    trace.end_turn(selected="default")
    trace.finish("default")


def failure(trace):
    trace.emit("node_failure", exception_type="TimeoutExceededError")


def plain_return(trace):
    trace.end_turn()
    trace.finish("text")


@pytest.mark.parametrize(
    ("end", "ending"),
    [
        (default_answer, Ending.DEFAULT_ANSWER),
        (failure, Ending.RUN_FAILED),
        (plain_return, Ending.RETURNED_WITHOUT_PROPOSAL),
        (None, Ending.NOT_RECORDED),
    ],
)
def test_an_end_without_a_new_answer_is_recorded_with_its_check(end, ending):
    case = Held(audit(), end=end)
    follow = case.follow()
    assert (follow.ending, follow.proposal_id, follow.turn) == (ending, None, None)
    assert (follow.answer_changed, follow.search_complete, follow.others) == (None, None, ())
    (found,) = follow.risks
    assert (found.coverage.state, found.link) == (COVERED, Link.NOT_APPLICABLE)
    if ending is not Ending.NOT_RECORDED:
        assert case.ledger.event(follow.ending_id).kind in (
            "finalization_path",
            "node_failure",
            "actual_return",
        )


# Delivery, use and the one hold


@cache
def held_message():
    return Held(()).decision.message


def requests(*prompts, numbers=None, between=None):
    """Turns after the hold. Each one names the messages of its own root request.

    A prompt of None was not recorded. The last turn holds the new answer.
    """

    def end(trace):
        text = held_message()
        for place, prompt in enumerate(prompts):
            if between is not None:
                between(trace, text)
            if place + 1 == len(prompts):
                write_answer(trace)
            trace.end_turn(selected=pairs_of(kept_of(ROWS)) if place + 1 == len(prompts) else None)
            event = trace.rows[-1]["event"]
            event["prompt"] = [] if prompt is None else prompt(text)
            if numbers is not None:
                event["iteration"] = numbers[place]

    return end


def times(count, role="user"):
    """A complete request that holds the message this many times."""

    def prompt(text):
        parts = [{"role": "system", "content": "s"}, {"role": "user", "content": "output"}]
        return parts + [{"role": role, "content": f"output\n\n{text}"}] * count

    return prompt


def cut_short(text):
    return [*times(1)(text)[:2], {"role": "user", "content": {"unobserved": "too long"}}]


def child_request(trace, text):
    """Another node asks something that quotes the message."""
    child = trace.emit("node_start", node=None, parent_node=trace.root, depth=1, inputs={})
    trace.emit(
        "iteration_selection",
        node=child,
        selected=None,
        iteration=trace.turn + 1,
        iteration_time=0.0,
        code_block_count=0,
        response="",
        prompt=times(1)(text),
    )


def seen_in_part(count):
    """The message is visible, but another part of the same request is not."""
    return lambda text: [*times(count)(text), *cut_short(text)[-1:]]


PRESENT, NOT_THERE, UNSURE = Delivery.PRESENT, Delivery.FAILED, Delivery.UNKNOWN


@pytest.mark.parametrize(
    ("prompts", "options", "recorded", "count"),
    [
        ([times(1)], {}, PRESENT, 1),
        ([times(0)], {}, NOT_THERE, 0),
        ([times(2)], {}, PRESENT, 2),
        ([times(1, role="assistant")], {}, NOT_THERE, 0),
        ([None], {}, UNSURE, None),
        ([cut_short], {}, UNSURE, None),
        ([seen_in_part(1)], {}, PRESENT, None),
        ([seen_in_part(2)], {}, PRESENT, 2),
        ([None, times(1)], {}, UNSURE, None),
        ([times(0), times(1)], {}, NOT_THERE, 0),
        ([times(1), times(2)], {}, PRESENT, 1),
        ([times(1)], {"numbers": [3]}, UNSURE, None),
        ([times(0)], {"between": child_request}, NOT_THERE, 0),
        ([times(1)], {"between": child_request}, PRESENT, 1),
        ([], {}, UNSURE, None),
    ],
    ids=[
        *("once", "absent", "twice", "quoted-by-the-model", "not-recorded", "cut-short"),
        *("seen-in-part", "seen-twice-in-part"),
        *("only-in-a-later-request", "later-is-not-delivery", "later-history", "turn-missing"),
        *("child-only", "child-between", "no-request"),
    ],
)
def test_only_the_next_root_request_shows_the_delivery(prompts, options, recorded, count):
    case = Held((), end=requests(*prompts, **options), delivery=UNSURE)
    follow = case.follow()
    assert follow.delivery is recorded
    assert (follow.delivery_recorded, follow.delivery_count) == (recorded, count)
    assert follow.delivery_adapter is UNSURE
    assert (follow.delivery_id is None) is (recorded is UNSURE)


@pytest.mark.parametrize("adapter", [NOT_THERE, PRESENT, UNSURE])
@pytest.mark.parametrize("later", [False, True], ids=["alone", "later-request"])
def test_what_the_adapter_saw_is_kept_when_the_next_request_is_missing(adapter, later):
    prompts = [None, times(1)] if later else [None]
    follow = Held((), end=requests(*prompts), delivery=adapter).follow()
    assert follow.delivery is adapter
    assert follow.delivery_adapter is adapter
    assert (follow.delivery_recorded, follow.delivery_count) == (UNSURE, None)


@pytest.mark.parametrize(
    ("adapter", "count", "recorded"), [(NOT_THERE, 1, PRESENT), (PRESENT, 0, NOT_THERE)]
)
def test_conflicting_delivery_evidence_is_kept_on_both_sides(adapter, count, recorded):
    follow = Held((), end=requests(times(count)), delivery=adapter).follow()
    assert (follow.delivery_adapter, follow.delivery_recorded) == (adapter, recorded)
    assert (follow.delivery_count, follow.delivery) == (count, recorded)


def test_a_failed_delivery_followed_by_a_new_answer_is_released():
    case = Held((), end=requests(times(0)), delivery=NOT_THERE)
    follow = case.follow()
    assert (follow.delivery, follow.ending) == (NOT_THERE, Ending.RESUBMITTED)
    assert case.state.consumed
    after = decide(case.ledger, count_words, turn=2, hold=case.state)
    assert (after.action, after.reasons) == (Action.ALLOW, (ReasonCode.ALREADY_HELD,))


def test_use_is_reported_only_where_it_is_recorded():
    follow = Held(audit()).follow()
    assert (follow.turns, follow.helper_calls, follow.tokens) == (1, 0, None)
    assert follow.elapsed_ns > 0
    case = Held(audit())
    rows = [{"source": "worker", "event": dict(event.raw)} for event in case.ledger.events]
    for row in rows:
        del row["event"]["monotonic_ns"]
    case.ledger = build_ledger(rows, POLICY)
    assert case.follow().elapsed_ns is None


def test_the_original_decision_is_not_changed():
    case = Held(audit(), end=redone)
    fresh = Held(()).decision
    follow = case.follow()
    assert follow.decision is case.decision
    assert case.decision == fresh
    assert case.decision.selected[0].record.c is UNCHECKED


def test_a_live_answer_is_followed_before_native_selection():
    recorded = Held(audit())
    rows = [{"source": "worker", "event": event.raw} for event in recorded.ledger.events]
    cut = max(i for i, row in enumerate(rows) if row["event"]["kind"] == "iteration_selection")
    live = build_ledger(rows[:cut], POLICY)
    found = reassess(recorded.decision, live, recorded.state, turn=2, block_count=3)
    assert found.risks == recorded.follow().risks
    assert found.ending is Ending.RESUBMITTED


def test_the_follow_up_offers_no_action():
    follow = Held(()).follow()
    assert not any("action" in name or "hold" in name for name in vars(follow))


def test_only_a_real_hold_of_the_same_run_is_followed():
    case = Held(())
    for state in (HoldState(RUN), HoldState(RUN).after_suppression("proposal:9")):
        with pytest.raises(ValueError, match="really held"):
            reassess(case.decision, case.ledger, state)
    with pytest.raises(ValueError, match="another run"):
        reassess(case.decision, case.ledger, HoldState("other").after_suppression("proposal:1"))
    with pytest.raises(ValueError, match="after the held turn"):
        case.follow(turn=1)
    with pytest.raises(ValueError, match="original proposal"):
        reassess(
            replace(case.decision, candidate=replace(case.decision.candidate, content="other")),
            case.ledger,
            case.state,
        )


def test_planning_does_not_use_up_the_hold():
    state = HoldState(RUN)
    case = make()
    for _ in range(2):
        found = decide(case.ledger, count_words, hold=state)
        assert (found.action, found.hold_available, state.consumed) == (Action.HOLD, True, False)
    assert state.delivery is Delivery.NOT_ATTEMPTED


def test_a_failed_delivery_never_gives_the_hold_back():
    state = HoldState(RUN).after_suppression("proposal:1")
    assert state.consumed
    failed = state.after_delivery(Delivery.FAILED)
    assert failed.consumed
    with pytest.raises(ValueError, match="already used"):
        failed.after_suppression("proposal:2")
    found = decide(make().ledger, count_words, hold=failed)
    assert (found.action, found.reasons) == (Action.ALLOW, (ReasonCode.ALREADY_HELD,))


def test_nothing_can_be_delivered_before_a_suppression():
    with pytest.raises(ValueError, match="no answer was suppressed"):
        HoldState(RUN).after_delivery(Delivery.PRESENT)
