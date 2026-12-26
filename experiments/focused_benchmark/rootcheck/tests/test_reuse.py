"""Possible reuse in answers typed by hand (P0 §2.6)."""

import json

import pytest
from made_up_trace import MadeUpTrace, build

from experiments.focused_benchmark.rootcheck.candidates import Extractor, extract_candidates
from experiments.focused_benchmark.rootcheck.derivation import derive_values
from experiments.focused_benchmark.rootcheck.ledger import proposal_prefix
from experiments.focused_benchmark.rootcheck.reuse import (
    SHOWN_LIMIT,
    MatchType,
    ReuseStatus,
    Shown,
    find_reuse,
    match_answer,
)

PLAIN = "alpha beta\ngamma"
VALUES = {"name": "delta", "size": 41, "parts": [1.5, "echo"]}
AS_JSON = json.dumps(VALUES)


def typed(answer):
    return f'text = {answer!r}\nanswer["content"] = text\nanswer["ready"] = True'


def prefix_for(answer, earlier=(), code=None, same_turn=(), later=()):
    """One turn per earlier (output, response), then the submitting turn."""
    trace = MadeUpTrace()
    for output, response in earlier:
        trace.block("print(1)", stdout=output)
        trace.end_turn(response=response)
    for output in same_turn:
        trace.block("print(1)", stdout=output)
    trace.block(code or typed(answer), captures=[answer], stdout=answer, text=answer)
    trace.end_turn(selected=answer, response=f"I will send {answer}\n{answer}")
    for output in later:
        trace.block("print(1)", stdout=output)
        trace.end_turn(response=output)
    ledger = build(trace.rows)
    return proposal_prefix(ledger, ledger.proposals[0])


def types(reuse):
    return {match.type for match in reuse.matches}


@pytest.mark.parametrize(
    ("answer", "output", "response", "expected"),
    [
        (PLAIN, f"Result:\n{PLAIN}\ndone", "", {MatchType.OUTPUT_TEXT}),
        (AS_JSON, json.dumps(VALUES, indent=2), "", {MatchType.OUTPUT_JSON}),
        (f"solution = {AS_JSON}", json.dumps(VALUES, indent=2), "", {MatchType.OUTPUT_JSON}),
        (AS_JSON, f"solution = {json.dumps(VALUES, indent=2)}\n", "", {MatchType.OUTPUT_JSON}),
        (AS_JSON, "size: 41\nother = 7", "", {MatchType.COMPUTED_FIELD}),
        (AS_JSON, '{"n": "delta"}', "", {MatchType.COMPUTED_FIELD}),
        (PLAIN, "", f"The answer is\n{PLAIN}\n", {MatchType.MODEL_RESPONSE}),
        (AS_JSON, "", f"x = {json.dumps(VALUES, indent=1)}", {MatchType.MODEL_RESPONSE}),
        ("zeta", "", 'I will use "zeta" next', {MatchType.MODEL_RESPONSE}),
    ],
    ids=[
        "output-text",
        "output-json",
        "wrapper-in-the-answer",
        "wrapper-in-the-output",
        "printed-field",
        "json-field",
        "response-text",
        "response-json",
        "quoted-in-a-response",
    ],
)
def test_match_types(answer, output, response, expected):
    found = find_reuse(prefix_for(answer, [(output, response)]))
    assert found.status is ReuseStatus.POSSIBLE_REUSE
    assert expected <= types(found) <= expected | {MatchType.COMPUTED_FIELD}


TEXT = "status: open\nfinal size = 41\nfirst item\nready: true"


@pytest.mark.parametrize(
    ("output", "places"),
    [
        ("first item", [(2,)]),
        ("status: open", [(0,), (0, "value")]),
        ("other: 41", [(1, "value")]),
        ("41", [(1, "value")]),
        ('{"n": 41, "s": "first item"}', [(1, "value"), (2,)]),
    ],
    ids=["line", "labelled-line", "value-after-another-label", "printed-value", "json"],
)
def test_fields_of_a_plain_text_answer(output, places):
    prefix = prefix_for(TEXT, [("nothing", ""), (output, "")])
    found = find_reuse(prefix)
    assert types(found) == {MatchType.COMPUTED_FIELD}
    assert [match.place for match in found.matches] == places
    results = [block.result_id for block in prefix.ledger.blocks]
    assert {match.event_id for match in found.matches} == {results[1]}


@pytest.mark.parametrize(
    "output",
    ["first", "first item too", "size: 4", "410", "status", "final size", "open door", "true", ""],
)
def test_partial_field_or_empty_value_is_not_a_match(output):
    found = find_reuse(prefix_for(TEXT, [(output, "")]))
    assert (found.status, found.matches) == (ReuseStatus.NO_MATCH, ())


def test_field_shown_only_in_a_response_is_not_printed_evidence():
    assert find_reuse(prefix_for(TEXT, [("", "first item")])).matches == ()


def test_labelled_line_is_matched_whole_for_json_as_well():
    found = find_reuse(prefix_for('{"a": "size: 41"}', [("size: 41", "")]))
    assert [match.place for match in found.matches] == [("a",)]


@pytest.mark.parametrize(
    "wrapper",
    ["a.b = ", "a[0] = ", "a['b'] = ", "a, b = ", "a: dict = ", "print(", "a = b = ", "1a = "],
)
def test_other_code_before_json_is_not_a_wrapper(wrapper):
    values = json.dumps(VALUES)
    for answer, output in ((f"{wrapper}{values}", values), (values, f"{wrapper}{values}")):
        found = find_reuse(prefix_for(answer, [(output, "")]))
        assert MatchType.OUTPUT_JSON not in types(found)


def test_wrapper_counts_only_at_the_start_of_the_text():
    spread = json.dumps(VALUES, indent=2)
    late = find_reuse(prefix_for(AS_JSON, [(f"Done\nsolution = {spread}", "")]))
    assert MatchType.OUTPUT_JSON not in types(late)
    first = find_reuse(prefix_for(AS_JSON, [(f"\n solution = {spread}\nDone", "")]))
    assert MatchType.OUTPUT_JSON in types(first)


def test_field_match_names_its_place():
    found = find_reuse(prefix_for(AS_JSON, [("size: 41\nlast = echo", "")]))
    assert [match.place for match in found.matches] == [("size",), ("parts", 1)]


@pytest.mark.parametrize(
    ("answer", "output"),
    [
        (PLAIN, "alpha beta"),
        ("41", "total 4100\n141"),
        ('{"a": 1}', "{'a': 1}"),
        ('{"a": 1}', '{"a": true}'),
        ('{"a": 1}', '{"a": 1.0}'),
        ('{"a": 1}', '{"a": 2, "a": 1}'),
        ('{"a": true}', "true"),
    ],
    ids=["part", "inside-a-number", "not-json", "true", "float", "repeated-key", "says-nothing"],
)
def test_near_misses_do_not_match(answer, output):
    found = find_reuse(prefix_for(answer, [(output, "")]))
    assert types(found) <= ({MatchType.COMPUTED_FIELD} if answer == PLAIN else set())


def test_submitting_response_is_never_a_source():
    """Its text, code, writes, echoes and earlier blocks of the same turn all hold the answer."""
    found = find_reuse(prefix_for(PLAIN, same_turn=[PLAIN]))
    assert (found.status, found.matches) == (ReuseStatus.NO_MATCH, ())
    assert found.searched_ids == ()
    own = Shown("e", 3, True, PLAIN)
    with pytest.raises(ValueError, match="before the submitting response"):
        match_answer(PLAIN, [own], submitting_turn=3)


def test_later_response_is_not_used():
    earlier = [("nothing", "nothing")]
    expected = find_reuse(prefix_for(PLAIN, earlier))
    assert expected.status is ReuseStatus.NO_MATCH
    assert find_reuse(prefix_for(PLAIN, earlier, later=[PLAIN])) == expected


def test_output_that_the_prompt_cut_off_is_not_used():
    filler = "x" * 50 + "\n"
    late = filler * (SHOWN_LIMIT // len(filler) + 1) + PLAIN
    assert find_reuse(prefix_for(PLAIN, [(late, "")])).status is ReuseStatus.NO_MATCH
    early = f"{PLAIN}\n{late}"
    assert MatchType.OUTPUT_TEXT in types(find_reuse(prefix_for(PLAIN, [(early, "")])))


def test_computed_answer_is_not_searched():
    trace = MadeUpTrace()
    trace.block("base = 'alpha'", base="alpha", stdout="alpha")
    trace.end_turn()
    code = 'answer["content"] = base\nanswer["ready"] = True'
    trace.block(code, captures=["alpha"])
    trace.end_turn(selected="alpha")
    ledger = build(trace.rows)
    found = find_reuse(proposal_prefix(ledger, ledger.proposals[0]))
    assert (found.status, found.matches) == (ReuseStatus.NOT_TYPED, ())


@pytest.mark.parametrize("code", ["text = llm_query('p')", "text = unknown()"])
def test_answer_from_a_call_is_not_typed(code):
    submit = f'{code}\nanswer["content"] = text\nanswer["ready"] = True'
    assert find_reuse(prefix_for("A", [("A", "")], code=submit)).status is ReuseStatus.NOT_TYPED


def test_match_creates_no_dependency():
    def run(output):
        trace = MadeUpTrace()
        trace.block("result = sorted(['alpha'])", result=["alpha"], stdout=output)
        trace.end_turn()
        trace.block(typed("alpha"), captures=["alpha"], text="alpha")
        trace.end_turn(selected="alpha")
        ledger = build(trace.rows)
        prefix = proposal_prefix(ledger, ledger.proposals[0])
        before = Extractor(prefix).answer
        reuse = find_reuse(prefix)
        assert Extractor(prefix).answer == before
        behind = {item.name for item in derive_values(prefix).derivations() if item.inputs}
        return reuse.status, before.object_ids, behind, extract_candidates(prefix).rows

    matched, unmatched = run("alpha"), run("nothing")
    assert (matched[0], unmatched[0]) == (ReuseStatus.POSSIBLE_REUSE, ReuseStatus.NO_MATCH)
    assert matched[1:] == unmatched[1:]
    assert "result#1" not in matched[1]
