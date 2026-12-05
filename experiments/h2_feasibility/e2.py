"""Four sequential scripted runtime executions, with experimental in-memory wrappers.

The historical mock module installs its offline guard before importing RLM. Only
literal loopback sockets are permitted. Programs and responses are researcher-written.
No claim of autonomous recovery, adversarial enforcement or process isolation is made.
"""

import json
from contextlib import ExitStack
from unittest.mock import patch

from experiments.official_baseline_h2_h5_h6.runners.mock import Script, SyntheticLM
from experiments.official_baseline_h2_h5_h6.runners.observe import NODE, Observer
from rlm.core import rlm as core
from rlm.environments.local_repl import LocalREPL
from rlm.logger import RLMLogger

from ..official_baseline_h2_h5_h6.fixtures.programs import Fixture, block, finish
from .checks import DUPLICATE, EXTRACTION_CONTRACT, SOURCE, VALID, extraction
from .common import ROOT, baseline_identity, historical_hashes, preservation, write_json

CHILD = "H2_CHILD: Extract all current records with exact qty and source_id. Inspect context in one Python turn, then compute in a subsequent turn. Return only records JSON."
CHILD_FIRST = block(
    "child_marker = 'child-local'\nprint('CHILD_INSPECT', len(context), child_marker)"
)
CHILD_VALID = block(
    "import json\nrecords = {r['id']: {'qty': r['qty'], 'source_id': r['source_id']} for r in context if r['scope'] == 'current'}\n"
    + finish("json.dumps({'records': records})")
)
ACK = block(
    "print('SCRIPTED_FEEDBACK_ACK')\n" + finish("'scripted acknowledgement; no repair claim'")
)


def fixtures() -> list[Fixture]:
    valid = block(
        f"import json\nraw = rlm_query({CHILD!r}, context, model='script-child')\nparsed = json.loads(raw)\nmark('consumer', parsed)\nprint('PARENT_CONSUMED', len(parsed['records']))"
    )
    fallback = block(
        "raw = rlm_query('H2_LEAF extraction', context)\nmark('fallback_consumer', raw)\n"
        + finish("raw")
    )
    plain = (
        block("effects = []\nprint('INIT')")
        + "\n"
        + block(
            "import json\n"
            "raw = llm_query('H2_OBSERVE extraction')\n"
            "parsed = json.loads(raw)\nmark('consumer_observed', parsed['records']['S1'])\n"
            "effects.append('before-caught-interruption')\n"
            "try:\n    rejected = llm_query('H2_RAISE extraction')\n    mark('forbidden_consumer', rejected)\n"
            "except ValueError as exc:\n    print('CAUGHT', str(exc))\n    mark('caught_interruption', str(exc))\n"
            "mark('bypass_reuse', json.loads(raw)['records']['S1'])\n"
            "error_text = llm_query('H2_PROVIDER_ERROR')\nmark('error_text_consumer', error_text)\n"
            "effects.append('before-uncaught-interruption')\n"
            "llm_query('H2_UNCAUGHT extraction')\nmark('forbidden_after_uncaught', True)"
        )
    )
    child = (
        block("effects = []\nprint('INIT')")
        + "\n"
        + block(
            f"effects.append('before-child')\nraw = rlm_query({CHILD!r}, context, model='script-child')\n"
            "mark('child_error_text_consumer', raw)\nprint(raw)\n"
            "import json\ntry:\n    json.loads(raw)\nexcept ValueError as exc:\n    mark('caught_parse_error', str(exc))\n"
            "effects.append('continued-after-child')\nmark('continued', effects)"
        )
    )
    return [
        Fixture(
            "genuine_iterative_child",
            [valid, ACK],
            "scripted acknowledgement; no repair claim",
            children={"H2_CHILD": [CHILD_FIRST, CHILD_VALID]},
            iterations=3,
        ),
        Fixture("depth_limit_fallback", [fallback], VALID, plain={"H2_LEAF": VALID}, iterations=3),
        Fixture(
            "invalid_plain_return",
            [plain, ACK],
            "scripted acknowledgement; no repair claim",
            plain={
                "H2_OBSERVE": DUPLICATE,
                "H2_RAISE": DUPLICATE,
                "H2_UNCAUGHT": DUPLICATE,
                "H2_PROVIDER_ERROR": "!ERROR",
            },
            iterations=3,
        ),
        Fixture(
            "invalid_child_return",
            [child, ACK],
            "scripted acknowledgement; no repair claim",
            children={"H2_CHILD": [CHILD_FIRST, block(finish(repr(DUPLICATE)))]},
            iterations=3,
        ),
    ]


def execute(fixture: Fixture) -> dict:
    observer = Observer()
    script = Script(fixture, observer)
    logger = RLMLogger()
    observer.install()
    environments = []

    def mark(name, value):
        observer.emit("probe", name=name, value=value)

    def inspect(raw: str, location: str) -> None:
        findings = extraction(EXTRACTION_CONTRACT, SOURCE, raw)
        observer.emit(
            "outcome_check",
            location=location,
            raw=raw,
            findings=findings,
            contract_ref="prospective_contract",
            source_ref="synthetic-current-v1",
        )

    def client(backend, kwargs):
        return SyntheticLM(kwargs["model_name"], script)

    environment_factory = core.get_environment
    plain_call = LocalREPL._llm_query
    subcall = core.RLM._subcall

    def environment_wrapper(*args, **kwargs):
        env = environment_factory(*args, **kwargs)
        environments.append(env)  # Retain identities until run end, avoiding id reuse.
        observer.emit(
            "environment_identity",
            environment_id=id(env),
            node_id=NODE.get(),
            temp_dir=env.temp_dir,
            namespace_id=id(env.locals),
        )
        return env

    def plain_wrapper(env, prompt, model=None):
        raw = plain_call(env, prompt, model)
        if prompt.startswith(("H2_OBSERVE", "H2_RAISE", "H2_UNCAUGHT")):
            inspect(raw, "outside_original_plain_helper")
            if not prompt.startswith("H2_OBSERVE"):
                observer.emit("interruption_attempt", location="outside_original_plain_helper")
                raise ValueError(
                    "H2_MISMATCH duplicate record keys; verify current source before reuse"
                )
        return raw

    def subcall_wrapper(instance, instruction, context, model=None):
        completion = subcall(instance, instruction, context, model)
        observer.emit(
            "completion_evidence",
            metadata_present=completion.metadata is not None,
            child_iteration_count=len(completion.metadata["iterations"])
            if completion.metadata
            else 0,
            response=completion.response,
        )
        inspect(completion.response, "recursive_callback_before_string_return")
        if fixture.name == "invalid_child_return":
            observer.emit("interruption_attempt", location="inside_original_recursive_helper")
            raise ValueError("H2_MISMATCH duplicate record keys; child result unsupported")
        return completion

    observer.emit(
        "prospective_contract",
        contract=EXTRACTION_CONTRACT,
        source=SOURCE,
        scripted_condition=fixture.name,
        intervention="experimental probes only",
    )
    try:
        with ExitStack() as stack:
            stack.enter_context(patch.object(core, "get_client", client))
            stack.enter_context(patch.object(core, "get_environment", environment_wrapper))
            stack.enter_context(patch.object(LocalREPL, "_llm_query", plain_wrapper))
            stack.enter_context(patch.object(core.RLM, "_subcall", subcall_wrapper))
            runtime = core.RLM(
                backend="openrouter",
                backend_kwargs={"model_name": "script-root"},
                environment="local",
                depth=1 if fixture.name == "depth_limit_fallback" else 0,
                max_depth=2,
                max_iterations=3,
                max_concurrent_subcalls=1,
                custom_tools={"mark": mark},
                logger=logger,
                persistent=False,
                compaction=False,
                experimental_spec_ptc=False,
            )
            try:
                result = runtime.completion(
                    SOURCE, root_prompt="H2 root: use the requested scripted condition"
                )
            finally:
                runtime.close()
    finally:
        observer.close()
    return {
        "condition": fixture.name,
        "provider": "scripted only",
        "response": result.response,
        "expected_response": fixture.expected,
        "requests": script.requests,
        "events": observer.events,
        "trajectory": logger.get_trajectory(),
    }


def verify(result: dict) -> dict:
    events = result["events"]
    name = result["condition"]
    nodes = [e for e in events if e["kind"] == "node_start"]
    envs = [e for e in events if e["kind"] == "environment_identity"]
    probes = {e["name"]: e for e in events if e["kind"] == "probe"}
    checks = [e for e in events if e["kind"] == "outcome_check"]
    requests = result["requests"]
    verified = {
        "expected_final": result["response"] == result["expected_response"],
        "contract_before_execution": events[0]["kind"] == "prospective_contract",
        "one_environment_per_node": len(envs)
        == len(nodes)
        == len({e["environment_id"] for e in envs}),
        "distinct_namespaces": len({e["namespace_id"] for e in envs}) == len(envs),
    }
    if "child" in name:
        children = [e for e in nodes if e["depth"] == 1]
        child_node = children[0]["event_id"]
        child_requests = [
            e for e in events if e["kind"] == "provider_dispatch" and e["node"] == child_node
        ]
        child_blocks = [
            e
            for e in events
            if e["kind"] == "python_start" and e["node"] == child_node and e["phase"] == "execution"
        ]
        verified.update(
            {
                "one_actual_child": len(children) == 1 and len(nodes) == 2,
                "child_two_python_turns": len(child_requests) == len(child_blocks) == 2,
                "child_feedback_delivered": "CHILD_INSPECT" in str(child_requests[1]["request"]),
                "parent_link": children[0]["parent_node"] == nodes[0]["event_id"],
                "dispatch_link": children[0]["action"]
                in {e["event_id"] for e in events if e["kind"] == "recursive_dispatch"},
                "child_metadata_retained": any(
                    e["kind"] == "completion_evidence" and e["child_iteration_count"] == 2
                    for e in events
                ),
            }
        )
    if name == "genuine_iterative_child":
        verified["check_before_consumer"] = checks[0]["seq"] < probes["consumer"]["seq"]
        verified["valid_checks_supported"] = all(
            f["verdict"] == "supported" for f in checks[0]["findings"]
        )
        verified["parent_feedback_delivered"] = "PARENT_CONSUMED" in str(requests[-1]["prompt"])
    elif name == "depth_limit_fallback":
        verified["no_child_instantiation"] = len(nodes) == 1
        verified["depth_limit_plain_dispatch"] = any(
            e.get("route") == "depth_limit_plain" for e in events
        )
        verified["no_child_metadata"] = all(
            not e["metadata_present"] for e in events if e["kind"] == "completion_evidence"
        )
    elif name == "invalid_plain_return":
        verified.update(
            {
                "observation_precedes_consumption": checks[0]["seq"]
                < probes["consumer_observed"]["seq"],
                "duplicate_overwrite_consumed": probes["consumer_observed"]["value"]["qty"] == 6,
                "direct_assignment_interrupted": "forbidden_consumer" not in probes,
                "generated_python_catches": "caught_interruption" in probes,
                "previous_raw_reused_after_catch": probes["bypass_reuse"]["value"]["qty"] == 6,
                "provider_error_is_consumed_text": probes["error_text_consumer"][
                    "value"
                ].startswith("Error:"),
                "uncaught_stops_rest_of_block": "forbidden_after_uncaught" not in probes,
                "mutation_not_rolled_back": any(
                    e["kind"] == "python_result"
                    and e.get("locals", {}).get("effects")
                    == ["before-caught-interruption", "before-uncaught-interruption"]
                    for e in events
                ),
                "feedback_reaches_root": "H2_MISMATCH" in str(requests[-1]["prompt"]),
            }
        )
    elif name == "invalid_child_return":
        verified.update(
            {
                "raw_check_before_return_consumption": checks[0]["seq"]
                < probes["child_error_text_consumer"]["seq"],
                "interruption_converted_to_text": probes["child_error_text_consumer"][
                    "value"
                ].startswith("Error: RLM query failed - H2_MISMATCH"),
                "generated_python_continues": "continued" in probes,
                "parse_error_caught": "caught_parse_error" in probes,
                "feedback_reaches_parent": "H2_MISMATCH" in str(requests[-1]["prompt"]),
            }
        )
    return verified


def run() -> None:
    before, identity = historical_hashes(), baseline_identity()
    summaries = []
    for fixture in fixtures():
        result = execute(fixture)
        result["verified"] = verify(result)
        result["identity"] = identity
        write_json(ROOT / f"results/e2-{fixture.name}.json", result)
        summaries.append(
            {
                "condition": fixture.name,
                "verified": result["verified"],
                "provider_requests": len(result["requests"]),
                "events": len(result["events"]),
            }
        )
        print(json.dumps(summaries[-1]))
        assert all(result["verified"].values()), "Inspect saved E2 evidence"
    write_json(
        ROOT / "results/e2-summary.json",
        {"conditions": summaries, "identity": identity, "preservation": preservation(before)},
    )


if __name__ == "__main__":
    run()
