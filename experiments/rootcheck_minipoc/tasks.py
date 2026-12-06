"""Small authored shipment tasks and an independent deterministic parser/solver.

JSONL, TSV and a mixed explicit-line grammar exercise source adaptation. These
are controlled conformance fixtures, not natural execution or held-out benchmarks.
"""

import json
import random
from dataclasses import dataclass

from rlm.rootcheck import OutcomeContract


@dataclass(frozen=True)
class ShipmentTask:
    document: str
    format: str

    def source_records(self) -> list[dict]:
        return parse_sources(self.document, self.format)

    def contract(self, *, total: bool = False, semantic: bool = False) -> OutcomeContract:
        return OutcomeContract.extraction(
            "manifest_total" if total else "manifest",
            requirement="Use current sources and highest revision. Eligible shipments have positive requested quantity, enough stock, quality=1 and hold=0. Rank by requested quantity descending, then ID; report top three and their total.",
            subgoal="Extract every request, stock, quality and hold value, retaining the unique latest current source_id for each key.",
            source_payload=self.document,
            source_records=self.source_records(),
            value_field="value",
            fields={"value": "int", "source_id": "str"},
            total_field="total" if total else None,
            semantic_requirement="Resolve whether an unrecorded shipment unit conversion is applicable."
            if semantic
            else None,
        )


def make_task(
    size: int = 8, *, seed: int = 11, format: str = "jsonl", ambiguous: bool = False
) -> ShipmentTask:
    rows = []
    for index in range(size):
        shipment = f"SH-{index + 1:03}"
        requested = 10 + index * 3
        values = {
            "request": requested,
            "stock": requested + (5 if index % 3 else -1),
            "quality": int(index % 5 != 0),
            "hold": int(index % 7 == 0),
        }
        for kind, value in values.items():
            base = {
                "key": kind + "/" + shipment,
                "value": value,
                "source_id": f"{kind}-{shipment}-v1",
                "scope": "current",
                "revision": 1,
            }
            rows.append(base)
            rows.append(
                {
                    **base,
                    "source_id": f"archive-{kind}-{shipment}",
                    "scope": "archive",
                    "value": 999,
                }
            )
            if kind == "stock" and index % 4 == 0:
                rows.append(
                    {
                        **base,
                        "source_id": f"{kind}-{shipment}-v2",
                        "revision": 2,
                        "value": requested + 2,
                    }
                )
    if ambiguous:
        base = next(
            row for row in rows if row["key"] == "request/SH-002" and row["scope"] == "current"
        )
        rows.append({**base, "source_id": "conflicting-request-SH-002", "value": base["value"] + 1})
    random.Random(seed).shuffle(rows)
    lines = []
    for index, row in enumerate(rows):
        kind = format if format != "mixed" else ("jsonl", "tsv", "notes")[index % 3]
        if kind == "jsonl":
            line = json.dumps(row, ensure_ascii=False)
        elif kind == "tsv":
            line = "\t".join(
                str(row[key]) for key in ("key", "source_id", "scope", "revision", "value")
            )
        elif kind == "notes":
            line = f"{row['source_id']} | {row['key']} | scope={row['scope']}; revision={row['revision']}; value={row['value']}"
        else:
            raise ValueError("Unsupported fixture format")
        lines.append((kind + ":" if format == "mixed" else "") + line)
    return ShipmentTask("\n".join(lines), format)


def parse_sources(document: str, format: str) -> list[dict]:
    rows = []
    for line in document.splitlines():
        kind, line = line.split(":", 1) if format == "mixed" else (format, line)
        if kind == "jsonl":
            row = json.loads(line)
        elif kind == "tsv":
            key, source_id, scope, revision, value = line.split("\t")
            row = {
                "key": key,
                "source_id": source_id,
                "scope": scope,
                "revision": int(revision),
                "value": int(value),
            }
        elif kind == "notes":
            source_id, key, fields = line.split(" | ")
            values = dict(item.split("=") for item in fields.split("; "))
            row = {
                "key": key,
                "source_id": source_id,
                "scope": values["scope"],
                "revision": int(values["revision"]),
                "value": int(values["value"]),
            }
        else:
            raise ValueError("Unsupported fixture format")
        rows.append(row)
    return rows


def deterministic_manifest(task: ShipmentTask) -> dict:
    """Reference solver selects current/latest rows; it refuses ambiguous winners."""
    output = {}
    records = task.source_records()
    for key in sorted({row["key"] for row in records if row["scope"] == "current"}):
        candidates = [row for row in records if row["key"] == key and row["scope"] == "current"]
        candidates.sort(key=lambda row: row["revision"], reverse=True)
        if len(candidates) > 1 and candidates[0]["revision"] == candidates[1]["revision"]:
            raise ValueError("Ambiguous latest source")
        output[key] = {"value": candidates[0]["value"], "source_id": candidates[0]["source_id"]}
    return {"records": output}


def reconcile(manifest: dict) -> dict:
    records = manifest["records"]
    eligible = []
    for key, row in records.items():
        if not key.startswith("request/"):
            continue
        shipment = key.split("/", 1)[1]
        required = row["value"]
        if (
            required > 0
            and records["stock/" + shipment]["value"] >= required
            and records["quality/" + shipment]["value"] == 1
            and records["hold/" + shipment]["value"] == 0
        ):
            eligible.append((shipment, required))
    top = sorted(eligible, key=lambda item: (-item[1], item[0]))[:3]
    return {"selected": [item[0] for item in top], "total": sum(item[1] for item in top)}


def injected_outcome(task, fault: str) -> str:
    value = deterministic_manifest(task)
    key = "request/SH-002"
    if fault == "missing":
        del value["records"][key]
    elif fault == "altered":
        value["records"][key]["value"] += 17
    elif fault in {"archive", "superseded"}:
        key = "stock/SH-001" if fault == "superseded" else key
        row = next(
            row
            for row in task.source_records()
            if row["key"] == key
            and row["scope"] == ("archive" if fault == "archive" else "current")
            and row["revision"] == 1
        )
        value["records"][key] = {"value": row["value"], "source_id": row["source_id"]}
    raw = json.dumps(value)
    if fault == "duplicate":
        payload = json.dumps(value["records"][key])
        raw = raw.replace(
            json.dumps(key) + ": " + payload,
            json.dumps(key) + ": " + payload + ", " + json.dumps(key) + ": " + payload,
        )
    elif fault == "non_delivery":
        raw = "Would you like me to extract the records?"
    return raw
