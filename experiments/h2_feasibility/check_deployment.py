"""Canned deployment check only; never executes the E3 task conditions or HTTP."""

import json
import shutil
from pathlib import Path

from experiments.official_baseline_h2_h5_h6.runners.offline_guard import install

install()

from . import e3  # noqa: E402
from .common import REPO, ROOT, historical_hashes, preservation, write_json  # noqa: E402


class CannedTransport:
    synthetic = True
    policy_revision = "H2-preparation-canned-no-provider"

    def __call__(self, body: dict, timeout: float) -> dict:
        assert timeout > 0
        e3.routed_body(body)
        messages = body["messages"]
        if len(messages) == 1:
            content = "CANNED_LEAF"
        elif "DEPLOY_CHILD" in messages[1]["content"]:
            content = "```repl\nleaf = rlm_query('DEPLOY_LEAF', 'sentinel')\nanswer['content'] = leaf\nanswer['ready'] = True\n```"
        else:
            protected = str(ROOT / "results/e1.json")
            content = (
                "```repl\nimport builtins\n"
                f"try:\n    open({protected!r}).read()\n"
                "except builtins.PermissionError:\n    print('RESEARCH_ARTIFACT_DENIED')\n"
                "else:\n    raise RuntimeError('Unexpected researcher-file access')\n"
                "a = llm_query('DEPLOY_PLAIN', model='openai/gpt-5-mini')\n"
                "b = rlm_query('DEPLOY_CHILD', 'sentinel', model='openai/gpt-5-mini')\n"
                "answer['content'] = 'DEPLOYMENT_ONLY'\nanswer['ready'] = True\n```"
            )
        return {
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        }


def run() -> None:
    before = historical_hashes()
    old_stage = json.loads(
        (REPO / "experiments/official_baseline_h2_h5_h6/results/windows-stage.json").read_text()
    )
    e3.windows_boundary.verify_stage(old_stage)
    stage_root = (ROOT / "isolation-staging/base").resolve()
    assert stage_root.is_relative_to(ROOT.resolve())
    if not stage_root.exists():
        shutil.copytree(Path(old_stage["root"]) / "payload", stage_root / "payload")
    stage = {**old_stage, "root": str(stage_root), "profile_registered": False}
    with e3.scope():
        e3.windows_boundary.verify_stage(stage)
    write_json(ROOT / "results/windows-stage.json", stage)
    # The existing broker reads study-specific overlays from WORKSPACE/runners.
    for name in ("observe.py", "broker_client.py"):
        assert (ROOT / "runners" / name).is_file(), "Run offline E3 preparation first"
    with e3.scope():
        record = e3.broker.run_isolated(
            "deployment sentinel; not an E3 task",
            "deployment sentinel root",
            e3.Ledger(e3.RATES, e3.LIMITS, rates_kind="canned-not-billed"),
            CannedTransport(),
            e3.pilot_policy.input_bound,
        )
    requests = record["provider_records"]
    events = record["observed_prefix"]
    checks = {
        "completed": record["status"] == "completed",
        "all_cleanup": all(record["cleanup"].values()),
        "routing": [r["body"]["model"] for r in requests]
        == [e3.MODELS[0], e3.MODELS[1], e3.MODELS[1], e3.MODELS[1]],
        "every_request_accounted": len(requests) == len(record["ledger"]["tickets"]) == 4,
        "researcher_read_denied": any(
            "RESEARCH_ARTIFACT_DENIED" in e.get("stdout", "") for e in events
        ),
        "depth_fallback": any(e.get("route") == "depth_limit_plain" for e in events),
        "two_environment_identities": len(
            [e for e in events if e["kind"] == "environment_identity"]
        )
        == 2,
    }
    output = {
        "kind": "canned deployment check, not E3",
        "live_requests": 0,
        "checks": checks,
        "record_path": str(ROOT / "results/broker" / (record["run_id"] + ".json")),
        "status": record["status"],
        "reason": record["reason"],
        "preservation": preservation(before),
    }
    write_json(ROOT / "results/deployment-check.json", output)
    print(json.dumps(output))
    assert all(checks.values()), "Inspect deployment record; no live execution permitted"
    readiness_path = ROOT / "results/e3-readiness.json"
    readiness = json.loads(readiness_path.read_text())
    readiness["new_stage_launched"] = "canned deployment sentinel only; no E3 task/model"
    readiness["readiness"] = (
        "Prepared for separate E3 authorization; canned isolated transport/routing/accounting checks passed. Live provider behavior remains untested."
    )
    readiness["deployment_check"] = "results/deployment-check.json"
    readiness["before_live_dispatch"] = [
        x
        for x in readiness["before_live_dispatch"]
        if not x.startswith("Perform offline staged-worker")
    ]
    write_json(readiness_path, readiness)


if __name__ == "__main__":
    run()
