"""Focused host-stop regressions. All completions and credentials are synthetic."""

import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import Event

import pytest

from experiments.focused_benchmark.accounting import (
    AdmissionDenied,
    Ledger,
    Limits,
    ResourceStopped,
)
from experiments.focused_benchmark.common import LOCAL, read_json
from experiments.focused_benchmark.runner import (
    ScriptedProvider,
    record_run_admission,
    require_run_funding,
    run_isolated,
)


def test_half_cap_warning_is_once_and_host_only():
    ledger = Ledger(Limits(run_usd="0.004"))
    ledger.start("fixture")
    ledger.admit("fixture", "openai/gpt-5", 100, 100)
    assert not ledger.warnings
    ledger.admit("fixture", "openai/gpt-5", 100, 100)
    assert len(ledger.warnings) == 1
    warning = ledger.warnings[0]
    assert warning["kind"] == "financial_half_cap" and warning["host_only"] is True
    ledger.admit("fixture", "openai/gpt-5", 100, 100)
    assert len(ledger.snapshot()["warnings"]) == 1


class FundingTransport:
    def authorize(self):
        return {"approved_spending_usd": "18"}


def credits(available="2", age=0):
    return {
        "source": "operator_verified_balance",
        "available_usd": available,
        "verified_utc": (datetime.now(UTC) - timedelta(seconds=age)).isoformat(),
    }


@pytest.mark.parametrize(
    "arguments,match",
    [
        (None, "verified available credits"),
        (("1.79",), "Available credits"),
        (("2", 301), "stale"),
        (("NaN",), "Invalid"),
    ],
)
def test_full_run_funding_denied(arguments, match):
    # Built when the test runs: evidence made at collection can pass its 300 s limit first.
    evidence = None if arguments is None else credits(*arguments)
    ledger = Ledger(Limits(campaign_usd="18"))
    with pytest.raises(PermissionError, match=match):
        require_run_funding(FundingTransport(), ledger, "2", evidence)
    assert not ledger.runs and not ledger.tickets


def test_full_run_budget_and_credit_reservations_count():
    ledger = Ledger(Limits(campaign_usd="18"))
    assert require_run_funding(FundingTransport(), ledger, "2", credits())["run_cap_usd"] == "2"
    ledger.start("prior")
    ledger.admit("prior", "openai/gpt-5", 100, 100)
    with pytest.raises(PermissionError, match="Available credits"):
        require_run_funding(FundingTransport(), ledger, "2", credits())
    with pytest.raises(PermissionError, match="Authorized remaining budget"):
        require_run_funding(FundingTransport(), ledger, "18", credits("100"))


def test_request_deadline_aborts_mock_socket(monkeypatch):
    from experiments.focused_benchmark import provider_transport as module

    interrupted = Event()
    calls = []

    class Socket:
        def shutdown(self, how):
            interrupted.set()

    class Connection:
        sock = Socket()

        def __init__(self, host, timeout):
            assert host == "openrouter.ai" and timeout <= 0.05

        def connect(self):
            pass

        def request(self, *args, **kwargs):
            calls.append(1)

        def getresponse(self):
            assert interrupted.wait(2)
            raise OSError("synthetic socket interruption")

        def close(self):
            pass

    monkeypatch.setattr(module.http.client, "HTTPSConnection", Connection)
    monkeypatch.setattr(module.OpenRouterHTTP, "authorize", lambda self: {})
    transport = module.OpenRouterHTTP(lambda: "synthetic-only")
    with pytest.raises(TimeoutError, match="deadline exceeded"):
        transport({}, deadline=time.monotonic() + 0.05)
    assert len(calls) == 1


@pytest.fixture(scope="module")
def stage():
    from experiments.focused_benchmark.isolation import build_stage, close_stage

    item = build_stage()
    try:
        yield item
    finally:
        close_stage(item)


@pytest.mark.parametrize("kind", ["request_limit", "wall_clock", "memory_limit", "request_timeout"])
def test_external_censoring_never_dispatches_recovery_or_finalization(stage, kind, monkeypatch):
    from experiments.focused_benchmark import isolation

    run_id = "offline-resource-" + uuid.uuid4().hex
    if kind == "request_limit":
        code = "print('preserved prefix')"
        ledger = Ledger(Limits(requests=1))
    elif kind == "wall_clock":
        code = "while True: pass"
        ledger = Ledger(Limits(seconds=5))
    elif kind == "request_timeout":
        code = "print('preserved prefix')"
        ledger = Ledger()
    else:
        code = "x = bytearray(512 * 1024**2)"
        ledger = Ledger()
        launch = isolation.launch
        monkeypatch.setattr(
            isolation,
            "launch",
            lambda *args, **kwargs: launch(*args, **kwargs, memory_limit_bytes=192 * 1024**2),
        )

    class TimeoutProvider(ScriptedProvider):
        def __call__(self, body):
            if len(self.calls) == 1:
                self.calls.append(body)
                raise TimeoutError("synthetic request timeout")
            return super().__call__(body)

    provider_class = TimeoutProvider if kind == "request_timeout" else ScriptedProvider
    provider = provider_class(["```repl\n" + code + "\n```"])
    with pytest.raises((AdmissionDenied, ResourceStopped)):
        run_isolated(
            {"run_id": run_id, "domain": "pairs", "context": "public fixture", "query": "fixture"},
            provider,
            stage=stage,
            ledger=ledger,
            timeout=8,
        )
    assert len(provider.calls) == (2 if kind == "request_timeout" else 1)
    folder = LOCAL / "runs" / run_id
    failure = read_json(folder / "failure.json")
    assert failure["status"] == "resource_censored" and failure["reason"] == kind
    assert failure["ledger"]["runs"][run_id]["tokens"] == 200
    if kind == "memory_limit":
        assert failure["resources"]["memory_limit_bytes"] == 192 * 1024**2
        assert failure["resources"]["job_notification"] in (9, 10)
    events = [json.loads(line) for line in (folder / "worker.jsonl").read_text().splitlines()]
    assert any(e["kind"] == "python_start" for e in events)
    assert not any(e["kind"] == "actual_return" for e in events)
    assert not any(e.get("path") == "_default_answer" for e in events)
    assert not (folder / "result.json").exists()
    assert Decimal(failure["ledger"]["exposure_usd"]) > 0


def test_funding_block_is_preserved_before_dispatch(tmp_path):
    ledger = Ledger(Limits(campaign_usd="18"))
    with pytest.raises(PermissionError, match="Available credits"):
        record_run_admission(FundingTransport(), ledger, "2", credits("1.79"), tmp_path)
    result = read_json(tmp_path / "failure.json")
    assert result["status"] == "operationally_blocked" and result["dispatches"] == 0
    assert result["ledger"]["tickets"] == {}
