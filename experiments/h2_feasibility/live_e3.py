"""Two explicitly authorized observation-only E3 trajectories; no automatic replay.

Credentials stay in this host process. The verified worker keeps its offline guard,
uses a mailbox transport and never receives credentials or benchmark answers.
"""

import argparse
import http.client
import json
from decimal import Decimal

from experiments.official_baseline_h2_h5_h6.preflight_attempt_two import read_parent_key

from . import e3
from .common import REPO, ROOT, baseline_identity, digest, historical_hashes, preservation

STATE = ROOT / "results/e3-live.json"


def get_json(path: str, key: str = "") -> dict:
    """One bounded GET, without retries or printing credential-bearing exceptions."""
    connection = http.client.HTTPSConnection("openrouter.ai", timeout=30)
    try:
        headers = {"Authorization": "Bearer " + key} if key else {}
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        raw = response.read(8 * 1024 * 1024 + 1)
        if response.status != 200 or len(raw) > 8 * 1024 * 1024:
            raise ValueError(f"Account/model metadata GET status {response.status}")
        return json.loads(raw)
    finally:
        connection.close()


def account_check(key: str) -> dict:
    models = get_json("/api/v1/models")["data"]
    prices = {}
    for model in e3.MODELS:
        row = next(item for item in models if item["id"] == model)
        expected = e3.RATES[model]
        incoming = Decimal(row["pricing"]["prompt"]) * 1000000
        outgoing = Decimal(row["pricing"]["completion"]) * 1000000
        if incoming != expected.input_per_million or outgoing != expected.output_per_million:
            raise ValueError("Prepared model pricing changed; no substitutions permitted")
        prices[model] = {"input_per_million": str(incoming), "output_per_million": str(outgoing)}
    credits = get_json("/api/v1/credits", key)["data"]
    key_info = get_json("/api/v1/key", key)["data"]
    remaining = Decimal(str(credits["total_credits"])) - Decimal(str(credits["total_usage"]))
    key_remaining = key_info.get("limit_remaining")
    effective = (
        min(remaining, Decimal(str(key_remaining))) if key_remaining is not None else remaining
    )
    required = e3.RATES[e3.MODELS[0]].cost(24000, 8192) * e3.LIMITS.margin * 8 * 2
    return {
        "available_account_usd": str(remaining),
        "key_limit_remaining_usd": None if key_remaining is None else str(key_remaining),
        "required_reserved_upper_usd": str(required),
        "sufficient": effective >= required,
        "public_prices": prices,
        "metadata_gets": 3,
        "model_requests": 0,
    }


def run() -> None:
    if STATE.exists() or STATE.with_suffix(".lock").exists():
        raise ValueError("E3 already started or recorded; no automatic retries")
    before, identity = historical_hashes(), baseline_identity()
    ready_path = ROOT / "results/e3-readiness.json"
    ready = json.loads(ready_path.read_text())
    overlays = {
        name: digest((ROOT / "runners" / name).read_bytes())
        for name in ("observe.py", "broker_client.py")
    }
    if overlays != ready["worker_overlay_hashes"] or not e3.verified_deployment(overlays):
        raise ValueError("Prepared worker/deployment identity mismatch")
    if ready["config"] != e3.CONFIG:
        raise ValueError("Prepared execution configuration changed")
    with e3.scope():
        e3.windows_boundary.verify_stage(
            json.loads((ROOT / "results/windows-stage.json").read_text())
        )
    state = {
        "status": "account_check",
        "identity": identity,
        "authorization": "User explicitly authorized E3-R01 plain and E3-R02 iterative child on 2026-12-05, subject to admission and balance; observation-only; no retries/substitutions.",
        "prepared_conditions_sha256": digest(ready_path.read_bytes()),
        "worker_overlay_hashes": overlays,
        "records": [],
        "active": None,
        "observation_only": True,
        "rootcheck_intervention": False,
        "credential_source": "project .env OPENROUTER_API_KEY; host process only",
    }
    key, transport = "", None
    ledger = e3.Ledger(e3.RATES, e3.LIMITS, rates_kind="public-prices-2026-12-05-E3")
    try:
        key = read_parent_key(REPO / ".env")
        state["account_admission"] = account_check(key)
        if not state["account_admission"]["sufficient"]:
            state["status"] = "insufficient_balance_no_execution"
            return
        with STATE.with_suffix(".lock").open("x", encoding="utf-8") as lock:
            lock.write("E3-R01 then E3-R02; no automatic replay\n")
        transport = e3.broker.OpenRouterHTTP(key)
        transport.pilot_policy_revision = "h2-E3-authorized-observation-only-v1"
        print(
            json.dumps(
                {
                    "status": "admitted",
                    "balance_sufficient": True,
                    "maximum_total_reserved_usd": state["account_admission"][
                        "required_reserved_upper_usd"
                    ],
                }
            ),
            flush=True,
        )
        for label, task in zip(("E3-R01", "E3-R02"), ready["tasks"], strict=True):
            state["status"], state["active"] = "running", label
            state["ledger"] = ledger.snapshot()
            e3.broker.atomic_record(STATE, state)
            print(json.dumps({"trajectory": label, "status": "starting"}), flush=True)
            with e3.scope():
                record = e3.broker.run_isolated(
                    task["context"], task["query"], ledger, transport, e3.pilot_policy.input_bound
                )
            state["records"].append(
                {
                    "trajectory": label,
                    "prepared_task": task["id"],
                    "broker_run_id": record["run_id"],
                    "status": record["status"],
                    "reason": record["reason"],
                    "cleanup": record["cleanup"],
                    "requests": len(record["provider_records"]),
                }
            )
            state["ledger"], state["active"] = ledger.snapshot(), None
            e3.broker.atomic_record(STATE, state)
            print(json.dumps(state["records"][-1]), flush=True)
            if record["status"] != "completed" or not all(record["cleanup"].values()):
                state["status"] = "stopped_after_incomplete_trajectory"
                break
            if any(ticket["reserved"] != "0" for ticket in state["ledger"]["tickets"].values()):
                raise ValueError("Unresolved provider exposure; do not dispatch another trajectory")
        else:
            state["status"] = "two_trajectories_completed"
    except (Exception, KeyboardInterrupt) as exc:
        state["status"] = "stopped"
        state["failure_type"] = type(exc).__name__
        # Credential/parser/HTTP exceptions are never printed or serialized verbatim.
    finally:
        if transport is not None:
            transport.api_key = ""
        key = ""
        state["ledger"] = ledger.snapshot()
        state["preservation"] = preservation(before)
        e3.broker.atomic_record(STATE, state)
        print(
            json.dumps(
                {
                    "status": state["status"],
                    "trajectories_recorded": len(state["records"]),
                    "failure_type": state.get("failure_type"),
                    "exposure_usd": state["ledger"]["campaign_exposure_usd"],
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute-authorized-E3", action="store_true", required=True)
    parser.parse_args()
    run()
