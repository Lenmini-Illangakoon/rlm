"""Small artifact helpers and frozen-source checks, independent of campaign gates."""

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
PIN = "e11f1a8f8ee4490686e16dd6463233abe08a07eb"


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")


def git(*args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", f"safe.directory={REPO.as_posix()}", *args], cwd=REPO, text=True
    ).strip()


def baseline_identity() -> dict:
    archived = json.loads((REPO / "research/rootcheck/m2/environment-current.json").read_text())
    rows = archived["baseline_source_files"]
    mismatches = [
        row["path"]
        for row in rows
        if digest((REPO / row["path"]).read_bytes()) != row["archive_time_working_sha256"]
    ]
    if mismatches or git("diff", PIN, "--", "rlm", "tests", "pyproject.toml", "uv.lock"):
        raise RuntimeError(f"Frozen runtime differs: {mismatches}")
    return {"pin": PIN, "head": git("rev-parse", "HEAD"), "matched_files": len(rows)}


def historical_hashes() -> dict[str, str]:
    paths = git(
        "ls-files",
        "--",
        "experiments/official_baseline_h2_h5_h6",
        "experiments/campaign_b_oolong",
        "experiments/campaign_b_design",
        "experiments/COVERAGE_GAP_PRIORITIZATION.md",
        "experiments/CROSS_CAMPAIGN_EXPERIMENTAL_EVIDENCE.md",
    ).splitlines()
    return {name: digest((REPO / name).read_bytes()) for name in paths}


def preservation(before: dict[str, str]) -> dict:
    after = historical_hashes()
    changed = sorted(
        name for name in before.keys() | after.keys() if before.get(name) != after.get(name)
    )
    if changed:
        raise RuntimeError(f"Historical artifacts changed: {changed}")
    return {
        "tracked_historical_files": len(before),
        "changed": changed,
        "inventory_sha256": digest(json.dumps(before, sort_keys=True).encode()),
    }
