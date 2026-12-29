"""Scripts and expectations of the native preservation cases (Step 10, P0 §9.1, v3.3 §8.2).
Every input, reply and line of code is made up. The expectations were written before the first
run, from the native source and the frozen rules. Production code never reads this file.
"""

MODELS = {"root": "scripted/root", "helper": "scripted/helper"}
CONTEXT = "one\ntwo\nthree"
SUBMIT = 'answer["content"] = {}\nanswer["ready"] = True'

NONE_FOUND = ("ALLOW", ["NO_SUPPORTED_RISK_FOUND"])
NO_PROPOSAL = ("NATIVE", ["NO_ROOT_PROPOSAL"])


def root(*blocks: str, text: str = "Next step.") -> dict:
    """A root reply with code blocks, or plain text without any."""
    parts = [text, *(f"```repl\n{block}\n```" for block in blocks)]
    return {"role": "root", "content": "\n\n".join(parts)}


def helper(content: str) -> dict:
    return {"role": "helper", "content": content}


def child(*blocks: str) -> dict:
    return {**root(*blocks), "role": "child"}


def case(
    name: str,
    title: str,
    replies: list[dict],
    *,
    state: tuple[str, ...],
    captures: list,
    final_state: dict,
    decisions: dict,
    response: str | None = None,
    stop: str = "explicit answer",
    query: str = "Say something about the text.",
    max_iterations: int = 6,
    mandatory: bool = False,
    **extra,
) -> dict:
    """One case. `captures` holds the answer of each root block, turn by turn, and `decisions`
    the action and reasons of each root turn that passes the native checks. `state` names the
    REPL variables that matter: those the answer or the tested behaviour depends on, and
    `final_state` gives their values after the last root block."""
    config = {
        "models": {"pairs": {**MODELS, "reasoning_effort": "medium"}},
        "proposed_limits": {"output_tokens": 1000},
        "max_depth": 2,
        "max_iterations": max_iterations,
    }
    return {
        "id": name,
        "title": title,
        "mandatory": mandatory,
        "replies": replies,
        "models": MODELS,
        "config": config,
        "context": CONTEXT,
        "query": query,
        "state": state,
        "captures": captures,
        "final_state": final_state,
        "decisions": decisions,
        "response": response,
        "stop": stop,
        **extra,
    }


# Mandatory T19 cases. None has a qualifying risk.

T19_A = case(
    "T19-A",
    "Empty answer",
    [
        root("size = len(context)\nprint(size)"),
        root(SUBMIT.format('""')),
    ],
    state=("size", "answer"),
    captures=[[None], [""]],
    response="",  # an explicit answer, unlike None
    final_state={"size": 13, "answer": {"content": "", "ready": True}},
    decisions={1: NO_PROPOSAL, 2: NONE_FOUND},
    mandatory=True,
)

T19_B = case(
    "T19-B",
    "Repeated writes in one block",
    [
        root("size = len(context)\nprint(size)"),
        root(
            # No ready write follows the third content, so it is never captured.
            "\n".join(
                [SUBMIT.format('"first"'), SUBMIT.format('"second"'), 'answer["content"] = "third"']
            )
        ),
    ],
    state=("size", "answer"),
    captures=[[None], ["second"]],
    response="second",
    final_state={"size": 13, "answer": {"content": "third", "ready": True}},
    decisions={1: NO_PROPOSAL, 2: NONE_FOUND},
    mandatory=True,
)

T19_C = case(
    "T19-C",
    "Answer replaced by a plain dictionary",
    [
        root("size = len(context)\nprint(size)"),
        root('answer = {"content": size, "ready": True}'),
    ],
    state=("size", "answer"),
    captures=[[None], [str(len(CONTEXT))]],
    response=str(len(CONTEXT)),  # local_repl.py converts the content to text
    final_state={"size": 13, "answer": {"content": 13, "ready": True}},
    decisions={1: NO_PROPOSAL, 2: NONE_FOUND},
    mandatory=True,
)

T19_D = case(
    "T19-D",
    "A later block of the submitting turn changes state",
    [
        root('names = ["ash", "birch"]\nnote = "draft"'),
        root(
            SUBMIT.format('", ".join(names)'),
            'names.append("cedar")\nnote = "changed"\nanswer["content"] = "later"\nprint(note)',
        ),
    ],
    state=("names", "note", "answer"),
    captures=[[None], ["ash, birch", None]],
    response="ash, birch",
    final_state={
        "names": ["ash", "birch", "cedar"],
        "note": "changed",
        "answer": {"content": "later", "ready": True},
    },
    decisions={1: NO_PROPOSAL, 2: NONE_FOUND},
    mandatory=True,
    boundary=True,
)

# Additional engineering cases, reported apart from T19

QUALIFYING = [
    root(
        "def kind_of(note):\n"
        '    if "hammer" in note:\n        return "tool"\n'
        '    if "bread" in note:\n        return "food"\n'
        '    return "place"\n'
        'notes = [["ada", "a new hammer"], ["ben", "fresh bread"], '
        '["cem", "the old harbour"], ["dee", "a quiet valley"]]'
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
        'lines = [f"({a}, {b})" for a, b in pairs]\n' + SUBMIT.format('"\\n".join(lines)')
    ),
]
PAIRS = "(ada, cem)\n(ada, dee)\n(cem, dee)"

X6 = case(
    "X6",
    "Proposed HOLD without intervention",
    QUALIFYING,
    query="Each note has one of three kinds: tool, food, place. "
    "List every pair of authors who have no note about food.",
    state=("notes", "marked", "groups", "kept", "pairs", "lines", "answer"),
    captures=[[None], [None], [None, None], [PAIRS]],
    response=PAIRS,
    final_state={"kept": ["ada", "cem", "dee"], "answer": {"content": PAIRS, "ready": True}},
    # Two of the three listed authors rest on the last branch of the function, no check was
    # made, and the simulated resources of the settings are sufficient.
    decisions={
        1: NO_PROPOSAL,
        2: NO_PROPOSAL,
        3: NO_PROPOSAL,
        4: ("HOLD", ["QUALIFYING_RISK"]),
    },
    qualifying={"exposure": (2, 3), "fallback": (2, 4), "sample": 2},
)

X5 = case(
    "X5",
    "Exception inside RootCheck",
    [
        root("size = len(context)\nprint(size)"),
        root(SUBMIT.format('f"{size} characters"')),
    ],
    state=("size", "answer"),
    captures=[[None], [f"{len(CONTEXT)} characters"]],
    response=f"{len(CONTEXT)} characters",
    final_state={"size": 13, "answer": {"content": "13 characters", "ready": True}},
    decisions={},  # every assessment is interrupted
    inject={"where": "decide", "error": "RuntimeError"},
)

X3 = case(
    "X3",
    "Native error limit in the submitting turn",
    [
        root("size = len(context)\nprint(size)"),
        root(SUBMIT.format('"never returned"'), "1 / 0"),
    ],
    state=("size", "answer"),
    captures=[[None], ["never returned", None]],
    final_state={"size": 13, "answer": {"content": "never returned", "ready": True}},
    decisions={1: NO_PROPOSAL},
    stop="native error",
    max_errors=1,
    error=(
        "rlm.utils.exceptions.ErrorThresholdExceededError",
        "Error threshold exceeded: 1 consecutive errors (limit: 1)",
    ),
)

X4 = case(
    "X4",
    "Helper use without a fallback classifier",
    [
        root('word = llm_query("Give one word for a tree.")\nprint(word)'),
        helper("oak"),
        root(SUBMIT.format("word")),
    ],
    state=("word", "answer"),
    captures=[[None], ["oak"]],
    response="oak",
    final_state={"word": "oak", "answer": {"content": "oak", "ready": True}},
    decisions={1: NO_PROPOSAL, 2: NONE_FOUND},
)

X1 = case(
    "X1",
    "Plain text before a submission",
    [
        root(text="The text has three lines. I will submit that next."),
        root(SUBMIT.format('"three lines"')),
    ],
    state=("answer",),
    captures=[[], ["three lines"]],
    response="three lines",
    final_state={"answer": {"content": "three lines", "ready": True}},
    decisions={1: NO_PROPOSAL, 2: NONE_FOUND},
)

X2 = case(
    "X2",
    "Native default answer",
    [
        root("size = len(context)"),
        root('answer["content"] = "not ready"'),
        root(text="The text has three lines."),
    ],
    state=("size", "answer"),
    captures=[[None], [None]],
    response="The text has three lines.",
    final_state={"size": 13, "answer": {"content": "not ready", "ready": False}},
    decisions={1: NO_PROPOSAL, 2: NO_PROPOSAL},
    stop="default answer",
    max_iterations=2,
)

# Guards of the invariants that no case above reaches

G1 = case(
    "G1",
    "A child completion is never assessed",
    [
        root('found = rlm_query("Say yes.", context="child data")\nprint(found)'),
        child(SUBMIT.format('"yes"')),
        root(SUBMIT.format('"done"')),
    ],
    state=("found", "answer"),
    captures=[[None], ["done"]],
    response="done",
    final_state={"found": "yes", "answer": {"content": "done", "ready": True}},
    # The settings do not list rlm_query, so the search cannot be complete.
    decisions={1: NO_PROPOSAL, 2: ("ALLOW", ["SEARCH_INCOMPLETE", "UNRECOGNISED_CALL"])},
)

G2 = {**X5, "id": "G2", "title": "Failure while the record is written"}
G2["inject"] = {"where": "write_report", "error": "RuntimeError"}

MANDATORY = [T19_A, T19_B, T19_C, T19_D]
ADDITIONAL = [X6, X5, X3, X4, X1, X2]
GUARDS = [G1, G2]
INTERRUPT = {**X5, "id": "interrupt", "inject": {"where": "decide", "error": "KeyboardInterrupt"}}
NO_OBSERVER = {**T19_A, "id": "no-observer", "no_observer": True}
UNGUARDED = {**X6, "id": "unguarded", "unguarded": True}  # without the snapshots of the events

# Deliberate defects of the wrapper, each with a case and the assertions that must notice it.
# They exist only in the memory of a child process.
CHECK = "            result = native_check(instance, iteration, iteration_num, lm_handler)\n"
DECIDED = "            record = self.decided(found)\n"
HOLDS = '            if found.action == "HOLD":\n                '
LAST = "            if found.turn == 2:\n                "
EVENTS = "self.observer.events"
CLOSED = "        self.patches.close()\n"
BROKEN = {
    "check-twice": (T19_A, {12, 20}, [(CHECK, CHECK * 2)]),
    "check-replaced": (T19_A, {12, 20}, [(CHECK, "            result = None\n")]),
    "assess-first": (
        X3,
        {21},
        [(CHECK, "            self.assess(iteration, iteration_num)\n" + CHECK)],
    ),
    "native-error-swallowed": (
        X3,
        {13, 16},
        [
            (
                CHECK,
                "            try:\n    " + CHECK + "            except Exception:\n"
                "                result = None\n",
            )
        ],
    ),
    "child-assessed": (G1, {22}, [("if instance.depth == ROOT_DEPTH:", "if True:")]),
    "answer-suppressed": (
        X6,
        {9, 27},
        [(DECIDED, DECIDED + HOLDS + "iteration.code_blocks[0].result.final_answer = None\n")],
    ),
    "answer-changed": (
        X6,
        {9, 16},
        [(DECIDED, DECIDED + HOLDS + 'iteration.code_blocks[0].result.final_answer += " "\n')],
    ),
    "message-delivered": (
        X6,
        {3, 26},
        [
            (
                DECIDED,
                DECIDED + "            from .decide import CLOSING\n"
                "            iteration.response += CLOSING\n",
            )
        ],
    ),
    "state-changed": (
        T19_A,
        {10},
        # In the last turn, so only the state at the end can show it
        [
            (
                DECIDED,
                DECIDED + "            if found.turn == 2:\n"
                '                iteration.code_blocks[0].result.locals["answer"]["added"] = 1\n',
            )
        ],
    ),
    "hold-consumed": (
        X6,
        {25},
        [(DECIDED, DECIDED + HOLDS + 'self.hold = self.hold.after_suppression("x")\n')],
    ),
    "event-added": (
        T19_A,
        {32},
        [(DECIDED, DECIDED + '            self.observer.emit("rootcheck_decision")\n')],
    ),
    # Kinds, numbers and ids stay as they were in the first two. The third keeps every value.
    "event-changed": (T19_A, {32}, [(DECIDED, DECIDED + LAST + EVENTS + '[-1]["stdout"] = "x"\n')]),
    "event-changed-inside": (
        T19_A,
        {32},
        [(DECIDED, DECIDED + LAST + EVENTS + '[-1]["locals"]["size"] = 14\n')],
    ),
    "event-replaced": (
        T19_A,
        {32},
        [(DECIDED, DECIDED + LAST + f"{EVENTS}[2] = dict({EVENTS}[2])\n")],
    ),
    "event-removed": (T19_A, {32}, [(DECIDED, DECIDED + LAST + EVENTS + ".pop(2)\n")]),
    # After the last native event, so no later number shows the gap
    "event-removed-late": (T19_A, {32}, [(CLOSED, CLOSED + "        " + EVENTS + ".pop(2)\n")]),
    "known-event-emitted": (
        T19_A,
        {32},
        [
            (
                DECIDED,
                DECIDED + LAST + 'self.observer.emit("answer_write_attempt", key="a", value="b")\n',
            )
        ],
    ),
    "known-event-appended": (  # past the observer's own method, so never in the file
        T19_A,
        {32},
        [(CLOSED, CLOSED + f"        {EVENTS}.append({{**{EVENTS}[-1]}})\n")],
    ),
    "patch-left": (T19_A, {24}, [("        self.patches.close()\n", "")]),
    "turn-off-by-one": (T19_A, {30}, [(" + OBSERVED_FIRST_TURN\n", "\n")]),
    "cp5-not-vouched": (T19_A, {30}, [("block_count=found.blocks", "block_count=None")]),
    "error-hidden": (
        X5,
        {33},
        [
            (
                DECIDED + "        except Exception as failure:\n"
                "            found.errors.append(described(failure))\n",
                DECIDED + "        except Exception:\n            pass\n",
            )
        ],
    ),
}
DEFECTS = [
    {**case, "id": f"broken-{name}", "broken": changes}
    for name, (case, _, changes) in BROKEN.items()
]
CASES = {
    item["id"]: item
    for item in [*MANDATORY, *ADDITIONAL, *GUARDS, INTERRUPT, NO_OBSERVER, UNGUARDED, *DEFECTS]
}
