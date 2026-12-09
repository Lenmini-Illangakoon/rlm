"""Offline checks for streamed transcripts, partial exports and passive checkpoints."""

import io
import json
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

from experiments.rootcheck_minipoc.live_observe import RunObservation
from experiments.rootcheck_minipoc.live_worker import rootcheck_observation
from experiments.rootcheck_minipoc.tasks import deterministic_manifest, make_task
from rlm.rootcheck import RootCheck


@pytest.mark.parametrize("failure", [ValueError, KeyboardInterrupt])
def test_transcript_and_full_prefix_survive_failure(tmp_path, failure):
    output, errors = io.StringIO(), io.StringIO()
    observation = RunObservation(tmp_path, "A", offline=True)
    observation.secrets.append("synthetic-test-secret")
    with redirect_stdout(output), redirect_stderr(errors):
        with pytest.raises(failure):
            with observation.capture():
                print("stdout: café; synthetic-test-secret")
                print("stderr: failure prefix", file=sys.stderr)
                print("\x1b[31mvisible ANSI")
                observation.note("test_prefix", value="synthetic-test-secret")
                raise failure("arbitrary exception text is deliberately not serialized")
    log = (observation.directory / "terminal-output.txt").read_text(encoding="utf-8")
    trace = json.loads((observation.directory / "trace.json").read_text(encoding="utf-8"))
    assert (
        "stdout: café; [REDACTED]" in output.getvalue()
        and "stderr: failure prefix" in errors.getvalue()
    )
    assert "\\x1b[31mvisible ANSI" in log and "\x1b" not in log
    assert "synthetic-test-secret" not in log
    assert trace == json.loads(
        (observation.directory / "trace.pretty.json").read_text(encoding="utf-8")
    )
    assert trace["chronological_host_arrivals"][-1]["event"]["failure_type"] == failure.__name__
    assert all((observation.directory / name).exists() for name in ("ledger.json", "summary.json"))
    assert "arbitrary exception text" not in json.dumps(trace)


def test_tee_flushes_to_terminal_and_file_before_process_finishes(tmp_path):
    # The child waits for stdin after printing. Both destinations must contain the
    # marker before it is allowed to finish; no model, broker or network is used.
    code = """
import sys
from pathlib import Path
from experiments.rootcheck_minipoc.live_observe import RunObservation
observation = RunObservation(Path(sys.argv[1]), 'STREAM', offline=True)
with observation.capture():
    print('EARLY_MARKER café', flush=True)
    sys.stdin.readline()
    print('LATE_MARKER', flush=True)
    observation.export('completed')
"""
    with subprocess.Popen(
        [sys.executable, "-u", "-X", "utf8", "-B", "-c", code, str(tmp_path)],
        cwd=Path(__file__).resolve().parents[1],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
    ) as process:
        assert process.stdout is not None and process.stdin is not None
        lines = []
        for _ in range(8):
            line = process.stdout.readline()
            lines.append(line)
            if "EARLY_MARKER" in line:
                break
        assert process.poll() is None
        assert "EARLY_MARKER café" in "".join(lines)
        log = next(tmp_path.glob("*/terminal-output.txt")).read_text(encoding="utf-8")
        assert "EARLY_MARKER café" in log and "LATE_MARKER" not in log
        process.stdin.write("continue\n")
        process.stdin.flush()
        rest, errors = process.communicate(timeout=15)
        assert process.returncode == 0, errors
        assert "LATE_MARKER" in rest


def test_tail_retains_order_and_waits_for_partial_lines(tmp_path):
    observation = RunObservation(tmp_path, "TAIL", offline=True)
    path = tmp_path / "events.jsonl"
    events = [{"kind": "test", "event_id": f"run:e{i}", "seq": i} for i in (1, 2)]
    encoded = [json.dumps(e).encode() for e in events]
    with observation.capture():
        path.write_bytes(encoded[0] + b"\n" + encoded[1][:9])
        observation.pump(path)
        assert len(observation.events) == 1
        with path.open("ab") as stream:
            stream.write(encoded[1][9:] + b"\n")
        observation.pump(path)
        observation.pump(path)
        assert [r["event"]["seq"] for r in observation.events] == [1, 2]
        observation.export("completed")


def test_checkpoint_observation_preserves_feedback_and_original_verdicts():
    task = make_task()
    observed, baseline = RootCheck([task.contract()]), RootCheck([task.contract()])
    events = []

    def perform(checker):
        with checker.node(0, task.document, "task"):
            action = checker.begin("manifest", "python", {"context": task.document})
            checker.complete(action, deterministic_manifest(task))
            with checker.feedback([{"role": "user", "content": "continue"}]) as actual:
                assert (
                    checker.snapshot()["actions"][0]["delivery_attempts"][-1]["status"]
                    == "dispatching"
                )
                assert "RootCheck H2" in actual[-1]["content"]
        return checker.snapshot()

    with rootcheck_observation(
        observed, lambda kind, **data: events.append({"kind": kind, **data})
    ):
        actual = perform(observed)
    assert actual == perform(baseline)
    kinds = [e["kind"] for e in events]
    assert (
        kinds.index("rootcheck_cp1")
        < kinds.index("rootcheck_cp3")
        < kinds.index("rootcheck_cp5_dispatch")
    )
    delivered = next(e for e in events if e["kind"] == "rootcheck_cp5_delivery")
    assert delivered["record"]["feedback_status"] == "delivered_to_client"


@pytest.mark.skipif(sys.platform != "win32", reason="Existing deployment broker uses Windows APIs")
def test_non_a_scenarios_require_separate_plan():
    from experiments.rootcheck_minipoc.run_live import require_scenario_authorized

    plan = {"authorized_scenarios": ["A"], "limits": {"trajectories": 1, "usd_total": "1"}}
    require_scenario_authorized(plan, "A")
    for scenario in ("A-control", "B", "C"):
        with pytest.raises(ValueError, match="Scenario A only"):
            require_scenario_authorized(plan, scenario)
