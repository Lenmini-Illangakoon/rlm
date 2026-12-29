"""The decision on made-up traces and constructed risks (P0 §2.7, §6, §7, v3.3 §3.6, §6.6)."""

import itertools
import re
from dataclasses import replace
from decimal import Decimal

import pytest
from made_up_trace import POLICY, MadeUpTrace, build
from test_dependence import FAILURE, IN_ONE, TYPED
from test_feasibility import live, make, renamed, two_open_rows
from test_feedback import concern
from test_risks import CLASSIFY, FILTER, GROUP, PAIR, SEND, TAG, TASK, UNSEEN, category, marked
from test_verification import ROWS, audit, pairs_of

from experiments.focused_benchmark.rootcheck import (
    decide as module,
)
from experiments.focused_benchmark.rootcheck import (
    feedback,
    intervention,
    reassess,
    tokens,
)
from experiments.focused_benchmark.rootcheck.candidates import CandidateSet
from experiments.focused_benchmark.rootcheck.decide import (
    FitReason,
    Qualified,
    RiskKey,
    decide,
    rank,
    select,
)
from experiments.focused_benchmark.rootcheck.feasibility import (
    Condition,
    ConditionStatus,
    check_resources,
)
from experiments.focused_benchmark.rootcheck.feedback import FeedbackGap
from experiments.focused_benchmark.rootcheck.intervention import HoldState
from experiments.focused_benchmark.rootcheck.ledger import build_ledger
from experiments.focused_benchmark.rootcheck.models import (
    Action,
    CoverageState,
    EvidenceStatus,
    FeasibilityState,
    ReasonCode,
    RelevanceState,
    ResultVersion,
    RiskState,
    Share,
)
from experiments.focused_benchmark.rootcheck.verification import RISK, SCOPE

R = ReasonCode
HOLD, ALLOW, NATIVE = Action.HOLD, Action.ALLOW, Action.NATIVE
RESOURCES = POLICY.simulated_resources
RUN = "made-up"


def count_words(text):
    """A made-up counter. The pinned tokenizer is tested in test_tokens and test_feedback."""
    return len(text.split())


def judged(ledger, **options):
    return decide(ledger, count_words, **options)


@pytest.fixture(scope="module")
def plain():
    return make()


@pytest.fixture(scope="module")
def held(plain):
    return judged(plain.ledger)


def states(row):
    return row.record.a, row.record.b, row.record.c, row.record.d


FOUR = (RelevanceState.YES, RiskState.YES, CoverageState.UNCHECKED, FeasibilityState.YES)


# A. Boundary and pipeline


def test_four_qualifying_states_and_a_fitting_plan_propose_a_hold(held):
    assert (held.action, held.reasons) == (HOLD, (R.QUALIFYING_RISK,))
    (row,) = held.rows
    assert (states(row), row.qualifies) == (FOUR, True)
    assert held.selected == (row,)
    assert held.message and held.selection.plan.resources.checks[0].simulated


STAGES = {
    "assess_relevance": [s for s in RelevanceState if s not in ("YES", "NOT_EVALUATED")],
    "assess_risks": [s for s in RiskState if s not in ("YES", "NOT_EVALUATED")],
    "assess_verification": [s for s in CoverageState if s not in ("UNCHECKED", "NOT_EVALUATED")],
    "assess_feasibility": [s for s in FeasibilityState if s not in ("YES", "NOT_EVALUATED")],
}
EXPECTED = {
    "NO_PATH": R.NO_DEPENDENCY,
    "NO_BELOW_THRESHOLD": R.BELOW_THRESHOLD,
    "FAILED": R.CHECK_DISAGREES,
    "COVERED": R.CHECK_COVERED,
    "PARTIAL": R.CHECK_PARTIAL,
    "INCONCLUSIVE": R.CHECK_INCONCLUSIVE,
    "INDETERMINATE": R.EVIDENCE_UNCERTAIN,
}


def force(monkeypatch, stage, index=0, **changes):
    """Replace what one question found for one row. Later questions then see that outcome."""
    original = getattr(module, stage)

    def changed(*args):
        found = original(*args)
        rows = list(found.rows)
        rows[index] = replace(rows[index], **changes)
        return replace(found, rows=tuple(rows))

    monkeypatch.setattr(module, stage, changed)


@pytest.mark.parametrize(
    ("stage", "state"), [(stage, state) for stage, found in STAGES.items() for state in found]
)
def test_every_other_outcome_prevents_a_hold(monkeypatch, plain, stage, state):
    changes = {"state": state}
    if (stage, state) == ("assess_feasibility", "NO"):
        row = plain.row()
        failed = replace(row.conditions[Condition.RESOURCES], status=ConditionStatus.FAILED)
        changes["conditions"] = {**row.conditions, Condition.RESOURCES: failed}
    force(monkeypatch, stage, **changes)
    found = judged(plain.ledger)
    (row,) = found.rows
    position = list(STAGES).index(stage)
    after = ("NOT_EVALUATED",) * (3 - position)
    assert states(row) == (*FOUR[:position], state, *after)
    other = R.RISK_NOT_PRESENT if stage == "assess_risks" else R.NOT_FEASIBLE
    reason = other if state == "NO" else EXPECTED[state]
    assert (found.action, found.reasons, row.record.reasons) == (ALLOW, (reason,), (reason,))
    assert (found.selection, found.message, found.selected) == (None, None, ())


def test_the_hold_condition_comes_from_the_settings():
    """A different condition is followed, so the four outcomes are not written in the code."""
    other = replace(POLICY.hold_condition, d=FeasibilityState.NO)
    assert module.meets_condition(*FOUR, POLICY)
    assert not module.meets_condition(*FOUR, replace(POLICY, hold_condition=other))
    assert module.meets_condition(
        *FOUR[:3], FeasibilityState.NO, replace(POLICY, hold_condition=other)
    )


@pytest.mark.parametrize("position", range(4))
def test_each_of_the_four_outcomes_is_needed(position):
    for state in type(FOUR[position]):
        changed = (*FOUR[:position], state, *FOUR[position + 1 :])
        assert module.meets_condition(*changed, POLICY) is (state is FOUR[position])


def test_an_empty_set_after_a_complete_search_is_its_own_reason():
    found = judged(make(tag=TAG.replace('return "animal"', 'return "mineral"')).ledger)
    assert (found.action, found.reasons) == (ALLOW, (R.NO_SUPPORTED_RISK_FOUND,))
    assert (found.rows, found.candidate_set) == ((), CandidateSet.EMPTY)
    assert found.search.complete


def test_an_incomplete_search_is_never_reported_as_absence():
    unread = [("hidden = rlm_query('?')\nfor x in hidden:\n    print(x)", {"hidden": "?"})]
    tag = TAG.replace('return "animal"', 'return "mineral"')
    found = judged(make(tag=tag, before=unread).ledger)
    assert (found.action, found.rows) == (ALLOW, ())
    assert found.reasons == (R.SEARCH_INCOMPLETE, R.UNRECOGNISED_CALL)
    assert found.search.gaps and found.candidate_set is CandidateSet.INDETERMINATE


def test_an_existing_full_check_is_the_reason_for_silence():
    found = judged(make(before=audit()).ledger)
    assert (found.action, found.reasons) == (ALLOW, (R.CHECK_COVERED,))
    assert found.rows[0].record.matching_check_ids


def test_a_later_full_check_in_the_same_turn_is_the_reason_for_silence():
    found = judged(make(later=audit()).ledger)
    assert (found.action, found.reasons) == (ALLOW, (R.LATER_SAME_TURN_CHECK,))
    assert found.rows[0].record.c is CoverageState.UNCHECKED  # as it was at the capture


def test_no_reason_for_silence_claims_a_verified_or_correct_answer():
    for reason in ReasonCode:
        assert not re.search("verified|correct|safe", str(reason), re.IGNORECASE)


def test_one_eligible_and_one_unresolved_row_are_both_kept(monkeypatch):
    case = two_open_rows(("note = 1", {"note": 1}))
    force(monkeypatch, "assess_verification", 1, state=CoverageState.INDETERMINATE)
    found = judged(case.ledger)
    assert found.action is HOLD
    first, second = found.rows
    assert (first.qualifies, second.qualifies) == (True, False)
    assert second.record.reasons == (R.EVIDENCE_UNCERTAIN,)
    assert second.record.d is FeasibilityState.NOT_EVALUATED
    assert found.selected == (first,)


def test_two_eligible_rows_share_one_message():
    found = judged(two_open_rows(("note = 1", {"note": 1})).ledger)
    assert found.action is HOLD
    assert len(found.selected) == len(found.selection.plan.risks) == 2
    assert "`marked`" in found.message and "`marked2`" in found.message
    asked = [r.position for item in found.selection.ranked for r in item.concern.records]
    planned = [p for row in found.selected for p in row.feasibility.sample.positions]
    assert asked == planned


# Which answers count


def turn_of_blocks(*answers, selected=None):
    trace = MadeUpTrace()
    for content in answers:
        trace.block("x = 1", captures=() if content is None else [content])
    trace.end_turn(selected=selected)
    return trace


def test_a_turn_without_an_answer_stays_native():
    trace = turn_of_blocks(None)
    trace.finish("text")
    found = judged(build(trace.rows))
    assert (found.action, found.reasons) == (NATIVE, (R.NO_ROOT_PROPOSAL,))
    assert (found.candidate, found.rows, found.selection) == (None, (), None)


def test_plain_text_stays_native():
    trace = MadeUpTrace()
    trace.end_turn(response="The answer is 4.")
    assert judged(build(trace.rows)).action is NATIVE


def test_a_native_default_answer_stays_native():
    trace = turn_of_blocks(None)
    trace.emit("finalization_path", path="_default_answer")
    trace.end_turn(selected="default")
    trace.finish("default")
    found = judged(build(trace.rows))
    assert (found.action, found.reasons) == (NATIVE, (R.NO_ROOT_PROPOSAL,))


def test_a_child_answer_stays_native():
    trace = MadeUpTrace()
    start = trace.emit("python_start", code='r = rlm_query("q")', phase="execution")
    call = trace.emit(
        "helper_start", action=start, helper="_rlm_query", inputs={}, route="r", batch=False
    )
    dispatch = trace.emit("recursive_dispatch", action=call, depth=1, route="r")
    child = trace.emit("node_start", node=None, action=dispatch, parent_node=trace.root, depth=1)
    inner = trace.emit("python_start", node=child, action=dispatch, code="c = 1", phase="execution")
    trace.emit("candidate_capture", node=child, action=inner, content="child answer")
    trace.result(inner, node=child, final_answer="child answer")
    trace.result(start)
    trace.blocks_in_turn += 1
    trace.end_turn()
    assert judged(build(trace.rows)).action is NATIVE


def test_no_turn_at_all_stays_native():
    assert judged(build(MadeUpTrace().rows)).action is NATIVE


def test_an_empty_answer_is_a_proposal():
    found = judged(build(turn_of_blocks("", selected="").rows))
    assert (found.action, found.candidate.content) == (ALLOW, "")


def test_the_first_answer_of_the_turn_is_the_effective_one():
    found = judged(build(turn_of_blocks(None, "", "second", selected="").rows))
    assert found.candidate.content == ""
    assert len(found.candidate.other_block_ids) == 1
    assert found.candidate.capture_id == found.capture_id


def test_a_block_without_a_recorded_answer_is_uncertain_and_native():
    trace = turn_of_blocks(None, "x", selected="x")
    results = [r["event"] for r in trace.rows if r["event"]["kind"] == "python_result"]
    del results[1]["final_answer"]
    found = judged(build(trace.rows))
    assert found.action is NATIVE
    assert found.reasons == (R.NO_ROOT_PROPOSAL, R.EVIDENCE_UNCERTAIN)


def test_an_answer_without_its_capture_is_allowed_as_uncertain():
    trace = turn_of_blocks("x", selected="x")
    capture = next(r["event"] for r in trace.rows if r["event"]["kind"] == "candidate_capture")
    capture["content"] = "other"
    found = judged(build(trace.rows))
    assert (found.action, found.reasons) == (ALLOW, (R.EVIDENCE_UNCERTAIN,))
    assert found.gaps and found.capture_id is None


def test_no_selection_event_is_needed_once_the_caller_vouches_for_the_turn(plain, held):
    ledger, blocks = live(plain)
    found = judged(ledger, turn=1, block_count=blocks)
    assert found == held


def test_a_turn_that_never_passed_the_native_limits_is_not_decided(plain):
    """Without the event or the caller's word, a limit may have ended the run first."""
    ledger, blocks = live(plain)
    assert judged(ledger).action is NATIVE
    with pytest.raises(ValueError, match="has to be named"):
        judged(ledger, block_count=blocks)


def test_a_live_turn_without_code_is_not_taken_for_an_earlier_one(plain):
    assert judged(plain.ledger, turn=2, block_count=0).action is NATIVE


def test_a_missing_block_prevents_a_hold(plain):
    ledger, blocks = live(plain)
    found = judged(ledger, turn=1, block_count=blocks + 1)
    assert (found.action, found.reasons) == (ALLOW, (R.EVIDENCE_UNCERTAIN,))
    assert found.turn_incomplete


def later_turns(trace):
    """A full check, a changed result and a new answer, all after the first decision."""
    for code, shown in audit():
        trace.block(code, **shown)
    trace.block("marked = []\nanswer['content'] = 'n'\nanswer['ready'] = True", ["n"], marked=[])
    trace.end_turn(selected="n")
    trace.finish("n")


def test_later_events_do_not_change_an_earlier_decision(held):
    assert judged(make(after=later_turns).ledger, turn=1) == held


def test_what_native_selection_chose_changes_nothing(plain, held):
    trace = make().trace
    event = next(r["event"] for r in trace.rows if r["event"]["kind"] == "iteration_selection")
    event["selected"] = None
    assert judged(build(trace.rows)) == held


# The record


def test_the_record_has_every_field_of_the_design(plain, held):
    (row,) = held.rows
    record = row.record
    assert (record.run, record.proposal_id, record.policy_revision) == (
        plain.ledger.run,
        "proposal:1",
        POLICY.revision,
    )
    assert (record.version, record.risk_type, record.scope) == (row.result.version, RISK, SCOPE)
    assert record.classifier_id == row.result.candidate_id
    assert (record.exposure.numerator, record.exposure.denominator) == (3, 4)
    assert (record.fallback_share.numerator, record.fallback_share.denominator) == (3, 5)
    assert record.exposure.unit != record.fallback_share.unit
    assert record.attribution_basis is EvidenceStatus.DERIVED
    assert len(record.dependency_path) == len(row.relevance.edges) > 0
    assert (record.budget_snapshot, record.action) == (RESOURCES, HOLD)
    assert (record.helper_slot, record.matching_check_ids) == (None, ())
    assert row.feasibility.sample.version == record.version


def test_supporting_events_are_in_order_and_end_at_the_capture(plain, held):
    known = {event.id: event.seq for event in plain.ledger.events}
    order = [known[i] for i in held.rows[0].record.source_event_ids]
    assert order == sorted(order) and order[-1] <= known[held.capture_id] < known[held.end_id]


def test_a_stopped_row_has_no_simulated_amounts():
    found = judged(make(before=audit()).ledger)
    assert found.rows[0].record.budget_snapshot is None


def test_a_row_without_a_version_stays_without_one():
    """Nothing invents an identity for a result that only a failed block held."""
    trace = MadeUpTrace({"args": ["data"], "kwargs": {"root_prompt": TASK}})
    trace.block(f"{TAG}rows = {ROWS}", rows=ROWS)
    trace.block(IN_ONE, stderr=FAILURE, stdout="rest\n")
    trace.end_turn()
    trace.block(TYPED, captures=["rest"])
    trace.end_turn(selected="rest")
    found = judged(build(trace.rows))
    (row,) = found.rows
    assert (found.action, found.reasons) == (ALLOW, (R.EVIDENCE_UNCERTAIN,))
    assert (row.record.version, row.record.exposure) == (None, None)
    assert row.record.attribution_basis is EvidenceStatus.UNAVAILABLE


# B. Distinct risks and their order


def qualified(
    name="r1", share=(1, 2), seq=10, risk=RISK, scope=SCOPE, unit="members", by="block:d1", **more
):
    """One made-up eligible risk."""
    version = ResultVersion(RUN, 1, 0, f"e{seq}", name, more.pop("revision", 1))
    given = {
        "key": RiskKey(version, risk, by, scope),
        "exposure": Share(*share, unit),
        "event_seq": seq,
        "order": (0, 0),
        "end_id": "end",
        "resources": check_resources(RESOURCES),
        "temporaries": ("t1", "t2"),
        "concern": concern(1, labels=name),
    }
    return Qualified(**{**given, **more})


def names(items):
    return [item.key.version.binding for item in items]


def test_a_duplicate_counts_once_and_is_recorded():
    """The same definition, version, risk type and scope, found twice."""
    one, other = qualified("a"), qualified("b", (1, 3))
    again = replace(one, exposure=Share(1, 4, "members"))
    ranked, duplicates = rank([again, one, other])
    assert ranked == (one, other)
    assert duplicates == (again,)


def test_another_classifier_of_the_same_version_is_no_duplicate():
    ranked, duplicates = rank([qualified("a", by="block:d2"), qualified("a", by="block:d1")])
    assert [item.key.classifier_id for item in ranked] == ["block:d1", "block:d2"]
    assert duplicates == ()


def test_distinct_versions_risks_and_scopes_stay_distinct():
    items = [
        qualified("a"),
        qualified("a", revision=2),
        qualified("a", scope="another scope"),
        qualified("a", risk="ANOTHER"),
    ]
    ranked, duplicates = rank(items)
    assert (len(ranked), duplicates) == (4, ())


def test_higher_exposure_comes_first():
    items = [qualified("low", (1, 10), 1), qualified("high", (9, 10), 9), qualified("mid", (1, 2))]
    assert names(rank(items)[0]) == ["high", "mid", "low"]


def test_exposures_are_compared_exactly():
    """These two shares are the same number once they are rounded to a float."""
    big = 10**17
    items = [qualified("less", (big, 3 * big + 1), 1), qualified("more", (1, 3), 2)]
    assert big / (3 * big + 1) == 1 / 3
    assert names(rank(items)[0]) == ["more", "less"]


def test_equal_shares_fall_back_to_the_event_and_then_the_risk_id():
    items = [
        qualified("late", (2, 4), 9),
        qualified("early", (1, 2), 3),
        qualified("a_name", (3, 6), 5, risk="B"),
        qualified("z_name", (50, 100), 5, risk="A"),
    ]
    assert names(rank(items)[0]) == ["early", "z_name", "a_name", "late"]


def test_other_units_are_not_compared():
    """A larger share of another unit does not pass over an earlier event."""
    items = [
        qualified("x1", (1, 10), 1, unit="x"),
        qualified("y1", (9, 10), 2, unit="y"),
        qualified("x2", (2, 10), 3, unit="x"),
    ]
    assert names(rank(items)[0]) == ["x2", "x1", "y1"]


def test_the_order_of_the_input_does_not_matter():
    items = [
        qualified("a", (1, 2), 4),
        qualified("b", (2, 4), 4),
        qualified("c", (3, 4), 8),
        qualified("d", (1, 9), 2, unit="other"),
        qualified("a", (1, 3), 4),
        qualified("a", (1, 2), 4, by="block:d2"),
    ]
    found = {select(order, POLICY, count_words) for order in itertools.permutations(items)}
    assert len(found) == 1


def test_no_more_risks_than_the_settings_allow_are_selected():
    items = [qualified(f"r{i}", (9 - i, 10)) for i in range(5)]
    found = select(items, POLICY, count_words)
    assert [key.version.binding for key in found.plan.risks] == ["r0", "r1", "r2"]
    assert [(item.key.version.binding, why) for item, why in found.omitted] == [
        ("r3", ()),
        ("r4", ()),
    ]
    assert len(found.ranked) == 5


# C. Fitting


def with_used(**used):
    """The frozen amounts, with another simulated use."""
    changed = {n: replace(getattr(RESOURCES, n), used=v) for n, v in used.items()}
    return check_resources(replace(RESOURCES, **changed))


def three(checks=None, **more):
    checks = checks or check_resources(RESOURCES)
    return [qualified(f"r{i}", (9 - i, 10), resources=checks, **more) for i in range(3)]


def fitted(items, policy=POLICY):
    found = select(items, policy, count_words)
    return (len(found.plan.risks) if found.plan else 0), found


def test_three_checks_that_need_exactly_what_remains_fit():
    size, found = fitted(three())
    cost = next(c for c in found.plan.resources.checks if c.name == "cost_usd")
    assert (size, len(found.attempts)) == (3, 1)
    assert (cost.reserve, cost.remaining, cost.margin) == (Decimal("1.20"), Decimal("1.20"), 0)


def test_one_cost_unit_less_leaves_two():
    size, found = fitted(three(with_used(cost_usd=Decimal("0.81"))))
    assert size == 2
    first, second = found.attempts
    assert (first.reasons, second.reasons) == ((FitReason.RESOURCES_SHORT,), ())
    ((left_out, why),) = found.omitted
    assert (left_out.key.version.binding, why) == ("r2", (FitReason.RESOURCES_SHORT,))


@pytest.mark.parametrize("name", ["time_seconds", "cost_usd", "total_tokens", "requests"])
@pytest.mark.parametrize("size", [1, 2, 3])
def test_every_added_reserve_decides_the_size(name, size):
    amount = getattr(RESOURCES, name)
    used = amount.limit - size * amount.reserve
    assert fitted(three(with_used(**{name: used})))[0] == size
    unit = Decimal("0.01") if name == "cost_usd" else 1
    assert fitted(three(with_used(**{name: used + unit})))[0] == size - 1


def test_one_iteration_serves_all_three():
    last = RESOURCES.root_iterations.limit - 1
    size, found = fitted(three(with_used(root_iterations=last)))
    turns = next(c for c in found.plan.resources.checks if c.name == "root_iterations")
    assert (size, turns.reserve, turns.margin) == (3, 1, 0)


def test_feasible_alone_does_not_mean_feasible_together():
    checks = with_used(time_seconds=RESOURCES.time_seconds.limit - RESOURCES.time_seconds.reserve)
    assert all(check.status is ConditionStatus.ESTABLISHED for check in checks)
    assert fitted(three(checks))[0] == 1


def test_no_group_at_all():
    size, found = fitted(three(with_used(cost_usd=Decimal("1.61"))))
    assert (size, found.plan, len(found.attempts)) == (0, None, 3)
    assert module.fit_reasons(found.attempts[-1]) == (R.NO_CONFIRMED_FIT,)
    assert len(found.omitted) == 3


def test_a_missing_amount_never_establishes_a_fit():
    size, found = fitted(three(with_used(total_tokens=None)))
    assert size == 0
    assert {attempt.reasons for attempt in found.attempts} == {(FitReason.RESOURCES_UNKNOWN,)}


def test_a_missing_amount_of_a_lower_risk_leaves_the_leader():
    """The amounts belong to one snapshot, so only the message parts can differ by risk."""
    items = three()
    items[1] = replace(items[1], concern=FeedbackGap.TEXTS_NOT_NAMED)
    size, found = fitted(items)
    assert (size, [a.reasons for a in found.attempts]) == (
        1,
        [(FitReason.FEEDBACK_INCOMPLETE,)] * 2 + [()],
    )


def test_checks_judged_on_other_states_are_not_combined():
    items = three()
    items[2] = replace(items[2], end_id="another end")
    size, found = fitted(items)
    assert (size, found.attempts[0].reasons) == (2, (FitReason.DIFFERENT_STATES,))


@pytest.mark.parametrize("read", ["labels", "texts"])
def test_a_check_that_would_replace_what_another_reads_is_not_combined(read):
    items = three()
    items[0] = replace(items[0], temporaries=("shared",))
    items[1] = replace(items[1], concern=concern(1, **{read: "shared"}))
    size, found = fitted(items)
    assert (size, found.attempts[1].reasons) == (1, (FitReason.CHECKS_INTERFERE,))
    assert fitted([replace(items[0], temporaries=())])[0] == 0


def long_concern(name):
    return concern(200, labels=name)


def test_a_lower_risk_never_passes_over_a_leader_that_is_too_long():
    items = three()
    items[0] = replace(items[0], concern=long_concern("r0"))
    size, found = fitted(items)
    assert (size, len(found.attempts)) == (0, 3)
    assert module.fit_reasons(found.attempts[-1]) == (R.MESSAGE_TOO_LONG,)
    assert fitted(items[1:])[0] == 2  # they would have fitted without it


def test_a_smaller_group_is_tried_when_the_message_is_too_long():
    items = three()
    items[2] = replace(items[2], concern=long_concern("r2"))
    size, found = fitted(items)
    assert (size, found.attempts[0].reasons) == (2, (FitReason.MESSAGE_TOO_LONG,))
    assert found.attempts[1].tokens == count_words(found.attempts[1].message)
    assert found.attempts[1].tokens < found.attempts[0].tokens
    assert "`r2`" in found.attempts[0].message and "`r2`" not in found.plan.message


def test_the_whole_message_is_counted_at_the_limit():
    size = fitted(three())[1].plan.tokens
    exact = replace(POLICY, message_limit_tokens=size)
    below = replace(POLICY, message_limit_tokens=size - 1)
    assert fitted(three(), exact)[0] == 3
    assert fitted(three(), below)[0] == 2


def test_the_cap_and_the_limit_come_from_the_settings():
    assert fitted(three(), replace(POLICY, risks_per_message=1))[0] == 1


def test_other_failures_keep_their_reason_beside_the_length():
    items = [replace(three()[0], concern=long_concern("r0"), temporaries=())]
    found = fitted(items)[1]
    assert module.fit_reasons(found.attempts[-1]) == (R.MESSAGE_TOO_LONG, R.NO_CONFIRMED_FIT)


def test_a_failed_plan_allows_the_proposal(plain):
    policy = replace(POLICY, message_limit_tokens=1)
    found = judged(build_ledger(plain.trace.rows, policy))
    assert (found.action, found.reasons) == (ALLOW, (R.MESSAGE_TOO_LONG,))
    (row,) = found.rows
    assert (row.qualifies, row.record.action) == (True, ALLOW)
    assert (found.message, found.selected) == (None, ())


# The one hold


def test_a_used_hold_releases_the_next_answer_without_an_assessment(monkeypatch, plain):
    def fail(*_):
        raise AssertionError("the release must not wait for an analysis")

    monkeypatch.setattr(module, "answer_questions", fail)
    used = HoldState(RUN).after_suppression("proposal:0")
    found = judged(plain.ledger, hold=used)
    assert (found.action, found.reasons, found.hold_available) == (ALLOW, (R.ALREADY_HELD,), False)
    assert (found.message, found.selection) == (None, None)


def test_a_used_hold_does_not_turn_a_missing_answer_into_a_release():
    used = HoldState(RUN).after_suppression("proposal:0")
    assert judged(build(turn_of_blocks(None).rows), hold=used).action is NATIVE


def test_a_hold_state_of_another_run_is_refused(plain):
    with pytest.raises(ValueError, match="another run"):
        judged(plain.ledger, hold=HoldState("other"))


def test_the_simulated_amounts_can_be_replaced_by_the_caller(plain):
    short = replace(RESOURCES, requests=replace(RESOURCES.requests, used=1199))
    found = judged(plain.ledger, resources=short)
    assert (found.action, found.reasons) == (ALLOW, (R.NOT_FEASIBLE,))
    assert found.rows[0].record.budget_snapshot is short


def test_an_existing_sample_is_used_again(plain, held):
    sample = replace(held.selected[0].feasibility.sample)
    found = judged(plain.ledger, planned=[sample])
    (row,) = found.selected
    assert row.feasibility.sample is sample and row.feasibility.sample_reused
    asked = [r.position for r in found.selection.ranked[0].concern.records]
    assert asked == list(sample.positions)


# F. Generality


def new_labels(text):
    for old, new in (("plant", "metal"), ("animal", "gas"), ("mineral", "fluid")):
        text = text.replace(old, new)
    return text


def renamed_run(change):
    """The same run with every name, category and shown value changed together."""
    kept = [who for who, text in ROWS if category(text) != "animal"]
    pairs = [[a, b] for i, a in enumerate(kept) for b in kept[i + 1 :]]
    trace = MadeUpTrace({"args": ["data"], "kwargs": {"root_prompt": new_labels(TASK)}})
    shown = [
        (f"{TAG}rows = {ROWS}", {"rows": ROWS}),
        (CLASSIFY, {"marked": [[who, new_labels(kind)] for who, kind in marked(ROWS)]}),
        (GROUP, {"groups": UNSEEN}),
        (FILTER, {"kept": kept}),
    ]
    for code, values in shown:
        trace.block(change(code), **{change(name): value for name, value in values.items()})
    values = {"pairs": pairs, "lines": pairs_of(kept).split("\n")}
    trace.block(
        change(f"{PAIR}\n{SEND}"),
        captures=[pairs_of(kept)],
        **{change(name): value for name, value in values.items()},
    )
    trace.end_turn(selected=pairs_of(kept))
    return build(trace.rows)


def test_new_names_and_categories_keep_the_outcome(held):
    found = judged(renamed_run(lambda text: renamed(new_labels(text))))
    assert (found.action, found.reasons) == (held.action, held.reasons)
    (row,), (first,) = found.rows, held.rows
    assert (states(row), row.record.exposure) == (states(first), first.record.exposure)
    assert row.feasibility.sample.positions == first.feasibility.sample.positions
    assert row.result.version.binding != first.result.version.binding


@pytest.mark.parametrize("part", [module, feedback, intervention, reassess, tokens])
def test_the_code_holds_no_setting_and_no_case_value(part):
    source = open(part.__file__, encoding="utf-8").read()
    numbers = {
        str(value)
        for name in type(RESOURCES).__dataclass_fields__
        for value in vars(getattr(RESOURCES, name)).values()
        if value >= 10
    }
    numbers |= {
        str(POLICY.message_limit_tokens),
        str(POLICY.sampling_seed),
        POLICY.tokenizer.version,
    }
    for number in numbers | {POLICY.tokenizer.encoding, POLICY.tokenizer.cache_file}:
        assert not re.search(rf"(?<![\w.]){re.escape(number)}(?![\w.])", source)
