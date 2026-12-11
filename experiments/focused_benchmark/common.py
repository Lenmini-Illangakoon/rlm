"""Paths, hashes and immutable JSON records; never discovers credentials."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
LOCAL = ROOT / ".local"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )


def config() -> dict:
    return read_json(ROOT / "config.json")


def python_sources(base: Path) -> list[Path]:
    """Python files under base, pruning .local and __pycache__ instead of walking them.

    .local/staging holds a copied runtime per sandbox, so walking it made every run manifest
    slower over time; the files found are the same as a filtered rglob.
    """
    found = []
    for directory, folders, files in base.walk():
        folders[:] = [f for f in folders if f not in {".local", "__pycache__"}]
        found += [directory / f for f in files if f.endswith(".py")]
    return found
