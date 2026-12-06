"""Deterministic tests through the official runtime. No model providers are used."""

import inspect
import json

import pytest

from experiments.rootcheck_minipoc.scripted import Script, block, execute, finish
from experiments.rootcheck_minipoc.tasks import (
    deterministic_manifest,
    make_task,
    reconcile,
)
from experiments.rootcheck_minipoc.tasks import (
    injected_outcome as corrupt,
)
from rlm import RLM
from rlm.rootcheck import OutcomeContract, RootCheck

PLAIN = "raw = llm_query('Extract current/latest records.\\nContext:\\n' + context, outcome='manifest')\nprint(raw)"


@pytest.mark.parametrize(
    "fault,obligation",
    [
        ("valid", None),
        ("missing", "coverage"),
        ("duplicate", "uniqueness"),
        ("altered", "field_fidelity"),
        ("archive", "source_scope"),
        ("superseded", "source_scope"),
        ("non_delivery", "structure"),
    ],
)
def test_plain_outcome_and_delivery(fault, obligation):
    task = make_task()
    checker = RootCheck([task.contract()])
    raw = corrupt(task, fault)
    _, requests, _ = execute(task, Script([block(PLAIN), block(finish())], [raw]), checker)
    record = checker.snapshot()["actions"][0]
    assert record["source_bound"]
    assert json.loads(record["result_json"]) == raw
    assert record["execution_status"] == "returned"
    assert record["verdict"] == ("supported" if obligation is None else "mismatch")
    if obligation:
        assert any(
            c["obligation"] == obligation and c["verdict"] == "mismatch" for c in record["checks"]
        )
    assert record["feedback_status"] == "delivered_to_client"
    assert record["feedback"] in requests[-1]["prompt"][-1]["content"]


def test_scripted_repair_preserves_failure_and_revalidates():
    task = make_task()
    checker = RootCheck([task.contract()])
    replacement = "fixed = llm_query('Extract current/latest.\\nContext:\\n' + context, outcome='manifest', replaces='run-1/action-1')\nprint(fixed)"
    script = Script(
        [block(PLAIN), block(replacement), block(finish())],
        [corrupt(task, "altered"), corrupt(task, "valid")],
    )
    execute(task, script, checker)
    before, after = checker.snapshot()["actions"]
    assert before["verdict"] == "mismatch" and after["verdict"] == "supported"
    assert before["replaced_by"] == [after["id"]] and after["replacement_of"] == before["id"]
    assert after["same_support_binding"]
    assert before["result_hash"] != after["result_hash"]
    assert before["feedback_status"] == after["feedback_status"] == "delivered_to_client"


def test_baseline_recovery_and_disabled_equivalence():
    task = make_task()
    programs = [
        block(
            PLAIN
            + "\nimport json\ntry:\n    parsed = json.loads(raw)\nexcept ValueError:\n    print('BASELINE_PARSE_FAILURE')"
        ),
        block(
            "raw = llm_query('Repair extraction.\\nContext:\\n' + context, outcome='manifest')\nprint(raw)"
        ),
        block(finish()),
    ]
    outputs = [corrupt(task, "non_delivery"), corrupt(task, "valid")]
    baseline = execute(task, Script(programs, outputs))
    disabled = RootCheck([task.contract()], enabled=False)
    control = execute(task, Script(programs, outputs), disabled)
    assert baseline[0].response == control[0].response
    assert baseline[1] == control[1]
    for a, b in zip(baseline[2]["iterations"], control[2]["iterations"], strict=True):
        assert a["response"] == b["response"]
        assert [(c["result"]["stdout"], c["result"]["stderr"]) for c in a["code_blocks"]] == [
            (c["result"]["stdout"], c["result"]["stderr"]) for c in b["code_blocks"]
        ]
    assert disabled.snapshot() == {"nodes": [], "actions": []}
    enabled = RootCheck([task.contract()])
    active = execute(task, Script(programs, outputs), enabled)
    assert active[0].response == baseline[0].response
    assert "BASELINE_PARSE_FAILURE" in str(active[2])


def test_genuine_iterative_child_with_local_feedback():
    task = make_task()
    checker = RootCheck([task.contract()])
    child_first = block(
        "print('CHILD_INSPECTION', len(context))\ndeclare_outcome('manifest', 'candidate', inputs=context)\ncandidate = "
        + repr(corrupt(task, "altered"))
    )
    child_second = block(
        "declare_outcome('manifest', 'corrected', inputs=context, replaces='run-1/action-2')\ncorrected = "
        + repr(corrupt(task, "valid"))
        + "\n"
        + finish("corrected")
    )
    root = block(
        "raw = rlm_query('CHILD_TASK extract current/latest records', context, outcome='manifest')\nprint(raw)"
    )
    _, requests, _ = execute(
        task, Script([root, block(finish())], [], [child_first, child_second]), checker
    )
    ledger = checker.snapshot()
    parent, bad, fixed = ledger["actions"]
    assert parent["route"] == "genuine_child" and parent["verdict"] == "supported"
    assert len(parent["child_nodes"]) == 1
    child = next(n for n in ledger["nodes"] if n["id"] == parent["child_nodes"][0])
    assert child["parent_action"] == parent["id"]
    assert bad["node"] == fixed["node"] == child["id"]
    assert bad["verdict"] == "mismatch" and fixed["verdict"] == "supported"
    child_requests = [r for r in requests if r["role"] == "child"]
    assert len(child_requests) == 2
    assert "CHILD_INSPECTION" in str(child_requests[1]["prompt"])
    assert any(bad["feedback"] in m["content"] for m in child_requests[1]["prompt"])
    assert bad["feedback_status"] == "delivered_to_client"
    assert fixed["feedback_status"] == "not_delivered_loop_closed"
    assert parent["feedback_status"] == "delivered_to_client"


def test_depth_fallback_is_not_a_child():
    task = make_task()
    checker = RootCheck([task.contract()])
    root = block("raw = rlm_query('extract', context, outcome='manifest')\nprint(raw)")
    execute(task, Script([root, block(finish())], [corrupt(task, "valid")]), checker, max_depth=1)
    ledger = checker.snapshot()
    assert len(ledger["nodes"]) == 1
    assert ledger["actions"][0]["route"] == "depth_limit_plain"
    assert ledger["actions"][0]["child_nodes"] == []


def test_direct_python_consistency_and_same_block_final():
    task = make_task()
    checker = RootCheck([task.contract(total=True)])
    payload = deterministic_manifest(task)
    payload["total"] = sum(r["value"] for r in payload["records"].values()) + 1
    code = (
        "declare_outcome('manifest_total', 'aggregate', inputs=context)\naggregate = "
        + repr(payload)
        + "\n"
        + finish("'already finalized'")
    )
    result, _, _ = execute(task, Script([block(code)], []), checker)
    action = checker.snapshot()["actions"][0]
    assert action["route"] == "python" and action["verdict"] == "mismatch"
    assert any(
        c["obligation"] == "consistency" and c["verdict"] == "mismatch" for c in action["checks"]
    )
    assert result.response == "already finalized"  # No H5 gate or forced extra iteration.
    assert action["feedback_status"] == "not_delivered_loop_closed"


def test_invalid_result_reuse_is_observed_not_prevented():
    task = make_task()
    checker = RootCheck([task.contract()])
    first = (
        PLAIN
        + "\nimport json\nbad = json.loads(raw)\nprint('CONSUMED', sum(r['value'] for r in bad['records'].values()))"
    )
    reuse = "declare_outcome('manifest', 'reused', inputs=context)\nreused = raw\nprint('REUSED_OLD_RESULT')"
    _, requests, trajectory = execute(
        task,
        Script([block(first), block(reuse), block(finish())], [corrupt(task, "altered")]),
        checker,
    )
    actions = checker.snapshot()["actions"]
    assert [a["verdict"] for a in actions] == ["mismatch", "mismatch"]
    assert actions[0]["result_hash"] == actions[1]["result_hash"]
    assert "CONSUMED" in str(trajectory) and "REUSED_OLD_RESULT" in str(trajectory)
    assert any(actions[0]["feedback"] in m["content"] for m in requests[2]["prompt"])


def test_error_text_and_python_execution_error_stay_distinct():
    task = make_task()
    checker = RootCheck([task.contract()])
    code = "declare_outcome('manifest', 'never_written', inputs=context)\nraise ValueError('SCRIPTED_EXECUTION_ERROR')"
    _, _, trajectory = execute(
        task,
        Script(
            [block(PLAIN), block(code), block(finish())], [RuntimeError("SCRIPTED_PROVIDER_ERROR")]
        ),
        checker,
    )
    helper, direct = checker.snapshot()["actions"]
    assert helper["execution_status"] == "error_text"
    assert direct["execution_status"] == "python_error" and direct["verdict"] == "unresolved"
    assert "SCRIPTED_EXECUTION_ERROR" in str(trajectory)


@pytest.mark.parametrize(
    "size,format,fault",
    [(24, "jsonl", "valid"), (32, "tsv", "altered"), (48, "mixed", "superseded")],
)
def test_fresh_larger_formats_and_parser_comparison(size, format, fault):
    task = make_task(size, seed=83, format=format)
    checker = RootCheck([task.contract()])
    reference = deterministic_manifest(task)
    solution = reconcile(reference)
    raw = corrupt(task, fault)
    if fault == "altered":
        damaged = json.loads(raw)
        damaged["records"]["request/" + solution["selected"][0]]["value"] += 10000
        raw = json.dumps(damaged)
    code = (
        PLAIN
        + "\nimport json\n"
        + inspect.getsource(reconcile)
        + "\nmanifest = json.loads(raw)\nsolution = reconcile(manifest)\nprint('DEPENDENT_RESULT', solution)"
    )
    result, _, _ = execute(
        task, Script([block(code), block(finish("json.dumps(solution)"))], [raw]), checker
    )
    assert json.loads(result.response) == reconcile(json.loads(raw))
    assert len(reference["records"]) == size * 4
    assert len(solution["selected"]) == 3 and solution["total"] > 0
    if fault == "valid":
        assert json.loads(result.response) == solution
    if fault == "altered":
        assert json.loads(result.response) != solution  # Detection did not prevent propagation.
    assert checker.snapshot()["actions"][0]["verdict"] == (
        "supported" if fault == "valid" else "mismatch"
    )


def test_ambiguous_latest_sources_remain_unresolved():
    task = make_task(24, seed=83, format="mixed", ambiguous=True)
    with pytest.raises(ValueError, match="Ambiguous"):
        deterministic_manifest(task)
    # Controlled candidate from the unambiguous source; no expected verdict enters checker inputs.
    raw = json.dumps(deterministic_manifest(make_task(24, seed=83, format="mixed")))
    checker = RootCheck([task.contract()])
    execute(task, Script([block(PLAIN), block(finish())], [raw]), checker)
    record = checker.snapshot()["actions"][0]
    assert record["verdict"] == "unresolved"
    assert {"source_scope", "field_fidelity"} <= set(record["unresolved"])


def test_wrong_input_binding_and_unsupported_semantics():
    task = make_task()
    checker = RootCheck([task.contract(semantic=True)])
    execute(
        task,
        Script(
            [
                block(
                    "raw = llm_query('Different source not supplied', outcome='manifest')\nprint(raw)"
                ),
                block(finish()),
            ],
            [corrupt(task, "valid")],
        ),
        checker,
    )
    record = checker.snapshot()["actions"][0]
    assert not record["source_bound"] and record["verdict"] == "unresolved"
    assert {"source_binding", "semantic_accuracy", "field_fidelity"} <= set(record["unresolved"])


@pytest.mark.parametrize("raw", ["not JSON", '{"records": []}'])
def test_unavailable_result_retains_all_declared_obligations(raw):
    task = make_task()
    checker = RootCheck([task.contract(total=True, semantic=True)])
    call = PLAIN.replace("outcome='manifest'", "outcome='manifest_total'")
    execute(task, Script([block(call), block(finish())], [raw]), checker)
    record = checker.snapshot()["actions"][0]
    assert record["verdict"] == "mismatch"
    assert {"consistency", "semantic_accuracy", "field_fidelity"} <= set(record["unresolved"])


def test_snapshot_mutation_does_not_change_retained_evidence():
    task = make_task()
    checker = RootCheck([task.contract()])
    execute(task, Script([block(PLAIN), block(finish())], [corrupt(task, "valid")]), checker)
    original = checker.snapshot()
    edited = checker.snapshot()
    edited["actions"][0]["verdict"] = "mismatch"
    assert checker.snapshot() == original


def test_child_return_mismatch_and_parent_revalidation():
    task = make_task()
    checker = RootCheck([task.contract()])
    first = block(
        "raw = rlm_query('CHILD_TASK extraction', context, outcome='manifest')\nprint(raw)"
    )
    retry = block(
        "fixed = rlm_query('CHILD_TASK extraction', context, outcome='manifest', replaces='run-1/action-1')\nprint(fixed)"
    )
    child = [
        block("print('CHILD_INSPECT', len(context))"),
        block(finish(repr(corrupt(task, "altered")))),
        block("print('CHILD_INSPECT', len(context))"),
        block(finish(repr(corrupt(task, "valid")))),
    ]
    _, requests, _ = execute(task, Script([first, retry, block(finish())], [], child), checker)
    bad, fixed = checker.snapshot()["actions"]
    assert bad["route"] == fixed["route"] == "genuine_child"
    assert bad["verdict"] == "mismatch" and fixed["verdict"] == "supported"
    assert len(checker.snapshot()["nodes"]) == 3
    roots = [r for r in requests if r["role"] == "root"]
    assert any(bad["feedback"] in m["content"] for m in roots[1]["prompt"])
    assert bad["replaced_by"] == [fixed["id"]]


def test_child_provider_failure_is_retained_as_error_text():
    task = make_task()
    checker = RootCheck([task.contract()])
    first = block(
        "raw = rlm_query('CHILD_TASK extraction', context, outcome='manifest')\nprint('CONSUMED_ERROR', raw)"
    )
    execute(
        task,
        Script([first, block(finish())], [], [RuntimeError("CHILD_PROVIDER_FAILURE")]),
        checker,
    )
    action = checker.snapshot()["actions"][0]
    assert action["route"] == "genuine_child" and action["execution_status"] == "error_text"
    assert "CHILD_PROVIDER_FAILURE" in json.loads(action["result_json"])
    assert action["verdict"] == "mismatch"


def test_prior_support_does_not_validate_another_source_version():
    task = make_task()
    rows = task.source_records()
    changed = next(r for r in rows if r["key"] == "request/SH-002" and r["scope"] == "current")
    rows.append(
        {
            **changed,
            "revision": 2,
            "source_id": "amended-request-v2",
            "value": changed["value"] + 50,
        }
    )
    new_document = "\n".join(json.dumps(r) for r in rows)
    amended = OutcomeContract.extraction(
        "amended",
        requirement="Use the amended current/latest source.",
        subgoal="Extract the amended manifest.",
        source_payload=new_document,
        source_records=rows,
        value_field="value",
    )
    checker = RootCheck([task.contract(), amended])
    reuse = (
        "declare_outcome('amended', 'stale', inputs="
        + repr(new_document)
        + ", replaces='run-1/action-1')\nstale = raw\nprint('OLD_RESULT_REVALIDATED')"
    )
    execute(
        task,
        Script([block(PLAIN), block(reuse), block(finish())], [corrupt(task, "valid")]),
        checker,
    )
    prior, current = checker.snapshot()["actions"]
    assert prior["verdict"] == "supported" and current["verdict"] == "mismatch"
    assert prior["source_hash"] != current["source_hash"] and not current["same_support_binding"]
    assert prior["result_hash"] == current["result_hash"]


def test_feedback_survives_stdout_truncation_and_default_completion():
    task = make_task()
    checker = RootCheck([task.contract()])
    # With one allowed iteration, the next call is the official default-answer path.
    execute(
        task,
        Script(
            [block(PLAIN + "\nprint('x' * 25000)"), "default completion"],
            [corrupt(task, "altered")],
        ),
        checker,
        max_iterations=1,
    )
    action = checker.snapshot()["actions"][0]
    assert action["feedback_status"] == "delivered_to_client"
    assert "default completion" != action["result_json"]


def test_failed_feedback_dispatch_is_not_marked_delivered():
    task = make_task()
    checker = RootCheck([task.contract()])
    with pytest.raises(RuntimeError, match="MODEL_CLIENT_FAILURE"):
        execute(
            task,
            Script(
                [block(PLAIN), RuntimeError("MODEL_CLIENT_FAILURE")], [corrupt(task, "altered")]
            ),
            checker,
        )
    action = checker.snapshot()["actions"][0]
    assert action["feedback_status"] == "not_delivered_loop_closed"
    assert action["delivery_attempts"][0]["status"] == "dispatch_failed"


def test_declared_result_must_be_new_and_uncaptured_values_are_unresolved():
    task = make_task()
    checker = RootCheck([task.contract()])
    code = "declare_outcome('manifest', 'missing', inputs=context)\nprint('no assignment')"
    execute(task, Script([block(code), block(finish())], []), checker)
    record = checker.snapshot()["actions"][0]
    assert record["execution_status"] == "missing_result" and record["verdict"] == "unresolved"


def test_unsupported_runtime_mode_fails_before_client_creation():
    with pytest.raises(ValueError, match="RootCheck mini-POC requires"):
        RLM(rootcheck=RootCheck([]), environment="docker")
