"""Prepare one separately authorized A-control using a completed A as reference."""

import json
from decimal import Decimal

from experiments.official_baseline_h2_h5_h6.runners.offline_guard import install

install()

from experiments.h2_feasibility.common import REPO, digest, git  # noqa: E402
from experiments.official_baseline_h2_h5_h6.runners.budget import AdmissionDenied, Ledger  # noqa: E402
from experiments.official_baseline_h2_h5_h6.runners.windows_boundary import verify_stage  # noqa: E402
from experiments.rootcheck_minipoc import live_protocol as protocol  # noqa: E402
from experiments.rootcheck_minipoc import run_live as live  # noqa: E402
from experiments.rootcheck_minipoc.live_observe import RunObservation  # noqa: E402
from experiments.rootcheck_minipoc.tasks import make_task  # noqa: E402
from experiments.rootcheck_minipoc.verify_live import SentinelTransport, routing_evidence  # noqa: E402
from rlm.rootcheck import RootCheck  # noqa: E402

REFERENCE = live.LIVE / "results/A-20261207T150258568080Z-dcdcd45a"


def evidence_inventory():
    paths = [p for p in (live.LIVE / "results").rglob("*") if p.is_file()]
    paths += [live.LIVE / "plan.json", *sorted((live.LIVE / "runners").glob("*.py"))]
    return {p.relative_to(REPO).as_posix(): digest(p.read_bytes()) for p in sorted(paths)}


def evidence_unchanged(inventory):
    return all(
        digest((REPO / name).read_bytes()) == expected for name, expected in inventory.items()
    )


def write_new(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def build_control_plan(trace, preserved):
    """Copy the actual A configuration; reject drift rather than silently adapting it."""
    original = trace["configuration"]["plan"]
    task = make_task(12, seed=211, format="jsonl")
    checker = RootCheck([task.contract()], enabled=False)
    messages = live.initial_messages(task, checker, "A-control")
    first_request = trace["broker_record"]["provider_records"][0]["body"]
    if task.document != original["task"]["source"] or messages != first_request["messages"]:
        raise ValueError("Control dataset or initial messages differ from the actual A execution")
    if original["runtime_hashes"] != live.runtime_hashes():
        raise ValueError("RLM or RootCheck implementation changed since A")
    current = live.source_hashes()
    for name, expected in original["preparation_hashes"].items():
        if name != "experiments/rootcheck_minipoc/run_live.py" and current[name] != expected:
            raise ValueError("An execution component changed since A: " + name)
    if git("rev-parse", "HEAD") != original["base_commit"]:
        raise ValueError("Preserved baseline commit changed")
    if protocol.config("A-control", original["task"]["contract"])["enabled"]:
        raise ValueError("Control must disable RootCheck")
    return {
        **original,
        "authorized_scenarios": ["A-control"],
        "live_authorized": False,
        "live_requests": 0,
        "preparation_hashes": current,
        "preserved_evidence": preserved,
        "comparison_reference": {
            "run_id": trace["run_id"],
            "broker_run_id": trace["broker_run_id"],
            "plan_sha256": trace["configuration"]["plan_sha256"],
            "directory": REFERENCE.relative_to(REPO).as_posix(),
            "initial_request_sha256": digest(json.dumps(first_request, sort_keys=True).encode()),
        },
        "scenarios": {
            "A-control": {
                "query": protocol.query("A-control"),
                "initial_messages": messages,
                "input_bound": live.input_bound(protocol.ROOT_MODEL, messages),
                "condition": "independent strategy; protocol-matched validation-disabled comparison",
            }
        },
        "matrix": "One separately authorized manual A-control trajectory only; independent strategy; no automatic progression or repetition. A/B/C refused.",
        "rootcheck_enabled": False,
        "accounting_scope": "Separate one-trajectory $1 ceiling; no Scenario A ledger reset, modification or accounting reuse.",
        "comparison": {
            "initial_messages": "Byte-equivalent message strings and ordering to A's actual first request, including contract guidance.",
            "tool_interface": "Same sequential helpers and optional outcome/replaces keywords; declare_outcome remains callable but is a no-op. No contract binding, checks, findings or RootCheck feedback.",
            "subsequent_messages": "Ordinary REPL results/errors remain. RootCheck-generated CP5 messages are absent. Model-generated code, delegation choices and later prompts may diverge.",
            "child_guidance": "If a genuine child is chosen, the same task-authored protocol guidance is appended by the existing control adapter; no child strategy is forced.",
            "limitations": "Protocol-matched ablation, not the ordinary unmodified-prompt RLM baseline. One stochastic pair cannot establish a causal effectiveness improvement. Resource admission/accounting and passive observation remain enabled.",
        },
    }


def prepare_control():
    plan_path, ready_path, state_path = live.authorization_paths("A-control")
    if any(
        path.exists()
        for path in (plan_path, ready_path, state_path, live.CONTROL / "A-control.lock")
    ):
        raise ValueError(
            "Existing control preparation/attempt must be preserved; no automatic replacement"
        )
    preserved = evidence_inventory()
    protected = live.protected_hashes()
    trace = json.loads((REFERENCE / "trace.json").read_text(encoding="utf-8"))
    summary = json.loads((REFERENCE / "summary.json").read_text(encoding="utf-8"))
    state = json.loads(live.STATE.read_text(encoding="utf-8"))
    if (
        summary["status"] != "completed"
        or summary["offline"]
        or state["active"]
        or state["runs"]["A"]["status"] != "completed"
        or state["runs"]["A"]["broker_run_id"] != trace["broker_run_id"]
        or any(Decimal(t["reserved"]) for t in state["ledger"]["tickets"].values())
        or not all(trace["broker_record"]["cleanup"].values())
    ):
        raise ValueError("A is not cleanly completed and accounted")
    plan = build_control_plan(trace, preserved)
    stage = json.loads((live.LIVE / "results/windows-stage.json").read_text())
    # Reuse the exact already verified worker/runtime stage and overlays; no overwrite.
    with live.scope(protocol.config("A-control", plan["task"]["contract"])):
        verify_stage(stage)
    task = make_task(12, seed=211, format="jsonl")
    ledger = Ledger(
        protocol.RATES, protocol.LIMITS, rates_kind="canned-control-preparation-no-billing"
    )
    observation = RunObservation(live.LIVE / "results", "A-control", offline=True)
    with observation.capture():
        observation.configuration = {
            "scenario": "A-control",
            "canned_transport": True,
            "reference_run": trace["run_id"],
        }
        observation.note(
            "offline_control_preparation",
            live_requests=0,
            rootcheck_enabled=False,
            independent_live_strategy=True,
        )
        with live.scope(protocol.config("A-control", plan["task"]["contract"]), observation):
            record = live.host_broker.run_isolated(
                task.document,
                protocol.query("A-control"),
                ledger,
                SentinelTransport(task),
                live.input_bound,
                run_id=observation.broker_id,
            )
        streamed = bool(observation.worker_ids)
        assessment = live.evaluate(record, task)
        observation.finish(record, assessment)
    events = record["observed_prefix"]
    routes = routing_evidence(record)
    worker = record.get("result") or {}
    checks = {
        "reference_a_completed_and_accounted": True,
        "source_task_seed_models_limits_evaluator_unchanged": plan["task"]
        == trace["configuration"]["plan"]["task"]
        and plan["models"] == trace["configuration"]["plan"]["models"]
        and plan["limits"] == trace["configuration"]["plan"]["limits"],
        "actual_initial_messages_match_a": record["provider_records"][0]["body"]["messages"]
        == trace["broker_record"]["provider_records"][0]["body"]["messages"],
        "completed_isolated_canned_control": record["status"] == "completed"
        and worker.get("boundary") == "appcontainer-job",
        "all_cleanup_and_evidence": all(record["cleanup"].values()) and record["evidence_captured"],
        "rootcheck_disabled_no_findings_or_feedback": any(
            e["kind"] == "runtime_identity" and e["rootcheck"] is False for e in events
        )
        and not assessment["ledger"]["actions"]
        and not assessment["ledger"]["nodes"]
        and not assessment["ledger"].get("coverage")
        and not any(e["kind"].startswith("rootcheck_") for e in events),
        "control_tool_keywords_accepted": all(
            path in {r["path"] for r in routes}
            for path in ("root_iteration", "child_iteration", "plain", "depth_limit_plain")
        ),
        "omitted_model_overrides_and_medium_routing": all(
            r["model"]
            == (protocol.ROOT_MODEL if r["path"] == "root_iteration" else protocol.DELEGATE_MODEL)
            and r["reasoning"] == {"effort": "medium"}
            for r in routes
        )
        and all(
            e["requested_override"] is None
            for e in events
            if e["kind"] == "delegation_model_routing"
        ),
        "control_host_file_and_network_denied": all(
            any(marker in e.get("stdout", "") for e in events)
            for marker in ("RESEARCH_READ_DENIED", "REMOTE_NETWORK_DENIED")
        ),
        "host_evaluator_correct_canned_final": assessment["final_correct"],
        "all_requests_reserved_on_actual_models": len(record["provider_records"])
        == len(record["ledger"]["tickets"])
        and all(
            record["ledger"]["tickets"][r["ticket"]]["model"] == r["body"]["model"]
            for r in record["provider_records"]
        ),
        "terminal_streamed_and_exports_equal": streamed
        and json.loads((observation.directory / "trace.json").read_text(encoding="utf-8"))
        == json.loads((observation.directory / "trace.pretty.json").read_text(encoding="utf-8")),
        "all_prior_evidence_unchanged": evidence_unchanged(preserved)
        and live.protected_hashes() == protected,
        "one_control_only_one_dollar": plan["authorized_scenarios"] == ["A-control"]
        and plan["limits"]["trajectories"] == 1
        and protocol.LIMITS.campaign_usd == Decimal("1"),
    }
    admission = Ledger(protocol.RATES, protocol.LIMITS, rates_kind="offline-control-admission")
    admission.start("control")
    for model in protocol.reservation_schedule():
        admission.admit("control", model, 48000, 8192)
    try:
        admission.admit("control", protocol.DELEGATE_MODEL, 1, 1)
    except AdmissionDenied:
        checks["ninth_request_denied"] = True
    else:
        checks["ninth_request_denied"] = False
    checks["eight_request_reservation_within_one_dollar"] = admission.exposure() == Decimal(
        "0.87422720"
    )
    live.require_scenario_authorized(plan, "A-control")
    checks["other_scenarios_refused"] = True
    for name in ("A", "B", "C"):
        try:
            live.require_scenario_authorized(plan, name)
        except ValueError:
            pass
        else:
            checks["other_scenarios_refused"] = False
    live.CONTROL.mkdir(parents=True, exist_ok=True)
    write_new(plan_path, plan)
    ready = {
        "live_requests": 0,
        "plan_sha256": digest(plan_path.read_bytes()),
        "checks": checks,
        "overlay_hashes": {
            n: digest((live.LIVE / "runners" / n).read_bytes())
            for n in ("observe.py", "broker_client.py")
        },
        "stage_root": stage["root"],
        "canned_broker_run": record["run_id"],
        "observability_run": str(observation.directory),
        "actual_model_routing": routes,
        "readiness": "READY FOR MANUAL A-CONTROL AUTHORIZATION"
        if all(checks.values())
        else "NOT READY",
    }
    write_new(ready_path, ready)
    if not all(checks.values()):
        print(json.dumps(ready, indent=2))
        raise RuntimeError("Offline A-control checks failed; preserve artifacts and review")
    live.require_prepared("A-control")
    print(json.dumps({"plan": str(plan_path), **ready}, indent=2))


if __name__ == "__main__":
    prepare_control()
