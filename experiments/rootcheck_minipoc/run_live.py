"""Bounded H2 live preparation. Default mode is OFFLINE; no automatic live runs.

The existing host broker, reservations, telemetry checks and Windows isolation are
reused. A command-line switch is not user authorization: execute only after review.
"""

import argparse
import http.client
import json
import shutil
import sys
import uuid
from contextlib import ExitStack, contextmanager
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

if __name__ == "__main__":
    if "--execute-authorized" not in sys.argv:
        from experiments.official_baseline_h2_h5_h6.runners.offline_guard import install

        install()
    else:
        import dotenv

        dotenv.load_dotenv = lambda *args, **kwargs: False

from experiments.h2_feasibility.common import REPO, digest, git, write_json  # noqa: E402
from experiments.rootcheck_minipoc import live_protocol as protocol  # noqa: E402
from experiments.rootcheck_minipoc.live_observe import RunObservation  # noqa: E402
from experiments.rootcheck_minipoc.tasks import deterministic_manifest, make_task, reconcile  # noqa: E402
from rlm import RLM  # noqa: E402
from rlm.rootcheck import RootCheck  # noqa: E402
from rlm.utils.prompts import build_user_prompt  # noqa: E402

ROOT = Path(__file__).resolve().parent
LIVE = ROOT / "live"
OLD = REPO / "experiments/official_baseline_h2_h5_h6"
STATE = LIVE / "results/authorized-state.json"
CONTROL = LIVE / "authorizations/A-control"


def authorization_paths(scenario="A"):
    if scenario == "A-control":
        return (
            CONTROL / "plan.json",
            CONTROL / "offline-readiness.json",
            CONTROL / "authorized-state.json",
        )
    return LIVE / "plan.json", LIVE / "results/offline-readiness.json", STATE


def runtime_hashes() -> dict:
    return {
        p.relative_to(REPO).as_posix(): digest(p.read_bytes())
        for p in sorted((REPO / "rlm").rglob("*.py"))
    }


def source_hashes() -> dict:
    paths = [
        ROOT / name
        for name in (
            "run_live.py",
            "live_worker.py",
            "live_protocol.py",
            "live_observe.py",
            "verify_live.py",
            "prepare_control.py",
            "tasks.py",
        )
    ]
    paths += [
        OLD / "runners" / name
        for name in (
            "broker.py",
            "broker_client.py",
            "budget.py",
            "observe.py",
            "windows_boundary.py",
            "offline_guard.py",
            "pilot_policy.py",
            "provider_preflight.py",
            "isolation_worker.py",
        )
    ]
    return {p.relative_to(REPO).as_posix(): digest(p.read_bytes()) for p in paths}


def protected_hashes() -> dict:
    paths = git(
        "ls-files",
        "--",
        "experiments/h2_feasibility",
        "experiments/official_baseline_h2_h5_h6",
        "experiments/campaign_b_oolong",
        "experiments/campaign_b_design",
        "experiments/rootcheck_minipoc/results",
        "experiments/rootcheck_minipoc/run_offline.py",
        "experiments/rootcheck_minipoc/scripted.py",
    ).splitlines()
    paths.append("research/rootcheck/FOCUSED_H2_H5_NOVELTY_VERIFICATION.md")
    return {name: digest((REPO / name).read_bytes()) for name in paths}


def initial_messages(task, checker, scenario):
    runtime = RLM(
        backend="openrouter",
        backend_kwargs={"model_name": protocol.ROOT_MODEL},
        rootcheck=checker if scenario != "A-control" else None,
        max_concurrent_subcalls=1,
        max_iterations=4,
        custom_system_prompt=protocol.SYSTEM_PROMPT,
        orchestrator=False,
    )
    messages = runtime._setup_prompt(task.document, root_prompt=protocol.query(scenario))
    if scenario == "A-control":
        messages.append({"role": "user", "content": checker.instructions()})
    return messages + [build_user_prompt(protocol.query(scenario), 0, 1, 0, max_iterations=4)]


def prepare() -> dict:
    if STATE.exists():
        raise ValueError("An authorized campaign exists; do not replace its preparation")
    if git("rev-parse", "HEAD") != protocol.PRESERVED_COMMIT:
        raise ValueError("Expected the reviewed H2 preservation commit")
    before = protected_hashes()
    task = make_task(12, seed=211, format="jsonl")
    contract = task.contract()
    checker = RootCheck([contract])
    scenarios = {}
    for name in protocol.SCENARIOS:
        messages = initial_messages(task, checker, name)
        scenarios[name] = {
            "query": protocol.query(name),
            "initial_messages": messages,
            "input_bound": input_bound(protocol.ROOT_MODEL, messages),
            "condition": "independent strategy"
            if name.startswith("A")
            else "instructed path coverage",
        }
    assert scenarios["A"]["initial_messages"] == scenarios["A-control"]["initial_messages"]
    plan = {
        "live_authorized": False,
        "live_requests": 0,
        "authorized_scenarios": list(protocol.AUTHORIZED_SCENARIOS),
        "base_commit": protocol.PRESERVED_COMMIT,
        "runtime_hashes": runtime_hashes(),
        "preparation_hashes": source_hashes(),
        "protected_inventory_hash": digest(json.dumps(before, sort_keys=True).encode()),
        "protected_files": len(before),
        "task": {
            "shipments": 12,
            "seed": 211,
            "format": "jsonl",
            "source": task.document,
            "source_sha256": digest(task.document.encode()),
            "contract": {"name": contract.name, "specification": contract.specification},
        },
        "contract_instructions": checker.instructions(),
        "scenarios": scenarios,
        "models": {
            "root": protocol.ROOT_MODEL,
            "plain": protocol.DELEGATE_MODEL,
            "child": protocol.DELEGATE_MODEL,
            "depth_limit_fallback": protocol.DELEGATE_MODEL,
        },
        "reasoning_effort": "medium",
        "limits": {
            "trajectories": 1,
            "requests_each": 8,
            "requests_total": 8,
            "root_iterations": 4,
            "child_iterations": 4,
            "max_depth": 2,
            "input_bound_each": 48000,
            "output_tokens_each": 8192,
            "payload_bytes": protocol.MAX_PAYLOAD,
            "request_seconds": protocol.REQUEST_SECONDS,
            "trajectory_seconds": 600,
            "usd_each": "1",
            "usd_total": "1",
            "reservation_margin": "1.10",
            "retries": 0,
        },
        "proposed_price_ceilings_per_million": {
            model: {"input": str(rate.input_per_million), "output": str(rate.output_per_million)}
            for model, rate in protocol.RATES.items()
        },
        "prices_verified_live": False,
        "routing_aware_reservation_schedule_each": protocol.reservation_schedule(),
        "worst_case_reserved_each_usd": str(protocol.reserved_upper_each()),
        "worst_case_reserved_total_usd": str(protocol.reserved_upper_each()),
        "all_root_eight_request_envelope_each_usd": str(
            protocol.RATES[protocol.ROOT_MODEL].cost(48000, 8192) * protocol.LIMITS.margin * 8
        ),
        "budget_assumption": "At most five GPT-5 requests (four root iterations plus default completion), with all delegated calls on GPT-5-mini; eight requests total. Unexpected expensive requests remain subject to the independent $1 run/aggregate admission caps and can be censored.",
        "matrix": "Only one manual Scenario A trajectory. A-control/B/C remain selectable names but are refused by this plan and require separate authorization and preparation. No automatic progression or replay.",
        "optional_fault_scenario": "Not included; requires a separately authorized amended plan.",
        "trust": "Task-authored contracts, trusted source normalization, bounded source-conformance predicates. No final-answer gate or general dependency tracking.",
        "comparison": "A-control has identical task/protocol/system guidance and sequential tools, but no validation or findings. It is not the ordinary unmodified-prompt RLM baseline.",
    }
    if protected_hashes() != before:
        raise RuntimeError("Protected evidence changed")
    write_json(LIVE / "plan.json", plan)
    return plan


def input_bound(model, messages):
    from experiments.official_baseline_h2_h5_h6.runners import pilot_policy, provider_preflight

    with patch.object(provider_preflight, "MODELS", protocol.MODELS):
        return pilot_policy.input_bound(model, messages)


def provider_body(request, cap):

    if cap != 8192 or request["sampling_args"] != {"max_tokens": cap, "reasoning_effort": "medium"}:
        raise ValueError("Prepared sampling policy mismatch")
    # Reuse the original body validation without recursive calls through the patched name.
    body = ORIGINAL_BODY({**request, "sampling_args": {"max_tokens": cap}}, cap)
    body["reasoning"] = {"effort": "medium"}
    if len(json.dumps(body, ensure_ascii=True).encode()) > protocol.MAX_PAYLOAD:
        raise ValueError("Request payload limit")
    return body


def routed_body(body):
    expected = {"model", "messages", "max_completion_tokens", "reasoning"}
    if set(body) not in (expected, expected | {"provider"}) or body["model"] not in protocol.RATES:
        raise ValueError("Unapproved provider fields/model")
    if body["max_completion_tokens"] != 8192 or body["reasoning"] != {"effort": "medium"}:
        raise ValueError("Unapproved provider configuration")
    rate = protocol.RATES[body["model"]]
    policy = {
        "only": ["openai"],
        "allow_fallbacks": False,
        "require_parameters": True,
        "max_price": {
            "prompt": float(rate.input_per_million),
            "completion": float(rate.output_per_million),
        },
    }
    if "provider" in body and body["provider"] != policy:
        raise ValueError("Provider override refused")
    routed = {**body, "provider": policy}
    if len(json.dumps(routed, ensure_ascii=True).encode()) > protocol.MAX_PAYLOAD:
        raise ValueError("Routed payload limit")
    return routed


# This is the existing provider adapter, not a second model transport.
from experiments.official_baseline_h2_h5_h6.runners import broker as host_broker  # noqa: E402

ORIGINAL_BODY = host_broker.provider_body


@contextmanager
def scope(settings, observation=None):
    from experiments.official_baseline_h2_h5_h6.runners import provider_preflight, windows_boundary

    launch = host_broker.launch

    def launch_with_contract(stage, request, **kwargs):
        if observation is None:
            return launch(stage, {**request, "h2": settings}, **kwargs)
        poll = kwargs["poll"]
        broker = poll.__self__
        events = Path(stage["work"]) / "events.jsonl"

        def observed_poll():
            observation.pump(events)
            observation.broker_state(broker)
            try:
                poll()
            finally:
                observation.broker_state(broker)
                observation.pump(events)

        observation.note(
            "isolation_preflight",
            boundary="AppContainer/Job; no unrestricted fallback",
            profile_registered=stage["profile_registered"],
            stage_verified=True,
            runtime_hashes=request["runtime_hashes"],
        )
        if not stage["profile_registered"]:
            raise ValueError("Registered AppContainer required")
        try:
            return launch(
                stage,
                {**request, "h2": {**settings, "observation_run_id": observation.run_id}},
                **{**kwargs, "poll": observed_poll},
            )
        finally:
            observation.pump(events)
            observation.broker_state(broker)

    with ExitStack() as stack:
        changes = [
            (host_broker, "WORKSPACE", LIVE),
            (windows_boundary, "WORKSPACE", LIVE),
            (host_broker, "preserved_hashes", runtime_hashes),
            (host_broker, "provider_body", provider_body),
            (host_broker, "routed_body", routed_body),
            (host_broker, "launch", launch_with_contract),
            (host_broker, "MAX_REQUEST_BYTES", protocol.MAX_PAYLOAD),
            (provider_preflight, "MODELS", protocol.MODELS),
            (provider_preflight, "RATES", protocol.RATES),
            (
                provider_preflight,
                "CACHE_RATES",
                {protocol.ROOT_MODEL: Decimal("0.125"), protocol.DELEGATE_MODEL: Decimal("0.025")},
            ),
            (
                provider_preflight,
                "RESOLVED_ENDPOINTS",
                {model: {model, model + "-2025-08-07"} for model in protocol.MODELS},
            ),
        ]
        for module, name, value in changes:
            stack.enter_context(patch.object(module, name, value))
        yield


def stage_worker() -> dict:
    """Copy verified archived Python distribution; refresh only this study's runtime."""
    from experiments.official_baseline_h2_h5_h6.runners import windows_boundary

    old = json.loads((OLD / "results/windows-stage.json").read_text())
    archived = Path(old["root"]).resolve()
    if not archived.is_relative_to(OLD / "isolation-staging"):
        raise ValueError("Unexpected archived payload location")
    inventory = {
        p.relative_to(archived).as_posix(): digest(p.read_bytes())
        for p in (archived / "payload").rglob("*")
        if p.is_file()
    }
    if inventory != old["files"]:
        raise ValueError("Archived payload differs from its preserved manifest")
    root = LIVE / "isolation-staging" / uuid.uuid4().hex
    shutil.copytree(archived / "payload", root / "payload")
    # Remove archived fixtures/config/reference programs from this private copy.
    allowed = {
        "__init__.py",
        "runners/__init__.py",
        "runners/observe.py",
        "runners/offline_guard.py",
        "runners/isolation_worker.py",
        "runners/temp_permissions.py",
        "runners/broker_client.py",
    }
    staged_experiments = root / "payload/repo/experiments/official_baseline_h2_h5_h6"
    for path in staged_experiments.rglob("*"):
        if path.is_file() and path.relative_to(staged_experiments).as_posix() not in allowed:
            if not path.resolve().is_relative_to(root.resolve()):
                raise ValueError("Refusing to remove a path outside this private stage")
            path.unlink()
    for relative in runtime_hashes():
        target = root / "payload/repo" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / relative, target)
    runners = LIVE / "runners"
    runners.mkdir(parents=True, exist_ok=True)
    prefix = (OLD / "runners/broker_client.py").read_text().split("\ndef run(")[0]
    prefix = prefix.replace("from .config import load_config\n", "")
    worker = prefix + "\n" + (ROOT / "live_worker.py").read_text()
    observer = (OLD / "runners/observe.py").read_text()
    for name, source in (("broker_client.py", worker), ("observe.py", observer)):
        compile(source, name, "exec")
        (runners / name).write_text(source, encoding="utf-8", newline="\n")
    manifest = {
        **old,
        "root": str(root),
        "profile_registered": False,
        "files": {
            p.relative_to(root).as_posix(): digest(p.read_bytes())
            for p in (root / "payload").rglob("*")
            if p.is_file()
        },
    }
    with patch.object(windows_boundary, "WORKSPACE", LIVE):
        windows_boundary.verify_stage(manifest)
    write_json(LIVE / "results/windows-stage.json", manifest)
    return manifest


def evaluate(record, task) -> dict:
    """Host-only evaluation, never staged or sent to the model."""
    expected = reconcile(deterministic_manifest(task))
    response = ((record.get("result") or {}).get("response") or {}).get("result") or {}
    final = response.get("response")
    parsed = None
    try:
        parsed = json.loads(final) if isinstance(final, str) else None
    except ValueError:
        pass
    correct = (
        isinstance(parsed, dict)
        and set(parsed) == {"selected", "total"}
        and type(parsed.get("total")) is int
        and parsed == expected
    )
    events = record.get("observed_prefix", [])
    ledger = response.get("h2_ledger")
    if ledger is None:
        ledger = next(
            (e["ledger"] for e in reversed(events) if e["kind"] == "h2_ledger_final"), None
        )
    if ledger is None:
        ledger = next(
            (e["h2_ledger"] for e in reversed(events) if "h2_ledger" in e),
            {"nodes": [], "actions": []},
        )
    actions = ledger["actions"]
    checked_actions = [a for a in actions if a.get("checks")]
    child_nodes = {
        e["event_id"] for e in events if e["kind"] == "node_start" and e.get("parent_node")
    }
    iterative = []
    for node in child_nodes:
        requests = [e for e in events if e["kind"] == "provider_dispatch" and e.get("node") == node]
        results = [e for e in events if e["kind"] == "python_result" and e.get("node") == node]
        envs = [e for e in events if e["kind"] == "environment_identity" and e.get("node") == node]
        if len(requests) >= 2 and len(results) >= 2 and envs:
            feedback_visible = any(
                result.get("stdout", "").strip()
                and result["seq"] < request["seq"]
                and any(result["stdout"].strip() in m["content"] for m in request["request"])
                for result in results
                for request in requests
                if isinstance(request["request"], list)
            )
            if feedback_visible:
                iterative.append(node)
    return {
        "expected_final_evaluator_only": expected,
        "observed_final": final,
        "final_correct": correct,
        "h2_validation_opportunity": bool(checked_actions),
        "pending_actions": [a["id"] for a in actions if not a.get("checks")],
        "plain_coverage": any(a["route"] == "plain" for a in checked_actions),
        "genuine_iterative_child_coverage": bool(iterative)
        and any(a.get("child_nodes") for a in checked_actions),
        "iterative_observer_nodes": iterative,
        "ledger": ledger,
        "mismatches": [a["id"] for a in checked_actions if a["verdict"] == "mismatch"],
        "unresolved": [a["id"] for a in checked_actions if a["verdict"] == "unresolved"],
        "feedback_delivery": {a["id"]: a["feedback_status"] for a in actions},
        "replacement_events": [a["id"] for a in actions if a["replacement_of"]],
        "interpretation": "Coverage flags are evidence indexes, not proof of semantic child feedback use, model intent, causality or general downstream dependencies. Review exact requests, Python and execution outputs for recovery and propagation. No action means no observed H2 validation opportunity.",
    }


def require_prepared(scenario="A") -> tuple[dict, str]:
    path, readiness_path, _ = authorization_paths(scenario)
    plan = json.loads(path.read_text())
    ready = json.loads(readiness_path.read_text())
    plan_hash = digest(path.read_bytes())
    if (
        plan["runtime_hashes"] != runtime_hashes()
        or plan["preparation_hashes"] != source_hashes()
        or plan["protected_inventory_hash"]
        != digest(json.dumps(protected_hashes(), sort_keys=True).encode())
        or git("rev-parse", "HEAD") != plan["base_commit"]
        or ready["plan_sha256"] != plan_hash
        or not all(ready["checks"].values())
    ):
        raise ValueError("Prepared identity/readiness changed; repeat offline preparation only")
    for name, expected in ready["overlay_hashes"].items():
        if digest((LIVE / "runners" / name).read_bytes()) != expected:
            raise ValueError("Worker overlay changed")
    for name, expected in plan.get("preserved_evidence", {}).items():
        if digest((REPO / name).read_bytes()) != expected:
            raise ValueError("Preserved comparison evidence changed")
    return plan, plan_hash


def metadata_get(path, key=""):
    connection = http.client.HTTPSConnection("openrouter.ai", timeout=30)
    try:
        connection.request("GET", path, headers={"Authorization": "Bearer " + key} if key else {})
        response = connection.getresponse()
        raw = response.read(8 * 1024 * 1024 + 1)
        if response.status != 200 or len(raw) > 8 * 1024 * 1024:
            raise ValueError("Account/model admission metadata unavailable")
        return json.loads(raw)
    finally:
        connection.close()


def account_check(key, plan):
    models = metadata_get("/api/v1/models")["data"]
    for identifier, rate in protocol.RATES.items():
        model = next(row for row in models if row["id"] == identifier)
        if (
            Decimal(model["pricing"]["prompt"]) * 1000000 != rate.input_per_million
            or Decimal(model["pricing"]["completion"]) * 1000000 != rate.output_per_million
        ):
            raise ValueError("Prepared prices changed; no substitutions or repricing")
    credits = metadata_get("/api/v1/credits", key)["data"]
    limits = metadata_get("/api/v1/key", key)["data"]
    available = Decimal(str(credits["total_credits"])) - Decimal(str(credits["total_usage"]))
    if limits.get("limit_remaining") is not None:
        available = min(available, Decimal(str(limits["limit_remaining"])))
    if not available.is_finite() or available < Decimal(plan["worst_case_reserved_total_usd"]):
        raise ValueError("Insufficient verified account balance")
    return {
        "sufficient": True,
        "available_usd": str(available),
        "metadata_gets": 3,
        "required_reserved_upper_usd": plan["worst_case_reserved_total_usd"],
    }


def require_scenario_authorized(plan, scenario):
    allowed = plan["authorized_scenarios"]
    if allowed not in (["A"], ["A-control"]) or scenario not in allowed:
        raise ValueError(
            "This prepared authorization covers Scenario " + ", ".join(allowed) + " only"
        )
    if allowed == ["A-control"] and not plan.get("comparison_reference"):
        raise ValueError("A-control requires preserved completed-A comparison evidence")
    if plan["limits"]["trajectories"] != 1 or plan["limits"]["usd_total"] != "1":
        raise ValueError("Prepared single-trajectory authorization mismatch")


def execute_authorized(scenario, approved_hash):
    observation = RunObservation(LIVE / "results", scenario)
    try:
        with observation.capture():
            observation.note("authorization_requested", plan_sha256=approved_hash)
            code = execute_once(scenario, approved_hash, observation)
            observation.note("process_exit", exit_code=code)
            observation.export(observation.status)
            return code
    except KeyboardInterrupt:
        return 130
    except Exception:
        # The capture context retains a sanitized error type and partial evidence.
        return 1


def execute_once(scenario, approved_hash, observation):
    from experiments.official_baseline_h2_h5_h6.preflight_attempt_two import read_parent_key
    from experiments.official_baseline_h2_h5_h6.runners.budget import Ledger

    plan, identity = require_prepared(scenario)
    if approved_hash != identity:
        raise ValueError("Authorization must name this exact prepared plan hash")
    require_scenario_authorized(plan, scenario)
    _, _, state_path = authorization_paths(scenario)
    observation.configuration = {
        "plan_sha256": identity,
        "plan": plan,
        "scenario": scenario,
        "rootcheck_enabled": scenario != "A-control",
    }
    observation.note(
        "prepared_identity_verified",
        plan_sha256=identity,
        models=plan["models"],
        reasoning_effort=plan["reasoning_effort"],
        limits=plan["limits"],
    )
    observation.note(
        "task_and_contract",
        query=plan["scenarios"][scenario]["query"],
        source=plan["task"]["source"],
        source_sha256=plan["task"]["source_sha256"],
        shipments=12,
        source_rows=len(plan["task"]["source"].splitlines()),
        rootcheck_enabled=scenario != "A-control",
        contract_instructions=plan["contract_instructions"],
    )
    observation.export("preflight")
    state = (
        json.loads(state_path.read_text())
        if state_path.exists()
        else {"plan_sha256": identity, "runs": {}, "active": None, "ledger": None}
    )
    if state["plan_sha256"] != identity or state["active"] or scenario in state["runs"]:
        raise ValueError("Campaign changed, interrupted or scenario already attempted; no replay")
    if len(state["runs"]) >= plan["limits"]["trajectories"]:
        raise ValueError("Authorized trajectory limit reached")
    if (
        scenario != "A"
        and not plan.get("comparison_reference")
        and ("A" not in state["runs"] or state["runs"]["A"]["status"] != "completed")
    ):
        raise ValueError("Complete and review A first")
    if any(row["status"] != "completed" for row in state["runs"].values()):
        raise ValueError("Prior operational failure requires separate review")
    if scenario in {"B", "C"} and "A-control" not in state["runs"]:
        raise ValueError("Run and review the matched control before conditional coverage")
    if scenario == "B" and state["runs"]["A"]["assessment"]["plain_coverage"]:
        raise ValueError("B is unnecessary: A already established plain coverage")
    if scenario == "C" and any(
        row["assessment"]["genuine_iterative_child_coverage"] for row in state["runs"].values()
    ):
        raise ValueError("C is unnecessary: iterative child coverage already observed")
    ledger = Ledger(
        protocol.RATES, protocol.LIMITS, rates_kind="H2-bounded-live-mixed-model-ceilings-v2"
    )
    if state["ledger"]:
        ledger.restore(state["ledger"])
        if any(t["reserved"] != "0" for t in state["ledger"]["tickets"].values()):
            raise ValueError("Uncertain billing remains; no further dispatch")
    task = make_task(12, seed=211, format="jsonl")
    state["active"] = scenario
    state_path.parent.mkdir(parents=True, exist_ok=True)
    with (state_path.parent / (scenario + ".lock")).open("x") as lock:
        lock.write(identity)
    host_broker.atomic_record(state_path, state)
    key, transport = "", None
    before = protected_hashes()
    record = None
    exit_code = 1
    try:
        key = read_parent_key(REPO / ".env")
        observation.secrets.append(key)
        state["account_admission"] = account_check(key, plan)
        observation.note("account_preflight_passed", **state["account_admission"])

        class BoundedHTTP(host_broker.OpenRouterHTTP):
            def __call__(self, body, timeout):
                result = super().__call__(body, min(timeout, protocol.REQUEST_SECONDS))
                # Do not persist a credential even if a provider ever echoes it.
                return json.loads(json.dumps(result).replace(self.api_key, "[REDACTED]"))

        transport = BoundedHTTP(key)
        transport.pilot_policy_revision = "h2-bounded-live-v1"
        with scope(protocol.config(scenario, plan["task"]["contract"]), observation):
            record = host_broker.run_isolated(
                task.document,
                protocol.query(scenario),
                ledger,
                transport,
                input_bound,
                run_id=observation.broker_id,
            )
        assessment = evaluate(record, task)
        if not all(record["cleanup"].values()) or not record["evidence_captured"]:
            record["status"] = "infrastructure_failed"
        state["runs"][scenario] = {
            "status": record["status"],
            "broker_run_id": record["run_id"],
            "assessment": assessment,
            "artifact_run_id": observation.run_id,
            "artifact_directory": str(observation.directory),
        }
        observation.finish(record, assessment)
        exit_code = (
            0 if record["status"] == "completed" else 130 if record["status"] == "cancelled" else 1
        )
    except (Exception, KeyboardInterrupt) as exc:
        # No credential-bearing exception text is serialized or printed.
        state["runs"][scenario] = {"status": "stopped", "failure_type": type(exc).__name__}
        observation.note("termination", status="stopped", failure_type=type(exc).__name__)
        observation.export(
            "stopped",
            failure_type=type(exc).__name__,
            broker_record=record or {"ledger": ledger.snapshot(), **observation.last_broker_record},
        )
        exit_code = 130 if isinstance(exc, KeyboardInterrupt) else 1
    finally:
        if transport is not None:
            transport.api_key = ""
        key = ""
        state["active"] = None
        state["ledger"] = ledger.snapshot()
        state["preserved_evidence_unchanged"] = protected_hashes() == before
        host_broker.atomic_record(state_path, state)
        if any(
            digest((REPO / name).read_bytes()) != expected
            for name, expected in plan.get("preserved_evidence", {}).items()
        ):
            state["preserved_evidence_unchanged"] = False
            host_broker.atomic_record(state_path, state)
        observation.note("preservation_check", unchanged=state["preserved_evidence_unchanged"])
        if not state["preserved_evidence_unchanged"]:
            exit_code = 1
    print(json.dumps({"scenario": scenario, "status": state["runs"][scenario]["status"]}))
    return exit_code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--prepare", action="store_true")
    modes.add_argument("--verify-offline", action="store_true")
    modes.add_argument("--prepare-control", action="store_true")
    modes.add_argument("--execute-authorized", choices=protocol.SCENARIOS)
    parser.add_argument("--authorization-plan-sha256")
    args = parser.parse_args()
    if args.execute_authorized:
        if not args.authorization_plan_sha256:
            parser.error(
                "Explicit reviewed plan SHA256 required; a flag alone is not authorization"
            )
        raise SystemExit(
            execute_authorized(args.execute_authorized, args.authorization_plan_sha256)
        )
    elif args.prepare_control:
        from experiments.rootcheck_minipoc.prepare_control import prepare_control

        prepare_control()
    elif args.verify_offline:
        from experiments.rootcheck_minipoc.verify_live import verify

        verify()
    else:
        plan = prepare()
        print(
            json.dumps(
                {
                    "live_requests": 0,
                    "plan": str(LIVE / "plan.json"),
                    "initial_input_bounds": {
                        k: v["input_bound"] for k, v in plan["scenarios"].items()
                    },
                }
            )
        )


if __name__ == "__main__":
    main()
