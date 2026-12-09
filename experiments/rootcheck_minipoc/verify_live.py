"""Narrow canned deployment/admission verification. Never uses provider HTTP."""

import json
from decimal import Decimal

from experiments.official_baseline_h2_h5_h6.runners.offline_guard import install

install()

from experiments.h2_feasibility.common import REPO, digest, write_json  # noqa: E402
from experiments.official_baseline_h2_h5_h6.runners.budget import AdmissionDenied, Ledger  # noqa: E402
from experiments.rootcheck_minipoc import live_protocol as protocol  # noqa: E402
from experiments.rootcheck_minipoc import run_live as live  # noqa: E402
from experiments.rootcheck_minipoc.live_observe import RunObservation  # noqa: E402
from experiments.rootcheck_minipoc.tasks import deterministic_manifest, make_task, reconcile  # noqa: E402


class SentinelTransport:
    synthetic = True
    policy_revision = "h2-live-readiness-canned-only"

    def __init__(self, task):
        self.good = deterministic_manifest(task)
        self.bad = json.loads(json.dumps(self.good))
        selected = reconcile(self.good)["selected"][0]
        self.bad["records"]["request/" + selected]["value"] += 10000
        assert reconcile(self.bad) != reconcile(self.good)
        self.final = json.dumps(reconcile(self.good))
        self.root_turn = self.child_turn = 0

    def __call__(self, body, timeout):
        assert 0 < timeout <= 300
        live.routed_body(body)
        messages = body["messages"]
        if len(messages) == 1:
            content = json.dumps(self.bad)
        elif "READINESS_CHILD" in messages[1]["content"]:
            self.child_turn += 1
            if self.child_turn == 1:
                code = (
                    "print('READINESS_CHILD_INSPECT', len(context))\n"
                    "declare_outcome('manifest', 'candidate', inputs=context)\ncandidate = "
                    + repr(self.bad)
                    + "\nchild_plain = llm_query('READINESS_CHILD_PLAIN')\n"
                    "child_leaf = rlm_query('READINESS_DEPTH_LEAF', context)\n"
                    "print('READINESS_CHILD_SUBCALLS', len(child_plain), len(child_leaf))"
                )
            else:
                code = (
                    "declare_outcome('manifest', 'fixed', inputs=context, replaces='run-1/action-4')\nfixed = "
                    + repr(self.good)
                    + "\nanswer['content'] = __import__('json').dumps(fixed)\nanswer['ready'] = True"
                )
            content = "```repl\n" + code + "\n```"
        else:
            self.root_turn += 1
            if self.root_turn == 1:
                protected = str(REPO / "research/rootcheck/FOCUSED_H2_H5_NOVELTY_VERIFICATION.md")
                code = (
                    "import builtins\n"
                    f"try:\n    open({protected!r}).read()\n"
                    "except builtins.PermissionError:\n    print('RESEARCH_READ_DENIED')\n"
                    "else:\n    raise RuntimeError('Unexpected research access')\n"
                    "import socket\ntry:\n    socket.create_connection(('203.0.113.1', 443))\n"
                    "except builtins.PermissionError:\n    print('REMOTE_NETWORK_DENIED')\n"
                    "else:\n    raise RuntimeError('Unexpected remote access')\n"
                    "declare_outcome('manifest', 'unsupported', inputs=context)\nunsupported = {1, 2}\n"
                    "raw = llm_query('READINESS_HELPER\\nContext:\\n' + context, outcome='manifest')\n"
                    "child = rlm_query('READINESS_CHILD', context, outcome='manifest')\n"
                    "print('RETURNED_CHILD_BYTES', len(child))"
                )
            else:
                code = "answer['content'] = " + repr(self.final) + "\nanswer['ready'] = True"
            content = "```repl\n" + code + "\n```"
        return {
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        }


def routing_evidence(record):
    """Classify actual dispatched requests using observer node/action identities."""
    events = {e["event_id"]: e for e in record["observed_prefix"]}
    rows = []
    for request in record["provider_records"]:
        correlation = request["worker_correlation"]
        node = events.get(correlation["node"], {})
        action = events.get(correlation["action"], {})
        if len(request["body"]["messages"]) > 1:
            path = "child_iteration" if node.get("parent_node") else "root_iteration"
        else:
            path = "depth_limit_plain" if action.get("route") == "depth_limit_plain" else "plain"
        rows.append(
            {
                "request_id": request["request_id"],
                "path": path,
                "model": request["body"]["model"],
                "node": correlation["node"],
                "owner_depth": node.get("depth"),
                "reasoning": request["body"]["reasoning"],
            }
        )
    return rows


def verify():
    before = live.protected_hashes()
    plan = live.prepare()
    stage = live.stage_worker()
    task = make_task(12, seed=211, format="jsonl")
    records = []
    observations = []
    streamed_before_completion = []
    for name in ("A", "A-control"):
        ledger = Ledger(protocol.RATES, protocol.LIMITS, rates_kind="canned-no-billing")
        observation = RunObservation(live.LIVE / "results", name, offline=True)
        with observation.capture():
            observation.configuration = {"plan": plan, "scenario": name, "canned_transport": True}
            observation.note(
                "offline_verification",
                model_requests="canned only; no HTTP",
                task=protocol.query(name),
                source=task.document,
                contract_instructions=plan["contract_instructions"],
            )
            with live.scope(protocol.config(name, plan["task"]["contract"]), observation):
                record = live.host_broker.run_isolated(
                    task.document,
                    protocol.query(name),
                    ledger,
                    SentinelTransport(task),
                    live.input_bound,
                    run_id=observation.broker_id,
                )
            streamed_before_completion.append(bool(observation.worker_ids))
            observation.finish(record, live.evaluate(record, task))
        observations.append(observation)
        records.append(record)
    enabled, disabled = records
    assessment = live.evaluate(enabled, task)
    control = live.evaluate(disabled, task)
    events = enabled["observed_prefix"]
    actions = assessment["ledger"]["actions"]
    actual_requests = [r["body"]["messages"] for r in enabled["provider_records"]]
    routing = [routing_evidence(record) for record in records]
    routing_events = [
        [e for e in record["observed_prefix"] if e["kind"] == "delegation_model_routing"]
        for record in records
    ]
    checks = {
        "both_completed": all(r["status"] == "completed" for r in records),
        "all_cleanup": all(all(r["cleanup"].values()) for r in records),
        "research_denied": any("RESEARCH_READ_DENIED" in e.get("stdout", "") for e in events),
        "network_denied": any("REMOTE_NETWORK_DENIED" in e.get("stdout", "") for e in events),
        "plain_boundary": any(
            a["route"] == "plain" and a["verdict"] == "mismatch" for a in actions
        ),
        "iterative_child": assessment["genuine_iterative_child_coverage"],
        "python_unsupported_retained": any(
            a["result_capture"] == "unsupported" and a["verdict"] == "unresolved" for a in actions
        ),
        "replacement_supported": any(
            a["replacement_of"] and a["verdict"] == "supported" for a in actions
        ),
        "feedback_in_actual_request": any(
            a["feedback_status"] == "delivered_to_client"
            and any(
                a["feedback"] in str(messages)
                or any(a["feedback"] in m["content"] for m in messages)
                for messages in actual_requests
            )
            for a in actions
        ),
        "control_no_checks": not control["ledger"]["actions"],
        "both_final_correct": assessment["final_correct"] and control["final_correct"],
        "all_requests_reserved": all(
            len(r["provider_records"]) == len(r["ledger"]["tickets"]) for r in records
        ),
        "prepared_inputs_fit": all(s["input_bound"] <= 48000 for s in plan["scenarios"].values()),
        "historical_unchanged": live.protected_hashes() == before,
        "mixed_routing_both_conditions": all(
            all(
                row["model"]
                == (
                    protocol.ROOT_MODEL
                    if row["path"] == "root_iteration"
                    else protocol.DELEGATE_MODEL
                )
                and row["reasoning"] == {"effort": "medium"}
                for row in rows
            )
            and {row["path"] for row in rows}
            == {"root_iteration", "child_iteration", "plain", "depth_limit_plain"}
            and sum(row["path"] == "root_iteration" for row in rows) == 2
            and sum(row["path"] == "child_iteration" for row in rows) == 2
            for rows in routing
        ),
        "omitted_overrides_routed": all(
            {e["path"] for e in events} == {"plain", "genuine_child", "depth_limit_plain"}
            and all(
                e["requested_override"] is None and e["selected_model"] == protocol.DELEGATE_MODEL
                for e in events
            )
            for events in routing_events
        ),
        "tickets_match_actual_models": all(
            all(
                record["ledger"]["tickets"][r["ticket"]]["model"] == r["body"]["model"]
                for r in record["provider_records"]
            )
            for record in records
        ),
        "terminal_streamed_before_export": all(streamed_before_completion),
        "raw_pretty_json_equivalent": all(
            json.loads((o.directory / "trace.json").read_text(encoding="utf-8"))
            == json.loads((o.directory / "trace.pretty.json").read_text(encoding="utf-8"))
            for o in observations
        ),
        "checkpoint_display_and_exports": all(
            kind in (observations[0].directory / "terminal-output.txt").read_text(encoding="utf-8")
            for kind in (
                "rootcheck_cp1",
                "rootcheck_cp2",
                "rootcheck_cp3",
                "rootcheck_feedback_queued",
                "rootcheck_cp5_dispatch",
                "rootcheck_cp5_delivery",
            )
        )
        and all(
            (o.directory / name).exists()
            for o in observations
            for name in ("trace.jsonl", "ledger.json", "summary.json", "terminal-output.txt")
        ),
        "only_a_prepared_for_manual_authorization": plan["authorized_scenarios"] == ["A"]
        and plan["limits"]["trajectories"] == 1
        and plan["limits"]["requests_total"] == 8
        and plan["limits"]["usd_total"] == "1",
    }
    # Full worst-case reservation schedule and denial checks, without dispatch.
    ledger = Ledger(protocol.RATES, protocol.LIMITS, rates_kind="synthetic-admission")
    for scenario in protocol.AUTHORIZED_SCENARIOS:
        ledger.start(scenario)
        for model in protocol.reservation_schedule():
            ledger.admit(scenario, model, 48000, 8192)
        try:
            ledger.admit(scenario, protocol.DELEGATE_MODEL, 1, 1)
        except AdmissionDenied:
            pass
        else:
            raise AssertionError("Ninth request admitted")
    checks["all_eight_reservations_fit"] = (
        ledger.exposure() == protocol.reserved_upper_each() <= Decimal("1")
    )
    row = {
        "live_requests": 0,
        "checks": checks,
        "plan_sha256": digest((live.LIVE / "plan.json").read_bytes()),
        "overlay_hashes": {
            n: digest((live.LIVE / "runners" / n).read_bytes())
            for n in ("observe.py", "broker_client.py")
        },
        "stage_root": stage["root"],
        "broker_runs": [r["run_id"] for r in records],
        "observability_runs": [str(o.directory) for o in observations],
        "status_details": [{"status": r["status"], "reason": r["reason"]} for r in records],
        "enabled_assessment": assessment,
        "control_assessment": control,
        "actual_model_routing": {"enabled": routing[0], "control": routing[1]},
        "delegation_routing_decisions": {
            "enabled": routing_events[0],
            "control": routing_events[1],
        },
        "reserved_upper_all_requests_usd": str(ledger.exposure()),
        "readiness": "READY FOR BOUNDED LIVE AUTHORIZATION"
        if all(checks.values())
        else "NOT READY — CONSEQUENTIAL BLOCKERS REMAIN",
    }
    write_json(live.LIVE / "results/offline-readiness.json", row)
    print(
        json.dumps({k: row[k] for k in ("live_requests", "checks", "readiness", "status_details")})
    )
    if not all(checks.values()):
        raise RuntimeError("Offline deployment checks failed; inspect recorded evidence")


if __name__ == "__main__":
    verify()
