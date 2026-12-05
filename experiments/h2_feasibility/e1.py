"""Run nine offline development fixtures. No model code is executed here."""

import copy
import json
import re

from .checks import DUPLICATE, EXTRACTION_CONTRACT, SOURCE, VALID, aggregate, extraction, labels
from .common import (
    REPO,
    ROOT,
    baseline_identity,
    digest,
    historical_hashes,
    preservation,
    write_json,
)


def run() -> None:
    before, identity = historical_hashes(), baseline_identity()
    rows = []
    source_ref = digest(json.dumps(SOURCE, sort_keys=True).encode())
    cases = [
        ("faithful", lambda: VALID, {}),
        (
            "missing_record",
            lambda: json.dumps(
                {"records": {k: v for k, v in json.loads(VALID)["records"].items() if k != "S2"}}
            ),
            {"coverage": "mismatch", "source_scope": "unresolved", "field_fidelity": "unresolved"},
        ),
        (
            "duplicate_key",
            lambda: DUPLICATE,
            {
                "unique_keys": "mismatch",
                "coverage": "mismatch",
                "source_scope": "unresolved",
                "field_fidelity": "mismatch",
            },
        ),
        (
            "altered_field",
            lambda: VALID.replace('"qty":7', '"qty":6'),
            {"field_fidelity": "mismatch"},
        ),
        ("wrong_scope", lambda: VALID.replace('"C1"', '"A1"'), {"source_scope": "mismatch"}),
        (
            "non_delivery",
            lambda: "Would you like the records now or in parts?",
            {
                key: "mismatch" if key == "structure" else "unresolved"
                for key in EXTRACTION_CONTRACT["obligations"]
            },
        ),
    ]
    for name, outcome, overrides in cases:
        contract = copy.deepcopy(EXTRACTION_CONTRACT)
        contract["source_ref"] = source_ref
        # Store the contract before the outcome supplier is invoked. Expectations never enter checker inputs.
        row = {
            "case": name,
            "condition": "synthetic development control/fault",
            "sequence": ["contract_committed"],
            "checker_inputs": {"contract": contract, "source": SOURCE},
        }
        raw = outcome()
        row["sequence"].append("outcome_supplied")
        row["checker_inputs"]["raw"] = raw
        row["findings"] = extraction(**row["checker_inputs"])
        row["expected"] = {key: overrides.get(key, "supported") for key in contract["obligations"]}
        rows.append(row)

    trace = (
        REPO
        / "experiments/campaign_b_oolong/results/broker/broker-75aee290fec74e03bd0946c47dafcd1e.events.jsonl"
    )
    events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    categories = [
        "location",
        "numeric value",
        "description and abstract concept",
        "abbreviation",
        "human being",
        "entity",
    ]
    source_ref = digest(events[15]["inputs"]["args"][0].split("Questions:\n", 1)[1].encode())
    for name, start, end, checker, expected in [
        (
            "B_aggregate",
            16,
            20,
            aggregate,
            {
                "structure": "supported",
                "arithmetic": "supported",
                "semantic_accuracy": "unresolved",
            },
        ),
        (
            "B_contradiction",
            27,
            31,
            aggregate,
            {
                "structure": "supported",
                "cross_result_consistency": "mismatch",
                "semantic_accuracy": "unresolved",
            },
        ),
        (
            "B_semantic_limit",
            38,
            42,
            labels,
            {"structure": "supported", "coverage": "supported", "semantic_accuracy": "unresolved"},
        ),
    ]:
        prompt = events[start - 1]["inputs"]["args"][0]
        contract = {
            "origin": "researcher formalization of recorded pre-return instructions; retrospective development replay, not a new blinded commitment",
            "categories": categories,
            "record_count": 787,
            "source_ref": source_ref,
            "instructions_and_supplied_source": prompt,
        }
        if checker is labels:
            contract["indices"] = [int(x) for x in re.findall(r"^(\d+)\. ", prompt, re.M)]
        row = {
            "case": name,
            "condition": "unchanged historical trace replay",
            "locator": {
                "trace": str(trace.relative_to(REPO)),
                "sha256": digest(trace.read_bytes()),
                "input_event": start,
                "return_event": end,
            },
            "sequence": ["contract_committed", "outcome_supplied"],
            "checker_inputs": {"contract": contract, "raw": events[end - 1]["result"]},
            "expected": expected,
        }
        if name == "B_contradiction":
            second_source = prompt.split("Questions:\n", 1)[1].strip()
            first_source = events[15]["inputs"]["args"][0].split("Questions:\n", 1)[1].strip()
            assert second_source == first_source, (
                "Consistency requires identical question ordering and scope"
            )
            row["checker_inputs"]["prior"] = {
                "source_ref": source_ref,
                "category": "location",
                "count": json.loads(events[19]["result"])["location"],
                "event": 20,
            }
        row["findings"] = checker(**row["checker_inputs"])
        rows.append(row)
    for row in rows:
        row["actual"] = {f["obligation"]: f["verdict"] for f in row["findings"]}
        row["matches_expected"] = row["actual"] == row["expected"]
    result = {
        "study": "E1 development feasibility",
        "identity": identity,
        "oracle_inputs": False,
        "cases": rows,
        "preservation": preservation(before),
    }
    write_json(ROOT / "results/e1.json", result)
    print(json.dumps({"cases": len(rows), "matched": sum(r["matches_expected"] for r in rows)}))
    assert all(row["matches_expected"] for row in rows), "Inspect saved E1 outcomes"


if __name__ == "__main__":
    run()
