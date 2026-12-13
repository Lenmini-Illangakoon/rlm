"""v1.6: Windows UTF-8 worker mode and the offline context-loading self-test."""

import hashlib
import json
from pathlib import Path

import pytest

from experiments.focused_benchmark import selftest
from experiments.focused_benchmark.isolation import (
    build_stage,
    close_stage,
    launch,
    prepare_work,
)

NON_ASCII = (
    "tau \u03c4, product \u00d7, arrow \u2192, forall \u2200, emoji \U0001f600\nsecond line\n"
)
EXPECTED_ENVIRONMENT = {
    "APPDATA",
    "LOCALAPPDATA",
    "PATH",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "WINDIR",
}


@pytest.fixture(scope="module")
def stage():
    item = build_stage()
    try:
        yield item
    finally:
        close_stage(item)


def probe(stage, code):
    record = launch(prepare_work(stage), {"operation": "probe", "code": code}, timeout=30)
    assert record["response"]["ok"], record
    return record["response"]["result"]


def test_worker_command_and_environment_block(stage):
    result = probe(
        stage,
        "import os, sys\n"
        "result = {'argv': sys.orig_argv[1:5], 'isolated': sys.flags.isolated,"
        " 'bytecode_off': sys.flags.dont_write_bytecode, 'utf8': sys.flags.utf8_mode,"
        " 'environment': sorted(k.upper() for k in os.environ)}\n",
    )
    assert result["argv"] == ["-I", "-B", "-X", "utf8"]
    assert (result["isolated"], result["bytecode_off"], result["utf8"]) == (1, 1, 1)
    assert set(result["environment"]) == EXPECTED_ENVIRONMENT


def test_worker_text_files_round_trip_non_ascii(stage):
    result = probe(
        stage,
        "import os, tempfile\n"
        "path = os.path.join(tempfile.mkdtemp(), 'c.txt')\n"
        f"text = {NON_ASCII!r}\n"
        "with open(path, 'w') as f:\n    f.write(text)\n"
        "with open(path, 'r') as f:\n    back = f.read()\n"
        "result = back == text\n",
    )
    assert result is True


def test_native_local_repl_loads_non_ascii_string_context(stage):
    row = selftest.check_context(stage, NON_ASCII)
    assert row["status"] == "PASS", row
    assert row["utf8_mode"] == 1
    assert row["loaded_length"] == len(NON_ASCII)
    assert row["loaded_sha256"] == hashlib.sha256(NON_ASCII.encode("utf-8")).hexdigest()


def test_ascii_context_bytes_are_identical_to_the_legacy_encoding(stage):
    text = "plain ascii\nsecond line\n"
    row = selftest.check_context(stage, text)
    assert row["status"] == "PASS", row
    # Windows text mode writes CRLF; cp1252 and UTF-8 agree on every ASCII byte.
    legacy = text.replace("\n", "\r\n").encode("cp1252")
    assert row["file_sha256"] == hashlib.sha256(legacy).hexdigest()


def test_selftest_fails_and_cleans_up_when_a_context_cannot_load(monkeypatch, tmp_path, capsys):
    built = []

    def record_stage(*args, **kwargs):
        built.append(build_stage(*args, **kwargs))
        return built[-1]

    monkeypatch.setattr(selftest, "build_stage", record_stage)
    monkeypatch.setattr(
        selftest,
        "check_context",
        lambda stage, context: {"status": "FAIL", "error": "UnicodeEncodeError"},
    )
    report = tmp_path / "report.json"
    assert selftest.run_selftest(["7"], str(report)) == 1
    assert "FAIL  pairs 7" in capsys.readouterr().out
    assert json.loads(report.read_text(encoding="utf-8"))["rows"][0]["task_id"] == "7"
    assert built and not Path(built[0]["root"]).exists()


def test_selftest_refuses_a_task_outside_the_frozen_order():
    with pytest.raises(ValueError, match="Not in the frozen sampled order"):
        selftest.selected_tasks(["not-a-task"])
    assert len(selftest.selected_tasks([])) == 15


def test_evaluator_scores_output_with_characters_cp1252_cannot_encode():
    row = {
        "id": "synthetic",
        "template": "HM",
        "prompt": "",
        "problem": {"template": "HM"},
        "answer": {"q1": "Bool", "q4": 3},
    }
    cases = [
        {
            "domain": "cs",
            "task": row,
            "output": 'tau \u03c4 \u2200 \u2192\nsolution = {"q1":"Bool","q4":3}',
        },
        {
            "domain": "cs",
            "task": row,
            "output": 'tau \u03c4 \u2200 \u2192\nsolution = {"q1":"Nat","q4":3}',
        },
    ]
    item = build_stage(evaluator=True)
    try:
        result = launch(prepare_work(item), {"operation": "evaluate", "cases": cases}, timeout=30)
    finally:
        close_stage(item)
    assert result["response"]["ok"], result
    assert [r["score"] for r in result["response"]["result"]] == [1, 0]
