"""Focused live-readiness checks: no HTTP or new task campaign."""

import json
import sys
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch

import pytest

from experiments.official_baseline_h2_h5_h6.runners.budget import AdmissionDenied, Ledger
from experiments.rootcheck_minipoc import live_protocol as protocol
from experiments.rootcheck_minipoc.live_worker import delegation_routing
from experiments.rootcheck_minipoc.scripted import Script, ScriptedLM, block, execute, finish
from experiments.rootcheck_minipoc.tasks import injected_outcome, make_task
from rlm import RLM
from rlm.core import rlm as core
from rlm.environments.local_repl import LocalREPL
from rlm.rootcheck import RootCheck

if sys.platform != "win32":
    pytest.skip(
        "Live deployment uses the existing Windows AppContainer runner", allow_module_level=True
    )

from experiments.rootcheck_minipoc.run_live import initial_messages, provider_body, routed_body  # noqa: E402


def test_complete_task_schema_and_matched_control_prompts():
    task = make_task()
    checker = RootCheck([task.contract()])
    messages = initial_messages(task, checker, "A")
    assert messages == initial_messages(task, checker, "A-control")
    text = " ".join(m["content"] for m in messages)
    for required in (
        "stock >= request",
        "quality == 1",
        "hold == 0",
        "descending",
        "ascending",
        "result_structure",
        "source_id",
        "int",
        "WHOLE",
        "replaces",
        "advisory",
    ):
        assert required in text
    assert task.document not in text
    assert "prefer batched" not in text and "orchestrator, not a solver" not in text


@pytest.mark.parametrize("value", [{1, 2}, float("nan")])
def test_unsupported_python_outcome_does_not_interrupt_advisory_execution(value):
    task = make_task()
    checker = RootCheck([task.contract()])
    with checker.node(0, task.document, "task"):
        action = checker.begin("manifest", "python", {"context": task.document})
        checker.complete(action, value)
    record = checker.snapshot()["actions"][0]
    assert record["verdict"] == "unresolved" and record["result_capture"] == "unsupported"
    assert record["result_hash_kind"] == "capture_descriptor_only"


def test_bad_contract_and_replacement_fail_before_dispatch_with_coverage_records():
    task = make_task()
    checker = RootCheck([task.contract()])
    program = (
        "try:\n    llm_query('x', outcome='missing')\nexcept ValueError as e:\n    print(e)\n"
        "try:\n    llm_query('x', outcome='manifest', replaces='unknown')\nexcept ValueError as e:\n    print(e)"
    )
    _, requests, trajectory = execute(task, Script([block(program), block(finish())], []), checker)
    assert all(r["role"] == "root" for r in requests)
    assert "available identifiers" in str(trajectory)
    assert {"unknown_contract", "invalid_replacement_reference"} <= {
        r["kind"] for r in checker.snapshot()["coverage"]
    }


def test_partial_source_is_not_a_source_grounded_mismatch():
    task = make_task()
    checker = RootCheck([task.contract()])
    raw = json.loads(injected_outcome(task, "valid"))
    raw["records"].pop(next(iter(raw["records"])))
    with checker.node(0, task.document, "task"):
        action = checker.begin("manifest", "plain", {"prompt": task.document[:100]})
        checker.complete(action, json.dumps(raw))
    record = checker.snapshot()["actions"][0]
    assert record["verdict"] == "unresolved" and not record["source_bound"]
    assert "coverage" in record["unresolved"]


def test_feedback_bound_queue_and_delivery_acknowledgement():
    task = make_task()
    checker = RootCheck([task.contract()], feedback_limit=1000)
    with checker.node(0, task.document, "task"):
        for _ in range(3):
            action = checker.begin("manifest", "python", {"context": task.document})
            checker.complete(action, injected_outcome(task, "missing"))
        for _ in range(3):
            with checker.feedback([]) as messages:
                assert len(messages[-1]["content"]) <= 1000
                assert "replaces=" in messages[-1]["content"]
    actions = checker.snapshot()["actions"]
    assert all(a["feedback_status"] == "delivered_to_client" for a in actions)
    assert all(a["delivery_attempts"][0]["client_response_received"] for a in actions)


@pytest.mark.parametrize("kind", ["tokens", "model", "time", "run_cost", "campaign_cost"])
def test_admission_denial_before_dispatch(kind):
    limits = replace(
        protocol.LIMITS,
        run_usd=Decimal("0") if kind == "run_cost" else Decimal("1"),
        campaign_usd=Decimal("0") if kind == "campaign_cost" else Decimal("4"),
    )
    clock = [0]
    ledger = Ledger(protocol.RATES, limits, clock=lambda: clock[0])
    ledger.start("test")
    if kind == "time":
        clock[0] = 601
    with pytest.raises(AdmissionDenied):
        ledger.admit(
            "test",
            "unpriced" if kind == "model" else protocol.ROOT_MODEL,
            48001 if kind == "tokens" else 48000,
            8192,
        )
    assert not ledger.tickets


@pytest.mark.parametrize("model", protocol.MODELS)
def test_provider_policy_and_uncertain_billing(model):
    body = provider_body(
        {
            "model": model,
            "prompt": "synthetic",
            "sampling_args": {"max_tokens": 8192, "reasoning_effort": "medium"},
            "node": None,
            "action": None,
            "slot": None,
        },
        8192,
    )
    assert routed_body(body)["provider"]["allow_fallbacks"] is False
    assert routed_body(body)["provider"]["max_price"] == {
        "prompt": float(protocol.RATES[model].input_per_million),
        "completion": float(protocol.RATES[model].output_per_million),
    }
    with pytest.raises(ValueError):
        routed_body({**body, "provider": {"allow_fallbacks": True}})
    ledger = Ledger(protocol.RATES, protocol.LIMITS)
    ledger.start("test")
    ticket = ledger.admit("test", model, 48000, 8192)
    ledger.reconcile(ticket, None, None)
    assert ledger.exposure() > 0
    with pytest.raises(AdmissionDenied):
        ledger.admit("test", model, 1, 1)


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("override", [None, protocol.DELEGATE_MODEL])
def test_actual_model_selection_all_paths(enabled, override):
    task = make_task()
    raw = injected_outcome(task, "valid")
    suffix = "" if override is None else ", model=" + repr(override)
    root = block(
        "plain = llm_query('plain'"
        + suffix
        + ")\nchild = rlm_query('CHILD_TASK', context"
        + suffix
        + ")\nprint(child)"
    )
    child_first = block(
        "print('CHILD_STATE', len(context))\na = llm_query('child plain'"
        + suffix
        + ")\nb = rlm_query('leaf', context"
        + suffix
        + ")\nprint(a, b)"
    )
    script = Script([root, block(finish())], [raw] * 3, [child_first, block(finish(repr(raw)))])
    checker = RootCheck([task.contract()], enabled=enabled)
    created = []

    def client(backend, kwargs):
        created.append(kwargs["model_name"])
        return ScriptedLM(kwargs["model_name"], script)

    decisions = []
    with (
        patch.object(core, "get_client", client),
        delegation_routing(protocol.DELEGATE_MODEL, lambda kind, **data: decisions.append(data)),
    ):
        with RLM(
            backend="openrouter",
            backend_kwargs={"model_name": protocol.ROOT_MODEL},
            other_backends=["openrouter"],
            other_backend_kwargs=[{"model_name": protocol.DELEGATE_MODEL}],
            rootcheck=checker,
            max_depth=2,
            max_iterations=4,
            max_concurrent_subcalls=1,
        ) as runtime:
            result = runtime.completion(task.document, root_prompt="root")
    assert result.response == "done"
    assert [r["model"] for r in script.requests] == [
        protocol.ROOT_MODEL,
        protocol.DELEGATE_MODEL,
        protocol.DELEGATE_MODEL,
        protocol.DELEGATE_MODEL,
        protocol.DELEGATE_MODEL,
        protocol.DELEGATE_MODEL,
        protocol.ROOT_MODEL,
    ]
    assert [r["model"] for r in script.requests if r["role"] == "child"] == [
        protocol.DELEGATE_MODEL
    ] * 2
    assert created.count(protocol.ROOT_MODEL) == 1
    assert {r["path"] for r in decisions} == {"plain", "genuine_child", "depth_limit_plain"}
    assert all(r["requested_override"] == override for r in decisions)


@pytest.mark.parametrize("enabled", [True, False])
def test_root_and_child_default_answers_keep_their_models(enabled):
    task = make_task()
    script = Script(
        [block("child = rlm_query('CHILD_TASK', context)\nprint(child)"), "root default"],
        [],
        [block("print('child inspection')"), "child default"],
    )
    with (
        patch.object(
            core, "get_client", lambda backend, kwargs: ScriptedLM(kwargs["model_name"], script)
        ),
        delegation_routing(protocol.DELEGATE_MODEL),
    ):
        with RLM(
            backend="openrouter",
            backend_kwargs={"model_name": protocol.ROOT_MODEL},
            other_backends=["openrouter"],
            other_backend_kwargs=[{"model_name": protocol.DELEGATE_MODEL}],
            rootcheck=RootCheck([task.contract()], enabled=enabled),
            max_depth=2,
            max_iterations=1,
            max_concurrent_subcalls=1,
        ) as runtime:
            result = runtime.completion(task.document, root_prompt="root")
    assert result.response == "root default"
    assert [r["model"] for r in script.requests if r["role"] == "root"] == [protocol.ROOT_MODEL] * 2
    assert [r["model"] for r in script.requests if r["role"] == "child"] == [
        protocol.DELEGATE_MODEL
    ] * 2


def test_expensive_delegation_overrides_are_refused_before_client_selection():
    with (
        patch.object(core, "get_client", side_effect=AssertionError("No dispatch permitted")),
        delegation_routing(protocol.DELEGATE_MODEL),
    ):
        runtime = RLM(
            backend="openrouter", backend_kwargs={"model_name": protocol.ROOT_MODEL}, max_depth=2
        )
        with pytest.raises(ValueError, match="GPT-5-mini delegation only"):
            runtime._subcall("child", "synthetic", model=protocol.ROOT_MODEL)
        with LocalREPL(context_payload="synthetic") as env:
            with pytest.raises(ValueError, match="GPT-5-mini delegation only"):
                env._llm_query("plain", model=protocol.ROOT_MODEL)


def test_mixed_model_upper_bound_and_independent_dollar_caps():
    assert protocol.reserved_upper_each() == Decimal("0.87422720")
    ledger = Ledger(protocol.RATES, protocol.LIMITS)
    for run in protocol.AUTHORIZED_SCENARIOS:
        ledger.start(run)
        for model in protocol.reservation_schedule():
            ledger.admit(run, model, 48000, 8192)
    assert ledger.exposure() == Decimal("0.87422720") < protocol.LIMITS.campaign_usd
    expensive = Ledger(protocol.RATES, protocol.LIMITS)
    expensive.start("unexpected")
    for _ in range(6):
        expensive.admit("unexpected", protocol.ROOT_MODEL, 48000, 8192)
    with pytest.raises(AdmissionDenied, match="run_budget"):
        expensive.admit("unexpected", protocol.ROOT_MODEL, 48000, 8192)
