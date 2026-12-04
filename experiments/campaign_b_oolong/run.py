"""One explicitly authorized future live action; preparation never accesses a key."""

import argparse
import json
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path

from experiments.campaign_b_oolong import runtime
from experiments.campaign_b_oolong.prepare import source_identity
from experiments.official_baseline_h2_h5_h6.common import sha
from experiments.official_baseline_h2_h5_h6.preflight_attempt_two import read_parent_key
from experiments.official_baseline_h2_h5_h6.runners import broker
from experiments.official_baseline_h2_h5_h6.runners.budget import Ledger, Limits
from experiments.official_baseline_h2_h5_h6.runners.pilot_policy import input_bound, verify_usage


def policy() -> dict:
    paths = (
        list(runtime.ROOT.glob("*.py"))
        + [
            runtime.ROOT / "config.json",
            runtime.ROOT / "researcher/manifest.json",
            runtime.ROOT / "researcher/upstream_eval.py",
            runtime.ROOT / "researcher/assessment-amendment.json",
            runtime.ROOT / "researcher/semantic-source-verification.json",
            runtime.ROOT / "results/windows-stage.json",
        ]
        + list((runtime.ROOT / "runners").glob("*.py"))
    )
    files = {p.relative_to(runtime.ROOT).as_posix(): sha(p.read_bytes()) for p in paths}
    paths_a = json.loads((runtime.ROOT / "researcher/protected-before.json").read_text())
    if source_identity() != paths_a:
        raise ValueError("Official source or Campaign A changed")
    for task_id in runtime.config()["run_order"]:
        runtime.load_task(task_id)
        manifest = json.loads(
            (runtime.ROOT / "researcher/manifest.json").read_text(encoding="utf-8")
        )
        entry = manifest["tasks"][task_id]
        for suffix, field in (("source", "source_row_sha256"), ("oracle", "oracle_sha256")):
            raw = (runtime.ROOT / "researcher" / f"{task_id}.{suffix}.json").read_bytes()
            if sha(raw) != entry[field]:
                raise ValueError("Frozen source row or independent oracle changed")
    value = {
        "files": files,
        "protected_source_identity": sha(json.dumps(paths_a, sort_keys=True).encode()),
        "rates": {k: asdict(v) for k, v in runtime.RATES.items()},
        "limits": asdict(runtime.limits()),
        "provider": "OpenAI only; no fallback",
    }
    return {
        "policy_sha256": sha(json.dumps(value, sort_keys=True, default=str).encode()),
        "identity": json.loads(json.dumps(value, default=str)),
    }


def readiness() -> dict:
    current = policy()
    freeze = runtime.ROOT / "researcher/freeze.json"
    if not freeze.exists() or json.loads(freeze.read_text()) != current:
        raise ValueError("Missing or changed preparation freeze")
    runtime.prepare_stage()
    return current


def approval(path: str | None, purpose: str, digest: str) -> dict:
    if not path:
        raise ValueError("Separate explicit authorization receipt required")
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if (
        value.get("purpose") != purpose
        or value.get("policy_sha256") != digest
        or not value.get("authorized_by")
        or not value.get("authorization_reference")
    ):
        raise ValueError("Authorization purpose, identity or provenance mismatch")
    return value


def validate_review_readiness(reviews: dict, digest: str) -> None:
    """Enforce B's approved AI assessment provenance without claiming human review."""
    if (
        reviews.get("policy_sha256") != digest
        or reviews.get("amendment_id") != "campaign-b-ai-assessment-2026-11-27-v1"
        or reviews.get("assessment_method") != "ai_assisted_chronological_with_human_adjudication"
        or reviews.get("workflow_approved_by_user") is not True
        or reviews.get("human_semantic_approval_complete") is not True
        or not reviews.get("human_semantic_approval_reference")
        or not reviews.get("evidence_custodian")
        or not reviews.get("human_final_adjudicator")
        or not reviews.get("h2_conversation_id")
        or not reviews.get("h6_conversation_id")
        or reviews["h2_conversation_id"] == reviews["h6_conversation_id"]
        or reviews.get("prefix_access_control_ready") is not True
    ):
        raise ValueError(
            "Human semantic acceptance or AI chronological-assessment readiness unresolved"
        )


def verify_provider(receipt: dict, digest: str):
    target = runtime.ROOT / "results/provider-verification.json"
    if target.exists():
        raise ValueError("Provider verification already attempted; no automatic retry")
    cap = Decimal("0.55")
    if Decimal(str(receipt.get("maximum_usd", "0"))) != cap:
        raise ValueError("Provider verification requires a separate $0.55 maximum")
    ledger = Ledger(runtime.RATES, Limits(run_usd=cap, campaign_usd=cap, attempts=2, seconds=600))
    ledger.start("B-provider-verification")
    record = {
        "policy_sha256": digest,
        "authorization": receipt,
        "verified": False,
        "responses": [],
        "ledger": ledger.snapshot(),
    }
    broker.atomic_record(target, record)
    key, transport = "", None
    try:
        key = read_parent_key(runtime.REPO / ".env")
        transport = broker.OpenRouterHTTP(key)
        with runtime.scope():
            for model in runtime.MODELS:
                body = runtime.routed_body(
                    {
                        "model": model,
                        "messages": [
                            {
                                "role": "user",
                                "content": "Compute 17 * 19. Reply with only the integer.",
                            }
                        ],
                        "max_completion_tokens": 32768,
                        "reasoning": {"effort": "medium"},
                    }
                )
                ticket = ledger.admit(
                    "B-provider-verification", model, input_bound(model, body["messages"]), 32768
                )
                record["ledger"] = ledger.snapshot()
                broker.atomic_record(target, record)
                result = transport(body, 300)
                record["responses"].append({"request": body, "response": result})
                # Preserve raw response and reservation before telemetry validation.
                broker.atomic_record(target, record)
                check = verify_usage(result, model, ledger.tickets[ticket])
                if result["choices"][0]["message"]["content"].strip() != "323":
                    raise ValueError("Provider verification response mismatch")
                usage = result["usage"]
                ledger.reconcile(
                    ticket,
                    usage["prompt_tokens"],
                    usage["completion_tokens"],
                    Decimal(str(usage["cost"])),
                )
                record["responses"][-1]["verification"] = check
            record["verified"] = True
    finally:
        if transport:
            transport.api_key = ""
        key = ""
        record["ledger"] = ledger.snapshot()
        broker.atomic_record(target, record)


def execute(task_id: str, receipt: dict, digest: str):
    cfg = runtime.config()
    if not receipt.get("approve_two_whole_context_counts"):
        raise ValueError(
            "Published temporal task unavailable; explicit substitution decision required"
        )
    if Decimal(str(receipt.get("maximum_run_usd", "0"))) != Decimal(cfg["per_run_usd"]):
        raise ValueError("Explicit $5 run ceiling required")
    reviews = json.loads((runtime.ROOT / "researcher/review-readiness.json").read_text())
    validate_review_readiness(reviews, digest)
    checked = json.loads((runtime.ROOT / "results/provider-verification.json").read_text())
    if not checked["verified"] or checked["policy_sha256"] != digest:
        raise ValueError("Provider verification missing or stale")
    state = runtime.ROOT / "results/stage-one.json"
    ledger = Ledger(runtime.RATES, runtime.limits(), rates_kind="public-prices-2026-11-27")
    saved = {"policy_sha256": digest, "records": [], "active_run": None}
    if state.exists():
        saved = json.loads(state.read_text())
        if saved["policy_sha256"] != digest or saved["active_run"]:
            raise ValueError("Changed/interrupted campaign requires review")
        ledger.restore(saved["ledger"])
    if any(Decimal(t["reserved"]) for t in ledger.snapshot()["tickets"].values()):
        raise ValueError("Unresolved B provider exposure")
    if any(r["status"] != "completed" or not all(r["cleanup"].values()) for r in saved["records"]):
        raise ValueError("Prior interruption or cleanup requires checkpoint review; no replacement")
    position = len(saved["records"])
    if position >= 2 or cfg["run_order"][position] != task_id:
        raise ValueError("Run order mismatch or stage complete")
    key, transport = "", None
    lock = state.with_suffix(".lock")
    with lock.open("x", encoding="utf-8") as stream:
        stream.write(task_id)
    try:
        saved["active_run"] = task_id
        saved["ledger"] = ledger.snapshot()
        broker.atomic_record(state, saved)
        key = read_parent_key(runtime.REPO / ".env")
        transport = broker.OpenRouterHTTP(key)
        transport.pilot_policy_revision = "campaign-b-medium-1"
        context, query = runtime.load_task(task_id)
        with runtime.scope():
            record = broker.run_isolated(context, query, ledger, transport, input_bound)
        record.update(
            {
                "task_id": task_id,
                "policy_sha256": digest,
                "authorization": receipt,
                "assessment_status": "awaiting_prefix_and_outcome_review",
            }
        )
        broker.atomic_record(runtime.ROOT / "results/broker" / (record["run_id"] + ".json"), record)
        if record["status"] == "completed":
            from experiments.campaign_b_oolong.score import score

            actual = record["result"]["response"]["result"]["response"]
            broker.atomic_record(
                runtime.ROOT / "researcher" / (task_id + ".score.json"), score(task_id, actual)
            )
        saved["records"].append(
            {
                "task_id": task_id,
                "run_id": record["run_id"],
                "status": record["status"],
                "cleanup": record["cleanup"],
            }
        )
        saved["active_run"] = None
        saved["ledger"] = ledger.snapshot()
        broker.atomic_record(state, saved)
        print(
            json.dumps(
                {
                    "task_id": task_id,
                    "status": record["status"],
                    "reason": record["reason"],
                    "run_id": record["run_id"],
                }
            )
        )
    finally:
        if transport:
            transport.api_key = ""
        key = ""
        lock.unlink()


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--verify-provider", action="store_true")
    mode.add_argument("--authorize-run", choices=("B-O1", "B-O2"))
    parser.add_argument("--approval")
    args = parser.parse_args()
    try:
        value = readiness()
        digest = value["policy_sha256"]
        if args.prepare:
            print(
                json.dumps(
                    {
                        "status": "offline_prepared_live_blocked",
                        "policy_sha256": digest,
                        "credential_access": False,
                        "provider_requests": 0,
                        "blockers": [
                            "authorized provider verification",
                            "explicit human semantic acceptance",
                            "separate H2/H6 AI conversation and custodian access readiness",
                            "exact-run authorization",
                        ],
                    }
                )
            )
        elif args.verify_provider:
            verify_provider(approval(args.approval, "B-provider-verification", digest), digest)
        else:
            execute(args.authorize_run, approval(args.approval, args.authorize_run, digest), digest)
    except (Exception, KeyboardInterrupt) as exc:
        print(json.dumps({"status": "stopped", "failure_type": type(exc).__name__}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
