"""Deterministic offline selection, independent count checks and measured feasibility."""

import ast
import json
import re
from collections import Counter
from datetime import datetime

import tiktoken

from experiments.campaign_b_oolong.runtime import ROOT, config, prepare_stage, worker_overlay
from experiments.official_baseline_h2_h5_h6.common import REPO, sha, write_json
from experiments.official_baseline_h2_h5_h6.common import WORKSPACE as A_ROOT

LABELS = {
    "location",
    "numeric value",
    "description and abstract concept",
    "abbreviation",
    "human being",
    "entity",
}
ROW = re.compile(r"^Date: (.*?) \|\| User: (\d+) \|\| Instance: (.*) \|\| Label: (.*)$")


def source_identity() -> dict:
    paths = [p for p in (REPO / "rlm").rglob("*.py")]
    paths.extend(
        p
        for p in A_ROOT.rglob("*")
        if p.is_file()
        and not any(
            part in {"isolation-staging", "isolation-private", "__pycache__"}
            for part in p.relative_to(A_ROOT).parts
        )
    )
    return {p.relative_to(REPO).as_posix(): sha(p.read_bytes()) for p in paths}


def parse_records(row: dict) -> list[dict]:
    labelled = row["context_window_text_with_labels"]
    unlabelled = row["context_window_text"]
    clean = re.sub(r" \|\| Label: [^\n]+", "", labelled)
    if clean != unlabelled or " || Label:" in unlabelled:
        raise ValueError("Context/label alignment or leakage")
    records = []
    for line in labelled.splitlines():
        if line.startswith("Date: "):
            match = ROW.fullmatch(line)
            if match is None or match[4] not in LABELS:
                raise ValueError("Unrecognized released record")
            records.append(
                {
                    "line": len(records) + 1,
                    "date": match[1],
                    "user": match[2],
                    "question": match[3],
                    "label": match[4],
                }
            )
    expected = int(re.search(r"contain (\d+) general-knowledge", labelled)[1])
    if len(records) != expected:
        raise ValueError("Record count disagrees with public header")
    return records


def recompute(row: dict) -> dict:
    records = parse_records(row)
    label = re.search(r"classified as label '(.*?)'", row["question"])[1]
    interval = re.search(r"between (.*?) and (.*?), inclusive", row["question"])
    start = end = None
    if interval:
        start, end = (datetime.strptime(x.strip(), "%b %d, %Y").date() for x in interval.groups())
    included = [
        r
        for r in records
        if start is None or start <= datetime.strptime(r["date"], "%b %d, %Y").date() <= end
    ]
    count = sum(r["label"] == label for r in included)
    # Independent second counting path: separate raw-line splitting and tallying.
    second = 0
    for line in row["context_window_text_with_labels"].splitlines():
        if not line.startswith("Date: "):
            continue
        fields = line.split(" || ")
        date = datetime.strptime(fields[0][6:], "%b %d, %Y").date()
        second += fields[-1] == "Label: " + label and (start is None or start <= date <= end)
    gold = ast.literal_eval(row["answer"])
    if len(gold) != 1 or count != second or count != gold[0]:
        raise ValueError("Independent counts disagree with released answer")
    duplicates = Counter(r["question"] for r in records)
    return {
        "released_answer": gold[0],
        "recomputed_answer": count,
        "second_count": second,
        "label": label,
        "records": len(records),
        "scope_records": len(included),
        "date_interval": list(interval.groups()) if interval else None,
        "label_counts": dict(Counter(r["label"] for r in records)),
        "duplicate_question_occurrences": sum(n - 1 for n in duplicates.values()),
        "duplicate_full_records": len(records)
        - len({(r["date"], r["user"], r["question"]) for r in records}),
        "record_ledger": records,
        "semantic_review": "Released labels retained; independent human audit outstanding",
    }


def select(rows: list[dict]) -> tuple[list[dict], dict]:
    contexts = sorted({r["context_window_id"] for r in rows})
    if len(contexts) != 2:
        raise ValueError("Unexpected 32K context population")
    first = min(
        (
            r
            for r in rows
            if r["context_window_id"] == contexts[0]
            and r["task_group"] == "counting"
            and r["task"] == "TASK_TYPE.NUMERIC_ONE_CLASS"
            and r["input_subset"] == "False"
        ),
        key=lambda r: r["id"],
    )
    temporal = [
        r
        for r in rows
        if r["context_window_id"] == contexts[1]
        and r["task"] == "TASK_TYPE.NUMERIC_ONE_CLASS"
        and "between " in r["question"]
    ]
    if temporal:
        return [first, min(temporal, key=lambda r: r["id"])], {"selection_compatible": True}
    # Explicit review candidate only; never represent substitution as approved.
    fallback = min(
        (
            r
            for r in rows
            if r["context_window_id"] == contexts[1]
            and r["task_group"] == "counting"
            and r["task"] == "TASK_TYPE.NUMERIC_ONE_CLASS"
            and r["input_subset"] == "False"
        ),
        key=lambda r: r["id"],
    )
    return [first, fallback], {
        "selection_compatible": False,
        "blocker": "No date-restricted count exists in the pinned 32K TREC task population",
        "minimum_adjustment_proposed": "Use the lowest-ID whole-context count on context 1",
        "substitution_approved": False,
    }


def measure(row: dict, enc) -> dict:
    context, query = row["context_window_text"], row["question"]
    lines = context.splitlines(keepends=True)
    chunks, pending = [], ""
    for line in lines:
        if len(pending) + len(line) > 6000 and pending:
            chunks.append(pending)
            pending = ""
        pending += line
    if pending:
        chunks.append(pending)
    if "".join(chunks) != context:
        raise ValueError("Feasibility chunks changed context")

    def bound(text):
        # Identical formula to A; only the text byte/framing computation is used.
        messages = [{"role": "user", "content": text}]
        return (
            len(json.dumps(messages, ensure_ascii=True, separators=(",", ":")).encode("ascii"))
            + 1152
        )

    prefix = "Classify relevant records exactly; do not estimate.\n"
    whole = bound(prefix + context + "\n" + query)
    from experiments.official_baseline_h2_h5_h6.runners.offline_guard import install

    install()  # Suppress the pinned package's dotenv discovery before importing it.
    from rlm.core.rlm import RLM
    from rlm.utils.prompts import build_user_prompt

    runtime = RLM(
        backend="openrouter",
        backend_kwargs={"model_name": "openai/gpt-5"},
        max_depth=2,
        max_iterations=10,
        verbose=False,
    )
    history = runtime._setup_prompt(context, root_prompt=query)
    history.append(build_user_prompt(query, 0, 1, 0, max_iterations=10))

    def history_bound(messages):
        return (
            len(json.dumps(messages, ensure_ascii=True, separators=(",", ":")).encode("ascii"))
            + 1024
            + 128 * len(messages)
        )

    initial_bound = history_bound(history)
    growth = {}
    for turn in range(1, 10):
        # Sensitivity calculation only; no model output or trace is simulated.
        history.extend(
            [
                {"role": "assistant", "content": "x" * 2000},
                {"role": "user", "content": "y" * 4000},
                build_user_prompt(query, turn, 1, 0, max_iterations=10),
            ]
        )
        growth[str(turn + 1)] = history_bound(history)
    return {
        "dataset_nominal_tokens": row["context_len"],
        "characters": len(context),
        "utf8_bytes": len(context.encode()),
        "o200k_base_content_tokens": len(enc.encode(context)),
        "whole_helper_input_bound": whole,
        "whole_helper_admissible": whole <= 64000,
        "illustrative_chunks": len(chunks),
        "chunk_max_characters": max(map(len, chunks)),
        "chunk_max_input_bound": max(bound(prefix + c + "\n" + query) for c in chunks),
        "chunks_are_runtime_instructions": False,
        "initial_root_request_bound": initial_bound,
        "history_sensitivity_2000_assistant_4000_feedback_chars_per_turn": growth,
        "query_tokens": len(enc.encode(query)),
    }


def main():
    private = ROOT / "researcher"
    baseline_path = private / "protected-before.json"
    identity = source_identity()
    if baseline_path.exists():
        if json.loads(baseline_path.read_text()) != identity:
            raise ValueError("Official source or Campaign A changed")
    else:
        write_json(baseline_path, identity)
    rows = json.loads((private / "candidates.json").read_text(encoding="utf-8"))
    selected, selection = select(rows)
    enc = tiktoken.get_encoding("o200k_base")
    manifest = {
        "dataset": "oolongbench/oolong-synth",
        "split": "validation",
        "revision": config()["dataset_revision"],
        "selection": selection,
        "tasks": {},
    }
    for index, row in enumerate(selected, 1):
        task_id = f"B-O{index}"
        target = ROOT / "public" / task_id
        target.mkdir(parents=True, exist_ok=True)
        for name, text in (("context", row["context_window_text"]), ("query", row["question"])):
            path = target / (name + ".txt")
            if path.exists() and path.read_bytes() != text.encode():
                raise ValueError("Prepared input would change")
            path.write_bytes(text.encode())
        write_json(private / (task_id + ".source.json"), row)
        oracle = recompute(row)
        write_json(private / (task_id + ".oracle.json"), oracle)
        manifest["tasks"][task_id] = {
            "task_id": row["id"],
            "context_window_id": row["context_window_id"],
            "question": row["question"],
            "status": "selected"
            if index == 1
            else "proposed_substitution_requires_approval"
            if not selection["selection_compatible"]
            else "selected",
            "context_sha256": sha(row["context_window_text"].encode()),
            "query_sha256": sha(row["question"].encode()),
            "labelled_context_sha256": sha(row["context_window_text_with_labels"].encode()),
            "source_row_sha256": sha((private / (task_id + ".source.json")).read_bytes()),
            "oracle_sha256": sha((private / (task_id + ".oracle.json")).read_bytes()),
            "ground_truth": {k: v for k, v in oracle.items() if k != "record_ledger"},
            "feasibility": measure(row, enc),
        }
    write_json(private / "manifest.json", manifest)
    worker_overlay()
    stage = prepare_stage()
    write_json(
        private / "offline-status.json",
        {
            "selection": selection,
            "protected_files_unchanged": source_identity() == identity,
            "stage_files": len(stage["files"]),
            "provider_requests": 0,
            "independent_review_complete": False,
            "live_authorized": False,
        },
    )
    print(
        json.dumps(
            {
                "tasks": {
                    k: {
                        "id": v["task_id"],
                        "context": v["context_window_id"],
                        "gold": v["ground_truth"]["recomputed_answer"],
                        "sizes": v["feasibility"],
                    }
                    for k, v in manifest["tasks"].items()
                },
                "selection": selection,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
