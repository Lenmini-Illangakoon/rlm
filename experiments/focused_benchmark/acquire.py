"""Explicit public, revision-pinned acquisition. Never imports RLM or provider clients."""

import json
import random
from pathlib import Path

import fsspec
import pyarrow.parquet as pq
import requests

from .common import LOCAL, ROOT, sha, write_json

PAIRS_REV = "d1e1522b86ac0c169bbc890b0471408aaa29e8fa"
OOLONG_REV = "81d2f8d9349f6ff329d695f9be494051e9f05cb9"
LONGCOT_DATA_REV = "7f9948570f5239f0f3697c6c9793b4866860c681"
LONGCOT_CODE_REV = "fb9649423f15f5b0091f8e988b100596cac592ca"
SCORER_REV = "9b78b7d6ceeaf8afd1557c4e3a999ce653fc0e17"
SESSION = requests.Session()
SESSION.trust_env = False


def download(url: str, target: Path, records: list) -> bytes:
    if not url.startswith(("https://huggingface.co/", "https://raw.githubusercontent.com/")):
        raise ValueError("Only public benchmark source hosts are permitted")
    response = SESSION.get(url, timeout=180)
    response.raise_for_status()
    data = response.content
    if target.exists() and target.read_bytes() != data:
        raise ValueError(f"Pinned acquisition would replace different bytes: {target.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    records.append(
        {
            "path": target.relative_to(ROOT).as_posix(),
            "url": url,
            "sha256": sha(data),
            "bytes": len(data),
        }
    )
    return data


def inventory_context() -> None:
    """Inventory pinned context identities with bounded HTTP range reads."""
    fs = fsspec.filesystem("https", client_kwargs={"trust_env": False})
    rows = []
    first = None
    for index in range(9):
        url = f"https://huggingface.co/datasets/oolongbench/oolong-synth/resolve/{OOLONG_REV}/data/validation-{index:05d}-of-00009.parquet"
        with fs.open(url, block_size=256 * 1024) as stream:
            parquet = pq.ParquetFile(stream)
            for group in range(parquet.num_row_groups):
                keys = parquet.read_row_group(group, columns=["dataset", "context_len"]).to_pylist()
                indices = [
                    i
                    for i, row in enumerate(keys)
                    if row["dataset"] == "trec_coarse" and int(row["context_len"]) == 32768
                ]
                if indices:
                    data = parquet.read_row_group(
                        group,
                        columns=["id", "context_window_text", "context_window_text_with_labels"],
                    ).to_pylist()
                    for i in indices:
                        item = data[i]
                        first = item if first is None else first
                        rows.append(
                            {
                                "id": item["id"],
                                "url": url,
                                "row_group": group,
                                "row_in_group": i,
                                "plain_sha256": sha(item["context_window_text"].encode()),
                                "labelled_sha256": sha(
                                    item["context_window_text_with_labels"].encode()
                                ),
                            }
                        )
        print(f"Inventoried pinned context shard {index + 1}/9", flush=True)
    if first is None:
        raise ValueError("Pinned context is missing")
    write_json(LOCAL / "sources/oolong-context-first.json", first)
    write_json(
        LOCAL / "sources/oolong-context-diagnostic.json",
        {
            "matching_rows": len(rows),
            "plain_context_hashes": sorted({row["plain_sha256"] for row in rows}),
            "labelled_context_hashes": sorted({row["labelled_sha256"] for row in rows}),
            "rows": rows,
        },
    )


def context(records: list) -> tuple[str, str]:
    """Bind the released answers to the first matching context, as the author loader does.

    A prior pinned range scan records all 50 matching rows and two distinct
    contexts. The dataset card's single-context claim is inaccurate.
    """
    import itertools
    import re

    cached = LOCAL / "sources/oolong-context-first.json"
    diagnostic = LOCAL / "sources/oolong-context-diagnostic.json"
    if not cached.exists() or not diagnostic.exists():
        inventory_context()
    row = json.loads(cached.read_text(encoding="utf-8"))
    inventory = json.loads(diagnostic.read_text(encoding="utf-8"))
    assert row["id"] == inventory["rows"][0]["id"] == 15000200
    assert sha(row["context_window_text"].encode()) == inventory["rows"][0]["plain_sha256"]
    assert (
        sha(row["context_window_text_with_labels"].encode())
        == inventory["rows"][0]["labelled_sha256"]
    )
    labelled = row["context_window_text_with_labels"]
    # A provenance consistency check for released task 1, not a replacement generator.
    users = {
        int(user)
        for user, label in re.findall(
            r"User:\s*(\d+)\s*\|\|.*?\|\|\s*Label:\s*([^\r\n]+)", labelled
        )
        if label.strip() in {"numeric value", "location"}
    }
    expected = {f"({a}, {b})" for a, b in itertools.combinations(sorted(users), 2)}
    released = json.loads((LOCAL / "sources/pairs-32768.json").read_text(encoding="utf-8"))
    assert expected == set(released[0]["answer"])
    records.append(
        {
            "dataset_revision": OOLONG_REV,
            "split": "validation",
            "selected_row_id": row["id"],
            "selection": "first matching row in pinned shard/row order, matching pinned author loader",
            "matching_rows": inventory["matching_rows"],
            "distinct_contexts": len(inventory["plain_context_hashes"]),
            "q1_gold_binding_verified": True,
            "q1_pairs": len(expected),
            "context_sha256": sha(row["context_window_text"].encode()),
        }
    )
    return row["context_window_text"], labelled


def main() -> None:
    if (ROOT / "sources.json").exists():
        raise RuntimeError(
            "Acquisition already finalized; inspect its manifest rather than overwrite samples"
        )
    records = []
    raw = LOCAL / "sources"
    pairs = json.loads(
        download(
            f"https://huggingface.co/datasets/mit-oasys/oolong-pairs/resolve/{PAIRS_REV}/data/oolong-pairs-32768.json",
            raw / "pairs-32768.json",
            records,
        )
    )
    for repo, rev, label in (
        ("mit-oasys/oolong-pairs", PAIRS_REV, "pairs"),
        ("oolongbench/oolong-synth", OOLONG_REV, "oolong"),
        ("LongHorizonReasoning/longcot", LONGCOT_DATA_REV, "longcot"),
    ):
        download(
            f"https://huggingface.co/datasets/{repo}/raw/{rev}/README.md",
            raw / f"{label}-README.md",
            records,
        )
    vendor = ROOT / "vendor"
    download(
        f"https://raw.githubusercontent.com/alexzhang13/spec-ptc/{SCORER_REV}/benchmark/oolong_campaign/data.py",
        vendor / "pairs_source.py",
        records,
    )
    download(
        f"https://raw.githubusercontent.com/alexzhang13/spec-ptc/{SCORER_REV}/LICENSE",
        vendor / "PAIRS-LICENSE",
        records,
    )
    codebase = f"https://raw.githubusercontent.com/LongHorizonReasoning/longcot/{LONGCOT_CODE_REV}"
    for name in (
        "_types.py",
        "_parsing.py",
        "_verify/_math.py",
        "_verify/_cs.py",
        "_verify/_regexes.py",
        "_verify/_fallback.py",
    ):
        download(f"{codebase}/src/{name}", vendor / "longcot" / name, records)
    for directory in (vendor, vendor / "longcot", vendor / "longcot/_verify"):
        (directory / "__init__.py").write_text("", encoding="utf-8")
    download(f"{codebase}/LICENSE", vendor / "LONGCOT-LICENSE", records)
    download(f"{codebase}/src/_verifier.py", raw / "longcot-dispatch.py", records)
    populations = {
        "pairs": [
            {
                "id": str(q["id"]),
                "prompt": q["question"],
                "answer": q["answer"],
                "template": q["type"],
            }
            for q in pairs
        ]
    }
    for domain in ("math", "cs"):
        download(
            f"https://huggingface.co/datasets/LongHorizonReasoning/longcot/resolve/{LONGCOT_DATA_REV}/data/{domain}/easy.parquet",
            raw / f"{domain}-easy.parquet",
            records,
        )
        rows = pq.read_table(raw / f"{domain}-easy.parquet").to_pylist()
        github = json.loads(
            download(
                f"{codebase}/src/data/{domain}/easy.json",
                raw / f"{domain}-easy-source.json",
                records,
            )
        )["questions"]
        by_id = {str(q["question_id"]): q for q in github}
        normalized = []
        for row in rows:
            q = by_id[str(row["question_id"])]
            answer = json.loads(row["answer"])
            assert q["prompt"] == row["prompt"]
            assert q["answer"] == answer
            assert q["problem"]["template"] == row["template"]
            normalized.append(
                {
                    "id": str(row["question_id"]),
                    "prompt": row["prompt"],
                    "answer": answer,
                    "template": row["template"],
                    "problem": q["problem"],
                }
            )
        assert len(by_id) == len(normalized)
        populations[domain] = normalized
    plain, labelled = context(records)
    write_json(LOCAL / "gold/context-with-labels.json", {"context": labelled})
    write_json(LOCAL / "inputs/context-32768.json", {"context": plain})
    selections = {}
    for domain, rows in populations.items():
        ordered = sorted(rows, key=lambda q: q["id"])
        assert len({q["id"] for q in ordered}) == len(ordered)
        chosen = random.Random(20261210).sample(ordered, 5)
        ids = [q["id"] for q in chosen]
        selections[domain] = {
            "eligible_count": len(rows),
            "selected_ids": ids,
            "pilot_id": ids[0],
            "ordering": "lexicographic str(id), independently seeded random.Random.sample",
        }
        write_json(LOCAL / f"gold/{domain}.json", rows)
        for q in chosen:
            public = {
                "domain": domain,
                "id": q["id"],
                "query": q["prompt"],
                "context": plain if domain == "pairs" else q["prompt"],
            }
            write_json(LOCAL / f"inputs/{domain}/{q['id']}.json", public)
            selections[domain].setdefault("input_sha256", {})[q["id"]] = sha(
                json.dumps(public, sort_keys=True, ensure_ascii=False).encode()
            )
    write_json(
        ROOT / "samples.json",
        {
            "seed": 20261210,
            "sample_size": 5,
            "pairs_context_len": 32768,
            "exclusions": [],
            "populations": selections,
        },
    )
    write_json(
        ROOT / "sources.json",
        {
            "revisions": {
                "pairs": PAIRS_REV,
                "oolong": OOLONG_REV,
                "longcot_data": LONGCOT_DATA_REV,
                "longcot_evaluator": LONGCOT_CODE_REV,
                "pairs_scorer": SCORER_REV,
            },
            "records": records,
            "context_sha256": sha(plain.encode()),
            "labelled_context_sha256": sha(labelled.encode()),
            "longcot_hf_github_equality": True,
            "generated_artifacts": {
                p.relative_to(ROOT).as_posix(): sha(p.read_bytes())
                for base in (LOCAL / "gold", LOCAL / "inputs")
                for p in base.rglob("*.json")
            },
            "generator_reimplemented": False,
        },
    )
    print(json.dumps(selections, indent=2), flush=True)


if __name__ == "__main__":
    main()
