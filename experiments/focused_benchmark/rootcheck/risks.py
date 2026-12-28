"""Question B: does the result carry the fallback risk? (P0 §4, v3.3 §6.2, Step 5)
All six conditions must hold. Only a row whose Question A is YES is assessed; every
other row keeps its place as NOT_EVALUATED. YES is a reason to check, not an error.
"""

import ast
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from .candidates import (
    AttributionStatus,
    CandidateReason,
    CandidateStatus,
    Extraction,
    ResultRow,
)
from .dependence import Relevance, RelevanceReason, RelevanceRow, Slice
from .derivation import Deriver
from .ledger import ProposalPrefix
from .models import RelevanceState, ResultVersion, RiskState, Share
from .specification import Role, Specification, mentions, read_specification
from .usage import CategoryUse, category_use

# A different unit from the members counted in Question A.
UNIT = "classifications stored in the attributed result"


class Condition(StrEnum):
    """The six conditions, in the order of P0 §4."""

    UNCONDITIONAL_DEFAULT = "1_UNCONDITIONAL_DEFAULT"  # Ends with a constant default.
    OTHER_CATEGORIES = "2_OTHER_CATEGORIES"  # Two or more other categories.
    DEFAULT_NOWHERE_ELSE = "3_DEFAULT_NOWHERE_ELSE"  # No other return gives it.
    CATEGORY_USE = "4_CATEGORY_USE"  # The category decides later logic.
    ATTRIBUTION = "5_ATTRIBUTION"  # Stored items came from this function.
    SUBSTANTIVE_CATEGORY = "6_SUBSTANTIVE_CATEGORY"  # A real category of the task.


class ConditionState(StrEnum):
    ESTABLISHED = "ESTABLISHED"  # The evidence shows it holds.
    DISPROVEN = "DISPROVEN"  # The evidence shows it does not hold.
    INDETERMINATE = "INDETERMINATE"  # Neither is shown.
    NOT_EVALUATED = "NOT_EVALUATED"  # Question A stopped the row.


class UseReason(StrEnum):
    NO_CATEGORY_TEST = "NO_CATEGORY_TEST"  # it is only stored, printed, counted or displayed
    USE_NOT_SETTLED = "USE_NOT_SETTLED"  # A use is neither shown nor excluded.
    NOT_USED_IN_DECISIONS = "NOT_USED_IN_DECISIONS"  # condition 6 also needs condition 4


@dataclass(frozen=True)
class Finding:
    """The state of one condition, with reasons and evidence."""

    state: ConditionState
    reasons: tuple[str, ...] = ()  # of condition 6 also when it holds: what shows the role
    evidence_ids: tuple[str, ...] = ()


NOT_EVALUATED = Finding(ConditionState.NOT_EVALUATED)
STRUCTURE = {  # P0 §4 conditions 1 to 3, as Step 3 reports them
    Condition.UNCONDITIONAL_DEFAULT: {CandidateReason.NO_UNCONDITIONAL_DEFAULT},
    Condition.OTHER_CATEGORIES: {
        CandidateReason.OTHER_RETURN_NOT_A_CATEGORY,
        CandidateReason.FEWER_THAN_TWO_OTHER_CATEGORIES,
    },
    Condition.DEFAULT_NOWHERE_ELSE: {CandidateReason.DEFAULT_RETURNED_ELSEWHERE},
}


@dataclass(frozen=True)
class RiskRow:
    """Question B for one result version. `YES` is a reason to check, never an error."""

    candidate_id: str
    version: ResultVersion | None
    state: RiskState
    conditions: Mapping[Condition, Finding]
    stopped_by: RelevanceState | None  # the Question A outcome that left B unevaluated
    fallback: Share | None  # over classifications, never the exposure of Question A
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class Risks:
    """Question B for one proposal."""

    proposal_id: str
    rows: tuple[RiskRow, ...]
    state: RiskState | None  # NOT_EVALUATED when there is no row, otherwise per row
    reason: RelevanceReason | None  # why Question A had no row


def judge(states: Mapping[Condition, ConditionState], complete: bool) -> RiskState:
    """The outcome table of P0 §4."""
    found = {states[condition] for condition in Condition}
    if ConditionState.NOT_EVALUATED in found:
        raise ValueError("Question B needs all six conditions")
    if found == {ConditionState.ESTABLISHED}:
        return RiskState.YES
    # Absence needs a disproven condition and a complete search.
    absent = ConditionState.DISPROVEN in found and complete
    return RiskState.NO if absent else RiskState.INDETERMINATE


def structure(
    reasons: tuple[CandidateReason, ...], evidence_ids: tuple[str, ...]
) -> dict[Condition, Finding]:
    """Conditions 1 to 3, read from the block that defines the function."""
    found = {}
    for condition, failures in STRUCTURE.items():
        against = tuple(str(reason) for reason in reasons if reason in failures)
        state = ConditionState.DISPROVEN if against else ConditionState.ESTABLISHED
        found[condition] = Finding(state, against, evidence_ids)
    return found


def attribution(row: ResultRow, status: CandidateStatus) -> Finding:
    """Condition 5. Uncertain evidence never shows that the items came from elsewhere."""
    settled = row.status is AttributionStatus.ESTABLISHED and row.version is not None
    if settled and status is CandidateStatus.QUALIFIES:
        return Finding(ConditionState.ESTABLISHED, (), row.evidence_ids)
    reasons = tuple(str(reason) for reason in (*row.reasons, *row.doubts))
    return Finding(ConditionState.INDETERMINATE, reasons, row.evidence_ids)


def use(found: CategoryUse) -> Finding:
    """Condition 4, from what the category-use trace found."""
    if found.established:
        return Finding(ConditionState.ESTABLISHED, (), found.evidence_ids)
    if found.possible:
        return Finding(ConditionState.INDETERMINATE, (UseReason.USE_NOT_SETTLED,))
    return Finding(ConditionState.DISPROVEN, (UseReason.NO_CATEGORY_TEST,))


def substantive(
    task: Specification, default: str, others: set[str], mapped: bool, used: ConditionState
) -> Finding:
    """Condition 6: named by the task as an ordinary category, and used to decide something."""
    role, reason = task.role(default, others, mapped)
    state = {
        Role.ORDINARY: ConditionState.ESTABLISHED,
        Role.EXCLUDED: ConditionState.DISPROVEN,
        Role.UNCLEAR: ConditionState.INDETERMINATE,
    }[role]
    reasons = (str(reason),)
    if state is not ConditionState.DISPROVEN and used is not ConditionState.ESTABLISHED:
        state = used if used is ConditionState.DISPROVEN else ConditionState.INDETERMINATE
        reasons += (str(UseReason.NOT_USED_IN_DECISIONS),)
    return Finding(state, reasons, task.evidence_ids)


class RiskAssessor:
    """Judges the six conditions for each row."""

    def __init__(self, prefix: ProposalPrefix, extraction: Extraction, deriver: Deriver):
        self.ledger, self.extraction = prefix.ledger, extraction
        self.behind = Slice(prefix, deriver)
        self.task = read_specification(prefix.ledger)
        self.candidates = {item.definition_id: item for item in extraction.candidates}

    def may_be_mapped(self, default: str) -> bool:
        """Whether the root's code names the default anywhere except in what functions return."""
        for scope in self.ledger.program.blocks.values():
            nodes = list(ast.walk(scope.tree))
            returned = {id(node.value) for node in nodes if isinstance(node, ast.Return)}
            for node in nodes:
                text = node.value if isinstance(node, ast.Constant) else None
                if isinstance(text, str) and id(node) not in returned:
                    if text == default or (
                        any(map(str.isalnum, default)) and mentions(text, default)
                    ):
                        return True
        return False

    def assess(self, row: ResultRow, relevance: RelevanceRow) -> RiskRow:
        """Judge all six conditions for one row, if its Question A is YES."""
        fallback = None
        if row.fallback_positions is not None and row.items is not None:
            fallback = Share(len(row.fallback_positions), row.items, UNIT)
        if relevance.state is not RelevanceState.YES:
            skipped = dict.fromkeys(Condition, NOT_EVALUATED)
            return RiskRow(
                candidate_id=row.candidate_id,
                version=row.version,
                state=RiskState.NOT_EVALUATED,
                conditions=skipped,
                stopped_by=relevance.state,
                fallback=fallback,
                evidence_ids=row.evidence_ids,
            )
        definition = self.ledger.program.catalogue.definitions[row.candidate_id]
        default = next(item.text for item in definition.returns if item.unconditional)
        others = {item.text for item in definition.returns} - {default, None}
        candidate = self.candidates[row.candidate_id]
        used = use(category_use(self.behind, row))
        written = self.behind.lineage.facts[definition.block_id].evidence_ids
        found = structure(candidate.reasons, written) | {
            Condition.CATEGORY_USE: used,
            Condition.ATTRIBUTION: attribution(row, candidate.status),
            Condition.SUBSTANTIVE_CATEGORY: substantive(
                self.task, default, others, self.may_be_mapped(default), used.state
            ),
        }
        states = {condition: finding.state for condition, finding in found.items()}
        evidence = {i for finding in found.values() for i in finding.evidence_ids}
        return RiskRow(
            candidate_id=row.candidate_id,
            version=row.version,
            state=judge(states, self.extraction.search.complete),
            conditions=found,
            stopped_by=None,
            fallback=fallback,
            evidence_ids=tuple(sorted(evidence)),
        )


def assess_risks(
    prefix: ProposalPrefix, extraction: Extraction, relevance: Relevance, deriver: Deriver
) -> Risks:
    """Question B for every row of one proposal, in the A to D order of v3.3 §6."""
    if {extraction.proposal_id, relevance.proposal_id} != {prefix.proposal_id}:
        raise ValueError("candidates, relevance and prefix belong to different proposals")
    pairs = list(zip(extraction.rows, relevance.rows, strict=True))
    if any((a.candidate_id, a.version) != (b.candidate_id, b.version) for a, b in pairs):
        raise ValueError("relevance was assessed for other rows")
    if not pairs:
        return Risks(prefix.proposal_id, (), RiskState.NOT_EVALUATED, relevance.reason)
    assessor = RiskAssessor(prefix, extraction, deriver)
    rows = tuple(assessor.assess(row, found) for row, found in pairs)
    return Risks(prefix.proposal_id, rows, None, None)
