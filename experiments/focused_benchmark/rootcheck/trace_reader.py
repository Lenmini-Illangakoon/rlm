"""Reads manifest-listed inputs only, after path and SHA-256 checks (Step 1, P0 §1).
In: an input id and kind. Out: parsed events of a recorded or constructed trace (Step 9, P0 §9),
or the tokenizer folder. Identities, paths and digests stay here, so the analyser receives
events only and cannot pick up a score, a reference value or another run.
"""

import hashlib
import json
import os
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from .models import CheckStatus, reject_duplicate_keys

BENCHMARK_DIR = Path(__file__).resolve().parents[1]
MANIFEST_PATH = Path(__file__).resolve().parent / "manifest.json"


class InputKind(StrEnum):
    RECORDED_TRACE = "recorded_trace"  # Event log of one recorded run.
    CONSTRUCTED_TRACE = "constructed_trace"  # Test case built from a recorded run (P0 §9).
    TOKENIZER = "tokenizer"  # Cached tokenizer file.


# The whole relative path must fit its kind, so no sibling file such as a score can be listed.
PATH_PATTERNS = {
    InputKind.RECORDED_TRACE: re.compile(r"\.local/evidence/[A-Za-z0-9_-]+/trace\.jsonl"),
    # The trace only. Other files of a constructed case are not inputs of the analyser.
    InputKind.CONSTRUCTED_TRACE: re.compile(
        r"\.local/rootcheck/constructed/[A-Za-z0-9_-]+/trace\.jsonl"
    ),
    InputKind.TOKENIZER: re.compile(r"\.local/tokenizer/[0-9a-f]{40}"),
}
# Kinds that hold events. Both pass the same path, link and digest checks.
TRACE_KINDS = frozenset({InputKind.RECORDED_TRACE, InputKind.CONSTRUCTED_TRACE})
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")


class InputError(Exception):
    """An input was refused. `status` is what a preflight report records."""

    status = CheckStatus.FAIL


class ManifestError(InputError):
    """The manifest is malformed or does not list the requested input."""


class UnsafePathError(InputError):
    """The path leaves its permitted location or passes through a link."""


class HashMismatchError(InputError):
    """The file differs from the recorded evidence. Nothing was parsed."""


class MalformedTraceError(InputError):
    """The digest matched but the content is not one JSON object per line."""


class MissingInputError(InputError):
    """A listed file is absent, so dependent work cannot run."""

    status = CheckStatus.BLOCKED


@dataclass(frozen=True)
class ManifestEntry:
    """One approved input with its expected digest."""

    id: str
    kind: InputKind
    path: str
    sha256: str


def parse_entry(value: Any) -> ManifestEntry:
    """Validate one manifest entry, including where its path may point."""
    fields = set(ManifestEntry.__dataclass_fields__)
    if type(value) is not dict or set(value) != fields:
        raise ManifestError(f"each input needs exactly {sorted(fields)}")
    if not all(type(text) is str and text for text in value.values()):
        raise ManifestError("input values must be non-empty text")
    if value["kind"] not in list(InputKind):
        raise ManifestError(f"unknown input kind {value['kind']!r}")
    if not SHA256_PATTERN.fullmatch(value["sha256"]):
        raise ManifestError(f"{value['id']}: sha256 must be 64 lowercase hex digits")
    kind = InputKind(value["kind"])
    if not PATH_PATTERNS[kind].fullmatch(value["path"]):
        raise UnsafePathError(f"{value['id']}: path is not a permitted {kind} location")
    return ManifestEntry(value["id"], kind, value["path"], value["sha256"])


def parse_manifest(raw: bytes) -> dict[str, ManifestEntry]:
    """Read the manifest into entries by id; repeats are refused."""
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=reject_duplicate_keys)
    except ValueError as exc:
        raise ManifestError(f"manifest: {exc}") from exc
    if type(data) is not dict or set(data) != {"inputs"} or type(data["inputs"]) is not list:
        raise ManifestError("manifest needs exactly one list named 'inputs'")
    entries = [parse_entry(value) for value in data["inputs"]]
    for field in ("id", "path"):
        values = [getattr(entry, field) for entry in entries]
        if len(values) != len(set(values)):
            raise ManifestError(f"repeated input {field}")
    return {entry.id: entry for entry in entries}


class TraceReader:
    """Resolves, verifies and reads the inputs that the manifest lists."""

    def __init__(self, base_dir: Path = BENCHMARK_DIR, manifest_path: Path = MANIFEST_PATH):
        self.base_dir = base_dir.resolve(strict=True)
        self.entries = parse_manifest(manifest_path.read_bytes())

    def entry(self, input_id: str, kind: InputKind) -> ManifestEntry:
        """The listed input with this id and kind; anything else is refused."""
        entry = self.entries.get(input_id)
        if entry is None or entry.kind is not kind:
            raise ManifestError(f"{input_id!r} is not a listed {kind}")
        return entry

    def resolve_path(self, entry: ManifestEntry) -> Path:
        """The input's path, refused if it goes through a link or alias."""
        path = self.base_dir.joinpath(*entry.path.split("/"))
        # Any symlink, junction, short name or case variant makes the real path differ.
        if os.path.realpath(path) != str(path):
            raise UnsafePathError(f"{entry.id}: path passes through a link or alias")
        if not path.is_file():
            raise MissingInputError(f"{entry.id}: file not found")
        # A hard link could give a protected file a permitted name.
        if path.stat().st_nlink != 1:
            raise UnsafePathError(f"{entry.id}: file has more than one hard link")
        return path

    def read_verified(self, entry: ManifestEntry) -> bytes:
        """Return the exact bytes that were hashed, so nothing can change in between."""
        raw = self.resolve_path(entry).read_bytes()
        actual = hashlib.sha256(raw).hexdigest()
        if actual != entry.sha256:
            raise HashMismatchError(f"{entry.id}: expected {entry.sha256}, found {actual}")
        return raw

    def read_trace(
        self, input_id: str, kind: InputKind = InputKind.RECORDED_TRACE
    ) -> tuple[dict[str, Any], ...]:
        """Return the events in file order. A constructed trace has to be asked for as such."""
        if kind not in TRACE_KINDS:
            raise ManifestError(f"a {kind} is not a trace")
        # The kind must also match the listed one, so neither sort of trace is read as the other.
        raw = self.read_verified(self.entry(input_id, kind))
        events = []
        # Split bytes on LF only. str.splitlines() also splits on characters JSON text may contain.
        for number, line in enumerate(raw.removesuffix(b"\n").split(b"\n"), 1):
            try:
                event = json.loads(line.decode("utf-8"))
            except ValueError:
                event = None
            if type(event) is not dict:
                # Position only, because the line itself is private trace content.
                raise MalformedTraceError(f"{input_id}: line {number} is not a JSON object")
            events.append(event)
        return tuple(events)

    def tokenizer_directory(self, input_id: str) -> Path:
        """Return the cache directory only after the cache file's digest matches.

        `tiktoken` deletes a cache file with the wrong digest and tries to download it again.
        """
        entry = self.entry(input_id, InputKind.TOKENIZER)
        self.read_verified(entry)
        return self.resolve_path(entry).parent
