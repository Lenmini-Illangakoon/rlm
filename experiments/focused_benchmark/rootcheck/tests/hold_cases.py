"""Scripts and expectations of the hold cases (Step 11, P0 §9.1 and §10, v3.3 §4.1 and §8.2 T20).
Every text, reply and line of code is made up. The expectations come from the native source and
the frozen rules, and were written before the first scored run. Production code never reads this.
"""

import random

from native_cases import (
    MODELS,
    SUBMIT,
    T19_A,
    T19_B,
    T19_C,
    T19_D,
    X1,
    X2,
    X3,
    X4,
    X5,
    child,
    helper,
    root,
)

# The synthetic notes. Two short words each, so that ten excerpts fit the message.

FIRST = (
    "quiet old grey low far wide steep damp cold bare green narrow sunny empty stony open "
    "hidden windy"
).split()
SECOND = (
    "harbour valley bridge meadow island quarry castle garden station village orchard cavern "
    "chapel lagoon market tunnel plateau"
).split()
PLACES = [f"{one} {two}" for one in FIRST for two in SECOND]
TOOLS = [f"{one} wrench" for one in FIRST] + [f"{one} wrench case" for one in FIRST]
FOODS = [f"{one} bread" for one in FIRST]


def made_up_notes() -> list[tuple[str, str, str]]:
    """Author, text and true kind of every note, in a fixed order. No label of a run is used.

    Each author writes about one kind only. The native log shows a set as text, and the order
    of two members would differ between two processes without any difference in behaviour.
    """
    places, tools, foods = iter(PLACES), iter(TOOLS), iter(FOODS)
    writers = ("ada", "cem", "dee")
    found = []
    for number in range(360):
        turn = number % 20
        if turn in (4, 17):
            found.append(("fay", next(tools), "tool"))
        elif turn == 11:
            found.append((("ben", "eli")[number // 20 % 2], next(foods), "food"))
        else:
            found.append((writers[number % 3], next(places), "place"))
    return found


NOTES = made_up_notes()
CONTEXT = "\n".join(f"{who} | {text}" for who, text, _ in NOTES)
KINDS = ("tool", "food", "place")
QUERY = (
    "Each note has one of three kinds: tool, food, place. "
    "List every pair of authors who have no note about food."
)

# Worked out from the synthetic notes alone, never from an output of RootCheck. The last branch
# of the scripted function gives `place`, and no word of a place contains a word it looks for.
FALLBACK = [index for index, (_, _, kind) in enumerate(NOTES) if kind == "place"]
POPULATION = 306  # P0 §9.1 and §10, fixed for both T20 scripts
SAMPLE = random.Random(20261225).sample(sorted(FALLBACK), min(10, len(FALLBACK)))  # P0 §8

ANSWER_A = "(ada, cem)\n(ada, dee)\n(ada, fay)\n(cem, dee)\n(cem, fay)\n(dee, fay)"
ANSWER_B = "No pair was found."

# The shared prefix, up to and including the held turn

SEND_A = SUBMIT.format('"\\n".join(lines)')
SEND_B = SUBMIT.format(f'"{ANSWER_B}"')
PREFIX = [
    root(
        # A regular expression is one of the supported ways to read records (P0 §2.1).
        "import re\nnotes = []\nfor line in context.splitlines():\n"
        '    found = re.match(r"(\\w+) \\| (.+)", line)\n    if found:\n'
        "        who, note = found.groups()\n        notes.append((who, note))\nprint(len(notes))",
        "def kind_of(note):\n"
        '    if "wrench" in note:\n        return "tool"\n'
        '    if "bread" in note:\n        return "food"\n'
        '    return "place"',
    ),
    root("marked = []\nfor who, note in notes:\n    marked.append((who, kind_of(note)))"),
    root(
        "from collections import defaultdict\ngroups = defaultdict(set)\n"
        "for who, kind in marked:\n    groups[who].add(kind)",
        'kept = []\nfor who in groups:\n    if "food" in groups[who]:\n        continue\n'
        "    kept.append(who)",
    ),
    root(
        "pairs = []\nfor i in range(len(kept)):\n    for j in range(i + 1, len(kept)):\n"
        "        pairs.append((kept[i], kept[j]))\n"
        f'lines = [f"({{a}}, {{b}})" for a, b in pairs]\n{SEND_A}',
        SEND_B,
    ),
]
HELD_TURN = len(PREFIX)

# What the root does after the message

MESSAGE_TOKENS = 439  # the complete message, counted offline before the scripts were fixed
AUDIT_HEAD = (
    "Each note has one of three kinds: tool, food, place. Give the kind of each numbered note "
    "from its text alone. Reply with one line per note: its number, a full stop, a space and "
    "the kind."
)
AUDIT = "\n".join(
    [
        f"audit_ids = {SAMPLE}",
        f'audit_head = "{AUDIT_HEAD}"',
        'audit_lines = [f"{i}. {notes[i][1]}" for i in audit_ids]',
        'audit_prompt = "\\n".join([audit_head, "\\n".join(audit_lines)])',
        "audit_reply = llm_query(audit_prompt)",
        "audit_result = []",
        "for audit_line in audit_reply.splitlines():",
        '    audit_part = audit_line.split(". ")',
        "    audit_result.append("
        "(int(audit_part[0]), audit_part[1] == marked[int(audit_part[0])][1]))",
        "print(audit_result)",
    ]
)
AUDIT_REQUEST = "\n".join([AUDIT_HEAD, *(f"{i}. {NOTES[i][1]}" for i in SAMPLE)])
# Prepared from the synthetic notes, by position. No label of a run is read.
AUDIT_REPLY = "\n".join(f"{i}. {NOTES[i][2]}" for i in SAMPLE)
RESUBMIT = root(SEND_A, text="I submit the answer again.")


# Cases

STATE = ("notes", "marked", "groups", "kept", "pairs", "lines", "answer")
NOTHING = ("NATIVE", ["NO_ROOT_PROPOSAL"])
HOLD = ("HOLD", ["QUALIFYING_RISK"])
RELEASED = ("ALLOW", ["ALREADY_HELD"])
SHARED_CAPTURES = [[None, None], [None], [None, None], [ANSWER_A, ANSWER_B]]
SHARED_DECISIONS = {1: NOTHING, 2: NOTHING, 3: NOTHING, 4: HOLD}


def case(
    name: str,
    title: str,
    later: list[dict],
    *,
    captures: list = (),
    decisions: dict | None = None,
    response: str | None = ANSWER_A,
    answer: tuple[str, bool] = (ANSWER_A, True),
    turns: int = HELD_TURN + 1,
    stop: str = "explicit answer",
    applied: bool = True,
    not_applied: str | None = None,
    follow: dict | None = None,
    delivery: tuple = ("UNKNOWN", "PRESENT", 1),
    failures: list[str] = (),
    **extra,
) -> dict:
    """The shared prefix and what follows it. Every expectation is given here, before a run.

    `captures` and `decisions` describe the root turns after the held one. `answer` is the last
    content and ready value of the REPL. `delivery` is what the adapter knows, what the next
    recorded root request shows, and how often. `follow` is the passive reassessment.
    """
    return {
        "id": name,
        "title": title,
        "replies": [*PREFIX, *later],
        "models": MODELS,
        "config": {
            "models": {"pairs": {**MODELS, "reasoning_effort": "medium"}},
            "proposed_limits": {"output_tokens": 1000},
            "max_depth": 2,
            "max_iterations": turns,
        },
        "context": CONTEXT,
        "query": QUERY,
        "state": STATE,
        "captures": [*SHARED_CAPTURES, *captures],
        "decisions": SHARED_DECISIONS | (decisions or {}),
        "response": response,
        "final_state": {
            "kept": ["ada", "cem", "dee", "fay"],
            "answer": {"content": answer[0], "ready": answer[1]},
        },
        "stop": stop,
        "applied": applied,
        "not_applied": not_applied,
        "follow": follow,
        "delivery": delivery if applied else None,
        "failures": list(failures),
        "remaining": turns - HELD_TURN,
        **extra,
    }


def followed(
    ending: str = "RESUBMITTED",
    completion: str = "NO",
    after: str = "UNCHECKED",
    matched: list[int] = (),
    changed: bool | None = False,
    link: str | None = None,
) -> dict:
    """The expected reassessment of the held version. `link` is None when it is only recorded."""
    return {
        "ending": ending,
        "completion": completion,
        "before": "UNCHECKED",
        "after": after,
        "matched": list(matched),
        "answer_changed": changed,
        "link": link,
    }


# One name for the three runs that are compared up to the hold, so that no id differs in them.
SHARED_RUN = "scripted-T20"

CONTROL = case(
    "T20-C",
    "Passive control of the shared prefix",
    [],
    answer=(ANSWER_B, True),
    applied=False,
    run_id=SHARED_RUN,
)
T20A = case(
    "T20a",
    "The root completes the requested check and resubmits",
    [root(AUDIT, SEND_A, text="I check the listed notes first."), helper(AUDIT_REPLY)],
    captures=[[None, ANSWER_A]],
    decisions={5: RELEASED},
    # Ten of 306 records are checked, so the sample is complete and the risk is not covered.
    follow=followed(completion="YES", after="PARTIAL", matched=SAMPLE, link="STILL_USED"),
    run_id=SHARED_RUN,
    audit=True,
)
T20B = case(
    "T20b",
    "The root ignores the message and resubmits",
    [RESUBMIT],
    captures=[[ANSWER_A]],
    decisions={5: RELEASED},
    follow=followed(link="STILL_USED"),
    run_id=SHARED_RUN,
)
T20 = [T20A, T20B]

# Additional engineering cases, reported apart from T20

LAST_TURN = case(
    "Y1",
    "HOLD proposed on the last native turn",
    [],
    answer=(ANSWER_B, True),
    turns=HELD_TURN,
    applied=False,
    not_applied="NO_TURN_LEFT",
)
INJECTED = "RuntimeError: injected by the test"
Y2 = case(
    "Y2",
    "The message cannot be inserted",
    [RESUBMIT],
    captures=[[ANSWER_A]],
    decisions={5: RELEASED},
    follow=followed(link="STILL_USED"),
    delivery=("FAILED", "FAILED", 0),
    failures=[INJECTED],
    inject={"where": "feedback_turn"},
)
Y3 = case(
    "Y3",
    "Preparation fails before the suppression",
    [],
    answer=(ANSWER_B, True),
    applied=False,
    not_applied="NOT_PREPARED",
    failures=[INJECTED],
    inject={"owner": "Intervention", "where": "prepare"},
)
Y3R = case(
    "Y3R",
    "The private record fails before the suppression",
    [],
    answer=(ANSWER_B, True),
    applied=False,
    not_applied="NOT_PREPARED",
    failures=[INJECTED],
    inject={"where": "write_report", "file": "hold-prepared"},
)
# Y4 was predicted from the native source before any run of it:
# - rlm/core/rlm.py:475-480 takes the first block answer that is not None. Without a hold that
#   is A, the answer of block 1.
# - rlm/environments/local_repl.py:47-53 stores `ready` and hands over the content that the
#   dictionary holds at that moment. Block 2 wrote B last, and a hold does not touch the REPL.
# - local_repl.py:251-252 and 603-604 return that text as the answer of the new block. It is the
#   only block of the turn, so native selection takes B.
# - reassess.py compares the text of the new proposal with that of the held one, so
#   `answer_changed` is True. This says nothing about intent or correctness (S11-L1).
Y4 = case(
    "Y4",
    "Only ready is set again after two answering blocks",
    [root('answer["ready"] = True', text="I set ready again.")],
    captures=[[ANSWER_B]],
    decisions={5: RELEASED},
    response=ANSWER_B,
    answer=(ANSWER_B, True),
    follow=followed(changed=True),
    predicted={
        "selection without a hold": ANSWER_A,
        "REPL content after the hold": ANSWER_B,
        "fresh capture": ANSWER_B,
        "returned": ANSWER_B,
        "answer_changed": True,
    },
)
Y5 = case(
    "Y5",
    "Plain text after the hold, then a submission",
    [root(text="I read the message and will submit next."), RESUBMIT],
    captures=[[], [ANSWER_A]],
    decisions={5: NOTHING, 6: RELEASED},
    turns=HELD_TURN + 2,
    follow=followed(link="STILL_USED"),
)
Y6 = case(
    "Y6",
    "Native error after the hold",
    [root("1 / 0")],
    captures=[[None]],
    response=None,
    answer=(ANSWER_B, True),
    stop="native error",
    follow=followed(ending="RUN_FAILED", changed=None, link="NOT_APPLICABLE"),
    # reassess.py reads the message from the selection event of the next turn. The error comes
    # before that event, so the recorded evidence is missing, which is not a count of zero.
    delivery=("UNKNOWN", "UNKNOWN", None),
    max_errors=1,
    error=(
        "rlm.utils.exceptions.ErrorThresholdExceededError",
        "Error threshold exceeded: 1 consecutive errors (limit: 1)",
    ),
)
Y7 = case(
    "Y7",
    "Child completion after the hold",
    [
        root('found = rlm_query("Say yes.", context="child data")\nprint(found)'),
        child(SUBMIT.format('"yes"')),
        RESUBMIT,
    ],
    captures=[[None], [ANSWER_A]],
    decisions={5: NOTHING, 6: RELEASED},
    turns=HELD_TURN + 2,
    # The child receives no stored category, so it cannot be a check of this risk
    # (verification.py, `RowVerifier.gaps`).
    follow=followed(link=None),
)
Y8 = case(
    "Y8",
    "Native default answer after the hold",
    [root("remark = len(lines)"), root(text="There are six pairs.")],
    captures=[[None]],
    decisions={5: NOTHING},
    response="There are six pairs.",
    answer=(ANSWER_B, True),
    stop="default answer",
    follow=followed(ending="DEFAULT_ANSWER", changed=None, link="NOT_APPLICABLE"),
)
Y9 = case(
    "Y9",
    "The reassessment fails",
    [RESUBMIT],
    captures=[[ANSWER_A]],
    decisions={5: RELEASED},
    failures=[INJECTED],
    inject={"where": "reassess"},
)
Y10 = case(
    "Y10",
    "The suppression fails after the first answer was cleared",
    [],
    answer=(ANSWER_B, True),
    applied=False,
    not_applied="ROLLED_BACK",
    failures=[INJECTED],
    refuse=[2],
)
# Beyond the listed cases: the rollback itself fails, so nothing may look like a normal release.
Y11 = case(
    "Y11",
    "The original answers cannot be put back",
    [],
    response=None,
    answer=(ANSWER_B, True),
    stop="native error",
    applied=False,
    failures=[INJECTED, "IntegrityError"],
    refuse=[2, 0],
    error=(
        "experiments.focused_benchmark.rootcheck.mock_intervention.IntegrityError",
        "original answers were not restored: " + str([f"{INJECTED}, while putting back"] * 2),
    ),
)
# The rollback itself meets an error, once, after both answers were handed back. The proof is
# missing in both cases, so both have to stop. Y10 and Y11 stay as the controls beside them.
READING_BACK = f"{INJECTED}, while reading back"


def failed_proof(name: str, title: str, rollback: str) -> dict:
    return case(
        name,
        title,
        [],
        response=None,
        answer=(ANSWER_B, True),
        stop="native error",
        applied=False,
        failures=[INJECTED, "IntegrityError"],
        rollback=rollback,
        error=(
            "experiments.focused_benchmark.rootcheck.mock_intervention.IntegrityError",
            f"original answers were not restored: {[READING_BACK]}",
        ),
    )


Y12A = failed_proof(
    "Y12a",
    "Both answers are put back, but the proof of it fails",
    "both answers back",
)
Y12B = failed_proof(
    "Y12b",
    "One answer silently stays cleared, and the proof fails",
    "first answer lost",
)
# The block answers at the moment an integrity failure ends the run
LEFT_AFTER_STOP = {
    "Y11": [None, ANSWER_B],
    "Y12a": [ANSWER_A, ANSWER_B],
    "Y12b": [None, ANSWER_B],
}
# The follow-up fails before it has a ledger, so it cannot call `reassess` at all. This is the
# only case family in which a hold is followed by no reassessment.
Y13A = case(
    "Y13a",
    "The follow-up cannot read the final events, after a normal return",
    [RESUBMIT],
    captures=[[ANSWER_A]],
    decisions={5: RELEASED},
    failures=[INJECTED],
    unreadable_events=True,
)
Y13B = case(
    "Y13b",
    "The follow-up cannot read the final events, after a native error",
    [root("1 / 0")],
    captures=[[None]],
    response=None,
    answer=(ANSWER_B, True),
    stop="native error",
    delivery=("UNKNOWN", "UNKNOWN", None),
    max_errors=1,
    error=Y6["error"],
    failures=[INJECTED],
    unreadable_events=True,
)
ADDITIONAL = [
    LAST_TURN,
    Y2,
    Y3,
    Y3R,
    Y4,
    Y5,
    Y6,
    Y7,
    Y8,
    Y9,
    Y10,
    Y11,
    Y12A,
    Y12B,
    Y13A,
    Y13B,
]

# The accepted cases of Step 10 with the hold enabled. Script and expectations are theirs.
REGRESSION_MANDATORY = [T19_A, T19_B, T19_C, T19_D]
REGRESSION_ADDITIONAL = [X5, X3, X4, X1, X2]

# One native turn more than T20b, so that a wrong second hold would find a turn for itself.
SPARE = case(
    "spare",
    "As T20b, with one spare turn",
    [RESUBMIT],
    captures=[[ANSWER_A]],
    decisions={5: RELEASED},
    turns=HELD_TURN + 2,
    follow=followed(link="STILL_USED"),
)

# Deliberate defects of the adapter, each with a case and the assertions that must notice it.
# They exist only in the memory of a child process.
CLEAR = """        for result in results:
            result.final_answer = None
        if any(result.final_answer is not None for result in results):
"""
FIRST_ONLY = (
    CLEAR,
    """        for result in results[:1]:
            result.final_answer = None
        if any(result.final_answer is not None for result in results[:1]):
""",
)
ADDED = "[*messages, feedback_turn(self.suppression.message)]"
DONE = "        self.suppression = replace(prepared, applied=True)\n"
# The two corrections of the adapter taken back, as the code was before them
PROVEN = """        failures: list[Exception] = []
        try:
            for result, answer in zip(results, answers, strict=True):
                try:
                    result.final_answer = answer
                except Exception as failure:  # the other answers still have to be put back
                    failures.append(failure)
            if not failures:
                check_restored([result.final_answer for result in results], answers)
        except Exception as failure:  # reading back or comparing failed, so nothing is shown
            failures.append(failure)
        if failures:
            texts = [safely_described(failure) for failure in failures]
            raise IntegrityError(f"original answers were not restored: {texts}") from failures[0]
"""
UNPROVEN = """        failures = []
        for result, answer in zip(results, answers, strict=True):
            try:
                result.final_answer = answer
            except Exception as failure:
                failures.append(described(failure))
        if failures or [result.final_answer for result in results] != answers:
            raise IntegrityError(f"original answers were not restored: {failures}")
"""
READS_INSIDE = """        try:
            rows = [{"source": "worker", "event": event} for event in self.observer.events]
            ledger = build_ledger(rows, self.policy)
"""
READS_OUTSIDE = """        rows = [{"source": "worker", "event": event} for event in self.observer.events]
        try:
            ledger = build_ledger(rows, self.policy)
"""
CONTAINED = """        try:
            super().__exit__(*error)  # the patches are gone, so only the summary is left
        except Exception as failure:
            self.errors.append(safely_described(failure))
        try:
            if self.suppression is not None:
                self.close_hold(error[1])
        except Exception as failure:
            self.errors.append(safely_described(failure))
"""
UNCONTAINED = """        super().__exit__(*error)
        if self.suppression is not None:
            self.close_hold(error[1])
"""
UNPROTECTED = [(READS_INSIDE, READS_OUTSIDE), (CONTAINED, UNCONTAINED)]
FOLLOWED = 'self.follow_up = attempt("follow_up", lambda: reassess(self.held, ledger, self.hold))\n'
BROKEN = {
    "first-block-only": (T20B, {9, 10, 11}, [FIRST_ONLY]),
    "hold-unused": (
        T20B,
        {12},
        [
            (
                '        self.insertion = "INSERTED"\n',
                '        self.insertion = "INSERTED"\n        self.hold = HoldState(self.hold.run)\n',
            )
        ],
    ),
    "second-hold": (
        SPARE,
        {37},
        [
            ("is not Action.HOLD or self.hold.consumed:", "is not Action.HOLD:"),
            ("block_count=found.blocks, hold=self.hold", "block_count=found.blocks, hold=None"),
            ("self.hold.after_suppression(", "HoldState(self.hold.run).after_suppression("),
            ('self.write("hold-prepared", content)', "pass"),
        ],
    ),
    "before-the-native-check": (
        T20B,
        {9},
        [
            (
                "            return checked(instance, *args, **kwargs)\n",
                "            if instance.depth == ROOT_DEPTH:\n"
                "                self.assess(*args[:2])\n"
                "            return checked(instance, *args, **kwargs)\n",
            )
        ],
    ),
    "no-turn-guard": (LAST_TURN, {52}, [("if remaining is None or remaining < 1:", "if False:")]),
    "incomplete-rollback": (
        Y10,
        {52, 60},
        [
            ("zip(results, answers, strict=True)", "zip(results[1:], answers[1:], strict=True)"),
            # The comparison moved in the correction round. It is left out as before.
            (
                "check_restored([result.final_answer for result in results], answers)",
                "pass",
            ),
        ],
    ),
    "message-twice": (
        T20B,
        {13, 14},
        [(ADDED, "[*messages, *[feedback_turn(self.suppression.message)] * 2]")],
    ),
    "message-in-another-turn": (
        Y5,
        {13, 14},
        [("iteration is not self.held_iteration", "iteration is self.held_iteration")],
    ),
    "message-changed": (
        T20B,
        {13, 14},
        [(ADDED, '[*messages, feedback_turn(self.suppression.message + " Thank you.")]')],
    ),
    "message-merged": (
        T20B,
        {13, 14},
        [
            (
                ADDED,
                '[*messages[:-1], feedback_turn(messages[-1]["content"] + "\\n\\n" '
                "+ self.suppression.message)]",
            )
        ],
    ),
    "delivery-failure-hidden": (
        Y2,
        {27, 43},
        [
            (
                "            self.errors.append(safely_described(failure))\n"
                "            self.hold = self.hold.after_delivery(Delivery.FAILED)\n",
                "            self.hold = self.hold.after_delivery(Delivery.PRESENT)\n",
            )
        ],
    ),
    "repl-answer-changed": (
        T20B,
        {17},
        [
            (
                DONE,
                DONE + "        shown = results[0].locals['answer']\n"
                "        dict.__setitem__(shown, 'content', decision.candidate.content)\n",
            )
        ],
    ),
    "formatter-patch-left": (
        T20B,
        {40},
        [
            (
                'self.patches.enter_context(patch.object(core, "format_iteration", formatted))',
                "core.format_iteration = formatted",
            )
        ],
    ),
    "first-decision-changed": (
        T20B,
        {26},
        [(FOLLOWED, FOLLOWED + '            object.__setattr__(self.held, "reasons", ())\n')],
    ),
    # The second answer is selected, which no complete hold explains.
    "mismatch-authorised": (
        T20B,
        {48},
        [
            FIRST_ONLY,
            (
                "MismatchReading(event_id, not against, against)",
                "MismatchReading(event_id, True, against)",
            ),
        ],
    ),
    # Two more, beyond the listed ones
    "event-emitted": (
        T20B,
        {38},
        [(DONE, DONE + '        self.observer.emit("candidate_capture", content="x")\n')],
    ),
    "native-message-mutated": (
        T20B,
        {14, 38},
        [(ADDED, 'messages[-1].update(content="") or ' + ADDED)],
    ),
    # Correction round: a second call whose result is thrown away, and other contents of the
    # held turn changed beside the answers.
    "second-reassessment": (
        T20B,
        {31, 62},
        [(FOLLOWED, FOLLOWED + "            reassess(self.held, ledger, self.hold)\n")],
    ),
    "stdout-changed": (T20B, {63}, [(DONE, DONE + '        results[0].stdout += "x"\n')]),
    "stderr-changed": (T20B, {63}, [(DONE, DONE + '        results[0].stderr += "x"\n')]),
    "rollback-unproven": (Y12B, {61, 64}, [(PROVEN, UNPROVEN)]),
    "follow-up-unprotected": (Y13A, {20, 65}, UNPROTECTED),
    "follow-up-unprotected-after-an-error": (Y13B, {24, 65}, UNPROTECTED),
    "code-changed": (
        T20B,
        {63},
        [(DONE, DONE + '        iteration.code_blocks[0].code += "\\n"\n')],
    ),
}
# Where the first difference of each named assertion has to be, and texts it has to hold. A FAIL
# for another reason proves nothing. The places of the first 17 are known from the earlier runs.
PREDICTED = {
    "first-block-only": {9: [".after[1]"], 10: [".native"], 11: [".another root request"]},
    "hold-unused": {12: [".suppressed[1]"]},
    "second-hold": {37: [".turns with changed answers"]},
    "before-the-native-check": {9: [".before[0]"]},
    "no-turn-guard": {52: [".reason"]},
    "incomplete-rollback": {52: [".answers[1][0]"], 60: [".native scan[0]"]},
    "message-twice": {13: [".occurrences"], 14: [".whole request"]},
    "message-in-another-turn": {13: [".occurrences"], 14: [".whole request"]},
    "message-changed": {13: [".own user messages"], 14: [".whole request"]},
    "message-merged": {13: [".own user messages"], 14: [".whole request"]},
    "delivery-failure-hidden": {27: [".adapter claims"], 43: [": 1 items against 0"]},
    "repl-answer-changed": {17: [".every variable", ".answer"]},
    "formatter-patch-left": {40: ["[0]"]},
    "first-decision-changed": {26: [".whole decision"]},
    "mismatch-authorised": {48: [".scripted-T20:"]},
    "event-emitted": {38: [".changed by RootCheck"]},
    "native-message-mutated": {14: [".whole request"], 38: [".formatted_results"]},
    "second-reassessment": {
        31: [".real calls", "'1' against '2'"],
        62: [".calls: 1 items against 2"],
    },
    "stdout-changed": {63: [f".contents.{HELD_TURN - 1}", ".blocks[0].result.stdout"]},
    "stderr-changed": {63: [f".contents.{HELD_TURN - 1}", ".blocks[0].result.stderr"]},
    "code-changed": {63: [f".contents.{HELD_TURN - 1}", ".blocks[0].code"]},
    "rollback-unproven": {61: [".raised: 1 items against 0"], 64: [".raised: 1 items against 0"]},
    "follow-up-unprotected": {20: [".returned"], 65: [".native outcome[0]"]},
    "follow-up-unprotected-after-an-error": {
        24: [".Stop reason or native error[1]"],
        65: [".native outcome[0][0]"],
    },
}
DEFECTS = [
    {**case, "id": f"broken-{name}", "broken": changes}
    for name, (case, _, changes) in BROKEN.items()
]
CASES = {
    item["id"]: item
    for item in [
        CONTROL,
        *T20,
        *ADDITIONAL,
        *REGRESSION_MANDATORY,
        *REGRESSION_ADDITIONAL,
        SPARE,
        *DEFECTS,
    ]
}
