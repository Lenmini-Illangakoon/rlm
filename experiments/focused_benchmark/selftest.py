"""Offline self-test: can each frozen task context be loaded by the staged native LocalREPL?

It uses the live run's own staging and launcher (isolation.build_stage, prepare_work, launch), so
the interpreter, flags, AppContainer, restricted environment and job limits are the live ones.
It needs no key, network, provider call or spend, never reads gold, and writes no run record.
It proves context loading only. It does not prove that model-written code or a model run is correct.
"""

import hashlib
import json
import shutil

from .common import ROOT, read_json
from .data import load_task
from .isolation import build_stage, close_stage, launch, prepare_work

NOTE = (
    "Scope: this proves only that the staged native LocalREPL loads each real task context "
    "unchanged. It does not prove the correctness of later model-written code or of a model run."
)

PROBE = """
import hashlib, json, os, sys
from rlm.environments import get_environment
context = json.loads({literal!r})
env = get_environment(
    "local",
    {{
        "context_payload": context,
        "depth": 1,
        "max_concurrent_subcalls": 1,
        "persistent": False,
        "compaction": False,
    }},
)
try:
    loaded = env.locals["context"]
    with open(os.path.join(env.temp_dir, "context_0.txt"), "rb") as stream:
        written = stream.read()
    result = {{
        "loaded_length": len(loaded),
        "loaded_sha256": hashlib.sha256(loaded.encode("utf-8")).hexdigest(),
        "file_sha256": hashlib.sha256(written).hexdigest(),
        "utf8_mode": sys.flags.utf8_mode,
    }}
finally:
    env.cleanup()
"""


def selected_tasks(only: list[str]) -> list[tuple[str, str]]:
    populations = read_json(ROOT / "samples.json")["populations"]
    tasks = [(d, t) for d, p in populations.items() for t in p["selected_ids"]]
    if only:
        unknown = set(only) - {t for _, t in tasks}
        if unknown:
            raise ValueError("Not in the frozen sampled order: " + ", ".join(sorted(unknown)))
        tasks = [(d, t) for d, t in tasks if t in only]
    return tasks


def check_context(stage: dict, context: str, timeout: int = 60) -> dict:
    """Load one context through the staged LocalREPL and compare it with the input."""
    code = PROBE.format(literal=json.dumps(context))
    record = launch(prepare_work(stage), {"operation": "probe", "code": code}, timeout=timeout)
    response = record["response"]
    if response is None:
        return {"status": "FAIL", "error": "no response from the worker"}
    if not response["ok"]:
        last = response["traceback"].strip().splitlines()[-1]
        return {"status": "FAIL", "error": last.split(":")[0], "detail": last}
    result = response["result"]
    expected = hashlib.sha256(context.encode("utf-8")).hexdigest()
    exact = result["loaded_length"] == len(context) and result["loaded_sha256"] == expected
    return {
        "status": "PASS" if exact else "FAIL",
        "error": None if exact else "context changed on loading",
        "expected_length": len(context),
        "expected_sha256": expected,
        **result,
    }


def run_selftest(only: list[str], report: str | None = None) -> int:
    rows = []
    stage = build_stage()
    try:
        for domain, task_id in selected_tasks(only):
            context = load_task(domain, task_id)["context"]
            row = {"domain": domain, "task_id": task_id, **check_context(stage, context)}
            rows.append(row)
            print(
                f"{row['status']}  {domain:<5} {task_id:<20} "
                f"{row['error'] or 'context loaded unchanged'}"
            )
    finally:
        close_stage(stage)
        shutil.rmtree(stage["root"])
    passed = sum(row["status"] == "PASS" for row in rows)
    print(f"{passed} of {len(rows)} passed. {NOTE}")
    if report:
        with open(report, "w", encoding="utf-8", newline="\n") as stream:
            json.dump({"note": NOTE, "rows": rows}, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
    return 0 if passed == len(rows) else 1
