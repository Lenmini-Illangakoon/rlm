"""Possible reuse of earlier text in an answer the root typed by hand (P0 §2.6, Step 4a).
Only text seen before the submitting response is searched. A match is a possible source.
It never establishes dependency, verification or correctness, and dependency code
never reads a match.
"""

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .helpers import is_read_only
from .ledger import Ledger, ProposalPrefix
from .lineage import Lineage, Source

SHOWN_LIMIT = 20_000  # rlm/utils/parsing.py:26, characters of one block's output in the prompt
WRAPPER = re.compile(r"[^\W\d]\w*\s*=\s*(?=[\[{])")  # such as `solution = ` before JSON
SAYS_NOTHING = {"", "false", "none", "null", "true"}  # with the Python spellings that `print` uses
LABEL = re.compile(r"[^:=]*[^:=\s]\s*[:=]\s+(.*\S)")  # `label: value` or `label = value`


class MatchType(StrEnum):
    OUTPUT_TEXT = "OUTPUT_TEXT"  # The whole answer was printed earlier.
    OUTPUT_JSON = "OUTPUT_JSON"  # Same JSON in earlier output.
    COMPUTED_FIELD = "COMPUTED_FIELD"  # One answer field appears in earlier output.
    MODEL_RESPONSE = "MODEL_RESPONSE"  # The answer is in an earlier model response.


class ReuseStatus(StrEnum):
    POSSIBLE_REUSE = "POSSIBLE_REUSE"  # A possible earlier source was found.
    NO_MATCH = "NO_MATCH"  # Searched; nothing matched.
    NOT_TYPED = "NOT_TYPED"  # the answer was not typed as a literal, so nothing is searched
    INDETERMINATE = "INDETERMINATE"  # the write behind the answer is not evidenced


@dataclass(frozen=True)
class Shown:
    """Text the root had seen: one block's output or one of its own earlier responses."""

    event_id: str
    turn: int
    is_response: bool
    text: str


@dataclass(frozen=True)
class ReuseMatch:
    """One possible source of the answer."""

    type: MatchType
    event_id: str
    place: tuple[int | str, ...] = ()  # of the field inside the answer


@dataclass(frozen=True)
class Reuse:
    """The reuse search for one proposal."""

    proposal_id: str
    status: ReuseStatus
    matches: tuple[ReuseMatch, ...] = ()
    searched_ids: tuple[str, ...] = ()


# Text and JSON


def unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("repeated key")
    return dict(pairs)


def refuse_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


DECODER = json.JSONDecoder(object_pairs_hook=unique_keys, parse_constant=refuse_constant)


def json_documents(text: str) -> Iterator[tuple[Any, int, int]]:
    """JSON objects and lists that start a line. A wrapper counts only where the text starts."""
    position, first = 0, len(text) - len(text.lstrip())
    for line in re.finditer(r"^[ \t]*", text, re.MULTILINE):
        if line.start() < position:
            continue  # inside the last document
        wrapper = WRAPPER.match(text, first) if line.end() == first else None
        start = wrapper.end() if wrapper else line.end()
        if text[start : start + 1] in ("{", "["):
            try:
                value, position = DECODER.raw_decode(text, start)
            except (ValueError, RecursionError):
                continue
            yield value, line.start(), position


def whole_json(text: str) -> Any | None:
    """The one JSON document that makes up a text, or None."""
    found = list(json_documents(text))
    if len(found) != 1:
        return None
    value, start, end = found[0]
    return value if not (text[:start] + text[end:]).strip() else None


def same_json(left: Any, right: Any) -> bool:
    """Compare as JSON text, because Python treats `1`, `1.0` and `True` as equal."""
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def leaves(value: Any, place: tuple[int | str, ...] = ()) -> Iterator[tuple[tuple, Any]]:
    """Text and numbers inside a JSON value. True, false, null and empty text say nothing."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from leaves(item, (*place, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from leaves(item, (*place, index))
    elif value is not None and not isinstance(value, bool) and value != "":
        yield place, value


def line_fields(text: str) -> Iterator[tuple[tuple[int | str, ...], str]]:
    """Each whole line, and what follows its label when it has one."""
    for index, line in enumerate(text.splitlines()):
        label = LABEL.fullmatch(line.strip())
        parts = [((index,), line.strip())]
        parts += [((index, "value"), label.group(1))] if label else []
        yield from (part for part in parts if part[1].lower() not in SAYS_NOTHING)


def field_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value)


def fields(answer: str) -> list[tuple[tuple[int | str, ...], Any]]:
    """The values inside a JSON answer, or the lines and labelled values of a plain-text one."""
    value = whole_json(answer)
    return list(line_fields(answer) if value is None else leaves(value))


def has_text(shown: Shown, answer: str) -> bool:
    """Whether the whole answer stands on its own lines or, in a response, between quotes."""
    text = re.escape(answer.strip())
    quoted = rf"|(?<=[\"'`]){text}(?=[\"'`])" if shown.is_response else ""
    pattern = rf"^[ \t]*{text}[ \t]*$" + quoted
    return bool(answer.strip()) and re.search(pattern, shown.text, re.MULTILINE) is not None


# Matching


def match_answer(answer: str, shown: Iterable[Shown], submitting_turn: int) -> list[ReuseMatch]:
    """Every possible source of an answer. Text from the submitting turn on is refused."""
    whole, separate = whole_json(answer), fields(answer)
    found: list[ReuseMatch] = []
    for item in shown:
        if item.turn >= submitting_turn:
            raise ValueError("only text shown before the submitting response can be a source")
        documents = [value for value, _, _ in json_documents(item.text)]
        same_text = has_text(item, answer)
        equal = whole is not None and any(same_json(whole, value) for value in documents)
        if item.is_response:
            if same_text or equal:
                found.append(ReuseMatch(MatchType.MODEL_RESPONSE, item.event_id))
            continue
        if same_text:
            found.append(ReuseMatch(MatchType.OUTPUT_TEXT, item.event_id))
        elif equal:
            found.append(ReuseMatch(MatchType.OUTPUT_JSON, item.event_id))
        printed = {text for _, text in line_fields(item.text)}
        parsed = [leaf for value in documents for _, leaf in leaves(value)]
        # Plain text has no types. A JSON answer keeps text and numbers apart.
        as_field = json.dumps if whole is not None else field_text
        known = {as_field(leaf) for leaf in parsed}
        for place, value in separate:
            if field_text(value) in printed or as_field(value) in known:
                found.append(ReuseMatch(MatchType.COMPUTED_FIELD, item.event_id, place))
    return found


def visible_output(stdout: str) -> str:
    """Output as the next prompt showed it. A line that was cut off is left out."""
    if len(stdout) < SHOWN_LIMIT:  # a line break is added in front of it
        return stdout
    return stdout[: SHOWN_LIMIT - 1].rpartition("\n")[0]


def shown_before(ledger: Ledger, turn_number: int) -> list[Shown]:
    """What the root had seen when it began to write the response of a turn."""
    found = []
    for turn in ledger.turns:
        if turn.number >= turn_number or turn.selection_id is None:
            continue
        response = ledger.event(turn.selection_id).raw.get("response")
        if isinstance(response, str):
            found.append(Shown(turn.selection_id, turn.number, True, response))
        for block in ledger.blocks:
            if block.turn == turn.number and block.result_id is not None:
                stdout = ledger.event(block.result_id).raw.get("stdout")
                if isinstance(stdout, str):
                    text = visible_output(stdout)
                    found.append(Shown(block.result_id, turn.number, False, text))
    return found


def is_typed(lineage: Lineage, source: Source, turn: int, seen: frozenset[Source]) -> bool:
    """Whether a value is made only of constants written in the submitting response."""
    if source in seen:
        return True
    site, scope = source.site, lineage.ledger.program.blocks[source.block_id]
    calls = [call for call in scope.calls if call.at.leaf == site.at.leaf]
    known = all(is_read_only(t) for call in calls for t in call.targets | call.callbacks)
    if source.block.turn != turn or site.opaque or site.called or not known:
        return False
    for reading in lineage.inputs(source):
        makers = lineage.makers(reading)
        if not makers or not all(is_typed(lineage, m, turn, seen | {source}) for m in makers):
            return False
    return True


def find_reuse(prefix: ProposalPrefix) -> Reuse:
    """Search for possible sources of the proposal's typed answer."""
    ledger, lineage = prefix.ledger, Lineage(prefix.ledger)
    block = next(item for item in ledger.blocks if item.id == prefix.block_id)
    end = (lineage.facts[block.id].ordinal + 1, 0)
    writes = [
        source
        for source in lineage.by_object.get("answer#0", ())
        if source.order < end and source.site.key != "ready"
    ]
    last = max(writes, key=lambda source: source.order, default=None)
    if last is None or last.version is None:
        return Reuse(prefix.proposal_id, ReuseStatus.INDETERMINATE)
    if not is_typed(lineage, last, block.turn, frozenset()):
        return Reuse(prefix.proposal_id, ReuseStatus.NOT_TYPED)
    shown = shown_before(ledger, block.turn)
    answer = ledger.event(prefix.capture_id).raw["content"]
    matches = match_answer(answer, shown, block.turn)
    status = ReuseStatus.POSSIBLE_REUSE if matches else ReuseStatus.NO_MATCH
    searched = tuple(item.event_id for item in shown)
    return Reuse(prefix.proposal_id, status, tuple(matches), searched)
