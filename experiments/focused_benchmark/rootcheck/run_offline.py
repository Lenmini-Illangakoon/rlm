"""Offline entry point: one manifest-listed trace in, one deterministic JSON report out.
Flow: verify the input, build the ledger, decide each root turn, write the report (Step 9,
P0 §1 and §6, v3.3 §3.6 and §8.1). A thin adapter over the shared analyser: it adds no rule
of its own, and it holds, sends and changes nothing.
"""

import argparse
import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import fields, is_dataclass
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

from .decide import AssessedRow, Decision, Qualified, decide, effective_proposal
from .ledger import Ledger, build_ledger, proposal_prefix
from .models import SETTINGS_PATH, Policy, load_policy
from .reuse import Reuse, find_reuse
from .tokens import INPUT_ID, CountTokens, load_counter
from .trace_reader import BENCHMARK_DIR, TRACE_KINDS, InputError, InputKind, TraceReader

REPORT_ROOT = BENCHMARK_DIR / ".local" / "rootcheck"
NAME = re.compile(r"[A-Za-z0-9_-]+")
FOLDER = re.compile(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*")
REVISION = re.compile(r"[0-9a-f]{40}")
MARK = "constructed"  # row key of a constructed trace. The analyser never sees it.

# What the sections of a report do and do not say.
NOTES = {
    "recorded_evidence": "Observed events. In a constructed trace, see constructed_evidence.",
    "derived_assessment": "Questions A to C and possible reuse, derived from that evidence.",
    "simulated_feasibility": "Question D. Each condition names its basis. Amounts are assumed.",
    "proposed_action": "An offline proposal. HOLD was not carried out. ALLOW, an empty candidate "
    "set or a missing match never shows that the answer is correct or was verified.",
    "intervention": "No answer was suppressed and no message was sent.",
}


class ConstructedMarkError(InputError):
    """The marks of a trace do not fit its listed kind."""


# Plain values


def plain(value: Any) -> Any:
    """JSON form of a record. Fields that a record hides from its `repr` are left out."""
    if isinstance(value, Enum):
        return value.value
    if value is None or type(value) in (bool, int, str):
        return value
    if isinstance(value, Decimal):
        return str(value)  # exact, where a float would round
    if is_dataclass(value):
        return {item.name: plain(getattr(value, item.name)) for item in fields(value) if item.repr}
    if isinstance(value, Mapping):
        return {str(plain(key)): plain(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        return [plain(item) for item in sorted(value)]
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    raise TypeError(f"{type(value).__name__} has no stable JSON form")


def text_identity(text: str) -> dict[str, Any]:
    """Names a long text without repeating it."""
    raw = text.encode("utf-8", "surrogatepass")
    return {"sha256": hashlib.sha256(raw).hexdigest(), "characters": len(text)}


# Inputs


def split_marks(
    rows: Iterable[Mapping[str, Any]], kind: InputKind
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Take the marks of a constructed trace off its rows, so that they stay out of the ledger."""
    events, marked, inherited = [], [], 0
    for row in rows:
        events.append({key: value for key, value in row.items() if key != MARK})
        if MARK in row:
            event = row["event"]
            place = event.get("event_id") or f"{row['source']}:{event['seq']}"
            marked.append({"event": place, "kind": event["kind"], **row[MARK]})
        else:
            inherited += 1
    # A constructed trace must carry marks and a recorded one none, so neither passes as the other.
    if bool(marked) != (kind is InputKind.CONSTRUCTED_TRACE):
        raise ConstructedMarkError(f"the rows do not carry the marks of a {kind}")
    return events, {"marked_events": marked, "unmarked_events": inherited} if marked else None


def analyser_identity(revision: str, policy: Policy) -> dict[str, Any]:
    """Which code and settings made the report. The caller states the source revision."""
    # File bytes are hashed, so a comment edit changes these digests too. A saved report keeps
    # the ones it was made with.
    folder = Path(__file__).resolve().parent
    modules = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(folder.glob("*.py"))
    }
    listing = "".join(f"{digest}  {name}\n" for name, digest in modules.items())
    return {
        "stated_source_revision": revision,
        "modules_sha256": hashlib.sha256(listing.encode()).hexdigest(),
        "modules": modules,
        "policy_revision": policy.revision,
        "settings_sha256": hashlib.sha256(SETTINGS_PATH.read_bytes()).hexdigest(),
    }


# Sections of one root turn


# Each turn has four sections, kept apart so that no reader takes one for another:
# recorded_evidence is what the trace shows. derived_assessment answers Questions A to C from
# that evidence. simulated_feasibility answers Question D, partly on assumed amounts.
# proposed_action is what RootCheck would do. None of it is carried out here.


def recorded_evidence(ledger: Ledger, decision: Decision) -> dict[str, Any]:
    """The recorded facts of one turn and, for a proposal, its two evidence boundaries."""
    turn = next((item for item in ledger.turns if item.number == decision.turn), None)
    blocks = []
    for block in ledger.blocks:
        if turn and block.id in turn.block_ids:
            shown = plain(block)
            shown["returned_answer"] = shown.pop("final_answer") is not None
            blocks.append(shown)
    candidate = decision.candidate
    return {
        "turn": plain(turn),
        "blocks": blocks,
        "non_proposals": [plain(n) for n in ledger.non_proposals if n.turn == decision.turn],
        "answer": text_identity(candidate.content) if candidate else None,
        "answer_block_id": candidate.block_id if candidate else None,
        "other_answer_block_ids": plain(candidate.other_block_ids) if candidate else [],
        "capture_id": decision.capture_id,
        "last_event_before_cp5": decision.end_id,
        "turn_incomplete": decision.turn_incomplete,
        "gaps": plain(decision.gaps),
    }


def assessed_result(row: AssessedRow) -> dict[str, Any]:
    """Questions A to C of one row. Question D and the action have their own sections."""
    record = plain(row.record)
    elsewhere = ("d", "budget_snapshot", "reasons", "action")
    return {
        "risk_id": row.record.risk_id,
        "record": {name: item for name, item in record.items() if name not in elsewhere},
        "attribution": plain(row.result),
        "question_a": plain(row.relevance),
        "question_b": plain(row.risk),
        "question_c": plain(row.coverage),
    }


def derived_assessment(decision: Decision, reuse: Reuse | None) -> dict[str, Any]:
    """Questions A to C and possible reuse. No simulated amount enters this section."""
    search = decision.search
    return {
        "candidate_search": None
        if search is None
        else {"complete": search.complete, **plain(search)},
        "candidate_set": plain(decision.candidate_set),
        "set_aside": plain(decision.set_aside),
        "rows": [assessed_result(row) for row in decision.rows],
        "possible_reuse": plain(reuse),
    }


def simulated_feasibility(decision: Decision) -> list[dict[str, Any]]:
    """Question D of each row, for the result version that the row assesses."""
    return [
        {
            "risk_id": row.record.risk_id,
            "version": plain(row.record.version),
            "state": plain(row.record.d),
            "question_d": plain(row.feasibility),
        }
        for row in decision.rows
    ]


def ranked_risk(item: Qualified) -> dict[str, Any]:
    """One ranked risk as a plain record, with its risk id first."""
    return {"risk_id": item.key.risk_id, **plain(item)}


def proposed_action(decision: Decision) -> dict[str, Any]:
    """The decision as the shared analyser made it, with its ranking and its message."""
    chosen = decision.selection
    plan = chosen.plan if chosen else None
    return {
        "action": plain(decision.action),
        "reasons": plain(decision.reasons),
        "hold_available": decision.hold_available,
        "rows": [
            {
                "risk_id": row.record.risk_id,
                "version": plain(row.record.version),
                "eligible": row.qualifies,
                "reasons": plain(row.record.reasons),
            }
            for row in decision.rows
        ],
        "ranked": [ranked_risk(item) for item in chosen.ranked] if chosen else [],
        "selected": [row.record.risk_id for row in decision.selected],
        "duplicates": [ranked_risk(item) for item in chosen.duplicates] if chosen else [],
        "omitted": [
            {"risk_id": item.key.risk_id, "reasons": plain(reasons)}
            for item, reasons in (chosen.omitted if chosen else ())
        ],
        "attempts": plain(chosen.attempts) if chosen else [],
        "message": decision.message,
        "message_tokens": plan.tokens if plan else None,
    }


def turn_report(ledger: Ledger, decision: Decision) -> dict[str, Any]:
    """All that the shared analyser says about one root turn, also when nothing was proposed."""
    proposal = effective_proposal(ledger, decision.turn, at_cp5=False)
    prefix = proposal_prefix(ledger, proposal) if proposal else None
    return {
        "turn": decision.turn,
        "proposal_id": decision.proposal_id,
        "eligible_proposal": decision.proposal_id is not None,
        "recorded_evidence": recorded_evidence(ledger, decision),
        "derived_assessment": derived_assessment(decision, find_reuse(prefix) if prefix else None),
        "simulated_feasibility": simulated_feasibility(decision),
        "proposed_action": proposed_action(decision),
    }


# The report


def build_report(
    input_id: str, revision: str, reader: TraceReader, policy: Policy, count_tokens: CountTokens
) -> dict[str, Any]:
    """Verify one input, then run the shared analyser on its last and on each earlier root turn."""
    if not REVISION.fullmatch(revision):
        raise ValueError("the source revision needs 40 lowercase hex digits")
    listed = reader.entries.get(input_id)
    kind = listed.kind if listed and listed.kind in TRACE_KINDS else InputKind.RECORDED_TRACE
    # The reader refuses an unlisted input, another kind and a wrong digest before parsing.
    rows, marks = split_marks(reader.read_trace(input_id, kind), kind)
    entry = reader.entry(input_id, kind)
    ledger = build_ledger(rows, policy)
    # Without a turn number, `decide` assesses the last root turn.
    last = decide(ledger, count_tokens)
    earlier = [
        decide(ledger, count_tokens, turn=turn.number)
        for turn in ledger.turns
        if turn.number != last.turn
    ]
    return {
        "notes": NOTES,
        "input": {
            "id": entry.id,
            "kind": plain(entry.kind),
            "sha256": entry.sha256,
            "run": ledger.run,
            "events": len(ledger.events),
            "host_events": len(ledger.host_events),
        },
        "constructed_evidence": marks,
        "analyser": analyser_identity(revision, policy),
        "tokenizer": {
            **plain(policy.tokenizer),
            "sha256": reader.entry(INPUT_ID, InputKind.TOKENIZER).sha256,
        },
        "assessed_turn": turn_report(ledger, last),
        "earlier_turns": [turn_report(ledger, decision) for decision in earlier],
        "intervention": {"performed": False, "answers_suppressed": 0, "messages_sent": 0},
    }


# The same input, code and settings must give the same bytes, so that a report can be hashed
# once and checked later. Hence no clock time or machine path, no floats and sorted sets.
def report_bytes(report: Mapping[str, Any]) -> bytes:
    return (json.dumps(report, indent=2, ensure_ascii=True, allow_nan=False) + "\n").encode()


def write_report(input_id: str, folder: str, raw: bytes, root: Path = REPORT_ROOT) -> Path:
    """Write a new private file. An existing report is never replaced."""
    if not NAME.fullmatch(input_id) or not FOLDER.fullmatch(folder):
        raise ValueError("the input id and the folder need plain names")
    target = root.resolve(strict=True).joinpath(*folder.split("/"))
    target.mkdir(parents=True, exist_ok=True)
    # A link inside the folder could send the report somewhere else.
    if target.resolve() != target:
        raise ValueError("the folder passes through a link")
    path = target / f"{input_id}.json"
    # "x" fails on an existing file, so saved evidence cannot be overwritten.
    with path.open("xb") as file:
        file.write(raw)
    return path


def main(arguments: list[str]) -> int:
    """Assess one input, save its report and print the id, proposed action and report digest."""
    parser = argparse.ArgumentParser(description="Assess one listed trace offline.")
    parser.add_argument("input_id")
    parser.add_argument("--revision", required=True, help="source revision, 40 hex digits")
    parser.add_argument("--folder", required=True, help="new or existing folder for the report")
    given = parser.parse_args(arguments)
    policy, reader = load_policy(), TraceReader()
    count_tokens = load_counter(policy.tokenizer, reader)
    report = build_report(given.input_id, given.revision, reader, policy, count_tokens)
    raw = report_bytes(report)
    write_report(given.input_id, given.folder, raw)
    print(given.input_id, report["assessed_turn"]["proposed_action"]["action"], end=" ")
    print(hashlib.sha256(raw).hexdigest())
    return 0
