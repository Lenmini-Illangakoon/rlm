"""Reuse A's broker, accounting, observer and Windows boundary in B-only paths.

The scoped bindings change experiment adapters, never official runtime methods.
No credential access or network request occurs on import or during preparation.
"""

import json
import shutil
from contextlib import ExitStack, contextmanager
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from experiments.official_baseline_h2_h5_h6.common import WORKSPACE as A_ROOT
from experiments.official_baseline_h2_h5_h6.common import preserved_hashes, sha
from experiments.official_baseline_h2_h5_h6.runners import broker, provider_preflight
from experiments.official_baseline_h2_h5_h6.runners import windows_boundary as boundary
from experiments.official_baseline_h2_h5_h6.runners.budget import Limits, Rate

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
MODELS = ("openai/gpt-5", "openai/gpt-5-mini")
RATES = {
    MODELS[0]: Rate(Decimal("1.25"), Decimal("10")),
    MODELS[1]: Rate(Decimal("0.25"), Decimal("2")),
}
CACHE_RATES = {MODELS[0]: Decimal("0.125"), MODELS[1]: Decimal("0.025")}
ENDPOINTS = {model: {model + "-2025-08-07"} for model in MODELS}
ORIGINAL_PROVIDER_BODY = broker.provider_body


def config() -> dict:
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


def limits() -> Limits:
    cfg = config()
    return Limits(
        run_usd=Decimal(cfg["per_run_usd"]),
        campaign_usd=Decimal(cfg["stage_one_usd"]),
        attempts=cfg["provider_attempts_per_run"],
        seconds=cfg["wall_clock_seconds"],
        margin=Decimal(cfg["reservation_margin"]),
    )


def provider_body(request: dict, cap: int) -> dict:
    if request["sampling_args"] != {"max_tokens": cap, "reasoning_effort": "medium"}:
        raise ValueError("B requires explicit medium reasoning and frozen completion cap")
    body = ORIGINAL_PROVIDER_BODY({**request, "sampling_args": {"max_tokens": cap}}, cap)
    return {**body, "reasoning": {"effort": "medium"}}


def routed_body(body: dict) -> dict:
    expected = {"model", "messages", "max_completion_tokens", "reasoning"}
    if set(body) not in (expected, expected | {"provider"}):
        raise ValueError("Unexpected B provider fields")
    if body["model"] not in RATES or body["max_completion_tokens"] != 32768:
        raise ValueError("Unapproved B model/cap")
    if body["reasoning"] != {"effort": "medium"}:
        raise ValueError("Unapproved reasoning configuration")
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
    """Use the existing broker implementation with explicit B policy bindings."""
    with ExitStack() as stack:
        for module, name, value in (
            (broker, "WORKSPACE", ROOT),
            (boundary, "WORKSPACE", ROOT),
            (broker, "provider_body", provider_body),
            (broker, "routed_body", routed_body),
            (provider_preflight, "MODELS", MODELS),
            (provider_preflight, "RATES", RATES),
            (provider_preflight, "CACHE_RATES", CACHE_RATES),
            (provider_preflight, "RESOLVED_ENDPOINTS", ENDPOINTS),
        ):
            stack.enter_context(patch.object(module, name, value))
        yield


def worker_overlay() -> dict:
    """Generate the two existing observer overlays; assert exact adaptation sites."""
    destination = ROOT / "runners"
    destination.mkdir(exist_ok=True)
    observer = (A_ROOT / "runners/observe.py").read_bytes()
    (destination / "observe.py").write_bytes(observer)
    worker = (A_ROOT / "runners/broker_client.py").read_text(encoding="utf-8")
    edits = {
        "from .config import load_config\n": "",
        "config = load_config()": "config = json.loads(" + repr(json.dumps(config())) + ")",
        "{'max_tokens': config['completion_tokens_per_request']}": "{'max_tokens': config['completion_tokens_per_request'], 'reasoning_effort': 'medium'}",
    }
    for original, replacement in edits.items():
        count = 2 if original.startswith("{'max_tokens'") else 1
        if worker.count(original) != count:
            raise ValueError("Campaign A worker adaptation site changed")
        worker = worker.replace(original, replacement)
    (destination / "broker_client.py").write_text(worker, encoding="utf-8", newline="\n")
    return {p.name: sha(p.read_bytes()) for p in destination.glob("*.py")}


def prepare_stage() -> dict:
    """Clone A's verified payload once; copy no dataset, oracle or credentials."""
    preserved_hashes()
    source = json.loads((A_ROOT / "results/windows-stage.json").read_text())
    boundary.verify_stage(source)
    stage_path = ROOT / "results/windows-stage.json"
    if stage_path.exists():
        stage = json.loads(stage_path.read_text())
        with scope():
            boundary.verify_stage(stage)
        return stage
    stage_root = ROOT / "isolation-staging/base"
    if stage_root.exists():
        raise ValueError("Incomplete B stage exists; inspect before reuse")
    shutil.copytree(Path(source["root"]) / "payload", stage_root / "payload")
    stage = {**source, "root": str(stage_root), "profile_registered": False}
    with scope():
        boundary.verify_stage(stage)
    broker.atomic_record(stage_path, stage)
    return stage


def load_task(task_id: str) -> tuple[str, str]:
    manifest = json.loads((ROOT / "researcher/manifest.json").read_text(encoding="utf-8"))
    entry = manifest["tasks"][task_id]
    result = []
    for name in ("context", "query"):
        raw = (ROOT / "public" / task_id / (name + ".txt")).read_bytes()
        if sha(raw) != entry[name + "_sha256"]:
            raise ValueError("Frozen public input changed")
        result.append(raw.decode("utf-8"))
    return result[0], result[1]
