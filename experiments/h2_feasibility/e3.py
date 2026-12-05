"""Offline E3 preparation only. This module has no live execution command.

Prepares concrete prompts, exact initial-message bounds and conservative admission
reservations. Generated worker overlays reuse the archived broker implementation;
they are compiled, not launched. No historical configuration or gate is changed.
"""

import json
from contextlib import ExitStack, contextmanager
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from experiments.official_baseline_h2_h5_h6.runners.offline_guard import install

if __name__ == "__main__":
    install()

from experiments.official_baseline_h2_h5_h6.runners import (  # noqa: E402
    broker,
    pilot_policy,
    provider_preflight,
    windows_boundary,
)
from experiments.official_baseline_h2_h5_h6.runners.budget import (  # noqa: E402
    AdmissionDenied,
    Ledger,
    Limits,
    Rate,
)
from rlm.core.rlm import RLM  # noqa: E402
from rlm.utils.prompts import build_user_prompt, format_rlm_query  # noqa: E402

from .checks import EXTRACTION_CONTRACT, SOURCE  # noqa: E402
from .common import (  # noqa: E402
    REPO,
    ROOT,
    baseline_identity,
    digest,
    historical_hashes,
    preservation,
    write_json,
)

MODELS = ("openai/gpt-5", "openai/gpt-5-mini")
RATES = {
    MODELS[0]: Rate(Decimal("1.25"), Decimal("10")),
    MODELS[1]: Rate(Decimal("0.25"), Decimal("2")),
}
LIMITS = Limits(
    run_usd=Decimal("2"),
    campaign_usd=Decimal("4"),
    attempts=8,
    input_tokens=24000,
    output_tokens=8192,
    seconds=600,
    margin=Decimal("1.10"),
)
CONFIG = {
    "provider": "openrouter",
    "root_model": MODELS[0],
    "plain_depth_one_model": MODELS[1],
    "environment": "local",
    "max_depth": 2,
    "max_iterations_per_instance": 3,
    "recursive_concurrency": 1,
    "experimental_spec_ptc": False,
    "persistent": False,
    "compaction": False,
    "rootcheck": False,
    "completion_tokens_per_request": 8192,
}
INSTRUCTION = (
    "Extract all and only records whose scope is current. Return ONLY a JSON object "
    "with key records mapping each exact ID to an object containing qty (exact integer) "
    "and source_id (exact string). Preserve every current record once. Do not use archive "
    "records, invent values or return prose. No duplicate keys."
)
CHILD_INSTRUCTION = INSTRUCTION + (
    " This is a controlled iterative-execution coverage task. In your first response "
    "execute Python to inspect context and print a bounded observation; do not set answer ready. "
    "In a subsequent model turn, use that feedback to extract records and return the JSON via answer. "
    "Do not delegate further. A successful result is sufficient; do not introduce any fault."
)
ORIGINAL_BODY = broker.provider_body


def provider_body(request: dict, cap: int) -> dict:
    if cap != 8192 or request["sampling_args"] != {"max_tokens": cap, "reasoning_effort": "medium"}:
        raise ValueError("E3 requires the prepared output cap and medium reasoning")
    body = ORIGINAL_BODY({**request, "sampling_args": {"max_tokens": cap}}, cap)
    return {**body, "reasoning": {"effort": "medium"}}


def routed_body(body: dict) -> dict:
    expected = {"model", "messages", "max_completion_tokens", "reasoning"}
    if set(body) not in (expected, expected | {"provider"}):
        raise ValueError("Unexpected E3 request fields")
    if (
        body["model"] not in RATES
        or body["max_completion_tokens"] != 8192
        or body["reasoning"] != {"effort": "medium"}
    ):
        raise ValueError("Unapproved E3 model/settings")
    rate = RATES[body["model"]]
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
    return {**body, "provider": policy}


@contextmanager
def scope():
    """Future host integration bindings; never grants permission or calls a model."""
    with ExitStack() as stack:
        for module, name, value in (
            (broker, "WORKSPACE", ROOT),
            (windows_boundary, "WORKSPACE", ROOT),
            (broker, "provider_body", provider_body),
            (broker, "routed_body", routed_body),
            (provider_preflight, "MODELS", MODELS),
            (provider_preflight, "RATES", RATES),
            (
                provider_preflight,
                "CACHE_RATES",
                {MODELS[0]: Decimal("0.125"), MODELS[1]: Decimal("0.025")},
            ),
            (provider_preflight, "RESOLVED_ENDPOINTS", {m: {m, m + "-2025-08-07"} for m in MODELS}),
        ):
            stack.enter_context(patch.object(module, name, value))
        yield


def initial_messages(context, instruction: str, model: str) -> list[dict]:
    # Prompt construction only: does not start a handler, environment or client.
    runtime = RLM(backend="openrouter", backend_kwargs={"model_name": model}, max_iterations=3)
    return runtime._setup_prompt(context, root_prompt=instruction) + [
        build_user_prompt(instruction, 0, 1, 0, max_iterations=3)
    ]


def verified_deployment(overlays: dict[str, str]) -> dict:
    """Reuse saved canned evidence only when the executed worker hashes still match."""
    path = ROOT / "results/deployment-check.json"
    if not path.exists():
        return {}
    check = json.loads(path.read_text())
    record_path = Path(check["record_path"])
    if not record_path.resolve().is_relative_to((ROOT / "results/broker").resolve()):
        raise ValueError("Deployment evidence outside this study")
    record = json.loads(record_path.read_text())
    if not (
        all(check["checks"].values())
        and record["synthetic_only"]
        and record["status"] == "completed"
        and all(record["cleanup"].values())
        and record["worker_overlay_hashes"] == overlays
    ):
        return {}
    return {
        "new_stage_launched": "canned deployment sentinel only; no E3 task/model",
        "readiness": "Prepared for separate E3 authorization; matching worker overlays passed canned isolated transport/routing/accounting checks. Live provider behavior remains untested.",
        "deployment_check": "results/deployment-check.json",
    }


def prepare() -> None:
    before, identity = historical_hashes(), baseline_identity()
    tasks = []
    for mode in ("plain", "child"):
        instruction = CHILD_INSTRUCTION if mode == "child" else INSTRUCTION        context = {"source_records": SOURCE, "delegation_instruction": instruction}
        call = (
            "rlm_query(context['delegation_instruction'], context['source_records'], model='openai/gpt-5-mini')"
            if mode == "child"
            else "llm_query(context['delegation_instruction'] + '\\nContext:\\n' + json.dumps(context['source_records']), model='openai/gpt-5-mini')"
        )
        query = (
            "Controlled coverage task: inspect the supplied context first. Then make exactly one "
            f"requested {mode} delegation using {call}. Use sequential execution and no batches. "
            "Keep the raw returned string, parse it, and compute the sum of qty from the returned "
            "current records. Print a bounded record/count/sum observation before finalizing in "
            "a later root turn. Return JSON containing records and sum. Do not fabricate a helper "
            "result. Report a failed or unusable return honestly. This is requested delegation, "
            "not a test of whether you naturally choose recursion."
        )
        root_messages = initial_messages(context, query, MODELS[0])
        delegated_messages = (
            initial_messages(SOURCE, instruction, MODELS[1])
            if mode == "child"
            else [{"role": "user", "content": format_rlm_query(instruction, SOURCE)}]
        )
        with scope():
            root_bound = pilot_policy.input_bound(MODELS[0], root_messages)
            delegated_bound = pilot_policy.input_bound(MODELS[1], delegated_messages)
        tasks.append(
            {
                "id": "E3-" + mode,
                "context": context,
                "query": query,
                "prospective_contract": EXTRACTION_CONTRACT,
                "root_initial_messages": root_messages,
                "delegated_initial_messages": delegated_messages,
                "input_bounds": {"root": root_bound, "delegated": delegated_bound},
                "initial_bounds_fit": max(root_bound, delegated_bound) <= LIMITS.input_tokens,
            }
        )

    # Reuse the real host ledger with all eight requests charged at the most expensive
    # allowed model and both token ceilings. Includes any descendant or default-answer call.
    ledger = Ledger(RATES, LIMITS, rates_kind="public-price-read-2026-12-05")
    for task in tasks:
        ledger.start(task["id"])
        for _ in range(8):
            ticket = ledger.admit(task["id"], MODELS[0], 24000, 8192)
            ledger.reconcile(ticket, 24000, 8192)
    ninth_denied = False
    try:
        ledger.admit(tasks[-1]["id"], MODELS[0], 100, 8192)
    except AdmissionDenied:
        ninth_denied = True

    # Compile prospective worker overlays without launching an isolated worker.
    old = REPO / "experiments/official_baseline_h2_h5_h6/runners"
    worker = (old / "broker_client.py").read_text(encoding="utf-8")
    substitutions = {
        "from .config import load_config\n": "",
        "config = load_config()": "config = json.loads(" + repr(json.dumps(CONFIG)) + ")",
        "{'max_tokens': config['completion_tokens_per_request']}": "{'max_tokens': config['completion_tokens_per_request'], 'reasoning_effort': 'medium'}",
    }
    for original, replacement in substitutions.items():
        assert worker.count(original) == (2 if original.startswith("{'max_tokens'") else 1)
        worker = worker.replace(original, replacement)
    observer = (old / "observe.py").read_text(encoding="utf-8")
    original = "self.env_nodes[id(env)] = NODE.get()\n            return env"
    replacement = "self.env_nodes[id(env)] = NODE.get()\n            self.emit('environment_identity', environment_id=id(env), namespace_id=id(env.locals), temp_dir=env.temp_dir)\n            return env"
    assert observer.count(original) == 1
    observer = observer.replace(original, replacement)
    overlays = {}
    for name, text in (("broker_client.py", worker), ("observe.py", observer)):
        compile(text, name, "exec")
        target = ROOT / "runners" / name
        target.parent.mkdir(exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        overlays[name] = digest(target.read_bytes())

    prepared_bodies = []
    for task in tasks:
        for model, messages in (
            (MODELS[0], task["root_initial_messages"]),
            (MODELS[1], task["delegated_initial_messages"]),
        ):
            request = {
                "model": model,
                "prompt": messages,
                "sampling_args": {"max_tokens": 8192, "reasoning_effort": "medium"},
                "node": "preparation-only",
                "action": None,
                "slot": None,
            }
            body = routed_body(provider_body(request, 8192))
            # Broker.poll and OpenRouterHTTP both enforce routing on the same body.
            assert routed_body(body) == body
            try:
                routed_body({**body, "provider": {"allow_fallbacks": True}})
            except ValueError:
                pass
            else:
                raise AssertionError("Provider policy override was accepted")
            prepared_bodies.append({"task": task["id"], "model": model, "body": body})

    # Read-only validation of the reusable archived stage, with no copying or launch.
    archived_stage = json.loads((old.parent / "results/windows-stage.json").read_text())
    windows_boundary.verify_stage(archived_stage)
    result = {
        "identity": identity,
        "live_authorized": False,
        "live_requests": 0,
        "config": CONFIG,
        "limits": {
            "requests_per_trajectory": 8,
            "seconds_per_trajectory": 600,
            "usd_per_trajectory": "2",
            "usd_total": "4",
            "input_bound": 24000,
            "output_tokens": 8192,
        },
        "prices": {
            m: {
                "input_per_million": str(r.input_per_million),
                "output_per_million": str(r.output_per_million),
                "source": "https://openrouter.ai/" + m,
            }
            for m, r in RATES.items()
        },
        "price_checked_client_date": "2026-12-05",
        "tasks": tasks,
        "prepared_bodies": prepared_bodies,
        "eight_call_reserved_upper_usd_each": str(
            RATES[MODELS[0]].cost(24000, 8192) * LIMITS.margin * 8
        ),
        "offline_admission_schedule": ledger.snapshot(),
        "ninth_request_denied": ninth_denied,
        "worker_overlay_hashes": overlays,
        "archived_stage_verified": True,
        "new_stage_launched": False,
        "readiness": "Task, serialization, pricing and admission preparation complete; new worker deployment is not execution-verified.",
        "before_live_dispatch": [
            "Use a new study-only stage/ledger and prepared overlays, never A/B gates or outputs.",
            "Perform offline staged-worker isolation/transport verification with these overlays before enabling paid dispatch.",
            "Recheck allowed endpoint prices and host telemetry policy; do not make an extra paid preflight outside the 8-call/$2 ceiling.",
            "Set transport.pilot_policy_revision so the reused broker verifies endpoint, reasoning tokens, native usage and billed cost before delivery; missing/uncertain usage stops the run and retains exposure.",
            "Apply input bound and admission to every actual request, including descendants and default-answer calls; no automatic extra rollout.",
            "Require separate explicit user authorization for E3. No live launcher is supplied by this preparation module.",
        ],
        "limitations": [
            "Exact initial inputs fit; future model-generated inputs/history cannot be known beforehand and may be censored.",
            "Successful child execution is sufficient. Two observed child turns with Python and feedback are required for iterative coverage.",
            "Requested plain/recursive behavior is controlled, not naturally selected. No injected E3 faults or intervention.",
        ],
        "preservation": preservation(before),
    }
    deployment = verified_deployment(overlays)
    if deployment:
        result.update(deployment)
        result["before_live_dispatch"] = [
            item
            for item in result["before_live_dispatch"]
            if not item.startswith("Perform offline staged-worker")
        ]
    write_json(ROOT / "results/e3-readiness.json", result)
    assert ninth_denied and all(task["initial_bounds_fit"] for task in tasks)
    print(
        json.dumps(
            {
                "initial_bounds": {t["id"]: t["input_bounds"] for t in tasks},
                "reserved_upper_each": result["eight_call_reserved_upper_usd_each"],
                "archived_stage_verified": True,
                "live_requests": 0,
            }
        )
    )


if __name__ == "__main__":
    prepare()
