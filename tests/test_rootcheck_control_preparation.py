"""Offline authorization separation and exact protocol matching for A-control."""

import sys
from unittest.mock import patch

import pytest

if sys.platform != "win32":
    pytest.skip("The reused broker requires Windows", allow_module_level=True)

from experiments.rootcheck_minipoc import live_protocol as protocol  # noqa: E402
from experiments.rootcheck_minipoc import prepare_control as control  # noqa: E402
from experiments.rootcheck_minipoc import run_live as live  # noqa: E402
from experiments.rootcheck_minipoc.tasks import make_task  # noqa: E402
from rlm.rootcheck import RootCheck  # noqa: E402


def reference():
    task = make_task(12, seed=211, format="jsonl")
    contract = task.contract()
    original = {
        "task": {
            "source": task.document,
            "contract": {"name": contract.name, "specification": contract.specification},
        },
        "runtime_hashes": live.runtime_hashes(),
        "preparation_hashes": live.source_hashes(),
        "base_commit": protocol.PRESERVED_COMMIT,
        "limits": {"trajectories": 1, "usd_total": "1"},
    }
    messages = live.initial_messages(task, RootCheck([task.contract()]), "A")
    return {
        "configuration": {"plan": original, "plan_sha256": "reviewed-a"},
        "run_id": "completed-a",
        "broker_run_id": "broker-reference",
        "broker_record": {"provider_records": [{"body": {"messages": messages}}]},
    }


def test_control_copies_exact_initial_messages_and_disables_checks():
    trace = reference()
    with patch.object(control, "git", return_value=protocol.PRESERVED_COMMIT):
        plan = control.build_control_plan(trace, {"original": "unchanged"})
    assert (
        plan["scenarios"]["A-control"]["initial_messages"]
        == trace["broker_record"]["provider_records"][0]["body"]["messages"]
    )
    assert plan["rootcheck_enabled"] is False
    assert plan["authorized_scenarios"] == ["A-control"]
    assert plan["preserved_evidence"] == {"original": "unchanged"}
    live.require_scenario_authorized(plan, "A-control")
    for scenario in ("A", "B", "C"):
        with pytest.raises(ValueError, match="A-control only"):
            live.require_scenario_authorized(plan, scenario)


@pytest.mark.parametrize("change", ["source", "messages", "runtime", "worker"])
def test_control_refuses_reference_drift(change):
    trace = reference()
    original = trace["configuration"]["plan"]
    if change == "source":
        original["task"]["source"] += "changed"
    elif change == "messages":
        trace["broker_record"]["provider_records"][0]["body"]["messages"][-1]["content"] = (
            "force a child"
        )
    elif change == "runtime":
        original["runtime_hashes"] = {}
    else:
        original["preparation_hashes"]["experiments/rootcheck_minipoc/live_worker.py"] = "changed"
    with pytest.raises(ValueError):
        control.build_control_plan(trace, {})


def test_control_plan_and_state_are_separate_from_a():
    a_plan, a_ready, a_state = live.authorization_paths("A")
    c_plan, c_ready, c_state = live.authorization_paths("A-control")
    assert {a_plan, a_ready, a_state}.isdisjoint({c_plan, c_ready, c_state})
    assert a_state == live.STATE
    assert all(p.parent == live.CONTROL for p in (c_plan, c_ready, c_state))


def test_control_without_completed_a_reference_is_refused():
    with pytest.raises(ValueError, match="completed-A"):
        live.require_scenario_authorized({"authorized_scenarios": ["A-control"]}, "A-control")
