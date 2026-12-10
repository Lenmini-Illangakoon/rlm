"""Verified public-input adapter; evaluator truth is never part of this result."""

import json

from .common import LOCAL, ROOT, read_json, sha


def load_task(domain: str, task_id: str) -> dict:
    sample = read_json(ROOT / "samples.json")["populations"][domain]
    if task_id not in sample["selected_ids"]:
        raise ValueError("Task is outside the frozen sampled order")
    result = read_json(LOCAL / f"inputs/{domain}/{task_id}.json")
    if set(result) != {"domain", "id", "context", "query"}:
        raise ValueError("Public task input contains unexpected fields")
    if (
        sha(json.dumps(result, sort_keys=True, ensure_ascii=False).encode())
        != sample["input_sha256"][task_id]
    ):
        raise ValueError("Selected input bytes changed")
    return result


def plain_prompt(task: dict) -> str:
    return (
        task["context"] + "\n\n" + task["query"] if task["domain"] == "pairs" else task["context"]
    )
