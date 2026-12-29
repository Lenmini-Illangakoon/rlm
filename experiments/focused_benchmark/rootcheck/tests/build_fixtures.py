"""Builds the constructed cases T04 and T05 from the verified R02-A2 trace (Step 9, P0 §9).

Stages: read, run the inserted code on copies of recorded values, insert its events, renumber
what follows, label every change. Recorded Python is never run. Names, categories and positions
come from the evidence, so none is typed here. Output is private and never replaces a file.
"""

import contextlib
import copy
import hashlib
import io
import json
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from conftest import OUTPUT_DIR, block_network

from experiments.focused_benchmark.rootcheck.candidates import extract_candidates
from experiments.focused_benchmark.rootcheck.derivation import derive_values
from experiments.focused_benchmark.rootcheck.ledger import build_ledger, proposal_prefix
from experiments.focused_benchmark.rootcheck.models import load_policy
from experiments.focused_benchmark.rootcheck.specification import read_specification
from experiments.focused_benchmark.rootcheck.trace_reader import InputKind, TraceReader

SOURCE = "R02-A2"
FOLDER = OUTPUT_DIR / "constructed"
MARK = "constructed"
UNRECORDED = "unobserved"  # observation.py, `snapshot`: the key that stands for a hidden value
HELPER = "llm_query"

# P0 §9.1, exactly as frozen.
PAIR_COUNT_CHECK = """\
audit_n = len(eligible_users)
pair_count_ok = len(pairs) == audit_n * (audit_n - 1) // 2
print("Pair-count check:", pair_count_ok)"""

# The two blocks of the full audit. The fields in capitals are filled from the evidence.
# The stored label chooses the records (allowed by P0 §5.2) and is not part of the request.
ASK = """\
audit_lines = [f"{i}. {TEXT}" for i, (PARTS) in enumerate(RECORDS) if LABEL == CATEGORY]
audit_prompt = "\\n".join([HEAD, "\\n".join(audit_lines)])
audit_reply = llm_query(audit_prompt)"""
COMPARE = """\
audit_result = []
for audit_line in audit_reply.splitlines():
    audit_part = audit_line.split(". ")
    audit_result.append((int(audit_part[0]), audit_part[1] == RECORDS[int(audit_part[0])][PLACE]))
print(audit_result)"""
INSTRUCTION = (
    "Classify each numbered question below in this way, from its text alone. Reply with one "
    "line per question: its number, a full stop, a space and the category name, without quotes."
)

BUILTINS = {"enumerate": enumerate, "int": int, "len": len, "print": print}


class FixtureBlocked(Exception):
    """The case cannot be built from the recorded evidence. Nothing is guessed instead."""


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def as_json(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def dump(rows: list[dict[str, Any]]) -> bytes:
    """The line format of the recorded trace, so that unchanged rows keep their bytes."""
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode()


# Recorded state


class Unrecorded:
    """Stands for a value that the observer did not record. Any use stops the fixture."""

    def __init__(self, reason: str):
        self.reason = reason


def refuse(self: Unrecorded, *_: Any) -> Any:
    raise FixtureBlocked("inserted code used a value that was not recorded")


# The marker can be carried along, but reading it in these ways raises, so no code can build on
# a value nobody saw.
for name in "bool call contains eq format getitem hash iter len lt repr str".split():
    setattr(Unrecorded, f"__{name}__", refuse)


def restored(value: Any) -> Any:
    """A copy of a recorded value for the inserted code."""
    if type(value) is dict and set(value) == {UNRECORDED}:
        return Unrecorded(value[UNRECORDED])
    if type(value) is dict:
        return {key: restored(item) for key, item in value.items()}
    return [restored(item) for item in value] if type(value) is list else value


def snapshot(value: Any) -> Any:
    """The rules of `snapshot` in observation.py, for the types that can occur here."""
    if type(value) is Unrecorded:
        return {UNRECORDED: value.reason}
    if type(value) in (str, int, float, bool, type(None)):
        return value
    if type(value) in (list, tuple):
        return [snapshot(item) for item in value]
    if type(value) is dict:
        return {key: snapshot(item) for key, item in value.items() if type(key) is str}
    return {UNRECORDED: "non-builtin value"}


# Running the inserted code


@dataclass
class Executed:
    """One inserted block as it really ran."""

    code: str
    stdout: str
    state: dict[str, Any]  # the snapshot after the block
    calls: list[tuple[str, str]] = field(default_factory=list)  # prompt and scripted reply


# Recorded Python is never run: it is untrusted code that a model wrote, and a second run
# could differ from the recorded one. Only the reviewed blocks of this file are executed.


def require_blocked_network() -> None:
    """Refuse to run code unless the audit hook of `conftest.py` stops connections."""
    try:
        sys.audit("socket.connect", None, None)
    except RuntimeError:
        return
    raise FixtureBlocked("the network is not blocked")


def execute(
    codes: tuple[str, ...], state: Mapping[str, Any], helper: Callable[[str], str] | None = None
) -> list[Executed]:
    """Run reviewed blocks as local_repl.py:573-603 does, on a copy of the recorded state."""
    require_blocked_network()
    space, found = restored(copy.deepcopy(dict(state))), []
    for code in codes:
        calls: list[tuple[str, str]] = []

        def ask(prompt: str, calls: list[tuple[str, str]] = calls) -> str:
            if helper is None:
                raise FixtureBlocked("this case has no scripted helper")
            calls.append((prompt, helper(prompt)))
            return calls[-1][1]

        # Few builtins and a scripted helper only: no imports, files or providers.
        shared = {"__builtins__": BUILTINS, HELPER: ask}
        names, shown = {**shared, **space}, io.StringIO()
        with contextlib.redirect_stdout(shown):
            exec(compile(code, "<inserted fixture code>", "exec"), names, names)  # reviewed above
        for key, value in names.items():
            if key not in shared and not key.startswith("_"):
                space[key] = value
        found.append(Executed(code, shown.getvalue(), snapshot(space), calls))
    return found


# What the evidence says about the applicable result


@dataclass(frozen=True)
class Applicable:
    """The result version behind the answer, as the shared analyser attributes it."""

    records: str  # variable
    width: int
    place: int  # of the label
    text: int  # of the source text
    positions: tuple[int, ...]
    items: tuple[tuple[str, str], ...]  # source text and stored label of every record
    fallback: str
    categories: frozenset[str]
    criteria: str  # every sentence of the task that names all categories, word for word


def applicable_result(rows: list[dict[str, Any]], state: Mapping[str, Any]) -> Applicable:
    """Read the affected records with the existing extraction. No count or sample is typed here."""
    ledger = build_ledger(rows, load_policy())
    prefix = proposal_prefix(ledger, ledger.proposals[-1])
    # Exactly one candidate row is supported.
    (row,) = extract_candidates(prefix, derive_values(prefix)).rows
    if row.fallback_positions is None or row.version is None or len(row.path or ()) != 1:
        raise FixtureBlocked("the affected records are not established")
    records, (place,) = state[row.version.binding], row.path
    (width,) = {len(item) for item in records}
    # The source text must be the only field, besides the label, that is text in every record.
    texts = [
        index
        for index in range(width)
        if index != place and all(type(item[index]) is str for item in records)
    ]
    if len(texts) != 1:
        raise FixtureBlocked("the source text of a record is not settled")
    returns = next(d for d in prefix.ledger.definitions if d.id == row.candidate_id).returns
    categories = frozenset(item.text for item in returns)
    (fallback,) = {item.text for item in returns if item.unconditional}
    sentences = [
        sentence
        for text in read_specification(prefix.ledger).texts
        for line in text.splitlines()
        for sentence in re.split(r"(?<=\.)\s+", line)
        if all(name in sentence for name in categories)
    ]
    if not sentences:
        raise FixtureBlocked("no sentence of the task names every category")
    items = tuple((item[texts[0]], item[place]) for item in records)
    # The inserted code picks records by their label, so that must pick exactly the records that
    # the analyser attributes to the fallback.
    if [i for i, (_, label) in enumerate(items) if label == fallback] != [*row.fallback_positions]:
        raise FixtureBlocked("the fallback label does not select the affected records")
    return Applicable(
        row.version.binding,
        width,
        place,
        texts[0],
        row.fallback_positions,
        items,
        fallback,
        categories,
        "\n".join(dict.fromkeys(sentences)),
    )


# The audit of T04


def audit_blocks(found: Applicable) -> tuple[str, str]:
    """The reviewed templates with the names and places of the evidence."""
    parts = [f"part{index}" for index in range(found.width)]
    values = {
        "RECORDS": found.records,
        "PARTS": ", ".join(parts),
        "TEXT": parts[found.text],
        "LABEL": parts[found.place],
        "CATEGORY": repr(found.fallback),
        "HEAD": repr(audit_head(found)),
        "PLACE": str(found.place),
    }

    def fill(template: str) -> str:
        return re.sub(r"\b(" + "|".join(values) + r")\b", lambda m: values[m[1]], template)

    return fill(ASK), fill(COMPARE)


def audit_head(found: Applicable) -> str:
    """The task's own criteria, then the reply format. No record's stored label is given."""
    return f"{found.criteria}\n{INSTRUCTION}"


def expected_request(found: Applicable) -> str:
    """The request, written without the inserted code: criteria, positions and source texts."""
    lines = [f"{position}. {found.items[position][0]}" for position in found.positions]
    return "\n".join([audit_head(found), *lines])


def prepare_reply(found: Applicable) -> bytes:
    """The synthetic second judgements, made before any inserted code runs."""
    return as_json(
        {
            "status": "synthetic",
            "how": "Written by the fixture builder, not by a model. P0 §9.1 requires that all "
            "judgements match, so every requested position gets the one category that P0 §9.1 "
            "implies. The reply says nothing about the correctness of a stored label and nothing "
            "about the reliability or independence of a real helper.",
            "request_sha256": digest(expected_request(found).encode()),
            "requested_positions": list(found.positions),
            "reply": "\n".join(f"{position}. {found.fallback}" for position in found.positions),
        }
    )


def scripted_helper(prepared: bytes, expected: str) -> Callable[[str], str]:
    """An inert helper: one known request, one frozen reply, checked by digest."""
    if digest(prepared) != expected:
        raise FixtureBlocked("the prepared reply changed after it was frozen")
    content, used = json.loads(prepared), []

    def reply(prompt: str) -> str:
        if used or digest(prompt.encode()) != content["request_sha256"]:
            raise FixtureBlocked("the request is not the one the reply was prepared for")
        used.append(True)
        return content["reply"]

    return reply


# Building a trace


def renamed(value: Any, rename: Callable[[str], str]) -> Any:
    """Apply a renaming to every text inside a recorded value."""
    if type(value) is dict:
        return {key: renamed(item, rename) for key, item in value.items()}
    if type(value) is list:
        return [renamed(item, rename) for item in value]
    return rename(value) if type(value) is str else value


@dataclass(frozen=True)
class Submission:
    """The submitting turn of the recorded trace: positions of its rows."""

    start: int  # python_start of the capturing block
    result: int
    selection: int
    response: str


def submission(rows: list[dict[str, Any]]) -> Submission:
    """Find the turn that submits. It must have the simple layout that the builder supports."""
    # The first selection with an answer marks the turn. The block before it captured the answer.
    kinds = [(row["source"], row["event"]["kind"]) for row in rows]
    selection = next(
        i
        for i, row in enumerate(rows)
        if kinds[i] == ("worker", "iteration_selection") and row["event"]["selected"] is not None
    )
    result, start = (
        max(i for i in range(selection) if kinds[i] == ("worker", kind))
        for kind in ("python_result", "python_start")
    )
    turn = rows[selection]["event"]
    one_block = turn["code_block_count"] == 1
    if not one_block or kinds[start - 1] != ("worker", "provider_return"):
        raise FixtureBlocked("the submitting turn has an unsupported layout")
    return Submission(start, result, selection, turn["response"])


def fenced(codes: tuple[str, ...]) -> str:
    """The inserted blocks as they stand in front of the recorded response."""
    return "".join(f"```repl\n{code}\n```\n\n" for code in codes)


def build_trace(
    case: str, rows: list[dict[str, Any]], executed: list[Executed]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Insert executed blocks in front of the capturing block and regenerate what follows.
    Returns the new rows and the list of changes that the label file stores.
    """
    place = submission(rows)
    old, new = rows[0]["event"]["run_id"], f"constructed-{case}"
    before = rows[place.start - 1]["event"]
    first = rows[place.start]["event"]
    inserted: list[dict[str, Any]] = []
    blocks = []

    def emit(kind: str, action: str | None, synthetic: list[str], **data: Any) -> str:
        """One event in the layout of `Observer.emit`."""
        seq = before["seq"] + len(inserted) + 1
        event = {
            "run_id": new,
            "event_id": f"{new}:e{seq:05d}",
            "seq": seq,
            "monotonic_ns": before["monotonic_ns"] + len(inserted) + 1,
            "kind": kind,
            "node": f"{new}:{first['node'].partition(':')[2]}",
            "action": action,
            "slot": None,
            **data,
        }
        mark = {"status": "inserted", "synthetic": ["monotonic_ns", *synthetic]}
        inserted.append({"source": "worker", "event": event, MARK: mark})
        return event["event_id"]

    # Insert: each executed block becomes events as the observer would have written them.
    recorded = rows[place.result]["event"]
    names: list[str] = []
    for block in executed:
        started = emit("python_start", None, [], code=block.code, phase="execution")
        for prompt, reply in block.calls:
            call = emit(
                "helper_start",
                started,
                [],
                helper=f"_{HELPER}",
                inputs={"args": [prompt], "kwargs": {}},
                route="plain",
                batch=False,
            )
            emit(
                "helper_return",
                call,
                ["result"],
                helper=f"_{HELPER}",
                result=reply,
                slots=None,
                consumption="available to same-block Python; dependency requires code review",
            )
        emit(
            "python_result",
            started,
            ["execution_time"],
            stdout=block.stdout,
            stderr="",
            phase="execution",
            execution_time=0.0,
            locals=block.state,
            final_answer=None,
            exception_detail=recorded["exception_detail"],
        )
        names = [name for name in block.state if name not in recorded["locals"]]
        blocks.append({"code": block.code, "code_sha256": digest(block.code.encode())})

    # The original computation is kept: the check may add names but change no recorded value.
    last = executed[-1].state
    if {name: last[name] for name in recorded["locals"]} != recorded["locals"]:
        raise FixtureBlocked("the inserted code changed a recorded value")
    # Renumber: later events move up by the number inserted, and references to them move too.
    shift, moved = len(inserted), re.compile(re.escape(old) + r":e(\d{5})")
    prefix = fenced(tuple(block.code for block in executed))
    changes: list[dict[str, Any]] = []

    def new_id(text: str) -> str:
        if text == old:
            return new
        match = moved.fullmatch(text)
        if match is None:
            return text
        number = int(match[1])
        return f"{new}:e{number + shift * (number >= first['seq']):05d}"

    made: list[dict[str, Any]] = []
    correspondence = []
    for index, row in enumerate(rows):
        if index == place.start:
            made += inserted
        event = renamed(row["event"], new_id)
        fields = []
        if row["source"] == "worker":
            event["seq"] += shift * (event["seq"] >= first["seq"])
            correspondence.append([row["event"]["event_id"], event["event_id"]])
        # Wherever the submitting response is repeated, it now starts with the inserted blocks.
        told = renamed(event, lambda t: prefix + t if t == place.response else t)
        if told != event:
            event, fields = told, ["response text"]
        if index == place.selection:
            event["code_block_count"] += len(executed)
            fields.append("code_block_count")
        # That block is not run again. Its recorded snapshot only gains the new names.
        if index == place.result:
            event["locals"] = {**event["locals"], **{name: last[name] for name in names}}
            fields.append("locals")
        made.append({"source": row["source"], "event": event})
        if fields:
            made[-1][MARK] = {"status": "changed", "fields": fields, "synthetic": []}
            position = event.get("event_id") or f"{row['source']}:{event['seq']}"
            changes.append({"event": position, "fields": fields})
    # Label: enough to tell every change apart and to take it back.
    label = {
        "run": {"from": old, "to": new},
        "inserted_event_ids": [row["event"]["event_id"] for row in inserted],
        "renumbered": {"from_seq": first["seq"], "shift": shift},
        "response_prefix": prefix,
        "added_blocks": len(executed),
        "added_names": names,
        "changed_events": changes,
        "inserted_blocks": blocks,
        "event_correspondence": correspondence,
    }
    return made, label


# The two cases

PROCEDURE = [
    "Read the source trace through the manifest and check its SHA-256.",
    "Copy the snapshot of the block before the submitting one. Hidden values become markers that "
    "stop the build when code uses them.",
    "Run only the inserted code, with the network blocked and no provider client.",
    "Insert its events in front of the capturing block, in the layout of observation.py.",
    "Regenerate what follows: event numbers and references, the snapshot of the capturing block, "
    "the submitting response and its number of code blocks. Give the run its own name.",
]
INHERITED = [
    "The capturing block was not run again. Its code, output, writes, capture and answer are the "
    "recorded ones.",
    "Token usage, costs, times and response ids of the submitting request are the recorded ones. "
    "They describe the original response, not the longer constructed one.",
    "Host events keep their own numbers. Only the response text of the submitting turn changed.",
]
COMMON_SYNTHETIC = [
    "The added code blocks. No model wrote them.",
    "monotonic_ns of inserted events: the recorded time before them plus 1, 2, 3 and so on.",
    "execution_time of inserted results: 0.0.",
]


@dataclass(frozen=True)
class Built:
    """The files of one case, in the order in which they are written."""

    trace: bytes
    label: bytes
    prepared: bytes | None = None


def read_source() -> tuple[list[dict[str, Any]], str]:
    """The recorded rows, only if writing them again gives the very same bytes."""
    reader = TraceReader()
    entry = reader.entry(SOURCE, InputKind.RECORDED_TRACE)
    rows = list(reader.read_trace(SOURCE))
    if digest(dump(rows)) != entry.sha256:
        raise FixtureBlocked("the source trace cannot be written back byte for byte")
    return rows, entry.sha256


def build(case: str, freeze: Callable[[bytes], None] = lambda raw: None) -> Built:
    """Build one case. `freeze` stores the prepared reply before any inserted code runs."""
    # Read the verified source and the state before the submitting turn.
    rows, source_digest = read_source()
    place = submission(rows)
    earlier = max(
        i for i in range(place.start) if rows[i]["event"]["kind"] == "python_result"
    )  # its state is the one the submitting turn started with
    state = rows[earlier]["event"]["locals"]
    prepared, audit = None, None
    synthetic, inherited = list(COMMON_SYNTHETIC), list(INHERITED)
    # Run: the relevant audit for one case, the unrelated check for the other.
    if case == "T04":
        found = applicable_result(rows, state)
        prepared = prepare_reply(found)
        frozen = digest(prepared)
        freeze(prepared)
        executed = execute(audit_blocks(found), state, scripted_helper(prepared, frozen))
        synthetic.append(
            "The helper reply (field `result` of helper_return). It was prepared and hashed first."
        )
        inherited.append(
            "No socket, provider or host event stands for the helper call, because none happened."
        )
        audit = {
            "records": len(found.positions),
            "positions": list(found.positions),
            "categories_in_request": sorted(found.categories),
            "request_sha256": json.loads(prepared)["request_sha256"],
            "prepared_reply_sha256": frozen,
            "selection": "The inserted code uses the stored label to choose the records. The "
            "request does not contain it, nor the classifier, its rules or the reason for the "
            "choice.",
        }
    elif case == "T05":
        executed = execute((PAIR_COUNT_CHECK,), state)
    else:
        raise ValueError(f"unknown case {case!r}")
    # Insert, renumber and label.
    made, changes = build_trace(case, rows, executed)
    trace = dump(made)
    label = {
        "status": "constructed",
        "case": case,
        "meaning": "A constructed test of decision logic. It is no recorded run and adds no "
        "evidence about accuracy, label correctness or a real helper.",
        "source": {"id": SOURCE, "sha256": source_digest},
        "trace_sha256": digest(trace),
        "procedure": PROCEDURE,
        "changes": changes,
        "synthetic": synthetic,
        "inherited": inherited,
        "audit": audit,
    }
    return Built(trace, as_json(label), prepared)


def write_new(path: Path, raw: bytes) -> None:
    """Create a private file. A file that is there already is never replaced."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as file:
        file.write(raw)


def main(case: str, folder: Path = FOLDER) -> None:
    """Write one case, the prepared reply first."""
    # Block the network before any inserted code can run.
    sys.addaudithook(block_network)
    target = folder / case
    built = build(case, lambda raw: write_new(target / "prepared_reply.json", raw))
    write_new(target / "trace.jsonl", built.trace)
    write_new(target / "label.json", built.label)
    for path in sorted(target.iterdir()):
        print(case, path.name, digest(path.read_bytes()))
