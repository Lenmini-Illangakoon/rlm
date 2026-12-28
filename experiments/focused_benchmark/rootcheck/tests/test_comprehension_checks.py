"""Checks inside comprehensions and generators, for Questions C and D (P0 §5.2, C-L8).

A comparison that could verify a stored category is never passed over because `zip`, `sorted`,
a slice or a filter stands around it. The same operations in unrelated code raise no concern.
"""

import pytest
from made_up_trace import POLICY, MadeUpTrace, build
from test_feasibility import (
    LATER,
    NO,
    OPEN,
    UNKNOWN,
    YES,
    amounts,
    make,
    statuses,
    two_open_rows,
    verifier_of,
)
from test_feasibility import R as WhyD
from test_risks import CLASSIFY, GROUP, TAG, TASK, UNSEEN, marked
from test_verification import ROWS, SECOND, audit, run, verify_all

from experiments.focused_benchmark.rootcheck.models import CoverageState
from experiments.focused_benchmark.rootcheck.verification import CheckReason, CheckStatus

COVERED, UNCHECKED = CoverageState.COVERED, CoverageState.UNCHECKED
UNSETTLED = CoverageState.INDETERMINATE
BOTH = "for (w, t), (v, k) in zip(rows, marked)"
OF = "of = dict(rows)\n"

RELEVANT = {
    "zip": f"x = [again(t) == k {BOTH}]",
    "zip-strict": f"x = [again(t) == k {BOTH[:-1]}, strict=True)]",
    "zip-items": "x = [again(r[1]) == m[1] for r, m in zip(rows, marked)]",
    "zip-numbered": "x = [again(t) == k for i, ((w, t), (v, k)) in enumerate(zip(rows, marked))]",
    "zip-kept-first": "both = list(zip(rows, marked))\nx = [again(t) == k for (w, t), (v, k) in both]",
    "zip-unpacked": "names, kinds = zip(*marked)\n"
    "x = [again(t) == k for (w, t), k in zip(rows, kinds)]",
    "zip-of-second-judgements": "seen = [again(t) for w, t in rows]\n"
    "x = [s == k for s, (v, k) in zip(seen, marked)]",
    "zip-beside-other-values": f"x = [(w, k, again(t) == k) {BOTH}]",
    "zip-typed-values": "typed = ['plant', 'animal', 'plant', 'plant', 'mineral']\n"
    "x = [a == k for a, (v, k) in zip(typed, marked)]",
    "generator-sum": f"x = sum(again(t) == k {BOTH})",
    "generator-all": f"x = all(again(t) == k {BOTH})",
    "generator-not-used": f"x = (again(t) == k {BOTH})",
    "set": f"x = {{w {BOTH} if again(t) != k}}",
    "dictionary": f"x = {{w: again(t) == k {BOTH}}}",
    "sorted": f"{OF}x = [again(of[w]) == k for w, k in sorted(marked)]",
    "sorted-by-category": f"{OF}x = [again(of[w]) == k for w, k in sorted(marked, key=lambda m: m[1])]",
    "slice-all": f"{OF}x = [again(of[w]) == k for w, k in marked[:]]",
    "slice-part": f"{OF}x = [again(of[w]) == k for w, k in marked[1:4]]",
    "slice-kept-first": f"{OF}part = marked[:3]\nx = [again(of[w]) == k for w, k in part]",
    "slice-of-sorted": f"{OF}x = [again(of[w]) == k for w, k in sorted(marked)[:3]]",
    "slice-chosen-by-order": f"{OF}ranked = sorted(marked, key=lambda m: m[1])\n"
    "x = [again(of[w]) == 'mineral' for w, k in ranked[:3]]",
    "slice-in-zip": "x = [again(t) == k for (w, t), (v, k) in zip(rows[:3], marked[:3])]",
    "filter": f"{OF}x = [again(of[w]) == k for w, k in marked if k == 'mineral']",
    "two-filters": f"{OF}x = [w for w, k in marked if k == 'mineral' if again(of[w]) != k]",
    "filter-in-zip": f"x = [again(t) == k {BOTH} if k == 'mineral']",
    "filter-then-its-name": f"x = [again(t) == 'mineral' {BOTH} if k == 'mineral']",
    "nested": f"{OF}x = [[again(of[w]) == k for w, k in marked if k == c] for c in ('plant',)]",
    "called-function": f"def look():\n    return [again(t) == k {BOTH}]\nx = look()",
}

UNRELATED = {
    "names-align": f"x = [w == v {BOTH}]",
    "text-length": f"x = [len(t) > 2 {BOTH}]",
    "category-tally": f"x = sum(k == 'mineral' {BOTH})",
    "category-filter": f"x = [w {BOTH} if k == 'mineral']",
    "name-filter": f"x = [w in ('a', 'b') {BOTH}]",
    "position": "x = [i == 2 for i, (w, k) in zip(range(5), marked)]",
    "classifier-again": f"x = [tag(t) == k {BOTH}]",
    "second-function-tally": f"x = sum(again(t) == 'plant' {BOTH})",
    "sorted-shown": "print(sorted(marked)[:3])",
    "sorted-lines": "x = [f'{w}: {k}' for w, k in sorted(marked)]",
    "sorted-names": "x = [w == 'a' for w, k in sorted(marked)]",
    "sorted-names-align": "x = [w == v for (w, t), (v, k) in zip(sorted(rows), sorted(marked))]",
    "slice-names-align": "x = [w == v for (w, t), (v, k) in zip(rows[1:], marked[1:])]",
    "slice-tally": "x = sum(k == 'plant' for w, k in marked[:3])",
    "slice-names": "x = [w != 'b' for w, k in marked[1:]]",
    "slice-neighbours": "x = [a[1] == b[1] for a, b in zip(marked, marked[1:])]",
    "source-only-zip": "x = [again(t) == s for (w, t), s in zip(rows, ['plant'] * 5)]",
    "source-only-sorted": "x = [again(t) == 'plant' for w, t in sorted(rows)]",
    "source-only-slice": "x = [t == 'z' for w, t in rows[:3]]",
}

NOT_RUN = {
    "function-not-called": f"def look():\n    return [again(t) == k {BOTH}]",
    "generator-not-called": f"def look():\n    return sum(again(t) == k {BOTH})",
    "branch-not-taken": f"if len(rows) > 9:\n    x = [again(t) == k {BOTH}]",
}


def check(code):
    return run((SECOND + code, {"x": UNSEEN}))


@pytest.mark.parametrize("code", RELEVANT.values(), ids=RELEVANT)
def test_a_possible_check_is_never_passed_over(code):
    row = check(code)
    assert (row.state, row.checked, row.matched) == (UNSETTLED, 0, 0)
    assert any(item.unknown_scope for item in row.checks)
    assert row.uncertainty


@pytest.mark.parametrize("code", UNRELATED.values(), ids=UNRELATED)
def test_unrelated_uses_raise_no_concern(code):
    row = check(code)
    assert row.state is UNCHECKED
    assert all(item.status is CheckStatus.NOT_A_CHECK for item in row.checks)


@pytest.mark.parametrize("code", NOT_RUN.values(), ids=NOT_RUN)
def test_code_that_never_ran_is_no_check(code):
    row = check(code)
    assert row.state is UNCHECKED
    assert not row.window.unresolved_ids
    assert all(CheckReason.FIXED_VALUE in item.reasons for item in row.checks)  # only the filter


def test_an_established_check_still_counts_beside_an_unread_one():
    """COVERED comes before INDETERMINATE in the order of v3.3 §6.3."""
    row = run(*audit(), (RELEVANT["zip"], {"x": UNSEEN}))
    assert row.state is COVERED


def test_a_loop_over_zip_is_followed_as_before():
    """A loop was read already. Its outcome is not tied to a record in this form."""
    code = f"same = []\n{BOTH}:\n    if k == 'mineral':\n        same.append((w, again(t) == k))"
    row = run((SECOND + code, {"same": [["a", True], ["d", True], ["e", True]]}))
    reasons = {reason for item in row.checks for reason in item.reasons}
    assert (row.state, reasons) == (
        UNSETTLED,
        {CheckReason.OUTCOME_NOT_VISIBLE, CheckReason.FIXED_VALUE},
    )


# Only the version that the check reads


@pytest.mark.parametrize(
    ("code", "states"),
    [
        ("zip(rows, marked)", [UNSETTLED, UNCHECKED]),
        ("zip(more, marked2)", [UNCHECKED, UNSETTLED]),
        ("zip(more[:2], marked2[:2])", [UNCHECKED, UNSETTLED]),
        ("zip(rows + more, marked + marked2)", [UNSETTLED, UNSETTLED]),
    ],
    ids=["first", "second", "part-of-second", "both"],
)
def test_only_the_version_that_is_read_is_affected(code, states):
    code = f"{SECOND}x = [again(t) == k for (w, t), (v, k) in {code}]"
    found = two_open_rows((code, {"x": UNSEEN})).assess()
    assert [row.later_state for row in found.rows] == states
    assert [row.state for row in found.rows] == [YES if s is UNCHECKED else OPEN for s in states]


def replaced(code, first, then):
    """An unread check of one result, then the classification is made again for the answer."""
    trace = MadeUpTrace({"args": ["data"], "kwargs": {"root_prompt": TASK}})
    trace.block(f"{TAG}rows = {first}", rows=first)
    trace.block(CLASSIFY, marked=marked(first))
    trace.block(SECOND + code, x=UNSEEN)
    trace.block(f"rows = {then}", rows=then)
    trace.block(CLASSIFY, marked=marked(then))
    trace.block(GROUP, groups=UNSEEN)
    return verify_all(trace)[-1]


def test_an_unread_check_of_other_records_does_not_reach_the_new_version():
    """Only `x` is in both, and it did not get its category from the fallback."""
    fresh = [["f", "zz"], ["g", "x"], ["h", "vv"]]
    row = replaced(RELEVANT["zip"], ROWS, fresh)
    assert row.state is UNCHECKED
    assert not row.window.unresolved_ids
    assert CheckReason.OTHER_VERSION in {why for item in row.checks for why in item.reasons}


def test_an_unread_check_that_might_transfer_stays_uncertain():
    """The source is typed again with the same texts, so the records may be the same."""
    assert replaced(RELEVANT["zip"], ROWS, [list(row) for row in ROWS]).state is UNSETTLED


def test_doubt_about_a_transfer_is_no_proof_of_another_version():
    one = verifier_of(make()).verifier
    made = one.made[0]
    assert one.could_apply(made)
    one.made[1] = None  # one record of the result has no known producer
    assert one.could_apply(made)


# The same rule for later checks in the turn


@pytest.mark.parametrize("form", ["zip", "sorted", "slice-part", "generator-sum", "filter"])
def test_question_d_uses_the_same_rule(form):
    case = make(later=[(SECOND + RELEVANT[form], {"x": UNSEEN})])
    row = case.row()
    assert (row.later_state, row.state) == (UNSETTLED, OPEN)
    assert row.reasons == (WhyD.LATER_CHECK_NOT_SETTLED,)
    assert statuses(row)[LATER] is UNKNOWN
    assert case.c.rows[0].state is UNCHECKED  # at the capture nothing had been checked


@pytest.mark.parametrize("form", ["names-align", "category-tally", "sorted-names", "slice-tally"])
def test_an_unrelated_later_comparison_leaves_d_alone(form):
    row = make(later=[(SECOND + UNRELATED[form], {"x": UNSEEN})]).row()
    assert (row.later_state, row.state) == (UNCHECKED, YES)


def test_an_unread_check_before_the_capture_is_seen_by_question_c():
    case = make(before=[(SECOND + RELEVANT["zip"], {"x": UNSEEN})])
    assert case.c.rows[0].state is UNSETTLED
    assert case.row().stopped_by == ("C", str(UNSETTLED))


def test_an_unread_later_check_never_hides_a_known_failure():
    case = make(later=[(SECOND + RELEVANT["zip"], {"x": UNSEEN})])
    used_up = amounts(total_tokens=("used", POLICY.simulated_resources.total_tokens.limit))
    row = case.row(resources=used_up)
    assert (row.state, statuses(row)[LATER]) == (NO, UNKNOWN)


def test_the_trace_builder_gives_one_turn():
    """The cases above rest on it."""
    trace = make().trace
    assert len(build(trace.rows).turns) == 1
