"""Post-execution evidence extraction only; cannot dispatch or alter runtime behavior."""

import json
from decimal import Decimal

from .checks import EXTRACTION_CONTRACT, SOURCE, extraction
from .common import ROOT, write_json


def summarize() -> None:
    state = json.loads((ROOT / "results/e3-live.json").read_text(encoding="utf-8"))
    rows = []
    for saved in state["records"]:
        path = ROOT / "results/broker" / (saved["broker_run_id"] + ".json")
        record = json.loads(path.read_text(encoding="utf-8"))
        events = record["observed_prefix"]
        nodes = [e for e in events if e["kind"] == "node_start"]
        root_node = nodes[0]["event_id"] if nodes else None
        requests = record["provider_records"]
        own_tickets = [
            t for t in record["ledger"]["tickets"].values() if t["run_id"] == saved["broker_run_id"]
        ]
        billed = sum(
            (
                Decimal(str(r["provider_response"]["usage"]["cost"]))
                for r in requests
                if "provider_response" in r
            ),
            Decimal(0),
        )
        row = {
            **saved,
            "record": str(path.relative_to(ROOT)),
            "provider_requests": len(requests),
            "elapsed_seconds": record["result"]["elapsed_seconds"],
            "maximum_input_bound": max((t["input_bound"] for t in own_tickets), default=0),
            "maximum_completion_tokens": max(
                (
                    r["provider_response"]["usage"]["completion_tokens"]
                    for r in requests
                    if "provider_response" in r
                ),
                default=0,
            ),
            "reported_billed_usd": str(billed),
            "ledger_exposure_usd": str(
                sum((Decimal(t["spent"]) + Decimal(t["reserved"]) for t in own_tickets), Decimal(0))
            ),
            "all_requests_delivered": all(r["delivered"] for r in requests),
            "all_delivered_requests_telemetry_verified": all(
                "verification" in r for r in requests if r["delivered"]
            ),
            "root_model_requests": sum(r["body"]["model"] == "openai/gpt-5" for r in requests),
            "mini_model_requests": sum(r["body"]["model"] == "openai/gpt-5-mini" for r in requests),
            "nodes": nodes,
            "environment_identities": [e for e in events if e["kind"] == "environment_identity"],
            "generated_python": [
                {k: e[k] for k in ("seq", "event_id", "node", "code")}
                for e in events
                if e["kind"] == "python_start" and e["phase"] == "execution"
            ],
            "children": [],
            "delegated_returns": [],
            "root_returns": [],
        }
        for node in nodes:
            if node["parent_node"] is None:
                continue
            child_id = node["event_id"]
            child_requests = [
                e for e in events if e["kind"] == "provider_dispatch" and e["node"] == child_id
            ]
            child_results = [
                e
                for e in events
                if e["kind"] == "python_result"
                and e["node"] == child_id
                and e["phase"] == "execution"
            ]
            feedback = []
            for request in child_requests[1:]:
                history = request["request"]
                prior_outputs = [
                    out for out in child_results if out["seq"] < request["seq"] and out["stdout"]
                ]
                # Require a complete prior stdout in an actual dispatched user message.
                matches = [
                    out["event_id"]
                    for out in prior_outputs
                    if any(
                        m["role"] == "user" and out["stdout"].strip() in m["content"]
                        for m in history
                    )
                ]
                feedback.append(
                    {"request_event": request["event_id"], "prior_output_events_delivered": matches}
                )
            envs = [e for e in row["environment_identities"] if e["node"] == child_id]
            root_envs = [e for e in row["environment_identities"] if e["node"] == root_node]
            row["children"].append(
                {
                    "node": child_id,
                    "parent": node["parent_node"],
                    "dispatch_action": node["action"],
                    "parent_link_matches_root": node["parent_node"] == root_node,
                    "distinct_environment": bool(
                        envs
                        and root_envs
                        and envs[0]["environment_id"] != root_envs[0]["environment_id"]
                        and envs[0]["namespace_id"] != root_envs[0]["namespace_id"]
                    ),
                    "model_request_events": [e["event_id"] for e in child_requests],
                    "python_result_events": [e["event_id"] for e in child_results],
                    "subsequent_feedback": feedback,
                    "return_events": [
                        e["event_id"]
                        for e in events
                        if e["kind"] == "actual_return" and e["node"] == child_id
                    ],
                }
            )
        for event in events:
            if event["kind"] == "helper_return":
                raw = event["result"]
                item = {
                    "event_id": event["event_id"],
                    "helper": event["helper"],
                    "raw": raw,
                    "posthoc_source_checks": extraction(EXTRACTION_CONTRACT, SOURCE, raw),
                    "checks_delivered_during_execution": False,
                }
                later = [
                    e
                    for e in events
                    if e["kind"] == "python_result"
                    and e["seq"] > event["seq"]
                    and e["node"] == root_node
                ]
                item["later_root_python_evidence"] = [
                    {
                        "event_id": e["event_id"],
                        "stdout": e["stdout"],
                        "stderr": e["stderr"],
                        "locals": e["locals"],
                    }
                    for e in later
                ]
                row["delegated_returns"].append(item)
            if event["kind"] == "actual_return" and event["node"] == root_node:
                row["root_returns"].append(
                    {
                        "event_id": event["event_id"],
                        "content": event["content"],
                        "execution_time": event["execution_time"],
                    }
                )
        row["recursive_results"] = [e for e in events if e["kind"] == "recursive_result"]
        row["depth_fallback_dispatches"] = [
            e["event_id"] for e in events if e.get("route") == "depth_limit_plain"
        ]
        row["generated_python_errors"] = [
            {"event_id": e["event_id"], "stderr": e["stderr"]}
            for e in events
            if e["kind"] == "python_result" and e["phase"] == "execution" and e["stderr"]
        ]
        if row["root_returns"]:
            final = json.loads(row["root_returns"][-1]["content"])
            expected_records = {
                r["id"]: {"qty": r["qty"], "source_id": r["source_id"]}
                for r in SOURCE
                if r["scope"] == EXTRACTION_CONTRACT["scope"]
            }
            row["posthoc_final_source_comparison"] = {
                "records_match_current_source": final.get("records") == expected_records,
                "sum_matches_source_records": final.get("sum")
                == sum(r["qty"] for r in expected_records.values()),
                "runtime_checker_input": False,
            }
        rows.append(row)
    output = {
        "status": state["status"],
        "observation_only": state["observation_only"],
        "identity": state["identity"],
        "trajectories": rows,
        "total_reported_billed_usd": str(
            sum((Decimal(r["reported_billed_usd"]) for r in rows), Decimal(0))
        ),
        "total_ledger_exposure_usd": state["ledger"]["campaign_exposure_usd"],
        "preservation": state["preservation"],
        "limits": "Two authorized trajectories; eight requests, 600 seconds, $2 each/$4 combined; no automatic retries or intervention.",
        "interpretation": "Requested delegation coverage on familiar synthetic conditions. Posthoc checks never reached the running models. No generalization, intervention-effectiveness or novelty claim.",
    }
    write_json(ROOT / "results/e3-summary.json", output)
    print(
        json.dumps(
            {
                "status": output["status"],
                "trajectories": len(rows),
                "billed_usd": output["total_reported_billed_usd"],
            }
        )
    )


if __name__ == "__main__":
    summarize()
