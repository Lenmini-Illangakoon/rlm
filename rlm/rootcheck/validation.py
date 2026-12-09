"""Bounded source predicates adapted from the preserved E1 extraction checks.

The supplied source adapter and prospective contract are trusted inputs. Checks
establish source conformance, never unrestricted semantic or external correctness.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Literal

Verdict = Literal["supported", "mismatch", "unresolved"]


def freeze(value: Any) -> str:
    """Strict, immutable JSON representation; unsupported host objects fail loudly."""
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False)


def fingerprint(value: Any) -> str:
    return hashlib.sha256(freeze(value).encode()).hexdigest()


@dataclass(frozen=True)
class OutcomeContract:
    """A researcher-authored record extraction obligation and its source binding.

    Each source record has key, scope, revision and the declared result fields.
    Highest revision within scope supersedes earlier versions. Tied latest sources
    are ambiguous, not silently selected. Source normalization is outside this class.
    """

    name: str
    specification: str

    @classmethod
    def extraction(
        cls,
        name: str,
        *,
        requirement: str,
        subgoal: str,
        source_payload: str | list | dict,
        source_records: list[dict],
        scope: str = "current",
        value_field: str = "qty",
        fields: dict[str, str] | None = None,
        total_field: str | None = None,
        semantic_requirement: str | None = None,
    ) -> "OutcomeContract":
        fields = fields or {value_field: "int", "source_id": "str"}
        if (
            not name
            or not requirement
            or not subgoal
            or "source_id" not in fields
            or value_field not in fields
        ):
            raise ValueError(
                "Named contract, original requirement, subgoal and source fields required"
            )
        if any(kind not in {"int", "str"} for kind in fields.values()):
            raise ValueError("Only exact integer/string record fields are supported")
        for record in source_records:
            if not {"key", "scope", "revision", *fields} <= record.keys():
                raise ValueError("Source adapter omitted a required field")
            if type(record["revision"]) is not int or any(
                type(record[k]) is not str for k in ("key", "scope", "source_id")
            ):
                raise ValueError("Invalid source identity or revision")
            if any(
                type(record[k]) is not {"int": int, "str": str}[kind] for k, kind in fields.items()
            ):
                raise ValueError("Source adapter field types do not match contract")
        return cls(
            name,
            freeze(
                {
                    "name": name,
                    "origin": "explicit task/researcher-authored; registered before execution",
                    "requirement": requirement,
                    "subgoal": subgoal,
                    "source_payload": source_payload,
                    "source_records": source_records,
                    "scope": scope,
                    "fields": fields,
                    "value_field": value_field,
                    "total_field": total_field,
                    "semantic_requirement": semantic_requirement,
                    "version_rule": "unique highest integer revision within scope",
                    "limitations": "Source conformance only; trusted source adapter; no general semantic correctness or terminal acceptance guarantee.",
                }
            ),
        )


def finding(obligation: str, expected: str, verdict: Verdict, evidence: Any) -> dict:
    return {
        "obligation": obligation,
        "expected": expected,
        "verdict": verdict,
        "evidence": evidence,
    }


def reject_constant(value: str) -> None:
    raise ValueError(f"Non-finite JSON value: {value}")


def validate(spec: dict, raw: Any, *, source_bound: bool) -> list[dict]:
    """Inspect raw text before duplicate keys are overwritten by ordinary parsing."""
    duplicates: list[str] = []

    def pairs(items: list[tuple[str, Any]]) -> dict:
        output = {}
        for key, value in items:
            if key in output:
                duplicates.append(key)
            output[key] = value
        return output

    obligations = {
        "structure": "Return the exact declared JSON object and record field types.",
        "uniqueness": "No duplicate JSON keys or record IDs.",
        "coverage": "Include every in-scope source key once, with no extra records.",
        "source_scope": "Use the unique latest in-scope source_id for each record.",
        "field_fidelity": "Copy declared values from their bound source records.",
    }
    if spec["total_field"]:
        obligations["consistency"] = "Reported total equals the sum of returned record values."
    if spec["semantic_requirement"]:
        obligations["semantic_accuracy"] = spec["semantic_requirement"]
    try:
        value = (
            json.loads(raw, object_pairs_hook=pairs, parse_constant=reject_constant)
            if isinstance(raw, str)
            else json.loads(freeze(raw))
        )
    except (ValueError, TypeError, RecursionError) as exc:
        return [
            finding(
                key,
                expected,
                "mismatch" if key == "structure" else "unresolved",
                str(exc) if key == "structure" else "Required JSON unavailable",
            )
            for key, expected in obligations.items()
        ]
    fields = spec["fields"]
    top_keys = {"records"} | ({spec["total_field"]} if spec["total_field"] else set())
    shape = (
        type(value) is dict
        and set(value) == top_keys
        and type(value.get("records")) is dict
        and all(
            type(record) is dict
            and set(record) == set(fields)
            and all(type(record[k]) is {"int": int, "str": str}[kind] for k, kind in fields.items())
            for record in value["records"].values()
        )
    )
    checks = [
        finding(
            "structure",
            obligations["structure"],
            "supported" if shape else "mismatch",
            "Exact field/type comparison",
        ),
        finding(
            "uniqueness",
            obligations["uniqueness"],
            "mismatch" if duplicates else "supported",
            {"duplicate_keys": duplicates},
        ),
    ]
    if not shape:
        return checks + [
            finding(k, obligations[k], "unresolved", "Required shape unavailable")
            for k in obligations
            if k not in {"structure", "uniqueness"}
        ]
    grouped: dict[str, list[dict]] = {}
    for record in spec["source_records"]:
        if record["scope"] == spec["scope"]:
            grouped.setdefault(record["key"], []).append(record)
    latest = {}
    ambiguous = []
    for key, sources in grouped.items():
        revision = max(row["revision"] for row in sources)
        candidates = [row for row in sources if row["revision"] == revision]
        if len(candidates) == 1:
            latest[key] = candidates[0]
        else:
            ambiguous.append(key)
    records = value["records"]
    missing, extra = (
        sorted(grouped.keys() - records.keys()),
        sorted(records.keys() - grouped.keys()),
    )
    checks.append(
        finding(
            "coverage",
            obligations["coverage"],
            "unresolved"
            if not source_bound
            else "mismatch"
            if missing or extra or duplicates
            else "supported",
            {"missing": missing, "extra": extra, "ambiguous_source_keys": ambiguous},
        )
    )
    for obligation, keys in (
        ("source_scope", ["source_id"]),
        ("field_fidelity", [k for k in fields if k != "source_id"]),
    ):
        differences = [
            {
                "key": key,
                "field": field,
                "observed": records[key][field],
                "source_value": latest[key][field],
                "source_id": latest[key]["source_id"],
                "revision": latest[key]["revision"],
            }
            for key in sorted(latest.keys() & records.keys())
            for field in keys
            if records[key][field] != latest[key][field]
        ]
        verdict: Verdict = (
            "unresolved"
            if not source_bound
            else "mismatch"
            if differences
            else "unresolved"
            if ambiguous or missing or extra or duplicates
            else "supported"
        )
        checks.append(
            finding(
                obligation,
                obligations[obligation],
                verdict,
                {
                    "differences": differences,
                    "ambiguous_source_keys": ambiguous,
                    "source_bound": source_bound,
                },
            )
        )
    if spec["total_field"]:
        observed = value[spec["total_field"]]
        quantities = [row[spec["value_field"]] for row in records.values()]
        numeric = all(type(qty) is int for qty in quantities)
        checks.append(
            finding(
                "consistency",
                obligations["consistency"],
                "unresolved"
                if not numeric
                else "supported"
                if type(observed) is int and observed == sum(quantities)
                else "mismatch",
                {
                    "reported": observed,
                    "computed_from_returned_records": sum(quantities) if numeric else None,
                    "limitation": "Arithmetic consistency does not validate source fidelity.",
                },
            )
        )
    if spec["semantic_requirement"]:
        checks.append(
            finding(
                "semantic_accuracy",
                spec["semantic_requirement"],
                "unresolved",
                "No independent semantic predicate is registered.",
            )
        )
    return checks
