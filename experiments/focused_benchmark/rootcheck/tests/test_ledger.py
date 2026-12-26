"""Ledger order, scope, turns, proposals, versions and frozen prefixes on made-up events."""

import copy
import dataclasses

import pytest
from made_up_trace import POLICY, SUBMIT, MadeUpTrace, build

from experiments.focused_benchmark.rootcheck.bindings import SiteKind, read_block
from experiments.focused_benchmark.rootcheck.ledger import (
    GapCode,
    LedgerError,
    NonProposalKind,
    Scope,
    proposal_prefix,
)
from experiments.focused_benchmark.rootcheck.names import Catalogue
from experiments.focused_benchmark.rootcheck.trace_reader import TraceReader
from experiments.focused_benchmark.rootcheck.versions import (
    BlockStatus,
    ChangeReason,
    VersionStatus,
)

FAILURE = "\nValueError: made up"


@pytest.fixture
def trace():
    return MadeUpTrace()


def versions(ledger, name):
    return [version for version in ledger.versions if version.id.binding == name]


def reasons(resolution):
    return set(resolution.reasons)


def gap_codes(ledger):
    return {gap.code for gap in ledger.gaps}


def submitted(trace, code=SUBMIT, content="A"):
    trace.block(code, captures=[content])
    trace.end_turn(selected=content)
    trace.finish(content)
    ledger = build(trace.rows)
    return ledger, proposal_prefix(ledger, ledger.proposals[0])


# Order and raw evidence


def test_event_order_and_raw_evidence_kept(trace):
    trace.block("x = 1", x=1)
    trace.end_turn()
    ledger = build(trace.rows)
    recorded = [row["event"] for row in trace.rows]
    assert [event.id for event in ledger.events] == [raw["event_id"] for raw in recorded]
    assert [event.seq for event in ledger.events] == list(range(1, len(recorded) + 1))
    assert ledger.events[0].raw["inputs"] == {} and ledger.events[0].kind == "node_start"
    with pytest.raises(TypeError):
        ledger.events[0].raw["kind"] = "changed"


def test_same_trace_gives_identical_ledger(trace):
    trace.block("rows = []\nfor i in items:\n    rows.append(i)", rows=[1], i=1)
    trace.end_turn()
    submitted(trace)
    first, second = build(trace.rows), build(copy.deepcopy(trace.rows))
    assert first == second and repr(first) == repr(second)


def test_input_rows_are_not_shared(trace):
    trace.block("x = [1]", x=[1])
    ledger = build(trace.rows)
    before = repr(ledger)
    trace.rows[-1]["event"]["locals"]["x"].append(2)
    assert repr(ledger) == before


@pytest.mark.parametrize("damage", ["swap", "repeat", "second-run", "no-id", "bad-source"])
def test_unorderable_rows_rejected(trace, damage):
    rows = trace.rows
    if damage == "swap":
        rows[1], rows[2] = rows[2], rows[1]
    elif damage == "repeat":
        rows.append(copy.deepcopy(rows[-1]))
    elif damage == "second-run":
        rows[-1]["event"]["run_id"] = "another"
    elif damage == "no-id":
        del rows[-1]["event"]["event_id"]
    else:
        rows[-1]["source"] = "other"
    with pytest.raises(LedgerError):
        build(rows)


def test_missing_event_and_field_are_recorded_gaps(trace):
    start = trace.block("x = 1", x=1)
    del trace.rows[-1]["event"]["stdout"]
    del trace.rows[2]
    ledger = build(trace.rows)
    assert GapCode.MISSING_EVENTS in gap_codes(ledger)
    missing = [gap for gap in ledger.gaps if gap.code is GapCode.MISSING_FIELD]
    assert [gap.detail for gap in missing] == ["stdout"]
    assert ledger.blocks[0].id == start


def test_host_events_stay_apart_and_unordered(trace):
    trace.rows.append({"source": "host", "event": {"kind": "dispatch", "seq": 1, "ticket": "t"}})
    ledger = build(trace.rows)
    assert [event.scope for event in ledger.host_events] == [Scope.HOST]
    assert "dispatch" not in {event.kind for event in ledger.events}
    assert GapCode.HOST_EVENTS_UNORDERED in gap_codes(ledger)


# Nodes


def run_child(trace, start_child=True, route="genuine_recursive"):
    """A root block that calls the recursive helper, with or without a real child run."""
    start = trace.emit("python_start", code='r = rlm_query("q", "c")', phase="execution")
    helper = trace.emit(
        "helper_start", action=start, helper="_rlm_query", inputs={}, route="recursive", batch=False
    )
    dispatch = trace.emit("recursive_dispatch", action=helper, route=route, depth=1)
    child = None
    if start_child:
        child = trace.emit(
            "node_start", action=dispatch, parent_node=trace.root, depth=1, inputs={}
        )
        inner = trace.emit(
            "python_start", node=child, action=dispatch, code="c = 1", phase="execution"
        )
        trace.result(inner, node=child)
    trace.emit("helper_return", action=helper, helper="_rlm_query", result="r", slots=None)
    trace.result(start, r="r")
    trace.blocks_in_turn += 1
    trace.end_turn()
    return start, dispatch, child


def test_root_and_child_events_separated(trace):
    start, dispatch, child = run_child(trace)
    ledger = build(trace.rows)
    assert [block.id for block in ledger.blocks] == [start]
    assert versions(ledger, "c") == []
    inner = [event for event in ledger.events if event.node == child]
    assert {event.kind for event in inner} == {"node_start", "python_start", "python_result"}
    assert {(e.scope, e.parent, e.depth) for e in inner} == {(Scope.CHILD, trace.root, 1)}
    root = ledger.event(start)
    assert (root.scope, root.node, root.parent, root.depth) == (Scope.ROOT, trace.root, None, 0)
    assert [(node.id, node.dispatch_id) for node in ledger.nodes][1] == (child, dispatch)
    assert ledger.helper_calls[0].child_node_ids == (child,)


def test_dispatch_without_node_start_is_not_a_child_run(trace):
    _, dispatch, _ = run_child(trace, start_child=False)
    ledger = build(trace.rows)
    assert [node.id for node in ledger.nodes] == [trace.root]
    assert ledger.helper_calls[0].dispatch_ids == (dispatch,)
    assert ledger.helper_calls[0].child_node_ids == ()


def test_route_label_not_trusted(trace):
    """A recursive label without a child, and a depth-limit label with one."""
    run_child(trace, start_child=False, route="genuine_recursive")
    run_child(trace, start_child=True, route="depth_limit_plain")
    ledger = build(trace.rows)
    assert [call.route_label for call in ledger.helper_calls] == ["recursive", "recursive"]
    assert [len(call.child_node_ids) for call in ledger.helper_calls] == [0, 1]


def test_events_outside_or_without_a_known_node(trace):
    trace.finish("A")
    trace.emit("helper_start", node="made-up:e09999", helper="x", inputs={}, route="", batch=False)
    ledger = build(trace.rows)
    assert ledger.events[-2].scope is Scope.OUTSIDE
    assert ledger.events[-1].scope is Scope.UNKNOWN
    assert GapCode.UNKNOWN_NODE in gap_codes(ledger)


def test_node_start_without_a_parent_field_is_not_the_root(trace):
    del trace.rows[0]["event"]["parent_node"]
    trace.block("x = 1", x=1)
    ledger = build(trace.rows)
    assert ledger.root is None and ledger.blocks == ()
    assert {GapCode.NO_SINGLE_ROOT, GapCode.MISSING_FIELD} <= gap_codes(ledger)


# Turns and blocks


def test_turn_numbers_and_setup_blocks(trace):
    first = trace.block("x = 1", x=1)
    second = trace.block("y = 2", y=2)
    trace.end_turn()
    trace.block("z = 3", z=3)
    trace.end_turn()
    ledger = build(trace.rows)
    assert [(turn.number, turn.native_index) for turn in ledger.turns] == [(1, 0), (2, 1)]
    assert ledger.turns[0].block_ids == (first, second)
    assert [(block.turn, block.index) for block in ledger.blocks] == [(1, 0), (1, 1), (2, 0)]
    assert len(ledger.setup_block_ids) == 1
    assert ledger.gaps == ()


def test_turn_count_conflicts_are_gaps(trace):
    trace.block("x = 1", x=1)
    trace.turn, trace.blocks_in_turn = 4, 3
    trace.end_turn()
    codes = gap_codes(build(trace.rows))
    assert {GapCode.TURN_NUMBER_MISMATCH, GapCode.BLOCK_COUNT_MISMATCH} <= codes


def test_failed_block_creates_no_version(trace):
    trace.block("x = 1", x=1)
    trace.block("x = 2\nrows.append(1)\nx = 3", stderr=FAILURE)
    ledger = build(trace.rows)
    assert [block.status for block in ledger.blocks] == [BlockStatus.COMPLETED, BlockStatus.FAILED]
    assert [version.id.revision for version in versions(ledger, "x")] == [1]
    unknown = [c for c in ledger.changes if c.reason is ChangeReason.EXECUTION_UNKNOWN]
    assert [change.binding for change in unknown] == ["x", "x"]
    # The native REPL discards rebindings from a failed block, so the old version still stands.
    assert ledger.resolve("x").version.id.revision == 1
    # A shared object can still have changed before the error.
    assert ("rows", ChangeReason.MUTATED_UNRESOLVED) in {
        (change.binding, change.reason) for change in ledger.changes
    }


def test_raised_block_is_failed(trace):
    start = trace.emit("python_start", code="x = 1", phase="execution")
    trace.emit("python_raised", action=start, exception_type="KeyboardInterrupt")
    trace.emit("node_failure", exception_type="CancellationError")
    ledger = build(trace.rows)
    assert ledger.blocks[0].status is BlockStatus.FAILED
    assert [item.kind for item in ledger.non_proposals] == [NonProposalKind.MISSING]


@pytest.mark.parametrize(
    ("code", "stderr", "new", "status"),
    [
        ("x = 1", "progress 10%", {}, BlockStatus.COMPLETED),
        ("x = 1", FAILURE, {"x": 1}, BlockStatus.COMPLETED),
        ("print(e, file=sys.stderr)", FAILURE, {}, BlockStatus.INDETERMINATE),
        ("f()", FAILURE, {}, BlockStatus.FAILED),
    ],
    ids=["plain-stderr", "new-name-shows-success", "own-stderr-text", "error"],
)
def test_stderr_alone_does_not_decide_failure(trace, code, stderr, new, status):
    trace.block(code, stderr=stderr, **new)
    assert build(trace.rows).blocks[0].status is status


def test_missing_result_is_a_gap_and_proves_no_new_names(trace):
    start = trace.emit("python_start", code="x = 1", phase="execution")
    trace.locals["x"] = 1
    trace.block("f()", stderr=FAILURE)
    ledger = build(trace.rows)
    assert GapCode.MISSING_RESULT in gap_codes(ledger)
    assert ledger.blocks[0].id == start
    assert ledger.blocks[0].status is BlockStatus.INDETERMINATE
    assert ledger.blocks[1].status is BlockStatus.FAILED
    assert reasons(ledger.resolve("x")) == {ChangeReason.EXECUTION_UNKNOWN}
    assert versions(ledger, "x") == []


# Proposals


def test_first_non_none_block_chosen(trace):
    trace.block("x = 1", x=1)
    second = trace.block(SUBMIT, captures=["B"])
    third = trace.block(SUBMIT, captures=["C"])
    trace.end_turn(selected="B")
    (proposal,) = build(trace.rows).proposals
    assert proposal.candidate.block_id == second
    assert proposal.candidate.content == "B"
    assert proposal.candidate.other_block_ids == (third,)


def test_empty_string_is_a_proposal(trace):
    first = trace.block(SUBMIT, captures=[""])
    trace.block(SUBMIT, captures=["B"])
    trace.end_turn(selected="")
    ledger = build(trace.rows)
    assert ledger.proposals[0].candidate.block_id == first
    assert ledger.proposals[0].candidate.content == ""
    assert ledger.gaps == ()


def test_several_truthy_writes_use_the_last_capture(trace):
    code = 'answer["ready"] = True\nx = 2\nanswer["ready"] = True\nx = 3'
    trace.block("x = 1", x=1)
    trace.block(code, captures=["old", "new"])
    trace.end_turn(selected="new")
    ledger = build(trace.rows)
    candidate = ledger.proposals[0].candidate
    assert candidate.content == "new"
    assert candidate.capture_id == ledger.blocks[1].capture_ids[-1]
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    assert prefix.resolve("x").version.id.revision == 2


def test_write_attempt_alone_is_not_a_proposal(trace):
    start = trace.emit("python_start", code='answer["ready"] = False', phase="execution")
    trace.write(start, "ready", False)
    trace.result(start)
    trace.blocks_in_turn = 1
    trace.end_turn()
    ledger = build(trace.rows)
    assert len(ledger.blocks[0].write_ids) == 1
    assert ledger.proposals == ()


def test_plain_text_is_recorded_but_not_a_proposal(trace):
    selection = trace.end_turn(response="The answer is 4.")
    trace.finish("later")
    ledger = build(trace.rows)
    assert ledger.proposals == ()
    assert (NonProposalKind.PLAIN_TEXT, selection) in {
        (item.kind, item.event_id) for item in ledger.non_proposals
    }


def test_default_answer_recorded_separately(trace):
    trace.block("x = 1", x=1)
    trace.end_turn()
    path = trace.emit("finalization_path", path="_default_answer")
    trace.end_turn(selected="default", response="default")
    trace.finish("default")
    ledger = build(trace.rows)
    assert ledger.proposals == () and len(ledger.turns) == 1
    kinds = [(item.kind, item.event_id) for item in ledger.non_proposals]
    assert kinds[0] == (NonProposalKind.DEFAULT_ANSWER, path)
    assert [kind for kind, _ in kinds] == [NonProposalKind.DEFAULT_ANSWER, NonProposalKind.MISSING]


def test_candidate_in_a_turn_stopped_by_a_limit_is_not_a_proposal(trace):
    trace.block(SUBMIT, captures=["A"])
    trace.emit("node_failure", exception_type="TokenLimitExceededError")
    ledger = build(trace.rows)
    assert ledger.proposals == ()
    assert ledger.turns[0].selection_id is None
    assert NonProposalKind.UNSELECTED_CANDIDATE in {item.kind for item in ledger.non_proposals}


def test_unmatched_capture_gives_no_prefix(trace):
    trace.block(SUBMIT, captures=["A"])
    trace.rows[-1]["event"]["final_answer"] = "other"
    trace.end_turn(selected="other")
    ledger = build(trace.rows)
    assert GapCode.CAPTURE_UNMATCHED in gap_codes(ledger)
    assert proposal_prefix(ledger, ledger.proposals[0]) is None


def test_missing_answer_field_leaves_the_candidate_uncertain(trace):
    trace.block("x = 1", x=1)
    del trace.rows[-1]["event"]["final_answer"]
    trace.block(SUBMIT, captures=["B"])
    trace.end_turn(selected="B")
    ledger = build(trace.rows)
    assert ledger.proposals == ()
    assert GapCode.CANDIDATE_UNCERTAIN in gap_codes(ledger)


# Versions


def test_reassignment_creates_a_new_version(trace):
    first = trace.block("x = 1", x=1)
    second = trace.block("x = 2")
    ledger = build(trace.rows)
    ids = [version.id for version in versions(ledger, "x")]
    assert [(i.event, i.revision) for i in ids] == [(first, 1), (second, 2)]
    assert (ids[0].run, ids[0].turn, ids[0].block) == ("made-up", 1, 0)
    assert ledger.resolve("x").version.id == ids[1]
    assert ledger.resolve("x").status is VersionStatus.NO_RECORDED_CHANGE


def test_equal_value_is_not_the_same_version(trace):
    trace.block("x = [1]\ny = [1]", x=[1], y=[1])
    trace.block("x = [1]")
    ledger = build(trace.rows)
    before, after = versions(ledger, "x")
    assert before.id != after.id
    assert versions(ledger, "y")[0].id not in (before.id, after.id)


def test_all_supported_targets(trace):
    code = (
        "a = 1\nb, (c, *d) = v\ne += 1\nfor f, g in rows:\n    pass\nh: int = 2\ni = j = 3\nk: int"
    )
    scope = read_block(code, "b", Catalogue(POLICY), {})
    kinds = {site.name: site.kind for site in scope.sites}
    assert kinds == {
        "a": SiteKind.ASSIGN,
        **dict.fromkeys("bcd", SiteKind.UNPACK),
        "e": SiteKind.AUGMENTED,
        **dict.fromkeys("fg", SiteKind.FOR_TARGET),
        **dict.fromkeys("hij", SiteKind.ASSIGN),
    }


def test_loop_target_needs_evidence_that_the_loop_ran(trace):
    trace.block("for seen in rows:\n    pass\nfor unseen in empty:\n    pass", seen=1)
    ledger = build(trace.rows)
    assert len(versions(ledger, "seen")) == 1
    assert versions(ledger, "unseen") == []
    assert [change.binding for change in ledger.changes] == ["unseen"]


def test_conditional_reassignment_is_indeterminate(trace):
    trace.block("x = 1", x=1)
    trace.block("if flag:\n    x = 2")
    resolution = build(trace.rows).resolve("x")
    assert resolution.status is VersionStatus.INDETERMINATE
    assert reasons(resolution) == {ChangeReason.EXECUTION_UNKNOWN}


@pytest.mark.parametrize(
    "code",
    [
        "x[0] = 2",
        "x.extend([2])",
        "x.sort()",
        "x.size = 2",
        "x[0] += 2",
        "del x[0]",
        "x[0].add(2)",
        "last = x.pop()",
        "if flag:\n    x.append(2)",
    ],
)
def test_unsupported_in_place_change_is_unresolved_not_a_new_revision(trace, code):
    trace.block("x = [1]", x=[1])
    trace.block(code)
    ledger = build(trace.rows)
    assert [version.id.revision for version in versions(ledger, "x")] == [1]
    resolution = ledger.resolve("x")
    assert resolution.version.id.revision == 1
    assert resolution.status is VersionStatus.INDETERMINATE
    assert ChangeReason.MUTATED_UNRESOLVED in resolution.reasons


def test_reassignment_after_a_change_starts_clean(trace):
    trace.block("x = []\nx.append(1)\nx = []", x=[])
    resolution = build(trace.rows).resolve("x")
    assert resolution.version.id.revision == 3  # the append is revision 2
    assert resolution.status is VersionStatus.NO_RECORDED_CHANGE


def test_proven_alias_follows_a_supported_change(trace):
    trace.block("x = [1]\ny = x\nz = 5", x=[1], y=[1], z=5)
    trace.block("x.append(2)", x=[1, 2], y=[1, 2])
    ledger = build(trace.rows)
    x, y = ledger.resolve("x"), ledger.resolve("y")
    assert y.status is VersionStatus.NO_RECORDED_CHANGE
    assert y.version.id.revision == 2 and y.version.object_id == x.version.object_id
    assert ledger.resolve("z").status is VersionStatus.NO_RECORDED_CHANGE


def test_proven_alias_of_an_unsupported_change_is_indeterminate(trace):
    trace.block("x = [1]\ny = x\nz = 5", x=[1], y=[1], z=5)
    trace.block("x += [2]", x=[1, 2], y=[1, 2])
    ledger = build(trace.rows)
    assert reasons(ledger.resolve("y")) == {ChangeReason.POSSIBLE_ALIAS}
    assert ledger.resolve("z").status is VersionStatus.NO_RECORDED_CHANGE


@pytest.mark.parametrize("change", ["x.append(2)", "x += [2]"])
@pytest.mark.parametrize(
    ("link", "extra"),
    [
        ("y = x or other", set()),
        ("box = [x]\ny = box[0]", set()),
        ("box = {'k': x}\ny = box.get('k', [])", set()),
        ("def same(v):\n    return v\ny = same(x)", {ChangeReason.UNSUPPORTED_OPERATION}),
    ],
    ids=["either-of-two", "list-item", "dict-item", "function-return"],
)
def test_unknown_alias_is_indeterminate(trace, link, extra, change):
    trace.block(f"x = [1]\n{link}\nz = 5", x=[1], y=[1], z=5)
    trace.block(change)
    ledger = build(trace.rows)
    assert reasons(ledger.resolve("y")) == {ChangeReason.POSSIBLE_ALIAS} | extra
    assert ledger.resolve("z").status is VersionStatus.NO_RECORDED_CHANGE


def test_unsupported_binding_is_indeterminate(trace):
    trace.block("x = 1", x=1)
    trace.block("def x():\n    pass")
    resolution = build(trace.rows).resolve("x")
    assert reasons(resolution) == {ChangeReason.UNSUPPORTED_BINDING}


def test_names_the_repl_does_not_keep(trace):
    """local_repl.py drops underscore names and restores `context` after each block."""
    start = trace.block("_t = 1\ncontext = 2")
    ledger = build(trace.rows)
    for name in ("_t", "context"):
        assert reasons(ledger.resolve(name)) == {ChangeReason.NO_ROOT_PRODUCER}
        assert ledger.resolve(name, inside=start).version.id.revision == 1


def test_unparsed_code_makes_every_name_uncertain(trace):
    trace.block("x = 1", x=1)
    trace.block("x = = 2")
    ledger = build(trace.rows)
    assert GapCode.CODE_UNAVAILABLE in gap_codes(ledger)
    assert ChangeReason.CODE_UNAVAILABLE in ledger.resolve("x").reasons


def test_failed_syntax_error_changes_nothing(trace):
    trace.block("x = 1", x=1)
    trace.block("x = = 2", stderr="\nSyntaxError: invalid syntax")
    assert build(trace.rows).resolve("x").status is VersionStatus.NO_RECORDED_CHANGE


# Unobserved values


def test_unobserved_values_stay_unobserved(trace):
    marker = {"unobserved": "non-builtin value"}
    trace.block("groups = make()", groups=marker)
    ledger = build(trace.rows)
    assert ledger.event(ledger.blocks[0].result_id).raw["locals"]["groups"] == marker


# Frozen prefix


def test_prefix_ends_at_the_effective_capture(trace):
    trace.block("text = 'A'\nother = 1", text="A", other=1)
    code = f"text = 'A'\n{SUBMIT}text = 'later'\nother.append(2)"
    ledger, prefix = submitted(trace, code)
    assert prefix.ledger.events[-1].id == prefix.capture_id
    assert "python_result" not in {
        event.kind for event in prefix.ledger.events if event.action == prefix.block_id
    }
    assert prefix.resolve("text").version.id.revision == 2
    assert prefix.resolve("other").status is VersionStatus.NO_RECORDED_CHANGE
    assert ledger.resolve("text").version.id.revision == 3
    assert prefix.ledger.gaps == ()


def test_future_events_cannot_change_a_saved_prefix(trace):
    trace.block("text = 'A'", text="A")
    ledger, prefix = submitted(trace)
    saved = repr(prefix)

    changed = copy.deepcopy(trace.rows)
    cutoff = next(i for i, r in enumerate(changed) if r["event"]["event_id"] == prefix.capture_id)
    for row in changed[cutoff + 1 :]:
        if row["event"]["kind"] == "python_result":
            row["event"].update(stdout="changed", stderr=FAILURE, locals={"text": "changed"})
    later = MadeUpTrace()
    later.rows, later.turn, later.locals = changed, 2, {"text": "changed"}
    later.block("text = 'B'\ntext.append(1)")
    later.end_turn()
    extended = build(changed)
    assert proposal_prefix(extended, extended.proposals[0]) == prefix
    assert repr(prefix) == saved
    with pytest.raises(dataclasses.FrozenInstanceError):
        prefix.capture_id = "other"


def test_version_ids_agree_before_and_after_the_cutoff(trace):
    """A loop target is proven only by later evidence, but later numbers must not shift."""
    code = f"for n in rows:\n    pass\nn = 5\ntext = 'A'\n{SUBMIT}"
    trace.block(code, captures=["A"], n=5, text="A")
    trace.end_turn(selected="A")
    ledger = build(trace.rows)
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    assert prefix.resolve("n").version.id == ledger.resolve("n").version.id
    assert prefix.resolve("n").version.id.revision == 2


def test_failed_block_still_yields_versions_used_before_its_capture(trace):
    trace.block(f"text = 'A'\n{SUBMIT}text = 'B'\nfail()", captures=["A"], stderr=FAILURE)
    trace.end_turn(selected="A")
    ledger = build(trace.rows)
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    assert ledger.blocks[0].status is BlockStatus.FAILED
    assert prefix.resolve("text").version.id.revision == 1
    assert reasons(ledger.resolve("text")) == {ChangeReason.NO_ROOT_PRODUCER}


@pytest.mark.parametrize(
    "code",
    [
        'def submit():\n    answer["ready"] = True\nsubmit()\ntext = 2',
        'a = answer\na["ready"] = True\ntext = 2',
        'for i in range(2):\n    answer["ready"] = True\ntext = 2',
        'if a:\n    answer["ready"] = True\nif b:\n    answer["ready"] = True\ntext = 2',
    ],
    ids=["function", "alias", "loop", "two-branches"],
)
def test_unclear_capture_position_is_indeterminate(trace, code):
    trace.block("text = 1", text=1)
    _, prefix = submitted(trace, code)
    assert GapCode.CAPTURE_POSITION_UNKNOWN in gap_codes(prefix.ledger)
    assert prefix.resolve("text").status is VersionStatus.INDETERMINATE


def test_replacement_dictionary_capture_covers_the_whole_block(trace):
    code = 'answer = {"content": "A", "ready": True}\ntext = 2'
    start = trace.emit("python_start", code=code, phase="execution")
    trace.capture(start, "A", capture_path="scaffold_restoration")
    trace.result(start, final_answer="A", text=2)
    trace.blocks_in_turn = 1
    trace.end_turn(selected="A")
    ledger = build(trace.rows)
    prefix = proposal_prefix(ledger, ledger.proposals[0])
    assert prefix.resolve("text").version.id.revision == 1


# Recorded traces


@pytest.mark.parametrize("run", ["R02-A2", "R06-A2", "R12"])
def test_recorded_trace_builds(run):
    """Structure only. Booleans keep trace content out of any failure message."""
    ledger = build(TraceReader().read_trace(run))
    built = ledger.root is not None and len(ledger.turns) > 0
    assert built, "ledger did not build"
    prefixes = [proposal_prefix(ledger, proposal) for proposal in ledger.proposals]
    assert all(prefix is not None for prefix in prefixes), "a capture was not matched"
