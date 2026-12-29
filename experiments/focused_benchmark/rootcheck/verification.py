"""Question C: was this risk checked for this version? (P0 §5, v3.3 §3.5, §6.3, Step 6)
A check needs a second judgement from the source text without the stored category, a
comparison, and a visible outcome per record. Doubt leaves the row open. A match never
proves a category right, and a mismatch only shows disagreement.
"""

import ast
import random
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from enum import StrEnum
from functools import cached_property
from typing import Any

from .candidates import AttributionStatus, Extraction, ResultRow
from .dependence import Relevance, RelevanceReason, Slice
from .derivation import Comparison as Agreement
from .evaluator import CONTAINERS, Unknown, holds
from .identity import same_record
from .independence import (
    Disclosure,
    Entry,
    Method,
    common_keywords,
    content,
    disclosure,
    entries,
    entry_of,
    is_version_of,
    names_every,
    relation,
    rests_on_content,
    same_code,
    uses_helper,
    words,
)
from .ledger import ProposalPrefix
from .marks import Marks, bare, leaves
from .models import (
    CoverageState,
    Policy,
    RelevanceState,
    ResultVersion,
    RiskState,
    SampleCompletion,
)
from .provenance import (
    EQUALITY,
    UNKNOWN_ORIGIN,
    Comparison,
    Followed,
    Judgement,
    Provenance,
    Reply,
    ReplyPart,
    Selected,
    Stored,
    marks_of,
)
from .risks import Risks
from .screening import Meeting, Place, Screen
from .search import SearchGapReason, search_window
from .versions import BlockFacts, BlockStatus

# The one risk type in scope, and the records it covers.
RISK = "FALLBACK_CLASSIFICATION"
SCOPE = "fallback-attributed classifications stored in the result version"


class Verdict(StrEnum):
    """What one comparison establishes for the records it names."""

    MATCHED = "MATCHED"  # An independent judgement agrees.
    MISMATCHED = "MISMATCHED"  # An independent judgement disagrees.
    INCONCLUSIVE = "INCONCLUSIVE"  # An independent attempt gave no category.
    UNCERTAIN = "UNCERTAIN"  # Cannot tell whether it is a check.
    NOT_A_CHECK = "NOT_A_CHECK"  # Shown not to be an applicable check.


class CheckStatus(StrEnum):
    """Whether one place in the code counts as a check."""

    COUNTS = "COUNTS"  # Gave a matched, mismatched or inconclusive result.
    NOT_A_CHECK = "NOT_A_CHECK"  # Shown not to be an applicable check.
    UNRESOLVED = "UNRESOLVED"  # Cannot be settled.


class CheckReason(StrEnum):
    """Why a place is not a check, or cannot be settled."""

    # Not a check
    PRODUCER_REPEATED = "PRODUCER_REPEATED"  # The original classifier judged again.
    PREDICATE_REUSED = "PREDICATE_REUSED"  # The classifier's own test was reused.
    SAME_FALLBACK = "SAME_FALLBACK"  # Another function's default, same category.
    LABEL_SHOWN = "LABEL_SHOWN"  # The judgement could see the stored category.
    SENT_TO_HELPER = "SENT_TO_HELPER"  # Chosen by category and sent; not compared.
    ONLY_STORED_CATEGORIES = "ONLY_STORED_CATEGORIES"  # Stored labels compared together.
    FIXED_VALUE = "FIXED_VALUE"  # A filter, a count or a tally.
    OTHER_VERSION = "OTHER_VERSION"  # Concerns another version of the result.
    # Unresolved
    STATEMENT_NOT_FOLLOWED = "STATEMENT_NOT_FOLLOWED"  # Unsupported, failed or not shown to run.
    GIVEN_TO_UNKNOWN_CODE = "GIVEN_TO_UNKNOWN_CODE"  # Passed to code that cannot be read.
    FORM_NOT_SUPPORTED = "FORM_NOT_SUPPORTED"  # It does not fit P0 §5.1.
    LABELS_NOT_FOLLOWED = "LABELS_NOT_FOLLOWED"  # Stored categories could not be traced.
    ORIGIN_UNKNOWN = "ORIGIN_UNKNOWN"  # The judgement's origin cannot be traced.
    VERSION_UNRESOLVED = "VERSION_UNRESOLVED"  # Version equivalence is not shown.
    RECORD_UNRESOLVED = "RECORD_UNRESOLVED"  # Which source record is not settled.
    METHOD_NOT_VISIBLE = "METHOD_NOT_VISIBLE"  # The second method cannot be read.
    KEYWORDS_SHARED = "KEYWORDS_SHARED"  # It may ask what the classifier asked.
    NOT_FROM_CONTENT = "NOT_FROM_CONTENT"  # No positive text test gave the judgement.
    TEXT_NOT_MATCHED = "TEXT_NOT_MATCHED"  # Same source text is not shown.
    TYPED_JUDGEMENT = "TYPED_JUDGEMENT"  # Nothing shows how the root reached it.
    HELPER_EVIDENCE_MISSING = "HELPER_EVIDENCE_MISSING"  # The helper's reply is not recorded.
    CRITERIA_NOT_SHOWN = "CRITERIA_NOT_SHOWN"  # The prompt omits some category.
    DISCLOSURE_UNCLEAR = "DISCLOSURE_UNCLEAR"  # The prompt may have shown stored labels.
    ITEM_MAPPING_UNRESOLVED = "ITEM_MAPPING_UNRESOLVED"  # Which record it answers is unclear.
    ALTERED_LABEL = "ALTERED_LABEL"  # Compared label differs from the stored one.
    DIFFERS_IN_SPELLING_ONLY = "DIFFERS_IN_SPELLING_ONLY"  # Unequal only in case or punctuation.
    OUTCOME_NOT_VISIBLE = "OUTCOME_NOT_VISIBLE"  # No visible result for the record.
    EVIDENCE_DISAGREES = "EVIDENCE_DISAGREES"  # A snapshot contradicts derived values.
    # No decisive judgement
    NO_CATEGORY_GIVEN = "NO_CATEGORY_GIVEN"  # The judgement gave no category.


class Uncertainty(StrEnum):
    """What kind of evidence is missing when a row is `INDETERMINATE` (v3.3 §8.3)."""

    UNSUPPORTED_OPERATION = "UNSUPPORTED_OPERATION"  # Unsupported, or not shown to finish.
    MISSING_EVIDENCE = "MISSING_EVIDENCE"  # A needed record is absent.
    UNCERTAIN_INDEPENDENCE = "UNCERTAIN_INDEPENDENCE"  # Independence is not established.
    UNRESOLVED_ITEM_MAPPING = "UNRESOLVED_ITEM_MAPPING"  # Records cannot be matched.
    UNCERTAIN_VERSION = "UNCERTAIN_VERSION"  # Version or label is not settled.
    UNCERTAIN_OUTCOME = "UNCERTAIN_OUTCOME"  # The comparison result is not settled.
    INCOMPLETE_VISIBILITY = "INCOMPLETE_VISIBILITY"  # Part of the window is not recorded.
    UNKNOWN_POPULATION = "UNKNOWN_POPULATION"  # The affected records are unknown.


# Which kind of missing evidence each open reason stands for.
UNCERTAINTY = {
    CheckReason.STATEMENT_NOT_FOLLOWED: Uncertainty.UNSUPPORTED_OPERATION,
    CheckReason.GIVEN_TO_UNKNOWN_CODE: Uncertainty.UNSUPPORTED_OPERATION,
    CheckReason.FORM_NOT_SUPPORTED: Uncertainty.UNSUPPORTED_OPERATION,
    CheckReason.HELPER_EVIDENCE_MISSING: Uncertainty.MISSING_EVIDENCE,
    CheckReason.ORIGIN_UNKNOWN: Uncertainty.UNCERTAIN_INDEPENDENCE,
    CheckReason.METHOD_NOT_VISIBLE: Uncertainty.UNCERTAIN_INDEPENDENCE,
    CheckReason.KEYWORDS_SHARED: Uncertainty.UNCERTAIN_INDEPENDENCE,
    CheckReason.NOT_FROM_CONTENT: Uncertainty.UNCERTAIN_INDEPENDENCE,
    CheckReason.TYPED_JUDGEMENT: Uncertainty.UNCERTAIN_INDEPENDENCE,
    CheckReason.CRITERIA_NOT_SHOWN: Uncertainty.UNCERTAIN_INDEPENDENCE,
    CheckReason.DISCLOSURE_UNCLEAR: Uncertainty.UNCERTAIN_INDEPENDENCE,
    CheckReason.RECORD_UNRESOLVED: Uncertainty.UNRESOLVED_ITEM_MAPPING,
    CheckReason.TEXT_NOT_MATCHED: Uncertainty.UNRESOLVED_ITEM_MAPPING,
    CheckReason.ITEM_MAPPING_UNRESOLVED: Uncertainty.UNRESOLVED_ITEM_MAPPING,
    CheckReason.LABELS_NOT_FOLLOWED: Uncertainty.UNCERTAIN_VERSION,
    CheckReason.VERSION_UNRESOLVED: Uncertainty.UNCERTAIN_VERSION,
    CheckReason.ALTERED_LABEL: Uncertainty.UNCERTAIN_VERSION,
    CheckReason.OUTCOME_NOT_VISIBLE: Uncertainty.UNCERTAIN_OUTCOME,
    CheckReason.EVIDENCE_DISAGREES: Uncertainty.UNCERTAIN_OUTCOME,
    CheckReason.DIFFERS_IN_SPELLING_ONLY: Uncertainty.UNCERTAIN_OUTCOME,
}


class CoverageReason(StrEnum):
    """Why Question C has its state."""

    MISMATCH_ESTABLISHED = "MISMATCH_ESTABLISHED"  # At least one established disagreement.
    WHOLE_SCOPE_MATCHED = "WHOLE_SCOPE_MATCHED"  # Every affected record matched.
    PROPER_SUBSET_MATCHED = "PROPER_SUBSET_MATCHED"  # Only some affected records matched.
    NO_DECISIVE_RESULT = "NO_DECISIVE_RESULT"  # An independent attempt decided nothing.
    NO_CHECK_IN_COMPLETE_WINDOW = "NO_CHECK_IN_COMPLETE_WINDOW"  # Full window, no check.
    POPULATION_UNKNOWN = "POPULATION_UNKNOWN"  # Affected records are not established.
    WINDOW_INCOMPLETE = "WINDOW_INCOMPLETE"  # A check could have been missed.
    CHECK_UNRESOLVED = "CHECK_UNRESOLVED"  # A possible check is not settled.
    POSSIBLE_CONTRADICTION = "POSSIBLE_CONTRADICTION"  # An open comparison came out unequal.


class VersionBasis(StrEnum):
    """How a check's version relates to the version under assessment."""

    STORED = "STORED"  # The check read the applicable version itself.
    TRANSFERRED = "TRANSFERRED"  # Another version, same record, unchanged.
    OTHER_VERSION = "OTHER_VERSION"  # The check does not apply to this version.
    UNRESOLVED = "UNRESOLVED"  # Cannot tell whether it applies.


# Sampling (P0 §5.4 and §8)


@dataclass(frozen=True)
class Sample:
    """A requested audit. It is kept as selected and never drawn again."""

    candidate_id: str
    version: ResultVersion
    positions: tuple[int, ...]  # zero-based, in the records list
    population: int  # number of affected records
    seed: int


def plan_sample(
    candidate_id: str, version: ResultVersion, population: Collection[int], policy: Policy
) -> Sample:
    """Draw from the known affected records. Drawing a sample checks nothing."""
    if not population:
        raise ValueError("a sample needs a known and non-empty population")
    # Count each affected record only once.
    indices = sorted(set(population))
    chosen = random.Random(policy.sampling_seed).sample(
        indices, min(policy.sample_size_cap, len(indices))
    )
    return Sample(candidate_id, version, tuple(chosen), len(indices), policy.sampling_seed)


def supplied_sample(
    row: ResultRow, population: Collection[int] | None, known: Iterable[Sample], policy: Policy
) -> Sample | None:
    """The existing sample of this classifier and version, as the caller gave it, or None.

    It must be the one that the frozen settings give for the affected records. The new draw only
    checks it and never takes its place.
    """
    own = [s for s in known if (s.candidate_id, s.version) == (row.candidate_id, row.version)]
    if not own:
        return None
    if any(sample != own[0] for sample in own):
        raise ValueError("two different samples exist for one result version")
    if not population or own[0] != plan_sample(row.candidate_id, row.version, population, policy):
        raise ValueError("the existing sample does not fit the affected records")
    return own[0]


# States


@dataclass(frozen=True)
class Outcomes:
    """Record positions by what the established and unresolved comparisons say about them."""

    matched: frozenset[int] = frozenset()
    mismatched: frozenset[int] = frozenset()
    inconclusive: frozenset[int] = frozenset()
    uncertain: frozenset[int] = frozenset()
    contradicted: frozenset[int] = frozenset()  # an unresolved comparison came out unequal

    @property
    def decisive(self) -> frozenset[int]:
        return self.matched | self.mismatched


def coverage(
    population: frozenset[int] | None, found: Outcomes, complete: bool
) -> tuple[CoverageState, tuple[CoverageReason, ...]]:
    """Apply the v3.3 §6.3 precedence. `complete` is False when a check could have been missed.
    Open questions give INDETERMINATE before PARTIAL, INCONCLUSIVE or UNCHECKED.
    """
    if population is None:
        return CoverageState.INDETERMINATE, (CoverageReason.POPULATION_UNKNOWN,)
    if not population:
        raise ValueError("a known empty population has nothing to verify")
    # A match elsewhere never cancels an established mismatch.
    if found.mismatched & population:
        return CoverageState.FAILED, (CoverageReason.MISMATCH_ESTABLISHED,)
    contradicted = found.contradicted & population
    if found.matched >= population and not contradicted:
        return CoverageState.COVERED, (CoverageReason.WHOLE_SCOPE_MATCHED,)
    rest = population - found.matched
    open_reasons = (
        (CoverageReason.POSSIBLE_CONTRADICTION, bool(contradicted)),
        (CoverageReason.CHECK_UNRESOLVED, bool(rest & found.uncertain)),
        (CoverageReason.WINDOW_INCOMPLETE, bool(rest) and not complete),
    )
    reasons = tuple(reason for reason, applies in open_reasons if applies)
    if reasons:
        return CoverageState.INDETERMINATE, reasons
    if found.matched & population:
        return CoverageState.PARTIAL, (CoverageReason.PROPER_SUBSET_MATCHED,)
    if found.inconclusive & population:
        return CoverageState.INCONCLUSIVE, (CoverageReason.NO_DECISIVE_RESULT,)
    return CoverageState.UNCHECKED, (CoverageReason.NO_CHECK_IN_COMPLETE_WINDOW,)


def sample_completion(sample: Sample | None, found: Outcomes, complete: bool) -> SampleCompletion:
    """Whether the requested audit was carried out, whatever it found (v3.3 §6.3 rule 3)."""
    if sample is None:
        return SampleCompletion.NOT_APPLICABLE
    # A completed sample is not the same as full coverage.
    missing = frozenset(sample.positions) - found.decisive
    if not missing:
        return SampleCompletion.YES
    known = missing - found.uncertain if complete else frozenset()
    return SampleCompletion.NO if known else SampleCompletion.UNKNOWN


# Records


@dataclass(frozen=True)
class CandidateCheck:
    """One place in the code that is, or could be, a check, with all of its outcomes."""

    id: str  # event of the block, with the source position
    status: CheckStatus
    reasons: tuple[CheckReason, ...]
    method: str | None  # FUNCTION, HELPER, or None when there is no second judgement
    version_basis: tuple[VersionBasis, ...]
    outcomes: Outcomes
    unknown_scope: bool  # it could concern any record
    outside: int  # records compared that do not carry this risk
    evidence_ids: tuple[str, ...]


class WindowStatus(StrEnum):
    """Whether absence of a check can be judged."""

    COMPLETE = "COMPLETE"  # All recorded and every place settled.
    UNRESOLVED_OPERATION = "UNRESOLVED_OPERATION"  # All is recorded, not all is settled.
    MISSING_EVIDENCE = "MISSING_EVIDENCE"  # Evidence is absent from the window.


class Reading(StrEnum):
    """How far each block of the window could be read."""

    READ = "READ"  # The whole block was read.
    READ_TO_CAPTURE = "READ_TO_CAPTURE"  # The rest of the block came after the answer.
    NOT_COMPILED = "NOT_COMPILED"  # The REPL ran none of it.
    UNREADABLE = "UNREADABLE"  # The code cannot be parsed.


@dataclass(frozen=True)
class InspectedBlock:
    """One block that Question C looked at."""

    id: str
    status: BlockStatus
    reading: Reading


@dataclass(frozen=True)
class WindowGap:
    """Missing evidence where a check could have been."""

    reason: SearchGapReason
    event_id: str | None


@dataclass(frozen=True)
class Window:
    """The evidence that Question C read for one result, up to the capture.

    A check of an equal earlier version could transfer, so the search begins where the
    classifier was first defined with the same text, and not only where the result was made.
    """

    start_id: str | None  # the block that produced the result, None when that is not settled
    searched_from_id: str
    end_id: str  # the effective capture
    status: WindowStatus
    blocks: tuple[InspectedBlock, ...]
    candidate_ids: tuple[str, ...]  # every place that is, or could be, a check
    unresolved_ids: tuple[str, ...]  # those of them that the evidence does not settle
    gaps: tuple[WindowGap, ...]


@dataclass(frozen=True)
class CoverageRow:
    """Question C for one result version, risk and scope. Unknown counts stay None."""

    candidate_id: str
    version: ResultVersion | None
    risk: str
    scope: str
    state: CoverageState
    reasons: tuple[CoverageReason, ...]
    stopped_by: tuple[str, str] | None  # the earlier question and its outcome
    population: int | None
    checked: int | None  # records with a decisive independent comparison
    matched: int | None
    mismatched: int | None
    inconclusive: int | None
    unchecked: int | None  # known to have no independent comparison
    uncertain: int | None
    checks: tuple[CandidateCheck, ...]
    matching_check_ids: tuple[str, ...]  # checks that matched an affected record
    planned_sample_size: int | None
    sample: Sample | None
    sample_completion: SampleCompletion
    uncertainty: tuple[Uncertainty, ...]  # empty unless the state is INDETERMINATE
    window: Window | None  # None when the question was not evaluated
    evidence_ids: tuple[str, ...]

    @property
    def window_gaps(self) -> tuple[SearchGapReason, ...]:
        gaps = self.window.gaps if self.window else ()
        return tuple(sorted({gap.reason for gap in gaps}))


@dataclass(frozen=True)
class Coverage:
    """Question C for one proposal."""

    proposal_id: str
    rows: tuple[CoverageRow, ...]
    state: CoverageState | None  # NOT_EVALUATED when there is no row, otherwise per row
    reason: RelevanceReason | None


@dataclass(frozen=True)
class Finding:
    """What one comparison says. `positions` is None when it could concern any record."""

    verdict: Verdict
    positions: frozenset[int] | None = frozenset()
    reason: CheckReason | None = None
    method: str | None = None
    basis: VersionBasis | None = None
    unequal: bool = False  # an unresolved comparison that was not seen to match
    evidence_ids: tuple[str, ...] = ()


class Doubt(Exception):
    """Something needed for a check is not established."""

    def __init__(self, reason: CheckReason):
        super().__init__(reason)
        self.reason = reason


class NoCheck(Exception):
    """The evidence shows that a comparison is no independent check."""

    def __init__(self, reason: CheckReason):
        super().__init__(reason)
        self.reason = reason


class RowVerifier:
    """Reads every comparison and every possible check for one result version."""

    def __init__(self, behind: Slice, provenance: Provenance, index: int, row: ResultRow):
        self.behind, self.provenance, self.index, self.row = behind, provenance, index, row
        self.program, self.ledger = behind.program, behind.ledger
        self.original = row.candidate_id
        definition = self.program.catalogue.definitions[self.original]
        self.categories = {item.text for item in definition.returns}
        self.default = next(item.text for item in definition.returns if item.unconditional)
        self.asked: dict[Reply, dict[Entry, Disclosure]] = {}
        self.labels = provenance.labels.get(index)
        self.made = [self.producer(label) for label in self.labels or ()]
        self.texts = [
            {text for text in (made.arguments if made else ()) if isinstance(text, str)}
            for made in self.made
        ]

    def producer(self, label: Any) -> Judgement | None:
        """The call that made a stored category, or None when that is not settled."""
        made = [m for m in marks_of(label) if isinstance(m, Judgement)]
        return made[0] if len(made) == 1 else None

    @cached_property
    def every_text(self) -> frozenset[str]:
        """The words of every source text. They only show where a check could be."""
        return frozenset(words(text) for texts in self.texts for text in texts)

    # One comparison

    def read(self, comparison: Comparison) -> Finding | None:
        """None when neither side holds a category of this result, in any version."""
        sides = [
            (comparison.left, marks_of(comparison.left)),
            (comparison.right, marks_of(comparison.right)),
        ]
        held = [self.holds_label(marks) for _, marks in sides]
        if not any(held):
            return None
        evidence = self.evidence(comparison.block_id)
        stored = [any(isinstance(m, Stored) for m in marks) for _, marks in sides]
        first = 0 if held[0] and (stored[0] or not held[1] or not stored[1]) else 1
        (label, label_marks), (other, other_marks) = sides[first], sides[1 - first]
        try:
            positions, basis, reason = self.records(label_marks)
        except NoCheck as found:
            return Finding(
                Verdict.NOT_A_CHECK,
                reason=found.reason,
                basis=VersionBasis.OTHER_VERSION,
                evidence_ids=evidence,
            )
        except Doubt as found:
            positions, basis, reason = None, VersionBasis.UNRESOLVED, found.reason
        method = self.method_of(other_marks)
        replies = [m.reply for m in other_marks if isinstance(m, ReplyPart)]
        evidence = tuple(sorted({*evidence, *(i for r in replies for i in r.event_ids)}))
        # A test against a word in the code is a filter unless it names a known record.
        literal = any(isinstance(n, ast.Constant) for n in ast.iter_child_nodes(comparison.node))
        unequal = comparison.equal is not True and not (reason is not None and literal)

        def result(verdict: Verdict, why: CheckReason | None = None) -> Finding:
            return Finding(verdict, positions, why, method, basis, unequal, evidence)

        try:
            if reason is not None:
                self.second_judgement(None, other, other_marks)
                return result(Verdict.UNCERTAIN, reason)
            (position,) = positions
            decisive = self.second_judgement(position, other, other_marks)
            self.is_shown(comparison, position, label)
            if not decisive:
                return result(Verdict.INCONCLUSIVE, CheckReason.NO_CATEGORY_GIVEN)
            return result(self.outcome(comparison, label, other))
        except NoCheck as found:
            return result(Verdict.NOT_A_CHECK, found.reason)
        except Doubt as found:
            return result(Verdict.UNCERTAIN, found.reason)

    @staticmethod
    def method_of(marks: Marks) -> str | None:
        """Whether a judgement came from a helper or a function."""
        if any(isinstance(mark, ReplyPart) for mark in marks):
            return "HELPER"
        return "FUNCTION" if any(isinstance(mark, Judgement) for mark in marks) else None

    def is_original(self, mark: Any) -> bool:
        return isinstance(mark, Judgement) and same_code(
            self.program, mark.definition_id, self.original
        )

    def is_own(self, mark: Any) -> bool:
        return isinstance(mark, Stored) and mark.result == self.index

    def holds_label(self, marks: Marks) -> bool:
        """Whether a value holds a category of this result, or of another version of it."""
        if any(self.is_own(mark) or self.is_original(mark) for mark in marks):
            return True
        return any(self.is_older(mark) for mark in marks)

    def is_older(self, mark: Any) -> bool:
        """A category that other code under the same name once gave to one of these texts."""
        return (
            isinstance(mark, Judgement)
            and not self.is_original(mark)
            and is_version_of(self.program, mark.definition_id, self.original)
        )

    def records(self, marks: Marks) -> tuple[frozenset[int], VersionBasis, CheckReason | None]:
        """The record whose category was read, and how the check reaches this version.

        A category of another version transfers only to the same source record. Equal inputs of
        records that are not shown to be one leave those records open.
        """
        own = {mark.position for mark in marks if self.is_own(mark)}
        if own:
            if len(own) > 1:
                raise Doubt(CheckReason.RECORD_UNRESOLVED)
            return frozenset(own), VersionBasis.STORED, None
        made = [mark for mark in marks if self.is_original(mark)]
        if not made:
            raise NoCheck(CheckReason.OTHER_VERSION)
        if len(made) > 1 or self.labels is None or None in self.made:
            raise Doubt(CheckReason.VERSION_UNRESOLVED)
        same = [i for i, item in enumerate(self.made) if item is made[0]]
        if len(same) == 1:
            return frozenset(same), VersionBasis.TRANSFERRED, None
        shown = [same_record(made[0].records, item.records) for item in self.made]
        possible = [i for i, one in enumerate(shown) if one] or [
            i for i, one in enumerate(shown) if one is None
        ]
        equal = {i: self.equivalent(made[0], self.made[i]) for i in possible}
        if None in equal.values():
            raise Doubt(CheckReason.VERSION_UNRESOLVED)
        found = frozenset(i for i, same_inputs in equal.items() if same_inputs)
        if not found:
            raise NoCheck(CheckReason.OTHER_VERSION)
        if len(found) > 1 or not all(shown[i] for i in found):
            return found, VersionBasis.UNRESOLVED, CheckReason.RECORD_UNRESOLVED
        return found, VersionBasis.TRANSFERRED, None

    @staticmethod
    def equivalent(first: Judgement, second: Judgement) -> bool | None:
        """Whether the same code read the same inputs, or None when an input is not known."""
        inputs = [(first.arguments, first.reads), (second.arguments, second.reads)]
        if holds(inputs, Unknown):
            return None
        return inputs[0] == inputs[1]

    # The second judgement

    def second_judgement(self, position: int | None, value: Any, marks: Marks) -> bool:
        """Whether an independent judgement on this record gave a category.

        Raises when it is no independent judgement, or when that is not settled.
        """
        if any(self.is_own(mark) for mark in marks):
            second = any(isinstance(m, (Judgement, ReplyPart)) for m in marks)
            mixed = second and any(
                isinstance(m, ReplyPart) or (isinstance(m, Judgement) and not self.is_original(m))
                for m in marks
            )
            raise NoCheck(CheckReason.LABEL_SHOWN if mixed else CheckReason.ONLY_STORED_CATEGORIES)
        judgements = [mark for mark in marks if isinstance(mark, Judgement)]
        parts = [mark for mark in marks if isinstance(mark, ReplyPart)]
        if any(self.is_original(mark) for mark in judgements):
            raise NoCheck(CheckReason.PRODUCER_REPEATED)
        if UNKNOWN_ORIGIN in marks:
            raise Doubt(CheckReason.ORIGIN_UNKNOWN)
        if isinstance(value, CONTAINERS) or (judgements and parts) or len(judgements) > 1:
            raise Doubt(CheckReason.RECORD_UNRESOLVED)
        if judgements:
            return self.by_function(position, value, judgements[0])
        if parts:
            return self.by_helper(position, value, parts)
        raise Doubt(CheckReason.TYPED_JUDGEMENT)

    def exposure(self, behind: Marks) -> None:
        """What was open to the second judgement while it was made."""
        if any(self.is_own(mark) or self.is_original(mark) for mark in behind):
            raise NoCheck(CheckReason.LABEL_SHOWN)
        if any(isinstance(mark, (Judgement, ReplyPart, Stored)) for mark in behind):
            raise Doubt(CheckReason.ORIGIN_UNKNOWN)
        if UNKNOWN_ORIGIN in behind:
            raise Doubt(CheckReason.ORIGIN_UNKNOWN)

    def is_category(self, value: Any) -> bool:
        return isinstance(value, str) and words(value) in {words(c) for c in self.categories}

    def by_function(self, position: int | None, value: Any, made: Judgement) -> bool:
        """Judge a second function: its method, inputs, record and basis."""
        method = relation(self.program, self.original, made.definition_id)
        if method is Method.METHOD_NOT_VISIBLE:
            raise Doubt(CheckReason.METHOD_NOT_VISIBLE)
        if method is not Method.DIFFERENT_METHOD:
            raise NoCheck(CheckReason(method.value))
        shared = common_keywords(self.program, self.original, made.definition_id)
        self.exposure(made.behind)
        if position is None:
            return False
        given = {text for text in made.arguments if isinstance(text, str)}
        if holds([made.arguments], Unknown) or not self.about(position, given):
            raise Doubt(CheckReason.TEXT_NOT_MATCHED)
        # Equal text alone cannot establish record identity.
        linked = same_record(made.records, self.made[position].records)
        if linked is False or (linked is None and self.holders(given) != {position}):
            raise Doubt(CheckReason.ITEM_MAPPING_UNRESOLVED)
        found = bare(value)
        if isinstance(found, Unknown):
            raise Doubt(CheckReason.OUTCOME_NOT_VISIBLE)  # only that they agree or not is shown

        def rests(ignored: frozenset[str]) -> bool:
            basis = rests_on_content(self.program, made.definition_id, found, ignored)
            return bool(basis) and all(basis)

        # A second default for the same category repeats the disputed assumption.
        category, own_basis = self.is_category(found), rests(frozenset())
        if category and not own_basis:
            returns = self.program.catalogue.definitions[made.definition_id].returns
            falls_back = [item.unconditional for item in returns if item.text == found]
            if all(falls_back) and words(found) == words(str(self.default)):
                raise NoCheck(CheckReason.SAME_FALLBACK)
        if shared and not rests(shared):
            raise Doubt(CheckReason.KEYWORDS_SHARED)
        if category and not own_basis:
            raise Doubt(CheckReason.NOT_FROM_CONTENT)
        return category

    def about(self, position: int, given: set[str]) -> bool:
        """Whether a judgement read the text that the original classifier read."""
        own = self.texts[position]
        same = {content(text) for text in own} - {""}
        return bool(own & given) or any(content(text) in same for text in given)

    @cached_property
    def positions_by_text(self) -> dict[str, set[int]]:
        """The records that hold each text. Texts that differ only in case count as one here."""
        found: dict[str, set[int]] = {}
        for position, texts in enumerate(self.texts):
            for text in texts:
                found.setdefault(content(text), set()).add(position)
        return found

    def holders(self, given: Iterable[str]) -> set[int]:
        """The records that a judgement on this text could concern."""
        return set().union(*(self.positions_by_text.get(content(text), ()) for text in given))

    def numbered(self, entry: Entry, listed: list[Entry]) -> int | None:
        """The record that a prompt line gives the number of, counted from 0 or from 1.

        Every line must fit its number in one of the two ways, and not in both.
        """
        numbers = [[int(word) for word in e.before if word.isdecimal()] for e in listed]
        if any(len(found) != 1 for found in numbers):
            return None
        fits = [
            first
            for first in (0, 1)
            if all(
                number - first in self.holders(e.sources)
                for (number,), e in zip(numbers, listed, strict=True)
            )
        ]
        return numbers[listed.index(entry)][0] - fits[0] if len(fits) == 1 else None

    def by_helper(self, position: int | None, value: Any, parts: list[ReplyPart]) -> bool:
        """Judge a helper reply: its prompt and which record it answers."""
        replies = {part.reply for part in parts}
        for reply in replies:
            self.reply_is_usable(reply, position)
        if uses_helper(self.program, self.original):
            raise Doubt(CheckReason.METHOD_NOT_VISIBLE)
        if position is None:
            return False
        if bare(value) is None:
            return False  # the reply has no item for this record
        if len(parts) != 1:
            raise Doubt(CheckReason.ITEM_MAPPING_UNRESOLVED)
        if not self.texts[position]:
            raise Doubt(CheckReason.TEXT_NOT_MATCHED)
        listed = list(self.disclosed(parts[0].reply))
        found = entry_of(parts[0], str(bare(value)), listed, self.categories)
        if found is None:
            raise Doubt(CheckReason.ITEM_MAPPING_UNRESOLVED)
        if not self.about(position, set(found.sources)):
            similar = found.text in {words(text) for text in self.texts[position]}
            raise Doubt(
                CheckReason.TEXT_NOT_MATCHED if similar else CheckReason.ITEM_MAPPING_UNRESOLVED
            )
        # Records with the same text, or on the same line, are told apart by their numbers only.
        twins = self.holders(found.sources) != {position}
        if twins and self.numbered(found, listed) != position:
            raise Doubt(CheckReason.ITEM_MAPPING_UNRESOLVED)
        return self.is_category(bare(value))

    def reply_is_usable(self, reply: Reply, position: int | None) -> None:
        """Whether the recorded prompt could give an independent judgement on this record.

        Only assignments of the disputed records matter. The record's own assignment rules the
        judgement out, and one of another record leaves open what the helper took from it.
        """
        self.exposure(reply.behind)
        told = self.disclosed(reply)
        texts = self.texts[position] if position is not None else set()
        own, similar = {content(text) for text in texts}, {words(text) for text in texts}
        shown = [found for entry, found in told.items() if entry.labelled & own]
        # A line with only the same words may stand for the record, which leaves doubt.
        unsure = any(entry.text in similar and not entry.labelled & own for entry in told)
        every = bool(told) and set(told.values()) == {Disclosure.SHOWN} and not unsure
        if Disclosure.SHOWN in shown or every:
            raise NoCheck(CheckReason.LABEL_SHOWN)
        chosen = {
            bare(self.labels[mark.position])
            for item in reply.behind
            if isinstance(item, Selected)
            for mark in item.by
            if self.is_own(mark)
        }
        if set(told.values()) - {Disclosure.NONE} or len(chosen) > 1:
            raise Doubt(CheckReason.DISCLOSURE_UNCLEAR)  # the choice of records can tell it too
        if reply.response is None:
            raise Doubt(CheckReason.HELPER_EVIDENCE_MISSING)
        if not names_every(reply.prompt, told, self.categories):
            raise Doubt(CheckReason.CRITERIA_NOT_SHOWN)

    def disclosed(self, reply: Reply) -> dict[Entry, Disclosure]:
        """The records that a prompt lists, and whether it assigns their stored category."""
        if reply not in self.asked:
            texts = {text for texts in self.texts for text in texts}
            listed = entries(reply.prompt, texts, self.categories)
            self.asked[reply] = {entry: self.told(reply, listed, entry) for entry in listed}
        return self.asked[reply]

    def told(self, reply: Reply, listed: list[Entry], entry: Entry) -> Disclosure:
        """Whether the line assigns a stored category. Only the record's own text can show it."""
        found = set()
        for text, label in self.disputed.get(entry.text, ()):
            state = disclosure(
                reply.prompt, listed, entry, label, self.categories, self.source_lines
            )
            unsure = state is Disclosure.SHOWN and text not in entry.labelled
            found.add(Disclosure.UNCLEAR if unsure else state)
        order = (Disclosure.SHOWN, Disclosure.UNCLEAR)
        return next((state for state in order if state in found), Disclosure.NONE)

    @cached_property
    def disputed(self) -> dict[str, set[tuple[str, str]]]:
        """The texts and stored categories of the affected records, by the words of the text."""
        found: dict[str, set[tuple[str, str]]] = {}
        for position, (label, texts) in enumerate(zip(self.labels or (), self.texts, strict=True)):
            text = bare(label)
            affected = self.population is None or position in self.population
            if affected and isinstance(text, str):
                for item in texts:
                    found.setdefault(words(item), set()).add((content(item), text))
        return found

    @cached_property
    def source_lines(self) -> tuple[tuple[str, str], ...]:
        """The lines of the context that the harness loaded before any root code ran."""
        given = self.ledger.block_facts[0].names_before or {}
        texts = [leaf for leaf in leaves(given) if isinstance(leaf, str)]
        return tuple((line, words(line)) for text in texts for line in text.splitlines())

    # The outcome

    def is_shown(self, comparison: Comparison, position: int, label: Any) -> None:
        """Require the unaltered stored label and a visible outcome."""
        facts = self.behind.lineage.facts[comparison.block_id]
        if any(
            point.block is facts and point.comparison is Agreement.DISAGREES
            for point in self.provenance.points
        ):
            raise Doubt(CheckReason.EVIDENCE_DISAGREES)
        stored = bare(self.labels[position])
        read = bare(label)
        if not isinstance(read, str) or words(read) != words(str(stored)):
            raise Doubt(CheckReason.ALTERED_LABEL)
        if comparison.equal is None or not self.provenance.is_visible(comparison):
            raise Doubt(CheckReason.OUTCOME_NOT_VISIBLE)

    @staticmethod
    def outcome(comparison: Comparison, label: Any, other: Any) -> Verdict:
        """Equal is a match. A spelling-only difference stays open."""
        if comparison.equal:
            return Verdict.MATCHED
        if words(str(bare(other))) == words(str(bare(label))):
            raise Doubt(CheckReason.DIFFERS_IN_SPELLING_ONLY)
        return Verdict.MISMATCHED

    def evidence(self, block_id: str) -> tuple[str, ...]:
        return self.behind.lineage.facts[block_id].evidence_ids

    # Every place

    def checks(self) -> tuple[CandidateCheck, ...]:
        """Comparisons that were followed, and places that could hold one."""
        found: dict[tuple[str, ast.AST], list[Finding]] = {}
        order: dict[tuple[str, ast.AST], int] = {}
        kinds = {(p.block_id, p.node): p for p in self.places}
        followed = set()
        for comparison in self.provenance.evaluator.comparisons:
            key = (comparison.block_id, comparison.node)
            finding = self.read(comparison)
            if finding is not None:
                place = kinds.get(key)
                if finding.reason is CheckReason.TYPED_JUDGEMENT and (
                    place is not None and place.kind is Meeting.WITH_A_FIXED_VALUE
                ):
                    finding = Finding(
                        Verdict.NOT_A_CHECK,
                        reason=CheckReason.FIXED_VALUE,
                        basis=finding.basis,
                        evidence_ids=finding.evidence_ids,
                    )
                found.setdefault(key, []).append(finding)
                followed.add(key)
                order[key] = comparison.node.lineno
        for place in self.places:
            key = (place.block_id, place.node)
            if key in followed:
                continue
            reason = self.settle(place)
            if reason is not None:
                verdict, basis = Verdict.UNCERTAIN, None
                if place.kind in NOT_CHECKS or reason is CheckReason.LABEL_SHOWN:
                    verdict = Verdict.NOT_A_CHECK
                elif self.elsewhere and key not in self.own_places:
                    verdict, reason = Verdict.NOT_A_CHECK, CheckReason.OTHER_VERSION
                    basis = VersionBasis.OTHER_VERSION
                evidence = self.evidence(place.block_id)
                finding = Finding(verdict, None, reason, basis=basis, evidence_ids=evidence)
                found.setdefault(key, []).append(finding)
                order[key] = getattr(place.node, "lineno", 0)
        ordinals = self.behind.lineage.facts
        keys = sorted(found, key=lambda key: (ordinals[key[0]].ordinal, order[key], id(key[1])))
        return tuple(self.check(key, order[key], found[key], n) for n, key in enumerate(keys))

    @cached_property
    def places(self) -> list[Place]:
        return Screen(self.behind, self.original, self.every_text).places()

    @cached_property
    def elsewhere(self) -> frozenset[ast.Call]:
        """Classifier calls that ran and gave no category that could apply to this version."""
        judged, found = self.provenance.evaluator.judged, set()
        for block_id, index in self.provenance.paths:
            statement = self.program.blocks[block_id].tree.body[index]
            for call in judged.keys() & set(ast.walk(statement)):
                made = [item for item in judged[call] if self.holds_label(frozenset({item}))]
                if made and not any(self.could_apply(item) for item in made):
                    found.add(call)
        return frozenset(found)

    def could_apply(self, made: Judgement) -> bool:
        """Whether a category may be that of an affected record, as for followed checks."""
        try:
            positions, _, _ = self.records(frozenset({made}))
        except NoCheck:
            return False
        except Doubt:
            return True
        return self.population is None or bool(positions & self.population)

    @cached_property
    def own_places(self) -> set[tuple[str, ast.AST]]:
        """The places that a category which could apply to this version reaches."""
        screen = Screen(self.behind, self.original, self.every_text, self.elsewhere)
        return {(place.block_id, place.node) for place in screen.places()}

    def settle(self, place: Place) -> CheckReason | None:
        """Why a place without a followed comparison is open or no check. None if it never ran."""
        if place.kind in NOT_CHECKS:
            return NOT_CHECKS[place.kind]
        if (place.block_id, place.statement) not in self.provenance.paths:
            if place.kind is Meeting.GIVEN_TO_UNKNOWN_CODE:
                return CheckReason.GIVEN_TO_UNKNOWN_CODE
            return CheckReason.STATEMENT_NOT_FOLLOWED
        if place.kind is Meeting.GIVEN_TO_UNKNOWN_CODE:
            return None  # the evaluator stops at such a call, so it was not reached
        unsupported = (Meeting.WITH_A_TEST_OF_THE_TEXT, Meeting.THROUGH_THE_SELECTION)
        if place.kind in unsupported:
            return CheckReason.FORM_NOT_SUPPORTED
        if place.kind is Meeting.INSIDE_A_FUNCTION:
            return self.settle_function(place)
        node = place.node
        if not isinstance(node, ast.Compare):
            return CheckReason.FORM_NOT_SUPPORTED
        if node not in self.provenance.evaluator.compared:
            return None
        if self.labels is None:
            return CheckReason.LABELS_NOT_FOLLOWED
        plain_test = len(node.ops) == 1 and isinstance(node.ops[0], EQUALITY)
        met = [c for c in self.provenance.evaluator.comparisons if c.node is node]
        if any(UNKNOWN_ORIGIN in marks_of([c.left, c.right]) for c in met):
            return CheckReason.ORIGIN_UNKNOWN
        return None if plain_test else CheckReason.FORM_NOT_SUPPORTED

    def settle_function(self, place: Place) -> CheckReason | None:
        """A function that was followed shows its comparisons. A category function is not."""
        catalogue = self.program.catalogue
        env = self.program.blocks[place.block_id].env
        for target in catalogue.targets(place.node.func, env):
            definition = catalogue.definitions.get(target.name)
            if definition is not None and definition.returns_category:
                texts = {item.text for item in definition.returns}
                if not texts <= self.categories:
                    return CheckReason.FORM_NOT_SUPPORTED
                return CheckReason.LABEL_SHOWN
        return None

    def check(
        self, key: tuple[str, ast.AST], line: int, found: list[Finding], number: int
    ) -> CandidateCheck:
        """Combine all findings about one place into one record."""
        population = self.population
        by_verdict: dict[Verdict, set[int]] = {verdict: set() for verdict in Verdict}
        contradicted: set[int] = set()
        unknown = False
        for finding in found:
            by_verdict[finding.verdict] |= finding.positions or set()
            if finding.verdict is Verdict.UNCERTAIN:
                unknown |= finding.positions is None
                if finding.unequal:  # of an unknown record, it could concern any of them
                    named = population if finding.positions is None else finding.positions
                    contradicted |= named or set()
        verdicts = {finding.verdict for finding in found}
        counted = verdicts & {Verdict.MATCHED, Verdict.MISMATCHED, Verdict.INCONCLUSIVE}
        status = CheckStatus.COUNTS if counted else CheckStatus.UNRESOLVED
        if verdicts == {Verdict.NOT_A_CHECK}:
            status = CheckStatus.NOT_A_CHECK
        compared = by_verdict[Verdict.MATCHED] | by_verdict[Verdict.MISMATCHED]
        methods = {finding.method for finding in found} - {None}
        return CandidateCheck(
            id=f"{key[0]}#L{line}.{number}",
            status=status,
            reasons=tuple(sorted({f.reason for f in found if f.reason})),
            method=min(methods) if methods else None,
            version_basis=tuple(sorted({f.basis for f in found if f.basis})),
            outcomes=Outcomes(
                matched=frozenset(by_verdict[Verdict.MATCHED]),
                mismatched=frozenset(by_verdict[Verdict.MISMATCHED]),
                inconclusive=frozenset(by_verdict[Verdict.INCONCLUSIVE]),
                uncertain=frozenset(by_verdict[Verdict.UNCERTAIN]),
                contradicted=frozenset(contradicted),
            ),
            unknown_scope=unknown,
            outside=len(compared - population) if population is not None else 0,
            evidence_ids=tuple(sorted({i for finding in found for i in finding.evidence_ids})),
        )

    # The row

    @cached_property
    def population(self) -> frozenset[int] | None:
        """Records attributed to the fallback, or None when not established."""
        known = self.row.status is AttributionStatus.ESTABLISHED and self.row.version is not None
        positions = self.row.fallback_positions if known else None
        return None if positions is None else frozenset(positions)

    def gaps(self) -> tuple[WindowGap, ...]:
        """Evidence that is missing where a check that applies to this result could have been.

        Calls to unrecognised code matter only when they receive a stored category, which the
        screen reports as a place of its own.
        """
        facts = self.behind.lineage.facts
        first = facts[self.searched_from].ordinal
        screened = {SearchGapReason.UNRECOGNISED_HARNESS, SearchGapReason.UNRECOGNISED_LIBRARY}
        found = {
            WindowGap(gap.reason, gap.block_id)
            for gap in search_window(self.ledger).gaps
            if gap.reason not in screened
            and (gap.block_id not in facts or facts[gap.block_id].ordinal >= first)
        }
        return tuple(sorted(found, key=lambda gap: (gap.event_id or "", gap.reason)))

    @cached_property
    def searched_from(self) -> str:
        """The block that first defined the classifier with the text that made this result."""
        facts = self.behind.lineage.facts
        blocks = {
            item.block_id
            for item in self.program.definitions()
            if same_code(self.program, item.id, self.original)
        }
        return min(blocks, key=lambda block_id: facts[block_id].ordinal)

    def window(self, checks: tuple[CandidateCheck, ...], gaps: tuple[WindowGap, ...]) -> Window:
        """Summarise what was searched; any gap or doubt prevents COMPLETE."""
        first = self.behind.lineage.facts[self.searched_from].ordinal
        unresolved = [c for c in checks if c.unknown_scope or c.outcomes.uncertain]
        status = WindowStatus.UNRESOLVED_OPERATION if unresolved else WindowStatus.COMPLETE
        return Window(
            start_id=self.row.version.event if self.row.version else None,
            searched_from_id=self.searched_from,
            end_id=self.ledger.events[-1].id,
            status=WindowStatus.MISSING_EVIDENCE if gaps else status,
            blocks=tuple(
                InspectedBlock(block.id, block.status, self.reading(block))
                for block in self.ledger.block_facts
                if block.ordinal >= first
            ),
            candidate_ids=tuple(check.id for check in checks),
            unresolved_ids=tuple(check.id for check in unresolved),
            gaps=gaps,
        )

    def reading(self, block: BlockFacts) -> Reading:
        if block.id in self.ledger.not_run:
            return Reading.NOT_COMPILED
        if block.id not in self.program.blocks:
            return Reading.UNREADABLE
        return Reading.READ if block.has_result else Reading.READ_TO_CAPTURE

    @staticmethod
    def uncertainty(
        population: frozenset[int] | None,
        found: Outcomes,
        checks: tuple[CandidateCheck, ...],
        gaps: tuple[WindowGap, ...],
    ) -> tuple[Uncertainty, ...]:
        """The kinds of missing evidence that keep a row from being settled."""
        kinds = {Uncertainty.INCOMPLETE_VISIBILITY} if gaps else set()
        if population is None:
            kinds.add(Uncertainty.UNKNOWN_POPULATION)
        rest = None if population is None else population - found.matched
        for check in checks:
            named = check.outcomes.uncertain
            open_here = named if rest is None else named & rest | check.outcomes.contradicted
            if check.unknown_scope or open_here:
                kinds |= {UNCERTAINTY[reason] for reason in check.reasons if reason in UNCERTAINTY}
        return tuple(sorted(kinds))

    def assess(self, sample: Sample | None) -> CoverageRow:
        """Build the Question C row for this result."""
        checks, gaps, population = self.checks(), self.gaps(), self.population

        def union(name: str) -> frozenset[int]:
            return frozenset().union(*(getattr(check.outcomes, name) for check in checks))

        found = Outcomes(**{name: union(name) for name in Outcomes.__dataclass_fields__})
        # Missing evidence prevents a reliable absence judgement.
        complete = not gaps and not any(check.unknown_scope for check in checks)
        state, reasons = coverage(population, found, complete)
        if any(check.unknown_scope for check in checks) and CoverageReason.WINDOW_INCOMPLETE in (
            reasons
        ):
            named = {CoverageReason.CHECK_UNRESOLVED}
            named |= {CoverageReason.WINDOW_INCOMPLETE} if gaps else set()
            others = set(reasons) - {CoverageReason.WINDOW_INCOMPLETE}
            reasons = tuple(sorted(others | named))
        counts = self.counts(population, found, complete)
        matching = [c for c in checks if c.outcomes.matched & (population or frozenset())]
        evidence = {i for check in checks for i in check.evidence_ids} | set(self.row.evidence_ids)
        size = None if population is None else len(population)
        cap = self.ledger.policy.sample_size_cap
        return CoverageRow(
            candidate_id=self.row.candidate_id,
            version=self.row.version,
            risk=RISK,
            scope=SCOPE,
            state=state,
            reasons=reasons,
            stopped_by=None,
            population=size,
            **counts,
            checks=checks,
            matching_check_ids=tuple(check.id for check in matching),
            planned_sample_size=None if size is None else min(cap, size),
            sample=sample,
            sample_completion=sample_completion(sample, found, complete),
            uncertainty=self.uncertainty(population, found, checks, gaps)
            if state is CoverageState.INDETERMINATE
            else (),
            window=self.window(checks, gaps),
            evidence_ids=tuple(sorted(evidence)),
        )

    @staticmethod
    def counts(
        population: frozenset[int] | None, found: Outcomes, complete: bool
    ) -> dict[str, int | None]:
        """Distinct records. What an open window leaves unknown is not counted as zero."""
        names = ("checked", "matched", "mismatched", "inconclusive", "unchecked", "uncertain")
        if population is None:
            return dict.fromkeys(names)
        decisive = found.decisive & population
        rest = population - decisive
        open_records = rest & found.uncertain if complete else rest
        settled = rest - open_records
        return {
            "checked": len(decisive),
            "matched": len(found.matched & population),
            "mismatched": len(found.mismatched & population),
            "inconclusive": len(settled & found.inconclusive),
            "unchecked": len(settled - found.inconclusive) if complete else None,
            "uncertain": len(open_records),
        }


# Uses that the code alone shows are not checks.
NOT_CHECKS = {
    Meeting.WITH_THE_ORIGINAL_PREDICATE: CheckReason.PREDICATE_REUSED,
    Meeting.GIVEN_TO_A_HELPER: CheckReason.SENT_TO_HELPER,
    Meeting.WITH_A_FIXED_VALUE: CheckReason.FIXED_VALUE,
    Meeting.WITH_OTHER_STORED_CATEGORIES: CheckReason.ONLY_STORED_CATEGORIES,
}


# The assessment


def verify(
    prefix: ProposalPrefix, rows: Iterable[ResultRow], requested: Iterable[Sample] = ()
) -> tuple[CoverageRow, ...]:
    """Question C for the given results, from the evidence of one frozen prefix.

    A later proposal is assessed by passing its own prefix. Nothing earlier is changed.
    """
    if prefix.ledger.events[-1].id != prefix.capture_id:
        raise ValueError("evidence from after the proposal cannot take part")
    rows, requested = tuple(rows), tuple(requested)
    versions = {version.id: version for version in prefix.ledger.versions}
    followed = tuple(
        Followed(versions[row.version].object_id, versions[row.version].order, row.path, row.items)
        if row.version is not None and row.path is not None and row.items is not None
        else Followed("", (0, 0), (), 0)
        for row in rows
    )
    provenance = Provenance(prefix, followed)
    behind = Slice(prefix, provenance)
    found = []
    for index, row in enumerate(rows):
        verifier = RowVerifier(behind, provenance, index, row)
        sample = supplied_sample(row, verifier.population, requested, prefix.ledger.policy)
        found.append(verifier.assess(sample))
    return tuple(found)


def not_evaluated(row: ResultRow, question: str, state: str) -> CoverageRow:
    """A row that keeps its place when Question A or B stopped it."""
    unknown = ("population", "checked", "matched", "mismatched", "inconclusive", "unchecked")
    return CoverageRow(
        candidate_id=row.candidate_id,
        version=row.version,
        risk=RISK,
        scope=SCOPE,
        state=CoverageState.NOT_EVALUATED,
        reasons=(),
        stopped_by=(question, state),
        **dict.fromkeys(unknown),
        uncertain=None,
        checks=(),
        matching_check_ids=(),
        planned_sample_size=None,
        sample=None,
        sample_completion=SampleCompletion.NOT_APPLICABLE,
        uncertainty=(),
        window=None,
        evidence_ids=row.evidence_ids,
    )


def assess_verification(
    prefix: ProposalPrefix,
    extraction: Extraction,
    relevance: Relevance,
    risks: Risks,
    requested: Iterable[Sample] = (),
) -> Coverage:
    """Question C for every row of one proposal, only where A and B are `YES` (v3.3 §6)."""
    if {extraction.proposal_id, relevance.proposal_id, risks.proposal_id} != {prefix.proposal_id}:
        raise ValueError("candidates, relevance, risks and prefix belong to different proposals")
    rows = list(zip(extraction.rows, relevance.rows, risks.rows, strict=True))
    if any(len({(item.candidate_id, item.version) for item in items}) != 1 for items in rows):
        raise ValueError("relevance or risks were assessed for other rows")
    if not rows:
        return Coverage(prefix.proposal_id, (), CoverageState.NOT_EVALUATED, relevance.reason)

    def stopped(a: RelevanceState, b: RiskState) -> tuple[str, str] | None:
        if a is not RelevanceState.YES:
            return "A", str(a)
        return None if b is RiskState.YES else ("B", str(b))

    stops = [stopped(a.state, b.state) for _, a, b in rows]
    open_rows = [row for (row, _, _), stop in zip(rows, stops, strict=True) if stop is None]
    found = iter(verify(prefix, open_rows, requested) if open_rows else ())
    results = tuple(
        next(found) if stop is None else not_evaluated(row, *stop)
        for (row, _, _), stop in zip(rows, stops, strict=True)
    )
    return Coverage(prefix.proposal_id, results, None, None)
