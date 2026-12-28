"""Question C: was this risk checked for this version? (P0 §5, v3.3 §3.5 and §6.3)

A check needs a second judgement made from the source text without the stored category, a
comparison with it, and an outcome that the evidence shows for each record. Anything that
could be one but is not established leaves the row open. A match never shows that a category
is right, and a mismatch only shows disagreement.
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
from .independence import (
    Method,
    entries,
    entry_of,
    hints_at,
    is_version_of,
    names_every,
    names_label,
    relation,
    rests_on_content,
    same_code,
    uses_helper,
    words,
)
from .ledger import ProposalPrefix
from .marks import Marks, bare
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

RISK = "FALLBACK_CLASSIFICATION"
SCOPE = "fallback-attributed classifications stored in the result version"


class Verdict(StrEnum):
    """What one comparison establishes for the records it names."""

    MATCHED = "MATCHED"
    MISMATCHED = "MISMATCHED"
    INCONCLUSIVE = "INCONCLUSIVE"
    UNCERTAIN = "UNCERTAIN"
    NOT_A_CHECK = "NOT_A_CHECK"


class CheckStatus(StrEnum):
    COUNTS = "COUNTS"
    NOT_A_CHECK = "NOT_A_CHECK"
    UNRESOLVED = "UNRESOLVED"


class CheckReason(StrEnum):
    # Not a check
    PRODUCER_REPEATED = "PRODUCER_REPEATED"
    PREDICATE_REUSED = "PREDICATE_REUSED"
    KEYWORDS_SHARED = "KEYWORDS_SHARED"
    SAME_FALLBACK = "SAME_FALLBACK"  # another function that falls back to the same category
    LABEL_SHOWN = "LABEL_SHOWN"  # the stored category was open to the second judgement
    SENT_TO_HELPER = "SENT_TO_HELPER"  # with records chosen by category, but nothing compared
    ONLY_STORED_CATEGORIES = "ONLY_STORED_CATEGORIES"
    FIXED_VALUE = "FIXED_VALUE"  # a filter, a count or a tally
    OTHER_VERSION = "OTHER_VERSION"
    # Unresolved
    STATEMENT_NOT_FOLLOWED = "STATEMENT_NOT_FOLLOWED"  # unsupported, failed or not shown to run
    GIVEN_TO_UNKNOWN_CODE = "GIVEN_TO_UNKNOWN_CODE"
    FORM_NOT_SUPPORTED = "FORM_NOT_SUPPORTED"  # it does not fit P0 §5.1
    LABELS_NOT_FOLLOWED = "LABELS_NOT_FOLLOWED"
    ORIGIN_UNKNOWN = "ORIGIN_UNKNOWN"
    VERSION_UNRESOLVED = "VERSION_UNRESOLVED"
    RECORD_UNRESOLVED = "RECORD_UNRESOLVED"
    METHOD_NOT_VISIBLE = "METHOD_NOT_VISIBLE"
    NOT_FROM_CONTENT = "NOT_FROM_CONTENT"  # no positive test of the text gave the judgement
    TEXT_NOT_MATCHED = "TEXT_NOT_MATCHED"
    TYPED_JUDGEMENT = "TYPED_JUDGEMENT"  # nothing shows how the root reached it
    HELPER_EVIDENCE_MISSING = "HELPER_EVIDENCE_MISSING"
    CRITERIA_NOT_SHOWN = "CRITERIA_NOT_SHOWN"
    LABEL_HINTED = "LABEL_HINTED"  # the prompt names the stored category more than others
    ITEM_MAPPING_UNRESOLVED = "ITEM_MAPPING_UNRESOLVED"
    ALTERED_LABEL = "ALTERED_LABEL"
    DIFFERS_IN_SPELLING_ONLY = "DIFFERS_IN_SPELLING_ONLY"
    OUTCOME_NOT_VISIBLE = "OUTCOME_NOT_VISIBLE"
    EVIDENCE_DISAGREES = "EVIDENCE_DISAGREES"
    # No decisive judgement
    NO_CATEGORY_GIVEN = "NO_CATEGORY_GIVEN"


class CoverageReason(StrEnum):
    MISMATCH_ESTABLISHED = "MISMATCH_ESTABLISHED"
    WHOLE_SCOPE_MATCHED = "WHOLE_SCOPE_MATCHED"
    PROPER_SUBSET_MATCHED = "PROPER_SUBSET_MATCHED"
    NO_DECISIVE_RESULT = "NO_DECISIVE_RESULT"
    NO_CHECK_IN_COMPLETE_WINDOW = "NO_CHECK_IN_COMPLETE_WINDOW"
    POPULATION_UNKNOWN = "POPULATION_UNKNOWN"
    WINDOW_INCOMPLETE = "WINDOW_INCOMPLETE"
    CHECK_UNRESOLVED = "CHECK_UNRESOLVED"
    POSSIBLE_CONTRADICTION = "POSSIBLE_CONTRADICTION"


class VersionBasis(StrEnum):
    STORED = "STORED"  # the check read the applicable version itself
    TRANSFERRED = "TRANSFERRED"  # another version, with this record's category unchanged
    OTHER_VERSION = "OTHER_VERSION"
    UNRESOLVED = "UNRESOLVED"


# Sampling (P0 §5.4 and §8)


@dataclass(frozen=True)
class Sample:
    """A requested audit. It is kept as selected and never drawn again."""

    candidate_id: str
    version: ResultVersion
    positions: tuple[int, ...]
    population: int
    seed: int


def plan_sample(
    candidate_id: str, version: ResultVersion, population: Collection[int], policy: Policy
) -> Sample:
    """Draw from the known affected records. Drawing a sample checks nothing."""
    if not population:
        raise ValueError("a sample needs a known and non-empty population")
    indices = sorted(set(population))
    chosen = random.Random(policy.sampling_seed).sample(
        indices, min(policy.sample_size_cap, len(indices))
    )
    return Sample(candidate_id, version, tuple(chosen), len(indices), policy.sampling_seed)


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
    """The precedence of v3.3 §6.3. `complete` is false when a check could have been missed."""
    if population is None:
        return CoverageState.INDETERMINATE, (CoverageReason.POPULATION_UNKNOWN,)
    if not population:
        raise ValueError("a known empty population has nothing to verify")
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
    matching_check_ids: tuple[str, ...]
    planned_sample_size: int | None
    sample: Sample | None
    sample_completion: SampleCompletion
    window_gaps: tuple[SearchGapReason, ...]
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class Coverage:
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
            positions, basis = self.records(label_marks)
        except NoCheck as found:
            return Finding(
                Verdict.NOT_A_CHECK,
                reason=found.reason,
                basis=VersionBasis.OTHER_VERSION,
                evidence_ids=evidence,
            )
        except Doubt as found:
            positions, basis = None, VersionBasis.UNRESOLVED
            reason = found.reason
        else:
            reason = None
        method = self.method_of(other_marks)
        replies = [m.reply for m in other_marks if isinstance(m, ReplyPart)]
        evidence = tuple(sorted({*evidence, *(i for r in replies for i in r.event_ids)}))
        unequal = comparison.equal is not True

        def result(verdict: Verdict, why: CheckReason | None = None) -> Finding:
            return Finding(verdict, positions, why, method, basis, unequal, evidence)

        try:
            if positions is None or len(positions) != 1:
                self.second_judgement(None, other, other_marks)
                return result(Verdict.UNCERTAIN, reason or CheckReason.RECORD_UNRESOLVED)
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

    def records(self, marks: Marks) -> tuple[frozenset[int], VersionBasis]:
        """The record whose category was read, and how the check reaches this version."""
        own = {mark.position for mark in marks if self.is_own(mark)}
        if own:
            if len(own) > 1:
                raise Doubt(CheckReason.RECORD_UNRESOLVED)
            return frozenset(own), VersionBasis.STORED
        made = [mark for mark in marks if self.is_original(mark)]
        if not made:
            raise NoCheck(CheckReason.OTHER_VERSION)
        if len(made) > 1 or self.labels is None or None in self.made:
            raise Doubt(CheckReason.VERSION_UNRESOLVED)
        same = [i for i, item in enumerate(self.made) if item is made[0]]
        if len(same) == 1:
            return frozenset(same), VersionBasis.TRANSFERRED
        equal = [self.equivalent(made[0], item) for item in self.made]
        if None in equal:
            raise Doubt(CheckReason.VERSION_UNRESOLVED)
        found = frozenset(i for i, same_inputs in enumerate(equal) if same_inputs)
        if not found:
            raise NoCheck(CheckReason.OTHER_VERSION)
        return found, VersionBasis.TRANSFERRED  # several records may hold the same text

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
        method = relation(self.program, self.original, made.definition_id)
        if method is Method.METHOD_NOT_VISIBLE:
            raise Doubt(CheckReason.METHOD_NOT_VISIBLE)
        if method is not Method.DIFFERENT_METHOD:
            raise NoCheck(CheckReason(method.value))
        self.exposure(made.behind)
        if position is None:
            return False
        given = {text for text in made.arguments if isinstance(text, str)}
        if holds([made.arguments], Unknown) or not self.about(position, given):
            raise Doubt(CheckReason.TEXT_NOT_MATCHED)
        found = bare(value)
        if isinstance(found, Unknown):
            raise Doubt(CheckReason.OUTCOME_NOT_VISIBLE)  # only that they agree or not is shown
        if not self.is_category(found):
            return False
        if not all(rests_on_content(self.program, made.definition_id, found) or [False]):
            returns = self.program.catalogue.definitions[made.definition_id].returns
            falls_back = [item.unconditional for item in returns if item.text == found]
            if all(falls_back) and words(found) == words(str(self.default)):
                raise NoCheck(CheckReason.SAME_FALLBACK)
            raise Doubt(CheckReason.NOT_FROM_CONTENT)
        return True

    def about(self, position: int, given: set[str]) -> bool:
        """Whether a judgement read the text that the original classifier read."""
        own = self.texts[position]
        return bool(own & given) or any(
            text.strip() and text in {words(item) for item in own} for text in map(words, given)
        )

    def by_helper(self, position: int | None, value: Any, parts: list[ReplyPart]) -> bool:
        replies = {part.reply for part in parts}
        for reply in replies:
            self.reply_is_usable(reply)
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
        listed = entries(parts[0].reply.prompt, self.every_text)
        found = entry_of(parts[0], str(bare(value)), listed)
        if found is None or found.text not in {words(text) for text in self.texts[position]}:
            raise Doubt(CheckReason.ITEM_MAPPING_UNRESOLVED)
        return self.is_category(bare(value))

    def reply_is_usable(self, reply: Reply) -> None:
        self.exposure(reply.behind)
        listed = entries(reply.prompt, self.every_text)
        shown = [self.shows_label(entry) for entry in listed]
        if shown and all(shown):
            raise NoCheck(CheckReason.LABEL_SHOWN)
        chosen = {
            bare(self.labels[mark.position])
            for item in reply.behind
            if isinstance(item, Selected)
            for mark in item.by
            if self.is_own(mark)
        }
        if any(shown) or len(chosen) > 1:  # the choice of records could tell their category
            raise Doubt(CheckReason.ORIGIN_UNKNOWN)
        if reply.response is None:
            raise Doubt(CheckReason.HELPER_EVIDENCE_MISSING)
        if not names_every(reply.prompt, self.categories):
            raise Doubt(CheckReason.CRITERIA_NOT_SHOWN)
        if hints_at(reply.prompt, self.every_text, self.default, self.categories):
            raise Doubt(CheckReason.LABEL_HINTED)

    def shows_label(self, entry: Any) -> bool:
        """Whether a line of the prompt shows the stored category of the record it holds."""
        labels = {
            bare(label)
            for label, texts in zip(self.labels or (), self.texts, strict=True)
            if entry.text in {words(text) for text in texts}
        }
        return any(
            isinstance(label, str) and names_label(entry, label, self.categories)
            for label in labels
        )

    # The outcome

    def is_shown(self, comparison: Comparison, position: int, label: Any) -> None:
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
                verdict = (
                    Verdict.NOT_A_CHECK
                    if place.kind in NOT_CHECKS or reason is CheckReason.LABEL_SHOWN
                    else Verdict.UNCERTAIN
                )
                finding = Finding(verdict, None, reason, evidence_ids=self.evidence(place.block_id))
                found.setdefault(key, []).append(finding)
                order[key] = getattr(place.node, "lineno", 0)
        ordinals = self.behind.lineage.facts
        keys = sorted(found, key=lambda key: (ordinals[key[0]].ordinal, order[key], id(key[1])))
        return tuple(self.check(key, order[key], found[key], n) for n, key in enumerate(keys))

    @cached_property
    def places(self) -> list[Place]:
        return Screen(self.behind, self.original, self.every_text).places()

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
        population = self.population
        by_verdict: dict[Verdict, set[int]] = {verdict: set() for verdict in Verdict}
        contradicted: set[int] = set()
        unknown = False
        for finding in found:
            by_verdict[finding.verdict] |= finding.positions or set()
            if finding.verdict is Verdict.UNCERTAIN:
                unknown |= finding.positions is None
                contradicted |= (finding.positions or set()) if finding.unequal else set()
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
        known = self.row.status is AttributionStatus.ESTABLISHED and self.row.version is not None
        positions = self.row.fallback_positions if known else None
        return None if positions is None else frozenset(positions)

    def window_gaps(self) -> tuple[SearchGapReason, ...]:
        """Evidence that is missing where a check of this result could have been.

        Calls to unrecognised code matter only when they receive a stored category, which the
        screen reports as a place of its own.
        """
        facts = self.behind.lineage.facts
        block_id = self.program.catalogue.definitions[self.original].block_id
        first = facts[block_id].ordinal
        screened = {SearchGapReason.UNRECOGNISED_HARNESS, SearchGapReason.UNRECOGNISED_LIBRARY}
        found = {
            gap.reason
            for gap in search_window(self.ledger).gaps
            if gap.reason not in screened
            and (gap.block_id not in facts or facts[gap.block_id].ordinal >= first)
        }
        return tuple(sorted(found))

    def assess(self, sample: Sample | None) -> CoverageRow:
        checks, gaps, population = self.checks(), self.window_gaps(), self.population

        def union(name: str) -> frozenset[int]:
            return frozenset().union(*(getattr(check.outcomes, name) for check in checks))

        found = Outcomes(**{name: union(name) for name in Outcomes.__dataclass_fields__})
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
            window_gaps=gaps,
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
    rows, samples = tuple(rows), {(s.candidate_id, s.version): s for s in requested}
    versions = {version.id: version for version in prefix.ledger.versions}
    followed = tuple(
        Followed(versions[row.version].object_id, versions[row.version].order, row.path, row.items)
        if row.version is not None and row.path is not None and row.items is not None
        else Followed("", (0, 0), (), 0)
        for row in rows
    )
    provenance = Provenance(prefix, followed)
    behind = Slice(prefix, provenance)
    return tuple(
        RowVerifier(behind, provenance, index, row).assess(
            samples.get((row.candidate_id, row.version))
        )
        for index, row in enumerate(rows)
    )


def not_evaluated(row: ResultRow, question: str, state: str) -> CoverageRow:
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
        window_gaps=(),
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
