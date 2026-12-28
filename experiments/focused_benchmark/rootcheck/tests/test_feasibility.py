"""Question D on made-up traces and made-up amounts: feasibility at CP5 (P0 §6, v3.3 §6.4)."""

import re
from dataclasses import replace
from decimal import Decimal, Inexact
from types import SimpleNamespace

import pytest
from made_up_trace import POLICY, MadeUpTrace, build
from test_risks import CLASSIFY, FILTER, GROUP, PAIR, SEND, TAG, TASK, UNSEEN, category, marked
from test_risks import start as begin
from test_verification import COMPARE, JUDGE, ROWS, SECOND, add, asked, audit, pairs_of

from experiments.focused_benchmark.rootcheck import feasibility
from experiments.focused_benchmark.rootcheck.candidates import extract_candidates
from experiments.focused_benchmark.rootcheck.dependence import RelevanceReason, assess_relevance
from experiments.focused_benchmark.rootcheck.derivation import derive_values
from experiments.focused_benchmark.rootcheck.feasibility import (
    HELPER_AUDIT,
    AuditMethod,
    Basis,
    Condition,
    ConditionStatus,
    FeasibilityReason,
    another_turn,
    assess_feasibility,
    check_resource,
    check_resources,
    combine_resources,
    judge,
    turn_end,
)
from experiments.focused_benchmark.rootcheck.ledger import ProposalPrefix, proposal_prefix
from experiments.focused_benchmark.rootcheck.models import (
    CoverageState,
    FeasibilityState,
    RelevanceState,
    ResourceAllowance,
    RiskState,
    SampleCompletion,
    SimulatedResources,
)
from experiments.focused_benchmark.rootcheck.risks import assess_risks
from experiments.focused_benchmark.rootcheck.verification import (
    Sample,
    assess_verification,
    plan_sample,
    verify,
)
from experiments.focused_benchmark.rootcheck.versions import Binding, ChangeReason

YES, NO = FeasibilityState.YES, FeasibilityState.NO
OPEN, SKIPPED = FeasibilityState.INDETERMINATE, FeasibilityState.NOT_EVALUATED
HOLDS, FAILS, UNKNOWN = (
    ConditionStatus.ESTABLISHED,
    ConditionStatus.FAILED,
    ConditionStatus.UNKNOWN,
)
R = FeasibilityReason
SOURCE, VERSION = Condition.SOURCE_AVAILABLE, Condition.VERSION_IDENTIFIABLE
METHOD, STATE = Condition.INDEPENDENT_METHOD, Condition.STATE_PRESERVED
TURN, AMOUNTS = Condition.ANOTHER_TURN, Condition.RESOURCES
LATER = Condition.NOT_RESOLVED_LATER
RESOURCES = POLICY.simulated_resources
NAMES = tuple(SimulatedResources.__dataclass_fields__)
UNCHECKED = CoverageState.UNCHECKED
SUBMIT = f"{PAIR}\n{SEND}"


class Case:
    """The assessments of the first proposal of a made-up trace, ready for Question D."""

    def __init__(self, trace, ledger=None, proposal=None, block_count=None):
        self.trace = trace
        self.ledger = ledger or build(trace.rows)
        self.proposal = proposal or self.ledger.proposals[0]
        self.prefix = proposal_prefix(self.ledger, self.proposal)
        self.deriver = derive_values(self.prefix)
        self.extraction = extract_candidates(self.prefix, self.deriver)
        self.a = assess_relevance(self.prefix, self.extraction, self.deriver)
        self.b = assess_risks(self.prefix, self.extraction, self.a, self.deriver)
        self.c = assess_verification(self.prefix, self.extraction, self.a, self.b)
        self.end = turn_end(self.ledger, self.proposal, block_count)

    def assess(self, a=None, b=None, c=None, **options):
        return assess_feasibility(
            self.prefix,
            options.pop("end", self.end),
            self.extraction,
            a or self.a,
            b or self.b,
            c or self.c,
            self.deriver,
            **options,
        )

    def row(self, **options):
        first, *others = self.assess(**options).rows
        assert all(row.state is SKIPPED for row in others)
        return first


def kept_of(rows):
    return [who for who, text in rows if category(text) != "animal"]


def write_answer(trace, rows=ROWS, submit=SUBMIT, name=str, **shown):
    """The answering block, with what the REPL would show after it."""
    kept = kept_of(rows)
    pairs = [[a, b] for i, a in enumerate(kept) for b in kept[i + 1 :]]
    values = {"pairs": pairs, "lines": pairs_of(kept).split("\n"), **shown}
    given = {name(key): value for key, value in values.items()}
    return trace.block(name(submit), captures=[pairs_of(kept)], **given)


def make(
    later=(),
    before=(),
    rows=ROWS,
    tag=TAG,
    submit=SUBMIT,
    name=str,
    after=None,
    loaded=None,
    **shown,
):
    """One turn: classify, group, filter and submit, with blocks before and after the answer.

    `name` renames the root's variables, `after` adds events once the turn has ended, and
    `loaded` is the context text.
    """
    trace = MadeUpTrace({"args": ["data"], "kwargs": {"root_prompt": TASK}})
    if loaded is not None:
        given = {"context_0": loaded, "context": loaded}
        trace.locals |= given
        trace.rows[-1]["event"]["locals"] |= given
    trace.block(name(f"{tag}rows = {rows}"), **{name("rows"): rows})
    trace.block(name(CLASSIFY), **{name("marked"): marked(rows)})
    for item in before:
        add(trace, *item)
    trace.block(name(GROUP), **{name("groups"): UNSEEN})
    trace.block(name(FILTER), **{name("kept"): kept_of(rows)})
    write_answer(trace, rows, submit, name, **shown)
    blocks = [add(trace, *item) for item in later]
    trace.end_turn(selected=pairs_of(kept_of(rows)))
    if after is not None:
        after(trace)
    case = Case(trace)
    case.later = blocks
    return case


@pytest.fixture(scope="module")
def plain():
    return make()


def statuses(row):
    return {condition: finding.status for condition, finding in row.conditions.items()}


def differing(row):
    return {c: s for c, s in statuses(row).items() if s is not HOLDS}


def amounts(**changes):
    """The frozen amounts with some fields changed: name=(field, value)."""
    return replace(
        RESOURCES,
        **{n: replace(getattr(RESOURCES, n), **{f: v}) for n, (f, v) in changes.items()},
    )


def with_state(assessment, **changes):
    return replace(assessment, rows=(replace(assessment.rows[0], **changes),))


# A. Order and outcomes


def test_all_conditions_established_give_yes(plain):
    row = plain.row()
    assert (row.state, row.stopped_by) == (YES, None)
    assert statuses(row) == dict.fromkeys(Condition, HOLDS)
    assert (row.reasons, row.missing, row.simulated) == ((), (), True)
    assert plain.c.rows[0].state is UNCHECKED


@pytest.mark.parametrize("condition", list(Condition))
def test_each_condition_decides_on_its_own(condition):
    every = dict.fromkeys(Condition, HOLDS)
    assert judge(every) is YES
    assert judge(every | {condition: FAILS}) is NO
    assert judge(every | {condition: UNKNOWN}) is OPEN


@pytest.mark.parametrize("failed", list(Condition))
def test_a_known_failure_comes_before_unknown_conditions(failed):
    assert judge(dict.fromkeys(Condition, UNKNOWN) | {failed: FAILS}) is NO


def test_a_missing_condition_is_never_passed_over():
    with pytest.raises(KeyError):
        judge(dict.fromkeys(list(Condition)[:-1], HOLDS))


@pytest.mark.parametrize("state", [s for s in RelevanceState if s is not RelevanceState.YES])
def test_skipped_when_question_a_is_not_yes(plain, state):
    row = plain.row(a=with_state(plain.a, state=state))
    assert (row.state, row.stopped_by) == (SKIPPED, ("A", str(state)))


@pytest.mark.parametrize("state", [s for s in RiskState if s is not RiskState.YES])
def test_skipped_when_question_b_is_not_yes(plain, state):
    row = plain.row(b=with_state(plain.b, state=state))
    assert (row.state, row.stopped_by) == (SKIPPED, ("B", str(state)))


@pytest.mark.parametrize("state", [s for s in CoverageState if s is not UNCHECKED])
def test_skipped_when_question_c_is_not_unchecked(plain, state):
    row = plain.row(c=with_state(plain.c, state=state))
    assert (row.state, row.stopped_by) == (SKIPPED, ("C", str(state)))
    assert (dict(row.conditions), row.sample, row.resources) == ({}, None, ())
    assert not row.simulated


def test_no_row_keeps_the_reason_of_question_a():
    rejected = TAG.replace('return "animal"', 'return "mineral"')
    found = make(tag=rejected).assess()
    assert (found.rows, found.state) == ((), SKIPPED)
    assert found.reason is RelevanceReason.EMPTY_CANDIDATE_SET


TWO_TAGS = TAG + (
    'def tag2(q):\n    if "z" in q:\n        return "mineral"\n    if "y" in q:\n'
    '        return "animal"\n    return "plant"\n'
)


MARKED2 = [[w, "mineral" if "z" in t else "animal" if "y" in t else "plant"] for w, t in ROWS]
CLASSIFY2 = CLASSIFY.replace("marked", "marked2").replace("tag(", "tag2(")


def test_a_result_that_question_a_stopped_keeps_its_own_place():
    before = [(CLASSIFY2, {"marked2": MARKED2}), ("for w, k in marked2:\n    print(w)", {})]
    found = make(tag=TWO_TAGS, before=before).assess()
    assert [row.state for row in found.rows] == [YES, SKIPPED]
    assert found.rows[1].stopped_by[0] == "A"


def two_open_rows(later):
    """One classifier fills two lists, and both decide who is in the answer."""
    first, second = ROWS[:3], ROWS[3:]
    trace = begin(rows=first)
    trace.block(f"more = {second}", more=second)
    trace.block(CLASSIFY, marked=marked(first))
    again = CLASSIFY.replace("marked", "marked2").replace("rows", "more")
    trace.block(again, marked2=marked(second))
    both = f"{GROUP}\nfor who, kind in marked2:\n    groups[who].add(kind)"
    trace.block(both, groups=UNSEEN)
    trace.block(FILTER, kept=kept_of(ROWS))
    write_answer(trace)
    add(trace, *later)
    trace.end_turn(selected=pairs_of(kept_of(ROWS)))
    return Case(trace)


def test_two_open_rows_keep_separate_samples_and_outcomes():
    """Only the second result loses its labels before CP5."""
    case = two_open_rows(("marked2 = []", {"marked2": []}))
    assert [row.state for row in case.c.rows] == [UNCHECKED, UNCHECKED]
    found = case.assess()
    first, other = found.rows
    assert (first.state, other.state) == (YES, NO)
    assert other.reasons == (R.STORED_LABELS_GONE,)
    assert first.sample.version != other.sample.version
    assert found.samples == (first.sample, other.sample)
    assert combine_resources([row.resources for row in found.rows]).risks == 2


# B. Resources


UNIT = {name: Decimal("0.01") if name == "cost_usd" else 1 for name in NAMES}


@pytest.mark.parametrize("name", NAMES)
def test_equality_passes_and_one_unit_below_fails(name):
    amount = getattr(RESOURCES, name)
    at = amount.limit - amount.reserve
    equal = check_resource(name, amount.limit, at, amount.reserve)
    assert (equal.status, equal.remaining, equal.margin) == (HOLDS, amount.reserve, 0)
    below = check_resource(name, amount.limit, at + UNIT[name], amount.reserve)
    assert (below.status, below.margin) == (FAILS, -UNIT[name])
    above = check_resource(name, amount.limit, at - UNIT[name], amount.reserve)
    assert (above.status, above.margin) == (HOLDS, UNIT[name])


@pytest.mark.parametrize("name", NAMES)
def test_one_short_resource_gives_no(plain, name):
    amount = getattr(RESOURCES, name)
    short = amount.limit - amount.reserve + UNIT[name]
    row = plain.row(resources=amounts(**{name: ("used", short)}))
    expected = {AMOUNTS: FAILS} | ({TURN: FAILS} if name == "root_iterations" else {})
    assert (row.state, differing(row)) == (NO, expected)
    assert R.RESERVE_NOT_COVERED in row.reasons


@pytest.mark.parametrize("name", NAMES)
def test_resources_at_the_reserve_give_yes(plain, name):
    amount = getattr(RESOURCES, name)
    row = plain.row(resources=amounts(**{name: ("used", amount.limit - amount.reserve)}))
    assert row.state is YES
    (check,) = [check for check in row.resources if check.name == name]
    assert check.margin == 0


@pytest.mark.parametrize("field", ["limit", "used", "reserve"])
@pytest.mark.parametrize("name", NAMES)
def test_an_unknown_amount_is_indeterminate_and_never_zero(plain, name, field):
    row = plain.row(resources=amounts(**{name: (field, None)}))
    expected = {AMOUNTS: UNKNOWN} | ({TURN: UNKNOWN} if name == "root_iterations" else {})
    assert (row.state, differing(row)) == (OPEN, expected)
    assert row.reasons == (R.AMOUNT_UNKNOWN,)
    (check,) = [check for check in row.resources if check.name == name]
    assert (check.margin, getattr(check, field)) == (None, None)


def test_a_shortfall_beside_an_unknown_amount_gives_no(plain):
    row = plain.row(resources=amounts(time_seconds=("used", None), requests=("used", 1199)))
    assert (row.state, row.conditions[AMOUNTS].reasons) == (NO, (R.RESERVE_NOT_COVERED,))


def test_costs_are_compared_exactly():
    third = Decimal("0.1")
    equal = check_resource("cost_usd", Decimal("0.3"), third + third, third)
    assert (equal.status, equal.margin) == (HOLDS, 0)  # 0.3 - 0.2 is below 0.1 in floats
    tiny = Decimal("0.000000000001")
    short = check_resource("cost_usd", Decimal("2.00"), Decimal("1.60") + tiny, Decimal("0.40"))
    assert (short.status, short.margin) == (FAILS, -tiny)


def test_amounts_are_never_rounded():
    with pytest.raises(TypeError, match="exact"):
        check_resource("cost_usd", 2.0, Decimal("0.80"), Decimal("0.40"))
    with pytest.raises(Inexact):
        check_resource("cost_usd", Decimal("1e30"), Decimal("1e-30"), Decimal("0.40"))


def test_the_current_turn_is_not_subtracted_again(plain):
    """29 of 30 used, the current turn included, leaves exactly one."""
    row = plain.row(resources=amounts(root_iterations=("used", 29)))
    (check,) = [check for check in row.resources if check.name == "root_iterations"]
    assert (row.state, check.remaining, check.margin) == (YES, 1, 0)


@pytest.mark.parametrize(("used", "holds"), [(28, True), (29, True), (30, False)])
def test_both_iteration_checks_read_one_remaining_count(plain, used, holds):
    """Of 30 iterations, the use already includes the current turn. Nothing is taken off twice."""
    row = plain.row(resources=amounts(root_iterations=("used", used)))
    (check,) = [item for item in row.resources if item.name == "root_iterations"]
    assert (check.limit, check.remaining) == (30, 30 - used)
    expected = HOLDS if holds else FAILS
    assert (statuses(row)[TURN], statuses(row)[AMOUNTS]) == (expected, expected)
    together = combine_resources([row.resources] * 3)
    (shared,) = [item for item in together.checks if item.name == "root_iterations"]
    assert (shared.remaining, shared.reserve, shared.status) == (30 - used, 1, expected)


def test_no_remaining_iteration_gives_no(plain):
    row = plain.row(resources=amounts(root_iterations=("used", 30)))
    assert (row.state, row.conditions[TURN].reasons) == (NO, (R.NO_TURN_LEFT,))
    without_reserve = check_resource("root_iterations", 30, 30, 0)
    assert another_turn(without_reserve) is FAILS


def test_separate_requests_count_separately(plain):
    """Three records need three audit requests and one root request."""
    single = AuditMethod(batched=False)
    for left, expected in ((4, YES), (3, NO)):
        row = plain.row(resources=amounts(requests=("used", 1200 - left)), method=single)
        (check,) = [check for check in row.resources if check.name == "requests"]
        assert (check.reserve, row.state) == (4, expected)
        assert plain.row(resources=amounts(requests=("used", 1200 - left))).state is YES


def combined(count, **changes):
    return combine_resources([check_resources(amounts(**changes))] * count)


def reserves(found):
    return {check.name: check.reserve for check in found.checks}


def test_combined_reserves_add_up_but_share_one_iteration():
    assert reserves(combined(3)) == {
        "time_seconds": 900,
        "cost_usd": Decimal("1.20"),
        "total_tokens": 300_000,
        "requests": 6,
        "root_iterations": 1,
    }
    assert reserves(combined(1)) == {n: getattr(RESOURCES, n).reserve for n in NAMES}


def test_three_checks_need_exactly_the_remaining_cost():
    found = combined(3)
    (cost,) = [check for check in found.checks if check.name == "cost_usd"]
    assert (found.risks, found.status, cost.margin) == (3, HOLDS, 0)


@pytest.mark.parametrize("name", [name for name in NAMES if name != "root_iterations"])
def test_combined_equality_and_shortfall(name):
    amount = getattr(RESOURCES, name)
    at = amount.limit - 2 * amount.reserve
    assert combined(2, **{name: ("used", at)}).status is HOLDS
    short = combined(2, **{name: ("used", at + UNIT[name])})
    assert short.status is FAILS
    assert [check.name for check in short.checks if check.status is FAILS] == [name]


def test_checks_that_fit_alone_may_not_fit_together(plain):
    given = amounts(cost_usd=("used", Decimal("1.30")))
    row = plain.row(resources=given)
    assert row.state is YES
    assert combine_resources([row.resources] * 2).status is FAILS
    assert combine_resources([row.resources]).status is HOLDS


def test_one_last_iteration_is_enough_for_several_checks():
    assert combined(3, root_iterations=("used", 29)).status is HOLDS
    assert combined(3, root_iterations=("used", 30)).status is FAILS


def test_combined_unknown_amounts_stay_unknown():
    found = combined(2, time_seconds=("reserve", None))
    (time,) = [check for check in found.checks if check.name == "time_seconds"]
    assert (found.status, time.reserve, time.margin) == (UNKNOWN, None, None)
    known = check_resources(RESOURCES)
    unknown = check_resources(amounts(time_seconds=("reserve", None)))
    for order in ([known, unknown], [unknown, known]):
        assert combine_resources(order).status is UNKNOWN


def test_combining_needs_checks_against_the_same_resources():
    with pytest.raises(ValueError, match="at least one"):
        combine_resources([])
    with pytest.raises(ValueError, match="different resources"):
        combine_resources(
            [check_resources(RESOURCES), check_resources(amounts(requests=("used", 21)))]
        )
    with pytest.raises(ValueError, match="iteration reserve"):
        combine_resources(
            [check_resources(RESOURCES), check_resources(amounts(root_iterations=("reserve", 2)))]
        )


def test_amounts_come_from_the_settings_and_are_marked_as_simulated(plain):
    row = plain.row()
    for check in row.resources:
        amount = getattr(RESOURCES, check.name)
        assert ResourceAllowance(check.limit, check.used, check.reserve) == amount
        assert check.simulated and check.unit
    bases = {c: finding.basis for c, finding in row.conditions.items()}
    simulated = {c for c, basis in bases.items() if basis is Basis.SIMULATED_RESOURCES}
    assert simulated == {TURN, AMOUNTS}
    assert all(row.conditions[c].evidence_ids == () for c in simulated)
    assert row.policy_revision == POLICY.revision


def test_totals_of_the_finished_run_change_nothing(plain):
    def spent(trace):
        usage = {"total_cost": 99.0, "total_tokens": 10**9, "requests": 10**6}
        trace.emit("actual_return", content="x", model="m", execution_time=1e9, usage_summary=usage)
        trace.emit("run_return", node=None, content="x", native_usage=usage)
        host = {"seq": 1, "kind": "run_end", "usage": usage}
        trace.rows.append({"source": "host", "event": host})

    assert make(after=spent).assess() == plain.assess()


# C. Evidence and state


def test_source_text_may_remain_in_what_the_harness_loaded():
    """The list is gone, but the loaded context still has every line."""
    text = "\n".join(f"{who} || {t}" for who, t in ROWS)
    assert make(later=[("rows = []", {"rows": []})], loaded=text).row().state is YES
    short = text.replace("|| w", "|| other")
    row = make(later=[("rows = []", {"rows": []})], loaded=short).row()
    assert (row.state, row.reasons) == (NO, (R.SOURCE_GONE,))


def test_source_overwritten_later_in_the_turn_gives_no():
    case = make(later=[("rows = []", {"rows": []})])
    row = case.row()
    assert (row.state, differing(row)) == (NO, {SOURCE: FAILS})
    assert case.c.rows[0].state is UNCHECKED  # as it was at capture


def test_one_missing_source_text_is_enough():
    some = [row for row in ROWS if row[1] != "w"]
    row = make(later=[(f"rows = {some}", {"rows": some})]).row()
    assert (row.state, row.reasons) == (NO, (R.SOURCE_GONE,))


def test_source_that_another_name_keeps_is_available():
    before = [("spare = rows", {"spare": ROWS})]
    row = make(before=before, later=[("rows = []", {"rows": []})]).row()
    assert row.state is YES


@pytest.mark.parametrize(
    "later",
    [
        ("rows = iter(rows)", {"rows": UNSEEN}),
        ("rows = {len(t): t for w, t in rows}", {"rows": {}}),
        ("rows = '; '.join(t for w, t in rows)", {"rows": "z; x; y; w; v"}),
    ],
    ids=["unobserved", "keys-left-out", "inside-another-text"],
)
def test_uncertain_source_is_indeterminate(later):
    row = make(later=[later]).row()
    assert (row.state, differing(row)) == (OPEN, {SOURCE: UNKNOWN})
    assert row.reasons == (R.SOURCE_NOT_SHOWN,)
    assert row.missing == (SOURCE,)


def test_state_without_a_snapshot_is_indeterminate(plain):
    facts = plain.end.ledger.block_facts
    blank = replace(facts[-1], names_after=None)
    ledger = replace(plain.end.ledger, block_facts=(*facts[:-1], blank))
    row = plain.row(end=replace(plain.end, ledger=ledger))
    assert row.state is OPEN
    assert differing(row) == {SOURCE: UNKNOWN, METHOD: UNKNOWN, STATE: UNKNOWN}
    assert row.reasons == (R.STATE_NOT_RECORDED,)


def verifier_of(case):
    rows = case.extraction.rows[:1]
    state = feasibility.EndState(case.prefix, case.end, rows)
    sample = plan_sample(rows[0].candidate_id, rows[0].version, rows[0].fallback_positions, POLICY)
    answer = feasibility.Slice(case.prefix, case.deriver)
    return feasibility.RowFeasibility(
        state, 0, rows[0], case.b.rows[0], sample, answer, HELPER_AUDIT
    )


def test_a_record_with_only_some_of_its_texts_is_uncertain(plain):
    one = verifier_of(plain)
    one.verifier.texts[0] = {"z", "a text that is nowhere"}
    assert one.record_source(0) is UNKNOWN
    one.verifier.texts[0] = {"a text that is nowhere"}
    assert one.record_source(0) is FAILS


def test_version_is_established_or_uncertain_but_never_assumed(plain):
    one = verifier_of(plain)
    assert one.version().status is HOLDS
    one.verifier.made[3] = None
    assert one.version().reasons == (R.RECORD_NOT_IDENTIFIED,)
    one.verifier.labels = None
    assert (one.version().status, one.version().reasons) == (UNKNOWN, (R.LABELS_NOT_FOLLOWED,))


def test_equal_texts_do_not_identify_a_record():
    twins = [["a", "z"], ["b", "x"], ["c", "y"], ["d", "z"], ["e", "v"]]
    one = verifier_of(make(rows=twins))
    assert one.version().status is HOLDS  # each is tied to its place in the source
    one.verifier.made[0] = replace(one.verifier.made[0], records=None)
    assert one.version().reasons == (R.RECORD_NOT_IDENTIFIED,)
    one.verifier.made[0] = replace(one.verifier.made[4], records=None)
    one.verifier.texts[0] = {"v"}
    assert not one.is_identified(0)


def test_a_result_made_again_has_no_stored_labels_of_this_version():
    """The new list holds equal categories. Equal values do not make it the same version."""
    row = make(later=[(CLASSIFY, {"marked": marked(ROWS)})]).row()
    assert (row.state, differing(row)) == (NO, {METHOD: FAILS})
    assert row.reasons == (R.STORED_LABELS_GONE,)


def test_an_alias_keeps_the_stored_labels():
    before = [("spare = marked", {"spare": marked(ROWS)})]
    row = make(before=before, later=[("marked = []", {"marked": []})]).row()
    assert row.state is YES


def test_labels_changed_in_an_unfollowed_way_are_uncertain():
    code = "marked.sort(key=lambda item: item[0])"
    row = make(later=[(code, {"marked": marked(ROWS)})]).row()
    assert row.state is OPEN
    assert R.STORED_LABELS_NOT_SHOWN in row.reasons


@pytest.mark.parametrize(
    "code",
    [
        "kinds = []\nfor who, kind in marked:\n    kinds.append(kind)",
        "kinds = [kind for who, kind in marked]",
    ],
    ids=["followed", "origin-lost"],
)
def test_labels_kept_in_another_form_are_uncertain(code):
    """All of them remain, but not in the known place of each record."""
    kinds = [kind for _, kind in marked(ROWS)]
    row = make(later=[(f"{code}\nmarked = []", {"kinds": kinds, "marked": []})]).row()
    assert (row.state, differing(row)) == (OPEN, {METHOD: UNKNOWN})
    assert row.reasons == (R.STORED_LABELS_NOT_SHOWN,)


def test_method_needs_a_recognised_helper(plain):
    assert statuses(plain.row())[METHOD] is HOLDS
    row = plain.row(method=AuditMethod(helper="ask_someone"))
    assert (row.state, differing(row)) == (NO, {METHOD: FAILS})
    assert row.reasons == (R.HELPER_NOT_RECOGNISED,)


def test_method_needs_the_task_to_list_every_category(plain, monkeypatch):
    task = feasibility.read_specification(plain.ledger)
    monkeypatch.setattr(feasibility, "read_specification", lambda ledger: replace(task, lists=()))
    row = plain.row()
    assert (row.state, row.reasons) == (OPEN, (R.CRITERIA_NOT_SHOWN,))


@pytest.mark.parametrize("change", ["incomplete", "not-closed"])
def test_an_incomplete_category_list_is_uncertain_and_no_failure(plain, monkeypatch, change):
    """A missing list shows no infeasibility. A lost helper or lost categories do."""
    task = feasibility.read_specification(plain.ledger)
    lists = [
        replace(found, items=found.items[1:])
        if change == "incomplete"
        else replace(found, closed=False)
        for found in task.lists
    ]
    monkeypatch.setattr(
        feasibility, "read_specification", lambda ledger: replace(task, lists=tuple(lists))
    )
    row = plain.row()
    assert (row.state, row.reasons) == (OPEN, (R.CRITERIA_NOT_SHOWN,))
    lost = plain.row(method=AuditMethod(helper="ask_someone"))
    assert (lost.state, lost.reasons) == (NO, (R.HELPER_NOT_RECOGNISED,))


def test_classifier_that_may_ask_a_helper_leaves_the_method_open(plain, monkeypatch):
    monkeypatch.setattr(feasibility, "uses_helper", lambda program, definition_id: True)
    row = plain.row()
    assert (row.state, row.reasons) == (OPEN, (R.MAY_REPEAT_CLASSIFIER,))


def test_temporary_values_get_free_names(plain):
    row = plain.row()
    assert row.temporaries == HELPER_AUDIT.temporaries
    assert not set(row.temporaries) & set(plain.end.ledger.block_facts[-1].names_after)


def test_a_taken_name_is_replaced_by_a_free_one():
    taken = HELPER_AUDIT.temporaries[0]
    row = make(before=[(f"{taken} = 1\n{taken}_2 = 2", {taken: 1, f"{taken}_2": 2})]).row()
    assert row.state is YES
    assert row.temporaries[0] == f"{taken}_3"


@pytest.mark.parametrize("name", ["lines", "kept", "marked", "rows", "answer"])
def test_a_method_that_must_replace_a_needed_value_gives_no(plain, name):
    row = plain.row(method=AuditMethod(temporaries=(name,), fixed_names=True))
    assert (row.state, differing(row)) == (NO, {STATE: FAILS})
    assert (row.reasons, row.temporaries) == ((R.NEEDED_VALUE_OVERWRITTEN,), ())


def test_a_fixed_name_that_nothing_needs_is_safe():
    case = make(before=[("note = 1", {"note": 1})])
    row = case.row(method=AuditMethod(temporaries=("note", "fresh"), fixed_names=True))
    assert row.state is YES


def test_a_fixed_name_whose_object_has_another_name_is_safe():
    case = make(before=[("spare = marked", {"spare": marked(ROWS)})])
    assert case.row(method=AuditMethod(temporaries=("spare",), fixed_names=True)).state is YES


def test_unknown_aliasing_of_a_replaced_name_stays_uncertain():
    code = "if len(rows) > 9:\n    note = kept\nelse:\n    note = marked"
    case = make(later=[(code, {"note": marked(ROWS)})])
    row = case.row(method=AuditMethod(temporaries=("note",), fixed_names=True))
    assert (row.state, row.conditions[STATE].reasons) == (OPEN, (R.ALIAS_NOT_SETTLED,))
    assert statuses(case.row())[STATE] is HOLDS  # with free names it does not matter


def test_an_unproven_name_is_uncertain_also_when_nothing_else_shares_it(plain):
    one = verifier_of(plain)
    objects = plain.end.ledger.repl["marked"].object_ids
    for reasons, expected in [
        ((), (FAILS, R.NEEDED_VALUE_OVERWRITTEN)),
        (tuple(ChangeReason)[:1], (UNKNOWN, R.ALIAS_NOT_SETTLED)),
    ]:
        one.state.ledger = SimpleNamespace(repl={"marked": Binding(objects, reasons)})
        assert one.conflict("marked") == expected


OTHER = 'answer["content"] = "none"\n'


def later_text(code=OTHER, **shown):
    """A later block that writes another submission text without a new ready flag."""
    trace = make().trace
    selection = trace.rows.pop()["event"]
    begun = trace.emit("python_start", code=code, phase="execution")
    trace.write(begun, "content", "none")
    trace.result(begun, **shown)
    trace.turn, trace.blocks_in_turn = 0, selection["code_block_count"] + 1
    trace.end_turn(selected=selection["selected"])
    return Case(trace)


def test_a_replaced_answer_can_be_written_again_from_its_inputs():
    assert later_text().row().state is YES


def test_a_replaced_answer_without_its_inputs_is_lost():
    case = later_text(f"lines = []\n{OTHER}", lines=[])
    row = case.row()
    assert (row.state, differing(row)) == (NO, {STATE: FAILS})
    assert row.reasons == (R.ANSWER_STATE_LOST,)
    assert case.c.rows[0].state is UNCHECKED


def test_a_replaced_answer_with_doubtful_inputs_is_uncertain():
    row = later_text(f"other = [lines]\nother[0].sort()\n{OTHER}", other=[["x"]]).row()
    assert (row.state, row.conditions[STATE].reasons) == (OPEN, (R.ANSWER_STATE_NOT_SETTLED,))


def test_inputs_lost_after_the_capture_do_not_matter_while_the_text_remains():
    assert make(later=[("lines = []", {"lines": []})]).row().state is YES


# D. Later in the same turn


def test_a_later_check_that_covers_the_scope_gives_no():
    case = make(later=audit())
    row = case.row()
    assert (row.state, differing(row)) == (NO, {LATER: FAILS})
    assert (row.reasons, row.later_state) == ((R.LATER_SAME_TURN_CHECK,), CoverageState.COVERED)
    assert row.later_check_ids
    assert case.later[1] in row.conditions[LATER].evidence_ids  # the block that compares
    assert set(row.conditions[LATER].evidence_ids) <= set(row.evidence_ids)
    assert set(case.later) <= set(row.later_event_ids)
    c = case.c.rows[0]
    assert (c.state, c.checked, c.sample) == (UNCHECKED, 0, None)
    assert not set(case.later) & set(c.evidence_ids)


def test_a_check_after_the_capture_in_the_same_block_counts_as_later():
    seen = [[i, "mineral" if t in "vwz" else "unsure"] for i, (_, t) in enumerate(ROWS)]
    same = [[0, True], [3, True], [4, True]]
    case = make(submit=f"{SUBMIT}{SECOND}{JUDGE}\n{COMPARE}", seen=seen, same=same)
    assert case.c.rows[0].state is UNCHECKED
    row = case.row()
    assert (row.state, row.reasons) == (NO, (R.LATER_SAME_TURN_CHECK,))


def test_a_later_helper_check_counts():
    row = make(later=asked()).row()
    assert (row.state, row.reasons) == (NO, (R.LATER_SAME_TURN_CHECK,))


@pytest.mark.parametrize(
    "later",
    [
        [("ok = len(pairs) == len(kept) * (len(kept) - 1) // 2\nprint(ok)", {"ok": True})],
        [("print(marked)", {"stdout": "...\n"})],
        [("for who, kind in marked:\n    print(who, kind)", {"stdout": "...\n"})],
        [
            (
                "from collections import Counter\nprint(Counter(k for w, k in marked))",
                {"stdout": "x\n"},
            )
        ],
        [
            (
                JUDGE.replace("again(", "tag("),
                {"seen": [[i, category(t)] for i, (_, t) in enumerate(ROWS)]},
            ),
            (COMPARE, {"same": [[0, True], [3, True], [4, True]]}),
        ],
    ],
    ids=["unrelated", "print", "view", "tally", "classifier-again"],
)
def test_a_later_action_that_is_no_check_resolves_nothing(later):
    row = make(later=later).row()
    assert (row.state, statuses(row)[LATER], row.later_state) == (YES, HOLDS, UNCHECKED)


def test_a_later_check_of_another_version_resolves_nothing():
    """The root classifies other texts and checks those. The first result stays unchecked."""
    fresh = [[who, "zz" if text == "z" else text] for who, text in ROWS]
    judge_new = SECOND.replace("[vwz]", "[vwz]+") + JUDGE
    seen = [[i, "mineral" if t[0] in "vwz" else "unsure"] for i, (_, t) in enumerate(fresh)]
    case = make(
        before=[("spare = marked\nspare_rows = rows", {"spare": marked(ROWS), "spare_rows": ROWS})],
        later=[
            (f"rows = {fresh}\n{CLASSIFY}", {"rows": fresh, "marked": marked(fresh)}),
            (judge_new, {"seen": seen}),
            (COMPARE, {"same": [[0, True], [3, True], [4, True]]}),
        ],
    )
    row = case.row()
    assert row.later_state is not CoverageState.COVERED
    assert R.LATER_SAME_TURN_CHECK not in row.reasons and row.state is not NO


def test_a_later_partial_check_is_not_taken_as_resolution():
    some = COMPARE.replace("        same", "        if i < 4:\n            same")
    row = make(later=[audit()[0], (some, {"same": [[0, True], [3, True]]})]).row()
    assert (row.state, differing(row)) == (OPEN, {LATER: UNKNOWN})
    assert (row.reasons, row.later_state) == ((R.LATER_CHECK_NOT_FULL,), CoverageState.PARTIAL)


@pytest.mark.parametrize(
    ("state", "status"),
    [
        (CoverageState.UNCHECKED, HOLDS),
        (CoverageState.COVERED, FAILS),
        (CoverageState.PARTIAL, UNKNOWN),
        (CoverageState.FAILED, UNKNOWN),
        (CoverageState.INCONCLUSIVE, UNKNOWN),
        (CoverageState.INDETERMINATE, UNKNOWN),
    ],
)
def test_what_each_later_state_means(state, status):
    assert feasibility.LATER[state][0] is status
    assert set(feasibility.LATER) == set(CoverageState) - {CoverageState.NOT_EVALUATED}


def test_a_later_mismatch_is_not_a_resolution():
    replies = "0. mineral\n3. plant\n4. mineral"
    row = make(later=asked(replies, same=[[0, True], [3, False], [4, True]])).row()
    assert (row.state, row.reasons) == (OPEN, (R.LATER_CHECK_DISAGREES,))


def test_a_later_place_that_cannot_be_followed_is_uncertain():
    code = "same = [again(rows[i][1]) == marked[i][1] for i in range(len(rows))]"
    row = make(later=[(f"{SECOND}{code}", {"same": [True, False, False, True, True]})]).row()
    assert (row.state, row.reasons) == (OPEN, (R.LATER_CHECK_NOT_SETTLED,))


@pytest.mark.parametrize("later", [(), (("print(kept)", {}),), ((SECOND, {}),)])
def test_the_later_state_is_that_of_question_c_at_the_turn_end(later):
    """The same Question C, with the turn end in place of the capture."""
    case = make(later=later)
    end = case.end
    window = ProposalPrefix(end.proposal_id, end.end_id, end.block_id, end.ledger)
    (expected,) = verify(window, case.extraction.rows)
    assert case.row().later_state is expected.state


def test_a_later_check_that_cannot_be_read_is_uncertain():
    """C-L8, corrected: a genuine check in this form was not seen, which gave D `YES`."""
    code = f"{SECOND}same = [again(t) == k for (w, t), (v, k) in zip(rows, marked)]"
    row = make(later=[(code, {"same": [True, False, False, True, True]})]).row()
    assert (row.later_state, row.state) == (CoverageState.INDETERMINATE, OPEN)
    assert row.reasons == (R.LATER_CHECK_NOT_SETTLED,)


# Partial, contradicting, undecided and unread later checks
HELPER_REPLY = "0. mineral\n3. {}\n4. mineral"


@pytest.mark.parametrize(
    ("later", "state"),
    [
        (
            [
                audit()[0],
                (
                    COMPARE.replace("        same", "        if i < 4:\n            same"),
                    {"same": [[0, True], [3, True]]},
                ),
            ],
            CoverageState.PARTIAL,
        ),
        (
            asked(HELPER_REPLY.format("plant"), same=[[0, True], [3, False], [4, True]]),
            CoverageState.FAILED,
        ),
        (
            [("same = [k == again(t) for (w, t), (v, k) in zip(rows, marked)]", {"same": [True]})],
            CoverageState.INDETERMINATE,
        ),
    ],
    ids=["partial", "failed", "unread"],
)
def test_a_known_failure_comes_before_an_open_later_check(later, state):
    if state is CoverageState.INDETERMINATE:
        later = [(SECOND + later[0][0], later[0][1])]
    case = make(later=later)
    row = case.row()
    assert (row.later_state, row.state) == (state, OPEN)
    short = case.row(resources=amounts(requests=("used", RESOURCES.requests.limit)))
    assert (short.state, short.later_state) == (NO, state)
    assert case.c.rows[0].state is UNCHECKED


def test_the_period_after_the_capture_is_recorded():
    """What produced the result comes earlier, so it is no evidence for this condition."""
    case = make(later=[("note = 1", {"note": 1})])
    row = case.row()
    order = {event.id: event.seq for event in case.ledger.events}
    cited = row.conditions[LATER].evidence_ids
    assert set(cited) == {row.capture_id, *row.later_event_ids}
    assert min(order[i] for i in cited) == order[row.capture_id]
    assert max(order[i] for i in cited) == order[row.end_id]
    assert row.version.event not in cited
    assert [block.id for block in row.later_blocks] == [case.end.block_id, case.later[0]]
    assert row.later_gaps == ()


def test_a_skipped_row_has_no_later_period(plain):
    row = plain.row(c=with_state(plain.c, state=CoverageState.COVERED))
    assert (row.later_blocks, row.later_gaps, row.later_event_ids) == ((), (), ())


def without(trace, *kinds_from_end):
    """The trace without these rows. The numbers of the others stay as recorded."""
    kept = [
        row for i, row in enumerate(trace.rows, 1) if i - len(trace.rows) - 1 not in kinds_from_end
    ]
    trace.rows[:] = kept
    return Case(trace)


NOTE = ("note = 1", {"note": 1})


def test_a_lost_block_at_the_end_of_the_turn_is_uncertain():
    """Rows from the end: selection, result, start."""
    row = without(make(later=[NOTE]).trace, -2, -3).row()
    assert (row.state, row.later_state) == (OPEN, UNCHECKED)
    assert row.reasons == (R.LATER_EVIDENCE_MISSING,)
    assert [gap.reason for gap in row.later_gaps] == ["MISSING_BLOCK"]


def test_a_lost_block_within_the_later_period_is_uncertain():
    row = without(make(later=[NOTE, NOTE]).trace, -4, -5).row()
    assert (row.state, row.later_state) == (OPEN, CoverageState.INDETERMINATE)
    assert row.reasons == (R.LATER_CHECK_NOT_SETTLED,)
    assert row.later_gaps


def test_a_later_block_without_a_result_is_uncertain():
    row = without(make(later=[NOTE]).trace, -2).row()
    assert row.state is OPEN
    assert R.LATER_EVIDENCE_MISSING in row.reasons


def test_full_coverage_counts_also_when_something_else_is_missing():
    row = without(make(later=[*audit(), NOTE]).trace, -2, -3).row()
    assert (row.state, row.later_state) == (NO, CoverageState.COVERED)


# Before native selection, as in Step 10


def live(case):
    """The same evidence without the selection event, and the number of blocks in the reply."""
    ledger = build(
        [row for row in case.trace.rows if row["event"]["kind"] != "iteration_selection"]
    )
    assert (ledger.proposals, ledger.turns[0].selection_id) == ((), None)
    return ledger, len(ledger.turns[0].block_ids)


@pytest.mark.parametrize("later", [(), (NOTE,), tuple(audit())], ids=["none", "other", "check"])
def test_the_selection_event_is_not_needed(later):
    """All four questions give the same result when that event does not exist yet."""
    recorded = make(later=later)
    ledger, count = live(recorded)
    case = Case(recorded.trace, ledger, recorded.proposal, count)
    assert not case.end.lost
    assert (case.a, case.b, case.c) == (recorded.a, recorded.b, recorded.c)
    assert case.assess() == recorded.assess()


def test_without_a_selection_event_the_number_of_blocks_is_needed(plain):
    ledger, count = live(plain)
    with pytest.raises(ValueError, match="number of code blocks"):
        turn_end(ledger, plain.proposal)
    row = plain.row(end=turn_end(ledger, plain.proposal, block_count=count + 1))
    assert row.reasons == (R.LATER_EVIDENCE_MISSING,)


def test_what_native_selection_chose_plays_no_part(plain):
    trace = make().trace
    trace.rows[-1]["event"] |= {"selected": "something else", "response": "none"}
    assert Case(trace).assess() == plain.assess()


def test_the_next_turn_cannot_change_the_assessment(plain):
    def go_on(trace):
        for item in [("rows = []\nlines = []", {"rows": [], "lines": []}), *audit()]:
            add(trace, *item)
        trace.end_turn()

    case = make(after=go_on)
    assert case.assess() == plain.assess()
    assert case.end.end_id == plain.end.end_id


def test_evidence_after_the_turn_is_refused(plain):
    with pytest.raises(ValueError, match="after CP5"):
        plain.assess(end=replace(plain.end, ledger=plain.ledger))


def test_parts_of_another_capture_are_refused(plain):
    with pytest.raises(ValueError, match="another capture"):
        plain.assess(end=replace(plain.end, capture_id="other"))
    with pytest.raises(ValueError, match="different proposals"):
        plain.assess(end=replace(plain.end, proposal_id="other"))
    with pytest.raises(ValueError, match="other rows"):
        plain.assess(c=with_state(plain.c, candidate_id="other"))


def test_assessing_d_leaves_the_earlier_assessments_alone(plain):
    before = (plain.a, plain.b, plain.c, plain.extraction)
    copies = tuple(replace(item) for item in before)
    plain.assess()
    assert (plain.a, plain.b, plain.c, plain.extraction) == copies


def test_the_record_names_both_evidence_boundaries():
    case = make(later=[("note = 1", {"note": 1})])
    row = case.row()
    known = [event.id for event in case.end.ledger.events]
    assert (row.capture_id, row.end_id) == (case.prefix.capture_id, known[-1])
    assert case.later[0] in row.later_event_ids
    assert set(row.evidence_ids) <= set(known)
    assert case.ledger.turns[0].selection_id not in known


# E. Sampling and generality


def test_a_planned_sample_is_drawn_once_and_kept(plain):
    first = plain.assess()
    (sample,) = first.samples
    row = plain.extraction.rows[0]
    assert sample == plan_sample(row.candidate_id, row.version, row.fallback_positions, POLICY)
    again = plain.assess(planned=first.samples)
    assert again.rows[0].sample is sample
    assert (first.rows[0].sample_reused, again.rows[0].sample_reused) == (False, True)


def test_an_existing_sample_is_never_drawn_again(plain, monkeypatch):
    (sample,) = plain.assess().samples
    turned = replace(sample, positions=sample.positions[::-1])
    monkeypatch.setattr(feasibility, "plan_sample", lambda *_: pytest.fail("drawn again"))
    assert plain.row(planned=[turned]).sample is turned
    requested = with_state(plain.c, sample=turned)
    assert plain.row(c=requested).sample is turned


def test_a_sample_of_another_version_is_not_used(plain):
    (sample,) = plain.assess().samples
    other = replace(sample, version=replace(sample.version, revision=99))
    row = plain.row(planned=[other])
    assert (row.sample, row.sample_reused) == (sample, False)


def test_a_sample_that_does_not_fit_is_refused(plain):
    (sample,) = plain.assess().samples
    for wrong in (
        replace(sample, positions=(0, 1, 3)),
        replace(sample, positions=(0, 3)),
        replace(sample, seed=1),
        replace(sample, population=9),
    ):
        with pytest.raises(ValueError, match="does not fit"):
            plain.row(planned=[wrong])
    with pytest.raises(ValueError, match="two different samples"):
        plain.row(planned=[sample, replace(sample, positions=sample.positions[::-1])])


def test_planning_requests_and_verifies_nothing(plain):
    row = plain.row()
    assert isinstance(row.sample, Sample)
    c = plain.c.rows[0]
    assert (c.sample, c.sample_completion) == (None, SampleCompletion.NOT_APPLICABLE)
    assert (c.checked, c.state, row.later_state) == (0, UNCHECKED, UNCHECKED)


def test_a_large_population_is_sampled_up_to_the_cap():
    rows = [[f"p{i}", f"v{i}"] for i in range(14)] + [["c", "y"], ["b", "x"]]
    row = make(rows=rows).row()
    assert (row.state, row.sample.population) == (YES, 14)
    assert len(row.sample.positions) == POLICY.sample_size_cap


NEW_NAMES = {
    "marked": "store",
    "tag": "sorter",
    "rows": "entries",
    "groups": "bins",
    "kept": "chosen",
    "pairs": "couples",
    "lines": "texts",
    "who": "person",
    "kind": "sort",
}


def renamed(text):
    pattern = rf"\b({'|'.join(NEW_NAMES)})\b"
    return re.sub(pattern, lambda found: NEW_NAMES[found[0]], text)


def test_renamed_code_gives_the_same_result(plain):
    row, other = plain.row(), make(name=renamed).row()
    assert other.version.binding == "store" != row.version.binding
    assert (other.state, statuses(other)) == (row.state, statuses(row))
    assert other.sample.positions == row.sample.positions
    assert other.resources == row.resources


def test_the_module_holds_no_amount_or_case_value():
    source = open(feasibility.__file__, encoding="utf-8").read()
    for name in NAMES:
        for value in vars(getattr(RESOURCES, name)).values():
            assert value < 10 or not re.search(rf"\b{value}\b", source)
    assert str(POLICY.sampling_seed) not in source
