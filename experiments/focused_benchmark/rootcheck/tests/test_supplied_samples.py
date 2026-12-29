"""A sample that already exists is the one the frozen settings give, or it is refused (P0 §5.4)."""

from dataclasses import replace

import pytest
from made_up_trace import POLICY
from test_decide import count_words
from test_feasibility import make
from test_reassess import Held, resubmit
from test_two_classifiers import many
from test_two_classifiers import run as two_classifiers
from test_verification import CLASSIFY, ROWS, UNCHECKED, assessed, marked, only

from experiments.focused_benchmark.rootcheck.decide import decide
from experiments.focused_benchmark.rootcheck.models import SampleCompletion
from experiments.focused_benchmark.rootcheck.verification import verify

# Fourteen records fall back, so many sets of ten positions would be possible.
TEXTS = [[f"p{i}", f"v{i}"] for i in range(14)] + [["c", "y"], ["b", "x"]]


@pytest.fixture(scope="module")
def case():
    return make(rows=TEXTS)


@pytest.fixture(scope="module")
def drawn(case):
    (sample,) = case.assess().samples
    assert (len(sample.positions), sample.population) == (POLICY.sample_size_cap, 14)
    return sample


def unused(sample):
    return next(p for p in range(14) if p not in sample.positions)


WRONG = {
    "other-valid-positions": lambda s: {"positions": (unused(s), *s.positions[1:])},
    "other-order": lambda s: {"positions": s.positions[::-1]},
    "two-swapped": lambda s: {"positions": (s.positions[1], s.positions[0], *s.positions[2:])},
    "sorted": lambda s: {"positions": tuple(sorted(s.positions))},
    "repeated": lambda s: {"positions": (s.positions[1], *s.positions[1:])},
    "outside": lambda s: {"positions": (14, *s.positions[1:])},
    "too-many": lambda s: {"positions": (*s.positions, unused(s))},
    "too-few": lambda s: {"positions": s.positions[:-1]},
    "none": lambda s: {"positions": ()},
    "seed": lambda s: {"seed": s.seed + 1},
    "population": lambda s: {"population": s.population + 1},
}


def through_d(case, sample):
    return case.row(planned=[sample]).sample


def through_c(case, sample):
    (row, *_) = verify(case.prefix, case.extraction.rows, [sample])
    return row.sample


def through_the_record_of_c(case, sample):
    first, *others = case.c.rows
    return case.row(c=replace(case.c, rows=(replace(first, sample=sample), *others))).sample


def through_the_decision(case, sample):
    return decide(case.ledger, count_words, planned=[sample]).rows[0].feasibility.sample


ENTRIES = [through_d, through_c, through_the_record_of_c, through_the_decision]


@pytest.mark.parametrize("entry", ENTRIES)
def test_the_sample_of_the_frozen_settings_is_kept_as_it_was_given(case, drawn, entry):
    given = replace(drawn)
    assert given is not drawn
    assert entry(case, given) is given


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize("name", WRONG)
def test_every_other_sample_is_refused_wherever_it_enters(case, drawn, entry, name):
    wrong = replace(drawn, **WRONG[name](drawn))
    with pytest.raises(ValueError, match="does not fit"):
        entry(case, wrong)


@pytest.mark.parametrize("entry", ["c", "d"])
def test_two_different_samples_of_one_result_are_refused(case, drawn, entry):
    both = [drawn, replace(drawn, positions=drawn.positions[::-1])]
    for given in (both, both[::-1]):
        with pytest.raises(ValueError, match="two different samples"):
            if entry == "d":
                case.row(planned=given)
            else:
                verify(case.prefix, case.extraction.rows, given)
    assert case.row(planned=[drawn, drawn]).sample is drawn


def test_a_sample_of_another_version_or_classifier_is_left_aside(case, drawn):
    other = replace(drawn, version=replace(drawn.version, revision=99), positions=(1,))
    unknown = replace(drawn, candidate_id="another", positions=(2, 1))
    row = case.row(planned=[other, unknown])
    assert (row.sample, row.sample_reused) == (drawn, False)
    (first, *_) = verify(case.prefix, case.extraction.rows, [other, unknown])
    assert (first.sample, first.state) == (None, UNCHECKED)


def test_a_sample_of_an_unknown_population_cannot_be_accepted(case, drawn):
    row = replace(case.extraction.rows[0], fallback_positions=None)
    with pytest.raises(ValueError, match="does not fit"):
        verify(case.prefix, [row], [drawn])


def test_two_classifiers_of_one_version_keep_their_own_samples():
    ledger = many(13)
    first, other = [row.feasibility.sample for row in decide(ledger, count_words).rows]
    assert first.version == other.version and first.candidate_id != other.candidate_id
    again = decide(ledger, count_words, planned=[other, first])
    assert [row.feasibility.sample is s for row, s in zip(again.rows, (first, other), strict=True)]
    small = decide(two_classifiers(), count_words)
    one, two = [row.feasibility.sample for row in small.rows]
    assert set(one.positions) != set(two.positions)
    with pytest.raises(ValueError, match="does not fit"):
        decide(
            two_classifiers(), count_words, planned=[replace(two, candidate_id=one.candidate_id)]
        )


def test_a_follow_up_keeps_the_first_sample_beside_a_later_version():
    """The later result has other records. The held one is still checked on its own sample."""
    now = [*ROWS, ["f", "u"], ["g", "t"]]
    later = [(f"rows = {now}\n{CLASSIFY}", {"rows": now, "marked": marked(now)})]
    small = replace(POLICY, sample_size_cap=2)
    held = Held(later, small, end=resubmit)
    (risk,) = held.follow().risks
    (row,) = held.decision.selected
    assert risk.sample is row.feasibility.sample is risk.coverage.sample
    assert (risk.sample.population, risk.coverage.population) == (3, 3)
    assert risk.completion is SampleCompletion.NO
    assert decide(held.ledger, count_words, turn=1) == held.decision


def test_no_sample_means_that_none_was_requested(case):
    row = only(assessed((case.prefix, case.extraction, case.a, case.deriver)))
    assert (row.sample, row.sample_completion) == (None, SampleCompletion.NOT_APPLICABLE)
