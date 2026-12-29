"""Question C on made-up traces: independence, coverage, versions and sampling (P0 §5, v3.3 §6.3)."""

import re
from dataclasses import replace

import pytest
from made_up_trace import POLICY, MadeUpTrace, build
from test_risks import (
    CLASSIFY,
    FILTER,
    GROUP,
    PAIR,
    SEND,
    TAG,
    TASK,
    UNSEEN,
    category,
    marked,
    parts,
    start,
)

from experiments.focused_benchmark.rootcheck.candidates import (
    AttributionStatus,
    extract_candidates,
)
from experiments.focused_benchmark.rootcheck.dependence import assess_relevance
from experiments.focused_benchmark.rootcheck.derivation import derive_values
from experiments.focused_benchmark.rootcheck.ledger import build_ledger, proposal_prefix
from experiments.focused_benchmark.rootcheck.models import (
    CoverageState,
    RelevanceState,
    RiskState,
    SampleCompletion,
)
from experiments.focused_benchmark.rootcheck.risks import assess_risks
from experiments.focused_benchmark.rootcheck.verification import (
    CheckReason,
    CheckStatus,
    CoverageReason,
    Outcomes,
    Sample,
    VersionBasis,
    assess_verification,
    coverage,
    plan_sample,
    sample_completion,
    verify,
)

FAILED, COVERED = CoverageState.FAILED, CoverageState.COVERED
OPEN, PARTIAL = CoverageState.INDETERMINATE, CoverageState.PARTIAL
INCONCLUSIVE, UNCHECKED = CoverageState.INCONCLUSIVE, CoverageState.UNCHECKED
ROWS = [["a", "z"], ["b", "x"], ["c", "y"], ["d", "w"], ["e", "v"]]  # 0, 3 and 4 fall back
FALLBACK = frozenset({0, 3, 4})
SECOND = (
    "import re\ndef again(t):\n"
    '    if re.fullmatch("[vwz]", t):\n        return "mineral"\n    return "unsure"\n'
)
JUDGE = "seen = []\nfor i, (who, t) in enumerate(rows):\n    seen.append((i, again(t)))"
COMPARE = (
    'same = []\nfor i, kind in seen:\n    if marked[i][1] == "mineral":\n'
    "        same.append((i, kind == marked[i][1]))"
)


def second(text):
    return "mineral" if text in "vwz" else "unsure"


def judged(rows=ROWS, judge=second):
    return [[i, judge(text)] for i, (_, text) in enumerate(rows)]


def compared(rows=ROWS, judge=second):
    return [[i, judge(t) == "mineral"] for i, (_, t) in enumerate(rows) if category(t) == "mineral"]


def audit(function=SECOND, rows=ROWS, judge=second, compare=COMPARE):
    """Two blocks: a second judgement on every record, then the comparison."""
    return [
        (f"{function}{JUDGE}", {"seen": judged(rows, judge)}),
        (compare, {"same": compared(rows, judge)}),
    ]


def add(trace, code, shown, asks=()):
    """One block, with the helper calls that the observer would record inside it."""
    if not asks:
        return trace.block(code, **shown)
    begun = trace.emit("python_start", code=code, phase="execution")
    for prompt, reply in asks:
        call = trace.emit(
            "helper_start",
            action=begun,
            helper="_llm_query",
            inputs={"args": [prompt], "kwargs": {}},
            route="plain",
            batch=False,
        )
        if reply is not None:
            trace.emit("helper_return", action=call, helper="_llm_query", result=reply, slots=None)
    trace.result(begun, **shown)
    trace.blocks_in_turn += 1
    return begun


def pairs_of(kept):
    return "\n".join(f"({a}, {b})" for i, a in enumerate(kept) for b in kept[i + 1 :])


def finish(trace, rows=ROWS):
    kept = [who for who, text in rows if category(text) != "animal"]
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=kept)
    return parts(trace, pairs_of(kept))


def assessed(found, requested=()):
    prefix, extraction, relevance, deriver = found
    risks = assess_risks(prefix, extraction, relevance, deriver)
    return assess_verification(prefix, extraction, relevance, risks, requested)


def only(found):
    """The row of `marked`. A second classifier has its own row, which no answer uses."""
    first, *others = found.rows
    assert all(row.stopped_by[0] == "A" for row in others)
    return first


def trace_with(blocks, rows=ROWS, tag=TAG):
    trace = start(rows=rows, tag=tag)
    trace.block(CLASSIFY, marked=marked(rows))
    for block in blocks:
        add(trace, *block)
    return trace


def run(*blocks, rows=ROWS, requested=()):
    return only(assessed(finish(trace_with(blocks, rows), rows), requested))


def reasons(row, status=None):
    """Reasons of every place, without the filter that the scenario always has."""
    found = {r for check in row.checks if status in (None, check.status) for r in check.reasons}
    return found - {CheckReason.FIXED_VALUE}


def run_directly(*blocks):
    """For code that also leaves A, B or the attribution open, to test the rule of C alone."""
    found = finish(trace_with(blocks))
    known = {
        "status": AttributionStatus.ESTABLISHED,
        "reasons": (),
        "path": (1,),
        "items": len(ROWS),
        "fallback_positions": tuple(sorted(FALLBACK)),
    }
    return verify(found[0], [replace(found[1].rows[0], **known)])


def counted(row):
    return [check for check in row.checks if check.status is CheckStatus.COUNTS]


# A. Verification and independence


def test_full_independent_comparison_covers_the_population():
    row = run(*audit())
    assert (row.state, row.reasons) == (COVERED, (CoverageReason.WHOLE_SCOPE_MATCHED,))
    assert (row.population, row.checked, row.matched, row.mismatched) == (3, 3, 3, 0)
    assert (row.inconclusive, row.unchecked, row.uncertain) == (0, 0, 0)
    (check,) = counted(row)
    assert (check.method, check.version_basis) == ("FUNCTION", (VersionBasis.STORED,))
    assert row.matching_check_ids == (check.id,)
    assert check.evidence_ids and set(check.evidence_ids) <= set(row.evidence_ids)


def test_matching_comparison_of_a_subset_is_partial():
    some = COMPARE.replace("        same", "        if i < 4:\n            same")
    row = run(audit()[0], (some, {"same": [[0, True], [3, True]]}))
    assert (row.state, row.checked, row.matched, row.unchecked) == (PARTIAL, 2, 2, 1)


def disagreeing(text):
    return "plant" if text == "w" else second(text)


DISAGREES = (
    'import re\ndef again(t):\n    if re.fullmatch("w", t):\n        return "plant"\n'
    '    if re.fullmatch("[vz]", t):\n        return "mineral"\n    return "unsure"\n'
)


def test_mismatch_fails_and_says_nothing_about_which_side_is_right():
    row = run(*audit(DISAGREES, judge=disagreeing))
    assert (row.state, row.reasons) == (FAILED, (CoverageReason.MISMATCH_ESTABLISHED,))
    assert (row.checked, row.matched, row.mismatched) == (3, 2, 1)


def test_attempt_without_a_decisive_result_is_inconclusive():
    never = SECOND.replace("[vwz]", "[kj]")
    row = run(*audit(never, judge=lambda text: "unsure"))
    assert (row.state, row.checked, row.inconclusive) == (INCONCLUSIVE, 0, 3)
    assert reasons(row) == {CheckReason.NO_CATEGORY_GIVEN}


RENAMED_COPY = (
    'def fresh(s):\n    s = s.lower()\n    if "x" in s:\n        return "plant"\n'
    '    if "y" in s:\n        return "animal"\n    return "mineral"\n'
)


@pytest.mark.parametrize(
    ("function", "call", "reason"),
    [
        ("", "tag", "PRODUCER_REPEATED"),
        ("again = tag\n", "again", "PRODUCER_REPEATED"),
        (RENAMED_COPY, "fresh", "PREDICATE_REUSED"),
        (
            'def fresh(s):\n    has = "x" in s\n    if has:\n        return "plant"\n'
            '    elif not "y" not in s:\n        return "animal"\n    return "mineral"\n',
            "fresh",
            "PREDICATE_REUSED",
        ),
        (
            'def fresh(s):\n    kinds = {"plant": "x", "animal": "y"}\n    if tag(s) == "plant":\n'
            '        return "plant"\n    return "mineral"\n',
            "fresh",
            "PRODUCER_REPEATED",
        ),
        (
            'import re\ndef fresh(s):\n    if re.search("x", s):\n        return "plant"\n'
            '    if re.search("y", s):\n        return "animal"\n    return "mineral"\n',
            "fresh",
            "SAME_FALLBACK",
        ),
    ],
    ids=["rerun", "alias", "renamed", "rearranged", "calls-it", "other-syntax"],
)
def test_reproducing_the_original_decision_is_no_check(function, call, reason):
    judge = function + JUDGE.replace("again(", f"{call}(")
    row = run((judge, {"seen": judged(judge=category)}), (COMPARE, {"same": compared()}))
    assert (row.state, row.checked, row.unchecked) == (UNCHECKED, 0, 3)
    assert reasons(row) == {CheckReason(reason)}


def test_the_same_fallback_in_other_code_does_not_count():
    fallback = (
        'import re\ndef again(t):\n    if re.fullmatch("[k]", t):\n        return "plant"\n'
        '    return "mineral"\n'
    )
    row = run(*audit(fallback, judge=lambda text: "mineral"))
    assert (row.state, row.checked) == (UNCHECKED, 0)
    assert reasons(row) == {CheckReason.SAME_FALLBACK}


HEADER = "import re\ndef again(t):\n"


@pytest.mark.parametrize(
    "body",
    [
        '    if t:\n        return "mineral"\n    return "unsure"\n',
        '    if len(t) > 0:\n        return "mineral"\n    return "unsure"\n',
        '    if "fern" not in t:\n        return "mineral"\n    return "unsure"\n',
        '    if not re.search("fern", t):\n        return "mineral"\n    return "unsure"\n',
        '    if re.search("[a-z]", t):\n        return "mineral"\n    return "unsure"\n',
        '    if re.search("[^k]", t):\n        return "mineral"\n    return "unsure"\n',
        '    if re.search("fern", t):\n        return "plant"\n    if t:\n'
        '        return "mineral"\n    return "unsure"\n',
        '    if "fern" in t or t:\n        return "mineral"\n    return "unsure"\n',
        '    if "fern" in t:\n        return "unsure"\n    return "mineral"\n',
    ],
)
def test_a_fallback_in_other_words_does_not_count(body):
    """It says mineral whatever a mineral is, so it could never expose the first fallback."""
    row = run(*audit(HEADER + body, judge=lambda text: "mineral"))
    assert row.checked == 0 and row.state in (OPEN, UNCHECKED)


@pytest.mark.parametrize(
    "body",
    [
        '    if not re.fullmatch("[vwz]", t):\n        return "unsure"\n    return "mineral"\n',
        '    hit = re.fullmatch("[vwz]", t)\n    if hit is not None:\n        return "mineral"\n'
        '    return "unsure"\n',
        '    if any(w in t for w in ("v", "w", "z")):\n        return "mineral"\n    return "unsure"\n',
        '    if "v" in t or "w" in t or "z" in t:\n        return "mineral"\n    return "unsure"\n',
    ],
)
def test_a_positive_test_of_the_content_counts_in_any_form(body):
    row = run(*audit(HEADER + body))
    assert (row.state, row.matched) == (COVERED, 3)


def test_a_function_outside_the_supported_patterns_is_indeterminate():
    body = '    return "mineral" if re.fullmatch("[vwz]", t) else "unsure"\n'
    row = run(*audit(HEADER + body))
    assert (row.state, row.checked) == (OPEN, 0)


def test_label_seen_while_judging_does_not_count():
    seen = SECOND.replace("def again(t)", "def again(t, old)").replace(
        "    if", '    if old == "plant":\n        return "plant"\n    if', 1
    )
    judge = "seen = []\nfor i, (who, t) in enumerate(rows):\n    seen.append((i, again(t, marked[i][1])))"
    shown = [[i, "plant" if text == "x" else second(text)] for i, (_, text) in enumerate(ROWS)]
    row = run((seen + judge, {"seen": shown}), (COMPARE, {"same": compared()}))
    assert row.checked == 0 and row.state is not COVERED
    assert CheckReason.LABEL_SHOWN in reasons(row, CheckStatus.NOT_A_CHECK)


def test_label_passed_only_as_a_value_makes_the_judgement_no_check():
    """A function that never tests the label still had it, so it is not independent."""
    seen = SECOND.replace("def again(t)", "def again(t, old)")
    judge = "seen = []\nfor i, (who, t) in enumerate(rows):\n    seen.append((i, again(t, marked[i][1])))"
    row = run((seen + judge, {"seen": judged()}), (COMPARE, {"same": compared()}))
    assert (row.state, reasons(row)) == (UNCHECKED, {CheckReason.LABEL_SHOWN})


def test_labels_may_select_the_records():
    judge = (
        "seen = []\nfor i, (who, kind) in enumerate(marked):\n"
        '    if kind == "mineral":\n        seen.append((i, again(rows[i][1])))'
    )
    shown = [item for item in judged() if item[0] in FALLBACK]
    row = run((SECOND + judge, {"seen": shown}), (COMPARE, {"same": compared()}))
    assert (row.state, row.matched) == (COVERED, 3)


def test_shared_preprocessing_is_allowed():
    tag = TAG.replace("def tag(q):\n", "def tag(q):\n    q = q.strip().lower()\n")
    function = SECOND.replace("def again(t):\n", "def again(t):\n    t = t.strip().lower()\n")
    row = only(assessed(finish(trace_with(audit(function), tag=tag))))
    assert (row.state, row.matched) == (COVERED, 3)


HEAD = "Classify each text as plant, animal or mineral. Reply with one line per text."
PROMPT = "\n".join([HEAD, "0. z", "3. w", "4. v"])
ASK = (
    'lines = [f"{i}. {rows[i][1]}" for i, (who, kind) in enumerate(marked) if kind == "mineral"]\n'
    f'prompt = "\\n".join(["{HEAD}", "\\n".join(lines)])\nreply = llm_query(prompt)'
)
READ = (
    "same = []\nfor line in reply.splitlines():\n"
    '    part = line.split(". ")\n'
    "    same.append((int(part[0]), part[1] == marked[int(part[0])][1]))"
)
REPLY = "0. mineral\n3. mineral\n4. mineral"


def asked(reply=REPLY, prompt=PROMPT, ask=ASK, read=READ, same=None, recorded=None):
    same = [[0, True], [3, True], [4, True]] if same is None else same
    shown = {"prompt": prompt, "lines": prompt.split("\n")[1:], "reply": reply}
    calls = [(prompt, reply if recorded is None else recorded[0])]
    return [(ask, shown, calls), (read, {"same": same})]


def test_full_helper_check_counts():
    row = run(*asked())
    assert (row.state, row.matched) == (COVERED, 3)
    (check,) = counted(row)
    assert check.method == "HELPER"
    assert len(check.evidence_ids) == 4  # both events of the comparing block and of the call


def test_helper_that_disagrees_fails():
    row = run(*asked("0. mineral\n3. plant\n4. mineral", same=[[0, True], [3, False], [4, True]]))
    assert (row.state, row.matched, row.mismatched) == (FAILED, 2, 1)


def test_helper_that_saw_the_disputed_labels_does_not_count():
    shown = "\n".join([HEAD, "0. z (mineral)", "3. w (mineral)", "4. v (mineral)"])
    ask = ASK.replace('{rows[i][1]}"', '{rows[i][1]} ({kind})"')
    row = run(*asked(prompt=shown, ask=ask))
    assert row.checked == 0 and row.state is UNCHECKED
    assert CheckReason.LABEL_SHOWN in reasons(row)


def test_labels_typed_into_the_prompt_are_found_too():
    shown = "\n".join([HEAD, "0. z (mineral)", "3. w (mineral)", "4. v (mineral)"])
    ask = f"prompt = {shown!r}\nreply = llm_query(prompt)"
    ask_block, read = asked(prompt=shown, ask=ask)
    ask_block[1].pop("lines")
    row = run(ask_block, read)
    assert (row.state, row.checked) == (UNCHECKED, 0)
    assert CheckReason.LABEL_SHOWN in reasons(row)


def test_a_prompt_that_says_more_about_one_category_still_counts():
    head = HEAD + " A mineral is a solid, and most minerals form crystals of one mineral."
    row = run(*asked(prompt=PROMPT.replace(HEAD, head), ask=ASK.replace(HEAD, head)))
    assert (row.state, row.matched) == (COVERED, 3)


def test_reply_items_may_be_named_by_key_or_by_order():
    keyed = '{"0": "mineral", "3": "mineral", "4": "mineral"}'
    read = (
        "import json\ngot = json.loads(reply)\nsame = []\nfor i in got:\n"
        "    same.append((int(i), got[i] == marked[int(i)][1]))"
    )
    assert run(*asked(keyed, read=read)).state is COVERED
    in_order = (
        "same = []\nfor i, kind in zip([0, 3, 4], reply.splitlines()):\n"
        "    same.append((i, kind == marked[i][1]))"
    )
    assert run(*asked("mineral\nmineral\nmineral", read=in_order)).state is COVERED
    short = in_order.replace("[0, 3, 4]", "[0, 3]")
    row = run(*asked("mineral\nmineral", read=short, same=[[0, True], [3, True]]))
    assert row.state is OPEN and CheckReason.ITEM_MAPPING_UNRESOLVED in reasons(row)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"recorded": (None,)}, CheckReason.HELPER_EVIDENCE_MISSING),
        (
            {
                "prompt": PROMPT.replace(HEAD, "What are these?"),
                "ask": ASK.replace(HEAD, "What are these?"),
            },
            CheckReason.CRITERIA_NOT_SHOWN,
        ),
    ],
    ids=["no-response", "no-criteria"],
)
def test_missing_helper_evidence_is_indeterminate(changes, reason):
    row = run(*asked(**changes))
    assert (row.state, row.checked) == (OPEN, 0)
    assert reason in reasons(row, CheckStatus.UNRESOLVED)


def test_uncertain_item_mapping_is_indeterminate():
    """Two of the reply lines carry the number of another record."""
    read = READ.replace("marked[int(part[0])]", "marked[[0, 3, 4][int(part[0])]]")
    row = run(
        *asked(
            "0. mineral\n1. mineral\n2. mineral", read=read, same=[[0, True], [1, True], [2, True]]
        )
    )
    assert row.state is OPEN
    assert CheckReason.ITEM_MAPPING_UNRESOLVED in reasons(row)


def test_reply_without_a_category_is_inconclusive():
    text = "0. unclear\n3. unclear\n4. unclear"
    row = run(*asked(text, same=[[0, False], [3, False], [4, False]]))
    assert (row.state, row.inconclusive) == (INCONCLUSIVE, 3)


@pytest.mark.parametrize(
    ("code", "shown"),
    [
        ("print(marked)", {"stdout": "...\n"}),
        ("for who, kind in marked:\n    print(who, kind)", {"stdout": "...\n"}),
        (
            "from collections import Counter\nprint(Counter(k for w, k in marked))",
            {"stdout": "x\n"},
        ),
        (
            'count = 0\nfor who, kind in marked:\n    if kind == "mineral":\n        count += 1',
            {"count": 3},
        ),
        ("print(len(rows), len(marked) == len(rows))", {"stdout": "5 True\n"}),
    ],
    ids=["print", "view", "tally", "count", "length"],
)
def test_observation_is_no_check(code, shown):
    row = run((code, shown))
    assert (row.state, row.reasons) == (UNCHECKED, (CoverageReason.NO_CHECK_IN_COMPLETE_WINDOW,))
    assert (row.checked, row.unchecked, row.uncertain) == (0, 3, 0)


def test_check_that_is_defined_but_never_run_is_ignored():
    body = f"{SECOND}{JUDGE}\n{COMPARE}".replace("\n", "\n    ")
    row = run((f"def verify():\n    {body}\n    return same", {}))
    assert row.state is UNCHECKED and reasons(row) == set()


def test_words_that_claim_a_check_are_no_evidence():
    row = run(('# verified every label\nchecked = "all labels verified"\nprint(checked)', {}))
    assert row.state is UNCHECKED and reasons(row) == set()


def test_pair_count_check_leaves_the_risk_unchecked():
    trace = trace_with([])
    kept = ["a", "b", "d", "e"]
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=kept)
    made = [[a, b] for i, a in enumerate(kept) for b in kept[i + 1 :]]
    trace.block(PAIR, pairs=made)
    trace.block(
        "n = len(kept)\nprint(len(pairs) == 6)\nassert len(pairs) == 6", stdout="True\n", n=4
    )
    row = only(assessed(parts(trace, pairs_of(kept), SEND)))
    assert (row.state, row.checked) == (UNCHECKED, 0)


@pytest.mark.parametrize(
    "code",
    [
        'exec("result = 1")',
        "import checker\nresult = checker.compare(rows, marked)",
        "result = rlm_query_batched([str(marked)])",
        "result = [again(t) == marked[i][1] for i, (w, t) in enumerate(rows)]",
        'result = [i for i, (w, k) in enumerate(marked) if k == "mineral" and "leaf" in rows[i][1]]',
        "result = sum(again(t) == marked[i][1] for i, (w, t) in enumerate(rows))",
        "import re\nresult = {i: k != again(rows[i][1]) for i, (w, k) in enumerate(marked)}",
        "for i, (w, t) in enumerate(rows):\n    assert again(t) == marked[i][1]",
    ],
)
def test_code_that_could_hold_a_check_keeps_the_row_open(code):
    (row, *_) = run_directly((SECOND, {}), (code, {"result": UNSEEN}))
    assert (row.state, row.checked, row.unchecked) == (OPEN, 0, None)
    assert row.uncertain == 3


LOOP = "for i, kind in seen:\n    if kind != marked[i][1]:\n        "
CHOOSE = (
    'ids = []\nfor i, (who, kind) in enumerate(marked):\n    if kind == "mineral":\n'
    "        ids.append(i)\n"
)


@pytest.mark.parametrize(
    "code",
    [
        "result = {k for w, k in marked} ^ {k for i, k in seen}",
        "result = {k for w, k in marked}.difference(k for i, k in seen)",
        f"{LOOP}break",
        f"{LOOP}raise ValueError",
        "for i, kind in seen:\n    assert kind == marked[i][1]",
        f'{CHOOSE}for i in ids:\n    if again(rows[i][1]) != "mineral":\n        print(i)',
        f'{CHOOSE}for i in ids:\n    if again(rows[i][1]) != "mineral":\n        break',
        "def compare():\n    return [i for i, k in seen if k != marked[i][1]]\nresult = compare()",
        "def differs(a, b):\n    return a != b\n"
        "result = [differs(k, marked[i][1]) for i, k in seen]",
        "class Audit:\n    def __init__(self, a, b):\n        self.bad = a != b\n"
        "result = Audit(marked, seen).bad",
        "result = list(filter(lambda p: p[1][1] != again(p[0][1]), zip(rows, marked)))",
        "import re\nresult = [re.search(k, rows[i][1]) for i, (w, k) in enumerate(marked)]",
        "result = [k in rows[i][1] for i, (w, k) in enumerate(marked)]",
        "result = [k for w, k in marked] == [k for i, k in seen]",
        "same = [k == marked[i][1] for i, k in seen]\nresult = all(same)",
        "result = 0\nfor i, kind in seen:\n    result += kind != marked[i][1]",
        'result = "ok" if seen[0][1] == marked[0][1] else "bad"',
        "from collections import Counter\n"
        "result = Counter(k for w, k in marked) == Counter(k for i, k in seen)",
    ],
)
def test_no_form_of_a_comparison_passes_unseen(code):
    """Forms that cannot be followed stay open, so a check is never reported as absent."""
    (row,) = run_directly(audit()[0], (code, {"result": UNSEEN, "ids": [0, 3, 4]}))
    assert (row.state, row.checked) == (OPEN, 0)


def test_typed_judgements_are_not_established_as_independent():
    mine = [[0, "mineral"], [3, "mineral"], [4, "mineral"]]
    code = f"mine = {mine}\nsame = []\nfor i, kind in mine:\n    same.append((i, kind == marked[i][1]))"
    row = run((code, {"same": [[0, True], [3, True], [4, True]], "mine": mine}))
    assert (row.state, row.checked) == (OPEN, 0)
    assert CheckReason.TYPED_JUDGEMENT in reasons(row)


def test_outcomes_shown_only_as_a_total_are_not_attributable():
    total = (
        "bad = 0\nfor i, kind in seen:\n    if kind != marked[i][1]:\n        bad = i\nprint('ok')"
    )
    row = run(audit()[0], (total, {"bad": 2, "stdout": "ok\n"}))
    assert (row.state, row.checked) == (OPEN, 0)


def test_failed_block_does_not_show_that_a_check_finished():
    judge, compare = audit()
    row = run(judge, (compare[0], {"stderr": "KeyError"}))
    assert (row.state, row.checked) == (OPEN, 0)


# B. Coverage and precedence

ALL = frozenset({0, 1, 2})


def of(**sets):
    return Outcomes(**{name: frozenset(positions) for name, positions in sets.items()})


@pytest.mark.parametrize(
    ("found", "complete", "state"),
    [
        (of(matched=[0, 1, 2], mismatched=[1]), False, FAILED),
        (of(mismatched=[0], uncertain=[1, 2]), False, FAILED),
        (of(matched=[0, 1, 2], inconclusive=[0]), False, COVERED),
        (of(matched=[0, 1, 2], uncertain=[0]), False, COVERED),
        (of(matched=[0, 1, 2], uncertain=[0], contradicted=[0]), True, OPEN),
        (of(matched=[0, 1], uncertain=[2]), True, OPEN),
        (of(matched=[0, 1]), False, OPEN),
        (of(matched=[0]), True, PARTIAL),
        (of(matched=[0], inconclusive=[1]), True, PARTIAL),
        (of(inconclusive=[1]), True, INCONCLUSIVE),
        (of(inconclusive=[1]), False, OPEN),
        (of(inconclusive=[1], uncertain=[0]), True, OPEN),
        (of(), True, UNCHECKED),
        (of(), False, OPEN),
        (of(uncertain=[0]), True, OPEN),
        (of(matched=[7, 8, 9], mismatched=[7]), True, UNCHECKED),  # other records
    ],
)
def test_states_in_the_frozen_order(found, complete, state):
    assert coverage(ALL, found, complete)[0] is state


def test_an_unknown_population_is_not_an_empty_one():
    everything = of(matched=[0, 1, 2], mismatched=[1])
    assert coverage(None, everything, True) == (OPEN, (CoverageReason.POPULATION_UNKNOWN,))
    with pytest.raises(ValueError, match="empty"):
        coverage(frozenset(), everything, True)


def subset(low, high):
    code = COMPARE.replace(
        "        same", f"        if {low} <= i:\n            if i <= {high}:\n                same"
    )
    return code, {"same": [item for item in compared() if low <= item[0] <= high]}


def test_separate_checks_add_up_without_counting_a_record_twice():
    row = run(audit()[0], subset(0, 3), subset(3, 4))
    assert (row.state, row.checked, row.matched) == (COVERED, 3, 3)
    assert len(row.matching_check_ids) == 2


def test_repeating_one_check_does_not_add_records():
    row = run(audit()[0], subset(0, 3), subset(0, 3))
    assert (row.state, row.checked, row.matched, row.unchecked) == (PARTIAL, 2, 2, 1)


def test_a_mismatch_is_kept_when_another_check_matches():
    first = audit(DISAGREES, judge=disagreeing)
    again = [(code.replace("again", "other"), shown) for code, shown in audit()]
    row = run(*first, *again)
    assert row.state is FAILED
    assert (row.checked, row.matched, row.mismatched) == (3, 3, 1)  # both outcomes stay
    kept = [check.outcomes for check in counted(row)]
    assert [3 in found.mismatched for found in kept] == [True, False]


def test_unknown_population_and_counts_stay_unknown():
    found = finish(trace_with(audit()))
    (row,) = found[1].rows
    unknown = replace(row, fallback_positions=None)
    (result,) = verify(found[0], [unknown])
    assert (result.state, result.reasons) == (OPEN, (CoverageReason.POPULATION_UNKNOWN,))
    assert (result.population, result.checked, result.unchecked) == (None, None, None)
    assert result.planned_sample_size is None


def test_an_uncertain_remainder_prevents_partial():
    opaque = ("result = [again(t) == marked[i][1] for i, (w, t) in enumerate(rows)]", {})
    row = run(audit()[0], subset(0, 3), opaque)
    assert (row.state, row.matched, row.unchecked) == (OPEN, 2, None)


@pytest.mark.parametrize("matched", [False, True])
def test_a_missing_block_prevents_unchecked_and_partial(matched):
    trace = trace_with([audit()[0], subset(0, 3)] if matched else [])
    trace.blocks_in_turn += 1  # the turn names one block more than was recorded
    row = only(run_open(trace))
    assert row.state is OPEN and row.unchecked is None
    assert CoverageReason.WINDOW_INCOMPLETE in row.reasons
    assert row.window_gaps == ("MISSING_BLOCK",)


def run_open(trace):
    """The window is incomplete after the classification, so C is asked for directly."""
    trace.end_turn()
    found = finish(trace)

    class Found:
        rows = verify(found[0], found[1].rows)

    return Found


# C. Versions and order


def test_a_check_of_a_replaced_result_does_not_cover_the_current_one():
    """The new text and code give another category, so the earlier match says nothing."""
    new_rows = [["a", "k"], *ROWS[1:3], ["d", "j"], ["e", "h"]]
    trace = trace_with(audit())
    trace.block(f"rows = {new_rows}\n{CLASSIFY}", rows=new_rows, marked=marked(new_rows))
    row = only(assessed(finish(trace, new_rows)))
    assert (row.state, row.checked, row.unchecked) == (UNCHECKED, 0, 3)
    assert CheckReason.OTHER_VERSION in reasons(row)


def test_a_check_transfers_when_code_and_inputs_are_the_same():
    trace = trace_with(audit())
    trace.block(CLASSIFY, marked=marked(ROWS))
    row = only(assessed(finish(trace)))
    assert (row.state, row.matched) == (COVERED, 3)
    assert counted(row)[0].version_basis == (VersionBasis.TRANSFERRED,)


def test_a_retyped_source_needs_a_new_check_only_where_the_text_changed():
    """The other texts are equal, but nothing shows that their records are the same."""
    new_rows = [*ROWS[:3], ["d", "j"], ["e", "v"]]
    trace = trace_with(audit())
    trace.block(f"rows = {new_rows}\n{CLASSIFY}", rows=new_rows, marked=marked(new_rows))
    row = only(assessed(finish(trace, new_rows)))
    assert (row.state, row.matched, row.uncertain, row.unchecked) == (OPEN, 0, 2, 1)


def test_records_added_after_a_check_are_not_covered_by_it():
    """The list is changed in place. Its attribution is given, to test the rule of C alone."""
    grown = [*ROWS, ["f", "u"]]
    trace = trace_with(audit())
    code = "more = [['f', 'u']]\nfor who, q in more:\n    marked.append((who, tag(q)))"
    trace.block(code, more=[["f", "u"]], marked=marked(grown))
    found = finish(trace, grown)
    known = {
        "status": AttributionStatus.ESTABLISHED,
        "path": (1,),
        "items": 6,
        "fallback_positions": (0, 3, 4, 5),
    }
    current = max(found[1].rows, key=lambda row: (row.version.event, row.version.revision))
    (row,) = verify(found[0], [replace(current, **known)])
    assert (row.state, row.population, row.matched, row.unchecked) == (PARTIAL, 4, 3, 1)
    assert counted(row)[0].version_basis == (VersionBasis.TRANSFERRED,)


def test_equal_categories_from_other_code_do_not_transfer():
    """The new classifier gives the same categories, but it is another transformation."""
    tag = TAG.replace('"x" in q', '"x" in q.replace("0", "x")')
    trace = trace_with(audit())
    trace.block(f"{tag}{CLASSIFY}", marked=marked(ROWS))
    row = only(assessed(finish(trace)))
    assert (row.state, row.checked) == (UNCHECKED, 0)
    assert CheckReason.OTHER_VERSION in reasons(row)


PICK = (
    'def pick(t):\n    if "x" in t:\n        return "x"\n    return "z"\n'
    "hidden = []\nfor who, q in rows:\n    hidden.append((who, pick(q)))"
)


@pytest.mark.parametrize(
    ("before", "shown", "reason"),
    [
        (
            "hidden = sorted(rows, key=lambda r: r[0])",
            UNSEEN,
            CheckReason.ORIGIN_UNKNOWN,
        ),
        (PICK, [[who, UNSEEN] for who, _ in ROWS], CheckReason.VERSION_UNRESOLVED),
    ],
    ids=["code-not-followed", "text-not-recorded"],
)
def test_ambiguous_equivalence_is_indeterminate(before, shown, reason):
    """Nothing shows what the first classifier read, so its check may or may not apply."""
    trace = start(rows=ROWS)
    trace.block(before, hidden=shown)
    trace.block(CLASSIFY.replace("in rows", "in hidden"), marked=marked(ROWS))
    for block in audit():
        add(trace, *block)
    trace.block(CLASSIFY, marked=marked(ROWS))
    found = finish(trace)
    current = max(found[1].rows, key=lambda row: row.version.event)
    (row,) = verify(found[0], [current])
    assert (row.state, row.checked) == (OPEN, 0)
    assert reason in reasons(row, CheckStatus.UNRESOLVED)


def test_a_check_of_another_property_does_not_count():
    code = (
        "same = []\nfor i, (who, t) in enumerate(rows):\n    same.append((i, who == marked[i][0]))"
    )
    row = run((code, {"same": [[i, True] for i in range(5)]}))
    assert (row.state, row.checked) == (UNCHECKED, 0)


def test_a_check_of_other_records_does_not_count():
    """Only records that another branch of the classifier labelled are compared."""
    compare = COMPARE.replace('== "mineral"', '== "plant"')
    row = run(audit(DISAGREES, judge=disagreeing)[0], (compare, {"same": [[1, False]]}))
    assert (row.checked, row.unchecked, row.mismatched) == (0, 3, 0)
    assert row.state is UNCHECKED


def second_proposal():
    """The answer is captured first. The check follows, and then a second proposal."""
    trace = trace_with([])
    first = finish(trace)
    for block in audit():
        add(trace, *block)
    content = pairs_of(["a", "b", "d", "e"])
    trace.block(f"{PAIR}\n{SEND}", captures=[content])
    trace.end_turn(selected=content)
    ledger = build(trace.rows)
    return first, proposal_prefix(ledger, ledger.proposals[1])


def test_a_later_check_leaves_the_first_assessment_unchanged():
    first, later = second_proposal()
    before = only(assessed(first))
    assert before.state is UNCHECKED
    deriver = derive_values(later)
    extraction = extract_candidates(later, deriver)
    relevance = assess_relevance(later, extraction, deriver)
    after = only(assessed((later, extraction, relevance, deriver)))
    (linked,) = verify(later, first[1].rows)  # the original risk, seen from the later proposal
    assert after.state is linked.state is COVERED
    assert linked.version == before.version
    assert only(assessed(first)) == before and before.state is UNCHECKED


def test_a_check_in_the_capturing_turn_after_the_answer_is_not_used():
    trace = trace_with([])
    kept = ["a", "b", "d", "e"]
    trace.block(GROUP, groups=UNSEEN)
    trace.block(FILTER, kept=kept)
    content = pairs_of(kept)
    trace.block(f"{PAIR}\n{SEND}", captures=[content])
    for block in audit():
        add(trace, *block)
    trace.end_turn(selected=content)
    ledger = build(trace.rows)
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    deriver = derive_values(prefix)
    extraction = extract_candidates(prefix, deriver)
    relevance = assess_relevance(prefix, extraction, deriver)
    assert only(assessed((prefix, extraction, relevance, deriver))).state is UNCHECKED


# D. Sampling, on made-up populations


@pytest.mark.parametrize(("size", "drawn"), [(1, 1), (4, 4), (10, 10), (11, 10), (500, 10)])
def test_sample_size_and_repeatability(size, drawn):
    population = [3 * position + 1 for position in range(size)]
    row = only(assessed(finish(trace_with([]))))
    first = plan_sample("f", row.version, population, POLICY)
    assert first == plan_sample("f", row.version, list(reversed(population)), POLICY)
    assert len(first.positions) == len(set(first.positions)) == drawn
    assert set(first.positions) <= set(population)
    assert (first.population, first.seed) == (size, POLICY.sampling_seed)


def test_sample_needs_a_population():
    with pytest.raises(ValueError, match="non-empty"):
        plan_sample("f", None, [], POLICY)


SMALL = replace(POLICY, sample_size_cap=2)  # smaller than the three affected records


def with_request(*blocks, policy=SMALL):
    """The run again, after the sample that these settings draw was requested."""
    trace = trace_with(blocks)
    _, extraction, *_ = finish(trace)
    ledger, row = build_ledger(trace.rows, policy), extraction.rows[0]
    drawn = plan_sample(row.candidate_id, row.version, row.fallback_positions, policy)
    (result,) = verify(proposal_prefix(ledger, ledger.proposals[0]), [row], [drawn])
    assert result.sample is drawn
    return result


def comparing(*positions):
    """A comparison of these affected records only."""
    code = COMPARE.replace("        same", f"        if i in {list(positions)}:\n            same")
    return audit()[0], (code, {"same": [item for item in compared() if item[0] in positions]})


def test_completed_matching_subset_is_partial():
    drawn = with_request().sample.positions
    assert len(drawn) == 2 and set(drawn) < FALLBACK
    row = with_request(*comparing(*drawn))
    assert (row.state, row.sample_completion) == (PARTIAL, SampleCompletion.YES)


def test_completed_sample_with_a_mismatch_fails():
    row = with_request(*audit(DISAGREES, judge=disagreeing))
    assert (row.state, row.sample_completion) == (FAILED, SampleCompletion.YES)


def test_full_population_with_and_without_a_request():
    asked_for = with_request(*audit(), policy=POLICY)
    assert set(asked_for.sample.positions) == FALLBACK
    assert (asked_for.state, asked_for.sample_completion) == (COVERED, SampleCompletion.YES)
    without = run(*audit())
    assert (without.state, without.sample_completion) == (COVERED, SampleCompletion.NOT_APPLICABLE)


def test_ignored_request_is_not_completed_and_the_risk_stays_unchecked():
    row = with_request()
    assert (row.state, row.sample_completion) == (UNCHECKED, SampleCompletion.NO)


def test_partly_compared_request_is_not_completed():
    one, *_ = with_request().sample.positions
    row = with_request(*comparing(one))
    assert (row.state, row.checked, row.sample_completion) == (PARTIAL, 1, SampleCompletion.NO)


@pytest.mark.parametrize(
    ("found", "complete", "expected"),
    [
        (of(matched=[0], mismatched=[1]), False, SampleCompletion.YES),
        (of(matched=[0], inconclusive=[1]), True, SampleCompletion.NO),
        (of(matched=[0]), True, SampleCompletion.NO),
        (of(matched=[0]), False, SampleCompletion.UNKNOWN),
        (of(matched=[0], uncertain=[1]), True, SampleCompletion.UNKNOWN),
        (of(uncertain=[1]), True, SampleCompletion.NO),  # record 0 was left out
    ],
)
def test_sample_completion(found, complete, expected):
    request = Sample("f", None, (0, 1), 3, 1)
    assert sample_completion(request, found, complete) is expected
    assert sample_completion(None, found, complete) is SampleCompletion.NOT_APPLICABLE


def test_drawing_a_sample_in_the_trace_is_no_check():
    code = (
        'import random\nchosen = []\nfor i, (w, k) in enumerate(marked):\n    if k == "mineral":\n'
        "        chosen.append(i)\nprint(chosen)"
    )
    row = run((code, {"chosen": [0, 3, 4], "stdout": "[0, 3, 4]\n"}))
    assert (row.state, row.checked) == (UNCHECKED, 0)


# E. Order and generality


def test_not_evaluated_unless_a_and_b_are_yes():
    found = finish(trace_with(audit()))
    prefix, extraction, relevance, deriver = found
    risks = assess_risks(prefix, extraction, relevance, deriver)
    for state in set(RiskState) - {RiskState.YES}:
        other = replace(risks, rows=(replace(risks.rows[0], state=state),))
        row = only(assess_verification(prefix, extraction, relevance, other))
        assert (row.state, row.stopped_by) == (CoverageState.NOT_EVALUATED, ("B", str(state)))
        assert (row.population, row.checked, row.checks) == (None, None, ())
    for state in set(RelevanceState) - {RelevanceState.YES}:
        other = replace(relevance, rows=(replace(relevance.rows[0], state=state),))
        row = only(assess_verification(prefix, extraction, other, risks))
        assert (row.state, row.stopped_by) == (CoverageState.NOT_EVALUATED, ("A", str(state)))


def test_no_row_keeps_the_earlier_reason():
    trace = MadeUpTrace({"args": ["data"], "kwargs": {"root_prompt": TASK}})
    found = assessed(parts(trace, "x", 'answer["content"] = "x"\nanswer["ready"] = True'))
    assert (found.rows, found.state) == ((), CoverageState.NOT_EVALUATED)
    assert found.reason == "EMPTY_CANDIDATE_SET"


def test_evidence_of_another_proposal_is_refused():
    first, later = second_proposal()
    with pytest.raises(ValueError, match="different proposals"):
        assessed((later, *first[1:]))
    with pytest.raises(ValueError, match="after the proposal"):
        verify(replace(later, capture_id=first[0].capture_id), first[1].rows)


def test_rows_are_assessed_independently():
    """Two results of one classifier are both used. Only the first one is checked."""
    other = [["k", "q"], ["b", "x"], ["m", "r"]]
    trace = trace_with(audit())
    trace.block(
        f"more = {other}\nextra = []\nfor who, q in more:\n    extra.append((who, tag(q)))",
        more=other,
        extra=marked(other),
    )
    trace.block(GROUP.replace("in marked:", "in marked + extra:"), groups=UNSEEN)
    found = verify_all(trace)
    assert [row.state for row in found] == [COVERED, UNCHECKED]
    assert [row.population for row in found] == [3, 2]


def verify_all(trace):
    content = "x"
    trace.block('answer["content"] = "x"\nanswer["ready"] = True', captures=[content])
    trace.end_turn(selected=content)
    ledger = build(trace.rows)
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    rows = extract_candidates(prefix, derive_values(prefix)).rows
    return verify(prefix, sorted(rows, key=lambda row: row.version.event))


NAMES = {
    **{"tag": "f1", "again": "f2", "marked": "v1", "rows": "source", "seen": "v2", "same": "v3"},
    **{"groups": "m", "kept": "z9", "pairs": "z8", "kind": "k0", "who": "p"},
    **{"plant": "KA", "animal": "KB", "mineral": "KC", "unsure": "no idea"},
}


def renamed(value):
    if isinstance(value, str):
        return re.sub(r"\b(" + "|".join(NAMES) + r")\b", lambda m: NAMES[m.group()], value)
    return [renamed(item) for item in value]


@pytest.mark.parametrize("blocks", [(), tuple(audit())], ids=["unchecked", "covered"])
def test_renaming_changes_nothing(blocks):
    trace = MadeUpTrace({"args": ["data"], "kwargs": {"root_prompt": renamed(TASK)}})
    trace.block(renamed(f"{TAG}rows = ") + str(ROWS), source=ROWS)
    trace.block(renamed(CLASSIFY), v1=renamed(marked(ROWS)))
    for code, shown in blocks:
        trace.block(
            renamed(code),
            **{
                NAMES[name]: [[i, renamed(v) if isinstance(v, str) else v] for i, v in value]
                for name, value in shown.items()
            },
        )
    kept = ["a", "b", "d", "e"]
    trace.block(renamed(GROUP), m=UNSEEN)
    trace.block(renamed(FILTER), z9=kept)
    other = only(assessed(parts(trace, pairs_of(kept), renamed(f"{PAIR}\n{SEND}"))))
    row = run(*blocks)
    assert other.state is row.state
    for name in ("population", "checked", "matched", "mismatched", "unchecked", "uncertain"):
        assert getattr(other, name) == getattr(row, name)
    assert [c.reasons for c in other.checks] == [c.reasons for c in row.checks]
