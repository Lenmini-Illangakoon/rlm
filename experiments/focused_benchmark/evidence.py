"""Post-run evidence pack, built only from saved records after a run has finished."""

import json
from collections import Counter
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from .common import LOCAL, ROOT, config, read_json, sha, write_json
from .data import load_task
from .runner import served_identity

PACK_ROOT = LOCAL / "evidence"
SECTIONS = (
    "Root strategy",
    "Key decisions and observations",
    "Faults",
    "Result",
    "Interpretation",
    "Conclusion",
    "Open questions",
)
FAULT_LABELS = ("Confirmed", "Suspected", "Indeterminate")
ORDERING = (
    "Worker events are causal within the restricted worker; host events record dispatch order. "
    "The two sequences are kept separate, not interleaved."
)


def label(record: dict) -> str:
    text = (
        f"R{record['position']:02d}-S{record['stage']}-{record['domain'].upper()}-"
        f"{record['task_id']}-{record['condition'].upper()}"
    )
    return text if record["attempt"] == 1 else f"{text}-A{record['attempt']}"


def optional_json(path: Path):
    # Interrupted or blocked runs legitimately leave some records unwritten.
    return read_json(path) if path.exists() else None


def jsonl(path: Path) -> list:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def host_events(run: Path, condition: str) -> list:
    if condition == "rlm":
        return jsonl(run / "host.jsonl")
    # The plain baseline keeps its single request and response as files, not host events.
    request, response = optional_json(run / "request.json"), optional_json(run / "response.json")
    events = []
    if request is not None:
        events.append({"kind": "request_body", "body": request, "derived_from": "request.json"})
    # v1.5: replies superseded by a provider-error retry (response.json is only the final reply).
    for path in sorted(run.glob("response-attempt-*.json")):
        events.append(
            {"kind": "provider_response", "response": read_json(path), "derived_from": path.name}
        )
    for path in sorted(run.glob("request-diagnostics-attempt-*.json")):
        events.append(
            {"kind": "request_diagnostics", "request": read_json(path), "derived_from": path.name}
        )
    if response is not None:
        events.append(
            {"kind": "provider_response", "response": response, "derived_from": "response.json"}
        )
    diagnostics = optional_json(run / "request-diagnostics.json")
    if diagnostics is not None:
        events.append(
            {
                "kind": "request_diagnostics",
                "request": diagnostics,
                "derived_from": "request-diagnostics.json",
            }
        )
    return events


def request_diagnostics(events: list) -> list:
    """Host-side timing per request (v1.4): from host events, or the plain run's file. A reply that
    fails screening has a provider_response and a request_failed event; it is counted once."""
    rows = {
        e["request"]["ticket"]: e["request"] for e in events if isinstance(e.get("request"), dict)
    }
    return list(rows.values())


def provider_error_retries(diagnostics: list, policy: dict) -> dict:
    """The v1.5 recovery record: eligible errors seen, retries made, and the allowance."""
    return {
        "eligible_errors": sum("provider_error" in r for r in diagnostics),
        "retries": sum("retry_of" in r for r in diagnostics),
        "retry_pairs": [
            {"ticket": r["ticket"], "retry_of": r["retry_of"]}
            for r in diagnostics
            if "retry_of" in r
        ],
        "allowed_per_request": policy["max_per_request"],
        "allowed_per_run": policy["max_per_run"],
        "delay_seconds": policy["delay_seconds"],
        "source": "request diagnostics (host.jsonl, or the plain run's attempt files)",
    }


def final_output(run: Path, condition: str):
    if condition == "plain":
        response = optional_json(run / "response.json") or {}
        choices = response.get("choices") or [{}]
        return choices[0].get("message", {}).get("content")
    worker = (optional_json(run / "result.json") or {}).get("response") or {}
    return worker["result"]["response"] if worker.get("ok") else None


def usage_totals(events: list) -> tuple[dict, Decimal]:
    tokens = dict.fromkeys(("prompt", "completion", "reasoning", "cached"), 0)
    reported = Decimal(0)
    for event in events:
        if event["kind"] != "provider_response":
            continue
        usage = (event["response"] or {}).get("usage") or {}
        tokens["prompt"] += usage.get("prompt_tokens") or 0
        tokens["completion"] += usage.get("completion_tokens") or 0
        tokens["reasoning"] += (usage.get("completion_tokens_details") or {}).get(
            "reasoning_tokens"
        ) or 0
        tokens["cached"] += (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        if usage.get("cost") is not None:
            reported += Decimal(str(usage["cost"]))
    tokens["total"] = tokens["prompt"] + tokens["completion"]
    return tokens, reported


def served(events: list, failure: dict) -> dict:
    """Who served the run's replies, and whether a provider content filter acted."""
    identities = [
        served_identity(event["response"])
        for event in events
        if event["kind"] == "provider_response" and isinstance(event["response"], dict)
    ]
    answered = [i for i in identities if i["finish_reason"] is not None]
    finish_reasons = Counter(i["finish_reason"] for i in answered)
    return {
        "providers": sorted({str(i["selected_provider"] or i["provider"]) for i in answered}),
        "snapshots": sorted({str(i["snapshot"]) for i in answered}),
        "service_tiers": sorted({str(i["service_tier"]) for i in answered}),
        "finish_reasons": dict(sorted(finish_reasons.items())),
        "content_filter": {
            "flag": bool(finish_reasons["content_filter"])
            or failure.get("reason") == "content_filtered",
            "completions_filtered": finish_reasons["content_filter"],
            "prompt_refused": failure.get("reason") == "content_filtered",
        },
        "source": "provider replies (openrouter_metadata, service_tier, finish_reason)",
    }


def usage_anomalies(record: dict, run_id: str) -> list:
    """Replies with contradictory token details, as the ledger recorded them (host-only)."""
    return [
        {
            "ticket": ticket,
            **{k: row["usage_anomaly"][k] for k in ("model", "generation_id", "provider")},
            "violations": row["usage_anomaly"]["violations"],
            "reported": row["usage_anomaly"]["reported"],
            "interpretations": row["usage_anomaly"]["interpretations"],
            "cost_verified": row["usage_anomaly"]["cost_verified"],
            "state": row["state"],
            "tokens_counted": row.get("tokens_counted"),
        }
        for ticket, row in record["tickets"].items()
        if row["run_id"] == run_id and "usage_anomaly" in row
    ]


def run_result(outcome: dict, run: Path, live_dir: Path, events: list) -> dict:
    cfg = config()
    domain, condition = outcome["domain"], outcome["condition"]
    record = read_json(live_dir / "ledger.json")
    tickets = [t for t in record["tickets"].values() if t["run_id"] == outcome["run_id"]]
    tokens, reported = usage_totals(events)
    failure = optional_json(run / "failure.json") or {}
    anomalies = usage_anomalies(record, outcome["run_id"])
    evaluation = optional_json(run / "independent-evaluation.json") or {}
    started = datetime.fromisoformat(outcome["created_utc"])
    finished = datetime.fromisoformat(outcome["finished_utc"])
    limits = cfg["proposed_limits"]
    return {
        "label": label(outcome),
        "run_id": outcome["run_id"],
        "position": outcome["position"],
        "stage": outcome["stage"],
        "domain": domain,
        "task_id": outcome["task_id"],
        "condition": condition,
        "attempt": outcome["attempt"],
        "retry": outcome["retry"],
        "status": outcome["status"],
        "natural_completion": outcome["status"] == "completed",
        "score": evaluation.get("score"),
        "evaluation_status": evaluation.get("status", "not_evaluated"),
        "content_missing": outcome["content_missing"],
        "cost_usd": {
            "spent": str(sum((Decimal(t["spent"]) for t in tickets), Decimal(0))),
            "unresolved_reserved": str(
                sum(
                    (Decimal(t["reserved"]) for t in tickets if t["state"] != "reconciled"),
                    Decimal(0),
                )
            ),
            "provider_reported": str(reported),
            "run_cap": limits["plain_run_usd" if condition == "plain" else "run_usd"][domain],
        },
        "tokens": tokens,
        "usage_anomaly_count": len(anomalies),
        "usage_anomalies": anomalies,
        "host_warnings": [w for w in record["warnings"] if w["run_id"] == outcome["run_id"]],
        "requests": {
            # Counted when the host admits a reservation, immediately before dispatch.
            "provider_requests": len(tickets),
            "reconciled": sum(t["state"] == "reconciled" for t in tickets),
            "usage_unknown": sum(t["state"] == "usage_unknown" for t in tickets),
            # None if the run was stopped before the ledger started it.
            "request_limit": (record["runs"].get(outcome["run_id"]) or {}).get("request_limit"),
            # A plain run sends one request; an RLM run dispatches up to this many at once.
            "provider_concurrency": 1 if condition == "plain" else cfg["provider_concurrency"],
            # v1.4: each request may run until the run deadline; the advisory is diagnostic only.
            "request_deadline": "run deadline",
            "request_advisory_seconds": cfg["request_advisory_seconds"][domain],
            "diagnostics": request_diagnostics(events),
            "provider_error_retries": provider_error_retries(
                request_diagnostics(events), cfg["provider_error_retry"]
            ),
        },
        "time": {
            "started_utc": outcome["created_utc"],
            "finished_utc": outcome["finished_utc"],
            "elapsed_seconds": round((finished - started).total_seconds(), 3),
            "deadline_seconds": limits["seconds"][domain],
            "worker_elapsed_seconds": (optional_json(run / "result.json") or {}).get(
                "elapsed_seconds"
            ),
        },
        "censoring": {
            "censored": outcome["status"] == "resource_censored",
            "category": outcome["status"],
            "reason": failure.get("reason"),
            "stop_class": outcome["stop_class"],
            "resources": failure.get("resources", {}),
        },
        "leak_found": outcome["leak_scan"]["leak_found"],
        "served": served(events, failure),
        "models": {
            "root": cfg["models"][domain]["root"],
            "helper": cfg["models"][domain]["helper"] if condition == "rlm" else None,
            "reasoning_effort": cfg["models"][domain]["reasoning_effort"],
        },
        "stage_tag": outcome["stage_tag"],
        "commit": outcome["head"],
        "config_sha256": sha((ROOT / "config.json").read_bytes()),
        "sources": {
            "status": "outcome.json",
            "score": "independent-evaluation.json",
            "cost and requests": ".local/live/ledger.json (tickets for this run)",
            "tokens and provider-reported cost": (
                "host.jsonl provider responses" if condition == "rlm" else "response.json"
            ),
            "time": "run lock created_utc and outcome finished_utc",
            "censoring": "failure.json",
            "served": "provider replies (host.jsonl or response.json)",
        },
    }


def visualizer_jsonl(trajectory: dict) -> str:
    """The file RLMLogger(log_dir=...) writes: one metadata line, then one line per iteration.

    The in-memory logger keeps no metadata timestamp, so the first iteration's stands in for it;
    the official visualizer does not read that field.
    """
    iterations = trajectory["iterations"]
    stamp = iterations[0]["timestamp"] if iterations else None
    entries = [{"type": "metadata", "timestamp": stamp, **trajectory["run_metadata"]}, *iterations]
    return "".join(json.dumps(entry) + "\n" for entry in entries)  # As json.dump in RLMLogger.


def request_line(requests: dict) -> str:
    rows = [r for r in requests["diagnostics"] if "elapsed_seconds" in r]
    advisory = requests["request_advisory_seconds"]
    line = f"each request until the run deadline; advisory {advisory} s (diagnostic only)"
    if not rows:
        return line + "; no request timing recorded"
    over = sum(bool(r.get("advisory_exceeded")) for r in rows)
    longest = max(r["elapsed_seconds"] for r in rows)
    return line + f"; longest request {longest} s; {over} over the advisory"


def retry_line(retries: dict) -> str:
    line = (
        f"{retries['retries']} retried, {retries['eligible_errors']} eligible error(s) "
        f"(allowance {retries['allowed_per_request']} per request, {retries['allowed_per_run']} "
        f"per run; fixed {retries['delay_seconds']} s delay)"
    )
    pairs = "; ".join(f"`{p['ticket']}` retried `{p['retry_of']}`" for p in retries["retry_pairs"])
    return line + (f": {pairs}" if pairs else "")


def summary(result: dict) -> str:
    tokens, cost, time, censoring = (
        result["tokens"],
        result["cost_usd"],
        result["time"],
        result["censoring"],
    )
    retry = result["retry"]
    censored = f"censored ({censoring['reason']})" if censoring["censored"] else "not censored"
    anomalies = "none"
    if result["usage_anomalies"]:
        anomalies = f"{result['usage_anomaly_count']}: " + "; ".join(
            f"{a['ticket']} ({a['model']}, {a['provider']}): {', '.join(a['violations'])}; "
            + (
                f"cost {a['reported']['cost']} verified at RATES; reconciled"
                if a["cost_verified"]
                else "cost not verified; reservation held, run stopped"
            )
            for a in result["usage_anomalies"]
        )
        anomalies += ". Host-only; reported values unchanged"
    requests = result["requests"]
    served = result["served"]
    filtered = served["content_filter"]
    content_filter = (
        f"FLAGGED: {filtered['completions_filtered']} completion(s) ended with "
        f"finish_reason content_filter; prompt refused: {filtered['prompt_refused']}. "
        "A provider safety filter, not a strategy fault"
        if filtered["flag"]
        else "none"
    )
    facts = [
        ("Label", result["label"]),
        ("Run ID", f"`{result['run_id']}`"),
        ("Position", f"{result['position']} of 30"),
        ("Stage", result["stage"]),
        ("Task", f"{result['domain']} `{result['task_id']}`"),
        ("Condition", result["condition"]),
        (
            "Attempt",
            result["attempt"]
            if retry is None
            else f"{result['attempt']} (retry of `{retry['retry_of']}`; reason {retry['reason']})",
        ),
        ("Root model", result["models"]["root"]),
        ("Helper model", result["models"]["helper"] or "not used (plain run)"),
        ("Reasoning effort", result["models"]["reasoning_effort"]),
        ("Started (UTC)", time["started_utc"]),
        ("Finished (UTC)", time["finished_utc"]),
        ("Stage tag / commit", f"`{result['stage_tag']}` / `{result['commit']}`"),
        ("Status", result["status"]),
        ("Score", "not scored" if result["score"] is None else result["score"]),
        ("Evaluation status", result["evaluation_status"]),
        ("Content missing", result["content_missing"]),
        (
            "Cost (USD)",
            f"spent {cost['spent']}; unresolved reserved {cost['unresolved_reserved']}; "
            f"provider-reported {cost['provider_reported']}; run cap {cost['run_cap']}",
        ),
        (
            "Tokens",
            f"prompt {tokens['prompt']}; completion {tokens['completion']} "
            f"(reasoning {tokens['reasoning']}); cached {tokens['cached']}; "
            f"total {tokens['total']}"
            + (
                " (provider-reported sums, including anomalous replies; see usage_anomalies)"
                if result["usage_anomalies"]
                else ""
            ),
        ),
        ("Usage metadata anomalies", anomalies),
        (
            "Provider requests",
            f"{requests['provider_requests']} (limit {requests['request_limit']}; "
            f"up to {requests['provider_concurrency']} at once)",
        ),
        ("Time", f"{time['elapsed_seconds']} s of {time['deadline_seconds']} s deadline"),
        ("Request deadline", request_line(requests)),
        ("Provider-error retries", retry_line(requests["provider_error_retries"])),
        ("Censoring", censored),
        ("Stop class", censoring["stop_class"] or "none (no host stop)"),
        (
            "Served by",
            f"{', '.join(served['providers']) or 'no model reply'}; "
            f"snapshot {', '.join(served['snapshots']) or 'none'}; "
            f"tier {', '.join(served['service_tiers']) or 'none'}",
        ),
        ("Content filter", content_filter),
        ("Leak found", result["leak_found"]),
        (
            "Visualizer file",
            result["visualizer_file"]
            or "not written: no native trajectory saved (plain run, or the RLM did not return)",
        ),
    ]
    lines = [
        f"# {result['label']}",
        "",
        "The facts below were filled in automatically from the saved run records.",
        "The headed sections after them are for the owner's analysis.",
        "",
        "| Field | Value |",
        "|---|---|",
        *[f"| {name} | {value} |" for name, value in facts],
        "",
    ]
    for section in SECTIONS:
        lines += [f"## {section}", ""]
        if section == "Faults":
            for fault in FAULT_LABELS:
                lines += [f"### {fault}", ""]
    return "\n".join(lines)


def write_text(path: Path, text: str) -> None:
    # newline="" keeps the saved text byte-for-byte; no CRLF translation on Windows.
    path.write_text(text, encoding="utf-8", newline="")


def build_pack(outcome: dict, console: list[str], live_dir: Path, pack_root: Path) -> Path:
    """Read saved records only; write a new, never-overwritten pack folder."""
    run = LOCAL / "runs" / outcome["run_id"]
    pack = pack_root / label(outcome)
    pack.mkdir(parents=True, exist_ok=False)
    task = load_task(outcome["domain"], outcome["task_id"])  # Public inputs only.
    worker, host = jsonl(run / "worker.jsonl"), host_events(run, outcome["condition"])
    worker_result = (optional_json(run / "result.json") or {}).get("response") or {}
    trajectory = (worker_result.get("result") or {}).get("trajectory")
    result = run_result(outcome, run, live_dir, host)
    result["visualizer_file"] = None
    if trajectory is not None:
        result["visualizer_file"] = "rlm_visualizer.jsonl"
        write_text(pack / "rlm_visualizer.jsonl", visualizer_jsonl(trajectory))
    write_text(pack / "console.txt", "\n".join(console) + "\n")
    write_text(pack / "query.txt", task["query"])
    write_text(pack / "context.txt", task["context"])
    write_text(pack / "output.txt", final_output(run, outcome["condition"]) or "")
    write_text(
        pack / "trace.jsonl",
        "".join(
            json.dumps({"source": source, "event": event}, ensure_ascii=False) + "\n"
            for source, events in (("worker", worker), ("host", host))
            for event in events
        ),
    )
    write_json(
        pack / "trace.pretty.json",
        {
            "run_id": outcome["run_id"],
            "ordering": ORDERING,
            "worker_events": worker,
            "host_events": host,
            "native_trajectory": trajectory,
        },
    )
    write_json(pack / "result.json", result)
    write_json(
        pack / "evaluation.json",
        optional_json(run / "independent-evaluation.json")
        or {"status": "not_evaluated", "reason": outcome["status"]},
    )
    write_text(pack / "summary.md", summary(result))
    write_text(
        pack / "SHA256SUMS.txt",
        "".join(
            f"{sha(path.read_bytes())}  {path.name}\n"
            for path in sorted(pack.iterdir())
            if path.name != "SHA256SUMS.txt"
        ),
    )
    return pack
