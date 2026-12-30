"""The reader opens listed files only, checks digests first and refuses unsafe paths.
This holds for recorded and for constructed traces.

Bad cases use made-up files. The last tests confirm the real inputs without showing content.
"""

import _winapi
import hashlib
import json
import os
import socket

import pytest

from experiments.focused_benchmark import rootcheck
from experiments.focused_benchmark.rootcheck import (
    alignment,
    bindings,
    candidates,
    decide,
    dependence,
    derivation,
    evaluator,
    exposure,
    feasibility,
    feedback,
    flow,
    helpers,
    identity,
    independence,
    intervention,
    ledger,
    lineage,
    marks,
    mock_hold,
    mock_intervention,
    models,
    names,
    program,
    provenance,
    reassess,
    reuse,
    risks,
    run_offline,
    screening,
    search,
    specification,
    tokens,
    trace_reader,
    usage,
    verification,
    versions,
)
from experiments.focused_benchmark.rootcheck.models import CheckStatus, load_policy
from experiments.focused_benchmark.rootcheck.trace_reader import (
    BENCHMARK_DIR,
    MANIFEST_PATH,
    HashMismatchError,
    InputKind,
    MalformedTraceError,
    ManifestError,
    MissingInputError,
    TraceReader,
    UnsafePathError,
)

TRACE_PATH = ".local/evidence/made-up/trace.jsonl"
BUILT_PATH = ".local/rootcheck/constructed/made-up/trace.jsonl"
BUILT = InputKind.CONSTRUCTED_TRACE
GOOD = b'{"n": 1}\n{"n": 2, "text": "a\xe2\x80\xa8b"}\n'


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def write(base, relative, raw):
    path = base.joinpath(*relative.split("/"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return path


def item(**changes):
    entry = {
        "id": "made-up",
        "kind": "recorded_trace",
        "path": TRACE_PATH,
        "sha256": digest(GOOD),
    }
    return {**entry, **changes}


def reader(base, *entries):
    manifest = base / "manifest.json"
    manifest.write_text(json.dumps({"inputs": list(entries)}), encoding="utf-8")
    return TraceReader(base, manifest)


def test_reads_a_listed_file_in_order(work_dir):
    write(work_dir, TRACE_PATH, GOOD)
    events = reader(work_dir, item()).read_trace("made-up")
    assert [event["n"] for event in events] == [1, 2]
    assert events[1]["text"] == "a\u2028b"


def test_wrong_hash_stops_before_parsing(work_dir, monkeypatch):
    write(work_dir, TRACE_PATH, GOOD + b"\n")
    listed = reader(work_dir, item())
    monkeypatch.setattr(trace_reader.json, "loads", lambda *a, **k: pytest.fail("parsed"))
    with pytest.raises(HashMismatchError) as error:
        listed.read_trace("made-up")
    assert error.value.status is CheckStatus.FAIL


def test_missing_file_is_blocked(work_dir):
    with pytest.raises(MissingInputError) as error:
        reader(work_dir, item()).read_trace("made-up")
    assert error.value.status is CheckStatus.BLOCKED


@pytest.mark.parametrize(
    "path",
    [
        ".local/evidence/../gold/trace.jsonl",
        ".local/evidence/made-up/../../gold/trace.jsonl",
        "../trace.jsonl",
        ".local/gold/trace.jsonl",
        ".local/gold/made-up/trace.jsonl",
        ".LOCAL/Gold/made-up/trace.jsonl",
        ".local/evidence/made-up/result.json",
        ".local/evidence/made-up/evaluation.json",
        ".local/evidence/made-up/trace.jsonl:stream",
        ".local/evidence/made-up/trace.jsonl.",
        ".local/evidence/made-up/trace.jsonl\n",
        ".local/evidence/./made-up/trace.jsonl",
        ".local/evidence//made-up/trace.jsonl",
        ".local\\evidence\\made-up\\trace.jsonl",
        "/.local/evidence/made-up/trace.jsonl",
        "C:/.local/evidence/made-up/trace.jsonl",
        "//server/share/trace.jsonl",
        ".local/evidence/*/trace.jsonl",
        ".local/review/made-up/trace.jsonl",
        ".local/tokenizer/" + "0" * 40,
    ],
)
def test_unsafe_path_rejected(work_dir, path):
    with pytest.raises(UnsafePathError):
        reader(work_dir, item(path=path))


@pytest.mark.parametrize("target", [".local/gold/made-up", ".local/evidence/other"])
def test_junction_rejected(work_dir, target):
    """A Windows junction needs no special privilege, so this case always runs."""
    real = write(work_dir, f"{target}/trace.jsonl", GOOD).parent
    link = work_dir / ".local" / "evidence" / "made-up"
    link.parent.mkdir(parents=True, exist_ok=True)
    _winapi.CreateJunction(str(real), str(link))
    assert (link / "trace.jsonl").read_bytes() == GOOD
    with pytest.raises(UnsafePathError, match="link"):
        reader(work_dir, item()).read_trace("made-up")


def test_symlink_rejected(work_dir):
    target = write(work_dir, ".local/gold/trace.jsonl", GOOD)
    link = work_dir.joinpath(*TRACE_PATH.split("/"))
    link.parent.mkdir(parents=True)
    try:
        os.symlink(target, link)
    except OSError:
        pytest.skip("NOT RUN: this account may not create symlinks")
    with pytest.raises(UnsafePathError, match="link"):
        reader(work_dir, item()).read_trace("made-up")


def test_hard_link_rejected(work_dir):
    target = write(work_dir, ".local/gold/trace.jsonl", GOOD)
    link = work_dir.joinpath(*TRACE_PATH.split("/"))
    link.parent.mkdir(parents=True)
    os.link(target, link)
    with pytest.raises(UnsafePathError, match="hard link"):
        reader(work_dir, item()).read_trace("made-up")


def test_case_variant_rejected(work_dir):
    write(work_dir, TRACE_PATH, GOOD)
    path = TRACE_PATH.replace("made-up", "MADE-UP")
    with pytest.raises(UnsafePathError, match="alias"):
        reader(work_dir, item(path=path)).read_trace("made-up")


@pytest.mark.parametrize(
    "raw",
    [b"", b"not json\n", b"[1]\n", b'{"n": 1}\n\n{"n": 2}\n', b'{"n": "\xff"}\n'],
    ids=["empty", "not-json", "not-object", "blank-line", "not-utf8"],
)
def test_malformed_trace_rejected(work_dir, raw):
    write(work_dir, TRACE_PATH, raw)
    with pytest.raises(MalformedTraceError):
        reader(work_dir, item(sha256=digest(raw))).read_trace("made-up")


def test_malformed_trace_error_hides_content(work_dir):
    raw = b'{"n": 1}\nprivate text\n'
    write(work_dir, TRACE_PATH, raw)
    with pytest.raises(MalformedTraceError) as error:
        reader(work_dir, item(sha256=digest(raw))).read_trace("made-up")
    assert "line 2" in str(error.value) and "private" not in str(error.value)


@pytest.mark.parametrize(
    "entries",
    [
        [item(note="extra")],
        [{key: value for key, value in item().items() if key != "sha256"}],
        [item(sha256="abc")],
        [item(sha256=digest(GOOD).upper())],
        [item(kind="score")],
        [item(id="")],
        [item(), item(path=".local/evidence/other/trace.jsonl")],
        [item(), item(id="other")],
    ],
    ids=[
        "extra-field",
        "missing-hash",
        "short-hash",
        "upper-hash",
        "unknown-kind",
        "empty-id",
        "repeated-id",
        "repeated-path",
    ],
)
def test_malformed_manifest_rejected(work_dir, entries):
    with pytest.raises(ManifestError):
        reader(work_dir, *entries)


def test_unlisted_input_rejected(work_dir):
    write(work_dir, TRACE_PATH, GOOD)
    with pytest.raises(ManifestError):
        reader(work_dir, item()).read_trace("unlisted")


def test_tokenizer_cannot_be_read_as_a_trace(work_dir):
    entry = item(kind="tokenizer", path=".local/tokenizer/" + "0" * 40)
    write(work_dir, entry["path"], GOOD)
    listed = reader(work_dir, entry)
    assert listed.tokenizer_directory("made-up") == work_dir / ".local" / "tokenizer"
    with pytest.raises(ManifestError):
        listed.read_trace("made-up")


def test_tokenizer_with_wrong_hash_is_refused(work_dir):
    entry = item(kind="tokenizer", path=".local/tokenizer/" + "0" * 40)
    write(work_dir, entry["path"], b"changed")
    with pytest.raises(HashMismatchError):
        reader(work_dir, entry).tokenizer_directory("made-up")


# Constructed traces (Step 9)
# Same safety checks as recorded traces, and neither kind may be read as the other.


def built(**changes):
    """A manifest entry for a made-up constructed trace."""
    return item(**{"kind": "constructed_trace", "path": BUILT_PATH, **changes})


def test_a_constructed_trace_is_read_only_when_asked_for(work_dir):
    write(work_dir, BUILT_PATH, GOOD)
    listed = reader(work_dir, built())
    assert [event["n"] for event in listed.read_trace("made-up", BUILT)] == [1, 2]
    with pytest.raises(ManifestError):
        listed.read_trace("made-up")


def test_a_recorded_trace_never_passes_as_constructed(work_dir):
    write(work_dir, TRACE_PATH, GOOD)
    with pytest.raises(ManifestError):
        reader(work_dir, item()).read_trace("made-up", BUILT)


def test_the_tokenizer_kind_is_no_trace(work_dir):
    entry = item(kind="tokenizer", path=".local/tokenizer/" + "0" * 40)
    write(work_dir, entry["path"], GOOD)
    with pytest.raises(ManifestError):
        reader(work_dir, entry).read_trace("made-up", InputKind.TOKENIZER)


# Only `trace.jsonl` in one case folder may be listed: not the files beside it, not another
# folder and not another spelling of the same place.
@pytest.mark.parametrize(
    "path",
    [
        TRACE_PATH,
        ".local/rootcheck/made-up/trace.jsonl",
        ".local/rootcheck/constructed/trace.jsonl",
        ".local/rootcheck/constructed/made-up/more/trace.jsonl",
        ".local/rootcheck/constructed/../../gold/trace.jsonl",
        ".local/rootcheck/constructed/../made-up/trace.jsonl",
        ".local/rootcheck/constructed/./trace.jsonl",
        ".local/rootcheck/constructed/*/trace.jsonl",
        ".local/rootcheck/constructed/made-up/label.json",
        ".local/rootcheck/constructed/made-up/prepared_reply.json",
        ".local/rootcheck/constructed/made-up/result.json",
        ".local/rootcheck/constructed/made-up/evaluation.json",
        ".local/rootcheck/constructed/made-up/trace.jsonl.",
        ".local/rootcheck/constructed/made-up/trace.jsonl:stream",
        ".local/rootcheck/constructed/made-up/trace.jsonl\n",
        ".LOCAL/rootcheck/constructed/made-up/trace.jsonl",
        ".local\\rootcheck\\constructed\\made-up\\trace.jsonl",
        "C:/.local/rootcheck/constructed/made-up/trace.jsonl",
        ".local/gold/made-up/trace.jsonl",
    ],
)
def test_unsafe_constructed_path_rejected(work_dir, path):
    with pytest.raises(UnsafePathError):
        reader(work_dir, built(path=path))


def test_a_constructed_path_is_no_recorded_one(work_dir):
    with pytest.raises(UnsafePathError):
        reader(work_dir, item(path=BUILT_PATH))


def test_wrong_hash_of_a_constructed_trace_stops_before_parsing(work_dir, monkeypatch):
    write(work_dir, BUILT_PATH, GOOD + b"\n")
    listed = reader(work_dir, built())
    monkeypatch.setattr(trace_reader.json, "loads", lambda *a, **k: pytest.fail("parsed"))
    with pytest.raises(HashMismatchError):
        listed.read_trace("made-up", BUILT)


def test_links_to_a_constructed_trace_are_rejected(work_dir):
    """Neither a junction nor a hard link may give a protected file a permitted name."""
    real = write(work_dir, ".local/gold/made-up/trace.jsonl", GOOD)
    folder = work_dir / ".local" / "rootcheck" / "constructed" / "made-up"
    folder.parent.mkdir(parents=True)
    _winapi.CreateJunction(str(real.parent), str(folder))
    with pytest.raises(UnsafePathError, match="link"):
        reader(work_dir, built()).read_trace("made-up", BUILT)
    os.rmdir(folder)
    folder.mkdir()
    os.link(real, folder / "trace.jsonl")
    with pytest.raises(UnsafePathError, match="hard link"):
        reader(work_dir, built()).read_trace("made-up", BUILT)


def test_an_alias_of_a_constructed_trace_is_rejected(work_dir):
    write(work_dir, BUILT_PATH, GOOD)
    listed = reader(work_dir, built(path=BUILT_PATH.replace("made-up", "MADE-UP")))
    with pytest.raises(UnsafePathError, match="alias"):
        listed.read_trace("made-up", BUILT)


def test_network_is_blocked():
    with pytest.raises(RuntimeError, match="network blocked"):
        socket.create_connection(("192.0.2.1", 80), timeout=1)


def test_real_manifest_matches_the_settings():
    entries = TraceReader().entries
    kinds = [entry.kind for entry in entries.values()]
    assert kinds.count(InputKind.RECORDED_TRACE) == 3
    assert kinds.count(InputKind.TOKENIZER) == 1
    tokenizer = load_policy().tokenizer
    expected = f"{tokenizer.cache_directory}/{tokenizer.cache_file}"
    assert entries["tokenizer"].path == expected
    # The first four entries are the ones of Step 1. Constructed inputs only follow them.
    assert [kind is BUILT for kind in kinds] == [False] * 4 + [True] * (len(kinds) - 4)


def test_the_manifest_holds_identities_only():
    """The manifest has no field in which an outcome or a reference value could travel."""
    data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert set(data) == {"inputs"}
    assert all(set(entry) == {"id", "kind", "path", "sha256"} for entry in data["inputs"])


@pytest.mark.parametrize("run", ["R02-A2", "R06-A2", "R12"])
def test_recorded_trace_verifies_and_parses(run):
    assert len(TraceReader().read_trace(run)) > 0


def test_recorded_tokenizer_verifies():
    assert TraceReader().tokenizer_directory("tokenizer").name == "tokenizer"


# Every production module, the package file included. The test below keeps the list complete.
PRODUCTION = [
    rootcheck,
    alignment,
    bindings,
    candidates,
    decide,
    dependence,
    derivation,
    evaluator,
    exposure,
    feasibility,
    feedback,
    flow,
    helpers,
    identity,
    independence,
    intervention,
    ledger,
    lineage,
    marks,
    mock_hold,
    mock_intervention,
    models,
    names,
    program,
    provenance,
    reassess,
    reuse,
    risks,
    run_offline,
    screening,
    search,
    specification,
    tokens,
    trace_reader,
    usage,
    verification,
    versions,
]


def test_the_source_scan_covers_every_production_module():
    """The files come from the folder itself. They are listed by name only, never run or read."""
    found = {path.name for path in (BENCHMARK_DIR / "rootcheck").glob("*.py")}
    scanned = [os.path.basename(module.__file__) for module in PRODUCTION]
    assert sorted(scanned) == sorted(found) and "__init__.py" in found


@pytest.mark.parametrize("module", PRODUCTION, ids=lambda module: module.__name__)
def test_code_contains_no_evidence_identity(module):
    source = open(module.__file__, encoding="utf-8").read()
    for entry in json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))["inputs"]:
        assert entry["path"] not in source and entry["sha256"] not in source
        assert entry["kind"] == "tokenizer" or entry["id"] not in source
