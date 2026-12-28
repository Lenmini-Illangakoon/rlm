"""Whether the search for classification producers is complete (P0 §2.2, Step 2a).
Only a complete search can support "no risk found". Unsupported code matters here only
when it could hide a classifier: code that is not visible, or an unknown callee.
"""

from dataclasses import dataclass
from enum import StrEnum

from .bindings import Call, Scope
from .ledger import GapCode, Ledger
from .names import KNOWN_CALLS, OPAQUE_BUILTINS, CallKind, Definition, DefinitionKind, Target
from .versions import BlockStatus


class SearchGapReason(StrEnum):
    MISSING_BLOCK = "MISSING_BLOCK"  # A root block could be absent.
    PARSE_FAILURE = "PARSE_FAILURE"  # Block code cannot be read.
    OPAQUE_CODE = "OPAQUE_CODE"  # exec, eval and other generated or dynamic code.
    REBOUND_NAME = "REBOUND_NAME"  # The callee may not be the visible definition.
    UNRESOLVED_CALL = "UNRESOLVED_CALL"  # An unknown callee could classify.
    UNRECOGNISED_LIBRARY = "UNRECOGNISED_LIBRARY"  # An unlisted library call could classify.
    UNRECOGNISED_HARNESS = "UNRECOGNISED_HARNESS"  # An unlisted harness result is used.
    MISSING_HELPER_RESULT = "MISSING_HELPER_RESULT"  # A helper call has no recorded return.


@dataclass(frozen=True)
class SearchGap:
    """One reason why a hidden classifier cannot be ruled out."""

    reason: SearchGapReason
    block_id: str | None
    detail: str = ""  # private: may name something from the trace


@dataclass(frozen=True)
class Search:
    """`complete` is a statement about visibility. It never means verified or risk-free."""

    gaps: tuple[SearchGap, ...]
    definitions: tuple[Definition, ...]
    reachable_ids: tuple[str, ...]  # could have run, which does not show that they did

    @property
    def complete(self) -> bool:
        return not self.gaps


# Ledger gaps that mean a root block, or its place in the window, could be missing.
WINDOW_GAPS = {
    GapCode.BLOCK_COUNT_MISMATCH: SearchGapReason.MISSING_BLOCK,
    GapCode.CODE_UNAVAILABLE: SearchGapReason.PARSE_FAILURE,
    GapCode.MISSING_EVENTS: SearchGapReason.MISSING_BLOCK,
    GapCode.NO_SINGLE_ROOT: SearchGapReason.MISSING_BLOCK,
    GapCode.TURN_NUMBER_MISMATCH: SearchGapReason.MISSING_BLOCK,
    GapCode.UNKNOWN_NODE: SearchGapReason.MISSING_BLOCK,
}


def could_classify(call: Call, target: Target) -> bool:
    """Whether an unknown callee could produce or pass on classifications."""
    if target.kind is CallKind.UNRECOGNISED_HARNESS:
        return call.used
    if target.kind is CallKind.UNRECOGNISED_LIBRARY:
        return call.takes_data
    return call.used or call.takes_data


def call_gaps(call: Call, block_id: str) -> list[SearchGap]:
    """Gaps that one call leaves in the search."""
    found = []
    known = any(target.kind in KNOWN_CALLS for target in call.targets)
    for target in sorted((*call.targets, *call.callbacks), key=lambda item: (item.kind, item.name)):
        if target.kind in KNOWN_CALLS:
            continue
        if target.kind is CallKind.OPAQUE_CODE:
            reason = SearchGapReason.OPAQUE_CODE
        elif target not in call.callbacks and not could_classify(call, target):
            continue
        elif target.kind is CallKind.UNRESOLVED:
            rebound = known and target in call.targets
            reason = SearchGapReason.REBOUND_NAME if rebound else SearchGapReason.UNRESOLVED_CALL
        else:
            reason = SearchGapReason(target.kind)
        found.append(SearchGap(reason, block_id, target.name))
    return found


def scope_gaps(scope: Scope, calls: list[Call], block_id: str) -> list[SearchGap]:
    """Gaps from the calls and opaque references of one scope."""
    found = [gap for call in calls for gap in call_gaps(call, block_id)]
    names = sorted({m.target for m in scope.references} & OPAQUE_BUILTINS)
    return found + [SearchGap(SearchGapReason.OPAQUE_CODE, block_id, name) for name in names]


def search_window(ledger: Ledger) -> Search:
    """Check every root block of a ledger, normally one cut at a proposal's capture."""
    program = ledger.program
    gaps = [
        SearchGap(WINDOW_GAPS[gap.code], gap.event_id, gap.detail)
        for gap in ledger.gaps
        if gap.code in WINDOW_GAPS
    ]
    gaps += [
        SearchGap(SearchGapReason.MISSING_BLOCK, gap.event_id, gap.detail)
        for gap in ledger.gaps
        if gap.code is GapCode.MISSING_FIELD and gap.detail == "phase"
    ]
    statuses = {block.id: block.status for block in ledger.blocks}
    for helper in ledger.helper_calls:
        # A failed block explains a helper call with no return.
        if helper.return_id is None and statuses.get(helper.block_id) is not BlockStatus.FAILED:
            gaps.append(SearchGap(SearchGapReason.MISSING_HELPER_RESULT, helper.block_id))

    used: set[str] = set()
    for block in ledger.block_facts:
        scope = program.blocks.get(block.id)
        if scope is None:
            continue  # unreadable, which is already a gap unless nothing ran
        # Only code up to the capture belongs to the window.
        cut = not block.has_result and block.reached is not None
        calls = [call for call in scope.calls if not cut or call.at.order <= block.reached]
        gaps += scope_gaps(scope, calls, block.id)
        used |= program.used_definitions(scope, calls)
    reachable = program.reachable(used)
    for item in reachable:
        definition = program.catalogue.definitions[item]
        if definition.kind is not DefinitionKind.CLASS:
            body = program.body(item)
            gaps += scope_gaps(body, body.calls, definition.block_id)
    return Search(tuple(dict.fromkeys(gaps)), program.definitions(), tuple(sorted(reachable)))
