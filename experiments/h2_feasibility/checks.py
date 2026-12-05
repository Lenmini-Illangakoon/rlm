"""Experimental checks for explicitly supplied obligations, not a general validator.

No benchmark answers, expected verdicts, assessment labels or recovery policy are inputs.
The source adapter is trusted only for this tiny, exact-field task family.
"""

import json
from typing import Any

SOURCE = [
    {"scope": "current", "source_id": "C1", "id": "S1", "qty": 7},
    {"scope": "current", "source_id": "C2", "id": "S2", "qty": 11},
    {"scope": "current", "source_id": "C3", "id": "S3", "qty": 5},
    {"scope": "archive", "source_id": "A1", "id": "S1", "qty": 6},
]
EXTRACTION_CONTRACT = {
    "origin": "researcher-authored synthetic task requirement; fixed before outcomes",
    "scope": "current",
    "obligations": {
        "structure": "Return only JSON: records maps IDs to integer qty and string source_id.",
        "unique_keys": "No duplicate JSON object keys, including nested keys.",
        "coverage": "Include every current-source ID exactly once, with no extra IDs.",
        "source_scope": "Each source_id refers to the current source record for that ID.",
        "field_fidelity": "Copy qty exactly from that current source record.",
    },
    "limits": "No guarantee of external truth, downstream computation or semantic reasoning.",
}
VALID = '{"records":{"S1":{"qty":7,"source_id":"C1"},"S2":{"qty":11,"source_id":"C2"},"S3":{"qty":5,"source_id":"C3"}}}'
DUPLICATE = VALID.replace(
    '"S1":{"qty":7,"source_id":"C1"}',
    '"S1":{"qty":7,"source_id":"C1"},"S1":{"qty":6,"source_id":"C1"}',
)


def finding(obligation: str, verdict: str, evidence: Any, limitation: str = "") -> dict:
    return {
        "obligation": obligation,
        "verdict": verdict,
        "evidence": evidence,
        "limitation": limitation,
    }


def extraction(contract: dict, source: list[dict], raw: str) -> list[dict]:
    duplicates = []

    def pairs(items: list[tuple[str, Any]]) -> dict:
        result = {}
        for key, value in items:
            if key in result:
                duplicates.append(key)
            result[key] = value
        return result

    try:
        value = json.loads(raw, object_pairs_hook=pairs)
    except json.JSONDecodeError as exc:
        return [finding("structure", "mismatch", {"position": exc.pos, "message": exc.msg})] + [
            finding(key, "unresolved", "Required JSON could not be decoded")
            for key in contract["obligations"]
            if key != "structure"
        ]
    shape = (
        type(value) is dict
        and set(value) == {"records"}
        and type(value["records"]) is dict
        and all(
            type(row) is dict
            and set(row) == {"qty", "source_id"}
            and type(row["qty"]) is int
            and type(row["source_id"]) is str
            for row in value["records"].values()
        )
    )
    findings = [
        finding("structure", "supported" if shape else "mismatch", "Exact field/type check"),
        finding(
            "unique_keys", "mismatch" if duplicates else "supported", {"duplicates": duplicates}
        ),
    ]
    if not shape:
        return findings + [
            finding(k, "unresolved", "Required shape unavailable")
            for k in ("coverage", "source_scope", "field_fidelity")
        ]
    expected_source = {row["id"]: row for row in source if row["scope"] == contract["scope"]}
    if len(expected_source) != sum(row["scope"] == contract["scope"] for row in source):
        raise ValueError("Ambiguous source IDs: this source adapter does not support them")
    records = value["records"]
    missing, extra = (
        sorted(expected_source.keys() - records.keys()),
        sorted(records.keys() - expected_source.keys()),
    )
    findings.append(
        finding(
            "coverage",
            "mismatch" if missing or extra or duplicates else "supported",
            {"missing": missing, "extra": extra, "duplicate_keys": duplicates},
        )
    )
    for obligation, field in (("source_scope", "source_id"), ("field_fidelity", "qty")):
        differences = [
            {"id": key, "source_record": expected_source[key], "observed": records[key][field]}
            for key in sorted(expected_source.keys() & records.keys())
            if records[key][field] != expected_source[key][field]
        ]
        verdict = (
            "mismatch"
            if differences
            else "unresolved"
            if missing or extra or duplicates
            else "supported"
        )
        findings.append(
            finding(
                obligation,
                verdict,
                differences,
                "Compared surviving fields; raw duplicate evidence retained. No external-truth claim.",
            )
        )
    return findings


def aggregate(contract: dict, raw: str, prior: dict | None = None) -> list[dict]:
    value = json.loads(raw)
    if prior is None:
        keys = contract["categories"]
        valid = set(value) == set(keys) | {"total"} and all(
            type(v) is int and v >= 0 for v in value.values()
        )
        arithmetic = (
            valid and sum(value[k] for k in keys) == value["total"] == contract["record_count"]
        )
        return [
            finding("structure", "supported" if valid else "mismatch", value),
            finding(
                "arithmetic",
                "supported" if arithmetic else "mismatch",
                {"total": value.get("total")},
            ),
            finding(
                "semantic_accuracy",
                "unresolved",
                "No per-item assignments or independently established labels",
            ),
        ]
    indices = value["indices"]
    valid = all(type(i) is int and 1 <= i <= contract["record_count"] for i in indices)
    valid = valid and len(indices) == len(set(indices)) == value["count"]
    same_scope = prior["source_ref"] == contract["source_ref"] and prior["category"] == "location"
    return [
        finding("structure", "supported" if valid else "mismatch", {"count": len(indices)}),
        finding(
            "cross_result_consistency",
            "unresolved"
            if not same_scope
            else "supported"
            if prior["count"] == value["count"]
            else "mismatch",
            {"previous": prior, "observed_count": value["count"]},
            "Disagreement does not identify the correct count.",
        ),
        finding(
            "semantic_accuracy", "unresolved", "No independently established semantic membership"
        ),
    ]


def labels(contract: dict, raw: str) -> list[dict]:
    items = [line.split("|", 1) for line in raw.splitlines()]
    valid = all(
        len(item) == 2 and item[0].isdigit() and item[1] in contract["categories"] for item in items
    )
    indices = [int(item[0]) for item in items] if valid else []
    coverage = (
        valid and len(indices) == len(set(indices)) and set(indices) == set(contract["indices"])
    )
    return [
        finding("structure", "supported" if valid else "mismatch", "Index and exact-label syntax"),
        finding(
            "coverage",
            "supported" if coverage else "mismatch",
            {"returned": len(indices), "requested": len(contract["indices"])},
        ),
        finding(
            "semantic_accuracy",
            "unresolved",
            "Source questions are available; their correct categories are not established by these checks.",
        ),
    ]
