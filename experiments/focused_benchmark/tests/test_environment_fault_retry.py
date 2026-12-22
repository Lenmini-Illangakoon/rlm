"""v1.8: the environment-fault retry. A common eligibility rule, read from an attempt's own
failure.json and host.jsonl timing, and a separate write-once owner authorisation per run and
attempt. Eligibility alone never starts a run. All records here are synthetic."""

import json
import shutil
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from experiments.focused_benchmark import live
from experiments.focused_benchmark.common import LOCAL, ROOT, config, read_json, write_json
from experiments.focused_benchmark.tests import test_live
from experiments.focused_benchmark.tests.test_live import (
    KEY,
    PREFIX,
    RLM_PROGRAM,
    TAG,
    ScriptedLive,
    check_pack,
    fake_attempt,
    folder_hashes,
    forbidden,
    locks,
    preflight,
    run,
)

live_dir = test_live.live_dir  # Shared fixtures.
scores = test_live.scores
START = datetime(2026, 12, 18, 9, 20, tzinfo=UTC)
FAULTY = (45.0,) * 12  # Twelve requests 50 s apart, each 45 s to headers: about 42 s excess.
CREATED = []


@pytest.fixture(autouse=True)
def remove_synthetic_runs():
    yield
    while CREATED:
        shutil.rmtree(CREATED.pop(), ignore_errors=True)


def earlier_run(
    live_dir,
    position,
    *,
    failure=("resource_censored", "deadline"),
    gaps=FAULTY,
    spacing=50.0,
    without_headers=0,
):
    """A synthetic attempt 1: its lock, failure.json and host.jsonl timing fields only."""
    entry = live.run_order()[position - 1]
    run_id = f"{PREFIX}-envfault-{position:02d}-{uuid.uuid4().hex[:8]}"
    out = LOCAL / "runs" / run_id
    out.mkdir(parents=True)
    CREATED.append(out)
    if failure is not None:
        status, stop_class = failure
        write_json(out / "failure.json", {"status": status, "stop_class": stop_class})
    rows = []
    for i, gap in enumerate(gaps):
        sent = START + timedelta(seconds=i * spacing)
        request = {
            "ticket": f"t{i}",
            "role": "sub_call",
            "dispatch_utc": sent.isoformat(),
            "headers_utc": (sent + timedelta(seconds=gap)).isoformat(),
            "headers_received": True,
        }
        # The host's own event shape (runner.py): ticket, response and the request trace.
        reply = {"choices": [{"finish_reason": "stop"}]}
        rows.append(
            {"kind": "provider_response", "ticket": f"t{i}", "response": reply, "request": request}
        )
    for j in range(without_headers):
        request = {"ticket": f"n{j}", "dispatch_utc": START.isoformat(), "headers_received": False}
        rows.append(
            {"kind": "request_failed", "ticket": f"n{j}", "request_id": f"n{j}", "request": request}
        )
    (out / "host.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    name = f"{position:02d}-{entry['domain']}-{entry['task_id']}-{entry['condition']}-a1.json"
    live.create_exclusive(
        live_dir / "locks" / name,
        {**entry, "attempt": 1, "retry": None, "run_id": run_id, "stage_tag": TAG},
    )
    return run_id


def stage_2(live_dir, r08=None, r10=None):
    """Runs 1 to 6, 8, 10 and 12 attempted with their reviews, as in the campaign now."""
    for position in range(1, 7):
        fake_attempt(live_dir, position)
    for position in (1, 2, 4):
        live.record_review(position, live_dir)
    first = earlier_run(live_dir, 8, **(r08 or {}))
    live.record_review(8, live_dir)
    tenth = earlier_run(live_dir, 10, **(r10 or {}))
    live.record_review(10, live_dir)
    fake_attempt(live_dir, 12)
    live.record_review(12, live_dir)
    return first, tenth


def authorise(live_dir, position):
    return live.authorise_retry(position, live_dir, confirm=lambda: True, show=lambda _: None)


def write_authorisation(live_dir, at, **changes):
    """An authorisation written directly, for a run the owner command would refuse.

    `at` is the run position whose file is written; `changes` may alter any recorded term,
    `position` included."""
    earlier = read_json(live.attempts(live_dir, at)[-1])
    terms = live.authorisation_terms(earlier, 2, config())
    path = live.authorisation_path(live_dir, at, 2)
    live.create_exclusive(path, {**terms, **changes, "authorised_by": "owner"})
    return path


def authorisation_files(live_dir):
    folder = live_dir / live.AUTHORISATIONS
    return sorted(p.name for p in folder.glob("*.json")) if folder.exists() else []


def refused(live_dir, position, match, **options):
    before = (locks(live_dir), authorisation_files(live_dir))
    with pytest.raises(PermissionError, match=match):
        run(live_dir, position, retry_environment_fault=True, **{"read_key": forbidden, **options})
    assert (locks(live_dir), authorisation_files(live_dir)) == before  # Nothing taken or used.
    assert not (live_dir / "active.lock").exists()


def test_eligible_r08_without_authorisation_is_refused(live_dir):
    first, _ = stage_2(live_dir, r08={"without_headers": 3})
    eligibility = live.environment_fault_eligibility(
        read_json(live.attempts(live_dir, 8)[-1]), config()
    )
    assert eligibility["eligible"] is True and eligibility["requests_timed"] == 12
    assert eligibility["requests_without_headers"] == 3  # Excluded from medians and shares.
    assert eligibility["median_dispatch_to_headers_seconds"] == 45.0
    refused(live_dir, 8, "no owner authorisation")
    assert not any(r["run_id"] != "carried-connectivity-gpt-5" for r in ledger_tickets(live_dir))


def ledger_tickets(live_dir):
    return list(read_json(live_dir / "ledger.json")["tickets"].values())


def test_authorised_r08_runs_once_and_a_second_start_is_refused(live_dir, scores):
    first, _ = stage_2(live_dir)
    kept = folder_hashes(LOCAL / "runs" / first)
    path = authorise(live_dir, 8)
    second = run(live_dir, 8, texts=RLM_PROGRAM, retry_environment_fault=True)
    assert second["status"] == "completed" and second["attempt"] == 2
    retry = second["retry"]
    assert (retry["retry_of"], retry["reason"], retry["attempt"]) == (
        first,
        "environment_fault",
        2,
    )
    assert retry["eligibility"]["eligible"] is True
    assert retry["authorisation"]["file"] == path.name
    used = read_json(live.used_path(path))
    assert used["run_id"] == second["run_id"]
    lock = read_json(live_dir / "locks" / "08-pairs-18-rlm-a2.json")
    assert lock["retry"] == retry and lock["key_check"]["seconds"] < 1
    check_pack(second, "R08-S2-PAIRS-18-RLM-A2", visualizer=True)
    assert folder_hashes(LOCAL / "runs" / first) == kept  # Attempt 1 is untouched.
    refused(live_dir, 8, "already had its one environment-fault retry")
    refused(live_dir, 10, "no owner authorisation")  # R10 stays blocked after R08's retry.


def test_eligible_r10_without_authorisation_is_refused(live_dir):
    stage_2(live_dir)
    assert live.environment_fault_eligibility(read_json(live.attempts(live_dir, 10)[-1]), config())[
        "eligible"
    ]
    authorise(live_dir, 8)  # R08's authorisation does nothing for R10.
    refused(live_dir, 10, "no owner authorisation")


@pytest.mark.parametrize(
    "changes",
    [
        {"attempt": 3},
        {"run_cap_usd": "4.50"},
        {"deadline_seconds": 3600},
        {"stage_tag": "focused-benchmark-pilot-v1.7"},
        {"rule_sha256": "0" * 64},
        {"retry_of": "another-run"},
        {"position": 10, "domain": "math", "task_id": "conditional_easy_6"},
    ],
)
def test_an_authorisation_binds_its_run_attempt_cap_deadline_tag_and_rule(live_dir, changes):
    stage_2(live_dir)
    write_authorisation(live_dir, 8, **changes)
    refused(live_dir, 8, "does not match")


def test_an_r08_authorisation_copied_to_r10_is_refused(live_dir):
    stage_2(live_dir)
    record = read_json(authorise(live_dir, 8))
    live.create_exclusive(live.authorisation_path(live_dir, 10, 2), record)
    refused(live_dir, 10, "does not match")


def test_an_authorisation_expires_when_the_tag_or_rule_changes(live_dir, monkeypatch):
    stage_2(live_dir)
    authorise(live_dir, 8)
    real = config()
    monkeypatch.setattr(live, "config", lambda: {**real, "stage_tag": "focused-benchmark-pilot-v9"})
    refused(live_dir, 8, r"does not match.*stage_tag")
    rule = {**real["environment_fault_rule"], "min_share_of_deadline": "0.05"}
    monkeypatch.setattr(live, "config", lambda: {**real, "environment_fault_rule": rule})
    refused(live_dir, 8, r"does not match.*rule_sha256")


@pytest.mark.parametrize(
    "r08",
    [
        {"failure": ("completed", None)},
        {"failure": ("resource_censored", "budget_or_resource")},
        {"failure": None},  # A missing failure.json fails condition 1.
        {"gaps": (30.9,) * 12},  # Median under 10 x 3.1 s.
        {"gaps": (0.099 * 1800 + 3.1,)},  # Excess 0.099 of the deadline.
        {"gaps": ()},  # No timed request.
    ],
)
def test_a_run_failing_any_condition_is_refused_even_when_authorised(live_dir, r08):
    stage_2(live_dir, r08=r08)
    earlier = read_json(live.attempts(live_dir, 8)[-1])
    assert not live.environment_fault_eligibility(earlier, config())["eligible"]
    with pytest.raises(PermissionError, match="Not eligible"):
        authorise(live_dir, 8)
    write_authorisation(live_dir, 8)
    refused(live_dir, 8, "Not eligible")


def test_a_slow_key_check_refuses_before_any_lock_or_use(live_dir, monkeypatch):
    stage_2(live_dir)
    authorise(live_dir, 8)
    original = ScriptedLive.check_key

    def slow(self):
        time.sleep(1.0)
        return original(self)

    monkeypatch.setattr(ScriptedLive, "check_key", slow)
    refused(live_dir, 8, "not shown to be gone", read_key=lambda: KEY)


def test_authorise_retry_refuses_ineligible_unconfirmed_and_repeated(live_dir):
    stage_2(live_dir, r10={"failure": ("completed", None)})
    with pytest.raises(PermissionError, match="Not eligible"):
        authorise(live_dir, 10)
    with pytest.raises(PermissionError, match="not been attempted"):
        authorise(live_dir, 14)
    shown = []
    assert live.authorise_retry(8, live_dir, confirm=lambda: False, show=shown.append) is None
    assert authorisation_files(live_dir) == [] and shown[-1] == "Not authorised."
    record = read_json(authorise(live_dir, 8))
    assert record["authorised_by"] == "owner" and record["attempt"] == 2
    assert record["stage_tag"] == config()["stage_tag"] and record["eligibility"]["eligible"]
    with pytest.raises(FileExistsError):
        authorise(live_dir, 8)  # Write-once.


def test_a_used_marker_blocks_reuse(live_dir):
    stage_2(live_dir)
    path = authorise(live_dir, 8)
    live.create_exclusive(live.used_path(path), {"run_id": "synthetic"})
    refused(live_dir, 8, "already been used")


def test_other_retry_routes_keep_the_later_run_rule(live_dir):
    stage_2(live_dir)
    authorise(live_dir, 8)
    for option in ("retry_zero_dispatch", "retry_pre_model_refusal"):
        with pytest.raises(PermissionError, match="later run has started"):
            run(live_dir, 8, read_key=forbidden, **{option: True})
    with pytest.raises(PermissionError, match="later run has started"):
        run(live_dir, 8, read_key=forbidden, retry_harness_fault="HF-03")


def test_one_retry_reason_only(live_dir):
    ledger = live.load_ledger(live_dir, config())
    with pytest.raises(ValueError, match="Choose one"):
        live.retry_record([], ledger, True, False, None, True, live_dir)
    with pytest.raises(ValueError, match="no earlier attempt"):
        live.retry_record([], ledger, False, False, None, True, live_dir)


def test_preflight_reports_the_environment_fault_route_and_writes_nothing(live_dir):
    stage_2(live_dir)
    authorise(live_dir, 8)
    before = folder_hashes(live_dir)
    shown, transports = [], []
    assert preflight(live_dir, 8, shown=shown, transports=transports, retry_environment_fault=True)
    assert all(line.startswith("PASS") for line in shown[:-1]) and len(shown) == 13
    shown = []
    assert not preflight(live_dir, 10, shown=shown, retry_environment_fault=True)
    assert any(
        line.startswith("FAIL  Attempt and retry: There is no owner authorisation")
        for line in shown
    )
    assert folder_hashes(live_dir) == before and not (live_dir / "active.lock").exists()


def test_the_rule_and_the_code_name_no_run():
    source = (ROOT / "live.py").read_text(encoding="utf-8")
    rule = json.dumps(config()["environment_fault_rule"])
    for name in ("R08", "R10", "pairs-18", "conditional_easy_6", "e48c7e6f", "45eb84b7"):
        assert name not in source and name not in rule


def test_excess_waiting_counts_overlapping_spans_once():
    t = START
    sequential = [(t, 13.1), (t + timedelta(seconds=20), 13.1)]
    assert live.excess_wait_seconds(sequential, 3.1) == pytest.approx(20.0)
    overlapping = [(t, 13.1), (t + timedelta(seconds=5), 13.1), (t, 3.0)]
    assert live.excess_wait_seconds(overlapping, 3.1) == pytest.approx(15.0)
    assert live.excess_wait_seconds([], 3.1) == 0.0


def test_eligibility_reads_only_failure_and_host_records(live_dir, monkeypatch):
    stage_2(live_dir)
    earlier = read_json(live.attempts(live_dir, 8)[-1])
    out = LOCAL / "runs" / earlier["run_id"]
    for name in ("evaluation.json", "independent-evaluation.json", "outcome.json"):
        (out / name).write_text("not to be read", encoding="utf-8")
    opened = []
    real_read, real_jsonl = live.read_json, live.jsonl
    monkeypatch.setattr(live, "read_json", lambda p: opened.append(Path(p).name) or real_read(p))
    monkeypatch.setattr(live, "jsonl", lambda p: opened.append(Path(p).name) or real_jsonl(p))
    assert live.environment_fault_eligibility(earlier, config())["eligible"]
    assert set(opened) == {"failure.json", "host.jsonl"}


def test_every_lock_records_the_key_check_time(live_dir, scores):
    outcome = run(live_dir, 1)
    key_check = read_json(live_dir / "locks" / "01-pairs-7-plain-a1.json")["key_check"]
    assert isinstance(key_check["seconds"], float) and 0 <= key_check["seconds"] < 1
    assert outcome["status"] == "completed"
