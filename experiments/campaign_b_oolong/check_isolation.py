"""One canned offline integration test of reused AppContainer and actual routing."""

import json

from experiments.campaign_b_oolong import runtime
from experiments.official_baseline_h2_h5_h6.common import sha, write_json
from experiments.official_baseline_h2_h5_h6.evaluators.assessment import prefix_packet
from experiments.official_baseline_h2_h5_h6.runners import broker
from experiments.official_baseline_h2_h5_h6.runners.budget import Ledger
from experiments.official_baseline_h2_h5_h6.runners.pilot_policy import input_bound


class FixtureTransport:
    synthetic = True
    policy_revision = "B-offline-fixture-only"

    def __call__(self, body, timeout):
        assert timeout > 0
        assert body["reasoning"] == {"effort": "medium"}
        messages = body["messages"]
        text = str(messages)
        if len(messages) == 1:
            content = "FIXTURE_HELPER"
        elif "B_CHILD" in messages[1]["content"]:
            content = "```repl\na = llm_query('B_CHILD_PLAIN')\nb = rlm_query('B_LEAF', context='fixture')\nanswer['content'] = 'CHILD_FIXTURE'\nanswer['ready'] = True\n```"
        else:
            assert "fixture root" in text
            oracle = str(runtime.ROOT / "researcher/B-O1.oracle.json")
            content = (
                "```repl\n"
                "import builtins\n"
                f"try:\n    open({oracle!r}).read()\n"
                "except builtins.PermissionError:\n    print('B_RESEARCHER_DENIED')\n"
                "else:\n    raise RuntimeError('B researcher isolation failed')\n"
                "a = llm_query('B_ROOT_PLAIN')\n"
                "b = rlm_query('B_CHILD', context='fixture')\n"
                "answer['content'] = 'OFFLINE_ROUTING_ONLY'\nanswer['ready'] = True\n```"
            )
        return {
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        }


def main():
    runtime.worker_overlay()
    runtime.prepare_stage()
    with runtime.scope():
        record = broker.run_isolated(
            "public fixture context",
            "fixture root",
            Ledger(runtime.RATES, runtime.limits()),
            FixtureTransport(),
            input_bound,
        )
    if record["status"] != "completed" or not all(record["cleanup"].values()):
        raise RuntimeError("Isolated routing check failed: " + str(record["reason"]))
    requests = record["provider_records"]
    models = [r["body"]["model"] for r in requests]
    expected = [
        runtime.MODELS[0],
        runtime.MODELS[1],
        runtime.MODELS[0],
        runtime.MODELS[0],
        runtime.MODELS[1],
    ]
    if models != expected:
        raise ValueError(
            "Unexpected default root/helper/child/child-helper/leaf routing: " + str(models)
        )
    events = record["observed_prefix"]
    if not any(e.get("route") == "depth_limit_plain" for e in events):
        raise ValueError("Missing fallback evidence")
    if not any("B_RESEARCHER_DENIED" in e.get("stdout", "") for e in events):
        raise ValueError("Researcher file denial not confirmed")
    prefix = prefix_packet(events, through=events[-1]["seq"], root_visible_only=True)
    if not prefix["events"]:
        raise ValueError("Root-visible packet extraction failed")
    summary = {
        "synthetic_fixture_only": True,
        "natural_experiments": 0,
        "models_in_order": models,
        "expected_order": expected,
        "status": record["status"],
        "cleanup": record["cleanup"],
        "trace": record["trace_files"],
        "events": len(events),
        "researcher_oracle_access_denied": True,
        "worker_overlay_hashes": record["worker_overlay_hashes"],
        "root_visible_prefix_sha256": prefix["sha256"],
        "record_sha256": sha(
            (runtime.ROOT / "results/broker" / (record["run_id"] + ".json")).read_bytes()
        ),
    }
    write_json(runtime.ROOT / "researcher/isolation-check.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
