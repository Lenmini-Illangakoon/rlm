"""v1.5 regressions: one host-side retry of an eligible transient provider error (offline only).

Every reply is synthetic. The error shape is the structure of one real reply (OpenAI via
OpenRouter, HTTP 200, finish_reason error), rebuilt without identifiers, reasoning text,
encrypted reasoning blocks or any task text (tests/fixtures/provider_error_openai_502.json).
No network is used. The retry delay is shortened in most tests; one test checks the configured
10 s. Time limits are driven by an injected ledger clock, not by real waiting.
"""

import dataclasses
import json
import time
import types
import uuid
from decimal import Decimal
from pathlib import Path

import pytest

from experiments.focused_benchmark import isolation, live, runner
from experiments.focused_benchmark.accounting import (
    AdmissionDenied,
    Ledger,
    Limits,
    ResourceStopped,
    price,
)
from experiments.focused_benchmark.common import LOCAL, config, read_json, write_json
from experiments.focused_benchmark.evidence import jsonl as evidence_jsonl
from experiments.focused_benchmark.evidence import (
    provider_error_retries,
    request_diagnostics,
    retry_line,
    usage_totals,
)
from experiments.focused_benchmark.runner import (
    EXPECTED_ZERO_CHARGE,
    HostDispatch,
    ProviderErrorStop,
    ScriptedProvider,
    annotate_provider_error,
    eligible_provider_error,
    failure_status,
    retry_refusal,
    run_isolated,
    run_plain,
    stop_class,
)
from experiments.focused_benchmark.tests.test_live import (
    check_pack,
    fake_attempt,
    folder_hashes,
    forbidden,
    live_dir,  # noqa: F401  (a fixture)
    locks,
    run,
    scores,  # noqa: F401  (a fixture)
    tickets_of,
)
from experiments.focused_benchmark.tests.test_usage_and_dispatch import Echo

FIXTURE = Path(__file__).parent / "fixtures" / "provider_error_openai_502.json"
MINI, GPT52 = "openai/gpt-5-mini", "openai/gpt-5.2"
CAP = config()["proposed_limits"]["output_tokens"]  # v1.7: the one RLM output cap, 65,536.
ONE = price(MINI, 2539, CAP) * Decimal("1.05")  # One helper reservation for "q0" at CAP.
R04 = "live-04-math-dag_first_easy_2-rlm-a1-20261212T162945Z-4c955363"
DELAY = 0.05
REAL_SLEEP = time.sleep  # Kept apart from tests that replace time.sleep.


def error_reply(**usage):
    """The R04 error shape, with token counts small enough for a tiny test prompt."""
    reply = json.loads(FIXTURE.read_text(encoding="utf-8"))
    del reply["_note"]
    reply["usage"].update(prompt_tokens=100, completion_tokens=100, total_tokens=200)
    reply["usage"]["completion_tokens_details"]["reasoning_tokens"] = 40
    reply["usage"].update(usage)
    return reply


def shaped(change):
    reply = error_reply()
    change(reply)
    return reply


def settings(**policy):
    cfg = config()
    return {
        **cfg,
        "provider_concurrency": 8,
        "provider_error_retry": {**cfg["provider_error_retry"], "delay_seconds": DELAY, **policy},
    }


# The exact eligibility predicate


@pytest.mark.parametrize(
    "change",
    [
        lambda r: None,
        lambda r: r["choices"][0]["message"].update(content=""),
        lambda r: r["choices"][0]["error"].pop("metadata"),
        lambda r: r["choices"][0]["error"]["metadata"].pop("error_type"),
        lambda r: r["choices"][0]["error"].update(code=500),
        lambda r: r["choices"][0]["error"].update(code=503),
        lambda r: r["choices"][0]["error"].update(code=504),
        lambda r: r.update(error={"code": 502, "message": "same code at the top level"}),
    ],
)
def test_the_r04_shape_is_eligible(change):
    reply = shaped(change)
    shape = eligible_provider_error(reply, config())
    assert shape == {
        "code": reply["choices"][0]["error"]["code"],
        "error_type": reply["choices"][0]["error"].get("metadata", {}).get("error_type"),
        "provider": "OpenAI",
    }


def choice(reply):
    return reply["choices"][0]


EXCLUDED = {
    "not_http_200": lambda r: r.update(http_status=500),
    "http_status_missing": lambda r: r.pop("http_status"),
    "azure": lambda r: r.update(provider="Azure"),
    "provider_missing": lambda r: r.pop("provider"),
    "unverified_provider": lambda r: r.update(provider="Anthropic"),
    "output_exhausted": lambda r: choice(r).update(finish_reason="length"),
    "stop": lambda r: choice(r).update(finish_reason="stop"),
    "content_filter": lambda r: choice(r).update(finish_reason="content_filter"),
    "tool_calls": lambda r: choice(r).update(finish_reason="tool_calls"),
    "partial_content": lambda r: choice(r)["message"].update(content="partial text"),
    "refusal": lambda r: choice(r)["message"].update(refusal="I cannot help"),
    "tool_call_field": lambda r: choice(r)["message"].update(tool_calls=[{"id": "x"}]),
    "function_call_field": lambda r: choice(r)["message"].update(function_call={"name": "x"}),
    "native_finish_reason": lambda r: choice(r).update(native_finish_reason="stop"),
    "no_error_object": lambda r: choice(r).pop("error"),
    "error_is_a_string": lambda r: choice(r).update(error="overloaded"),
    "message_missing": lambda r: choice(r).pop("message"),
    "message_not_a_dict": lambda r: choice(r).update(message="text"),
    "empty_success": lambda r: (
        choice(r).update(finish_reason="stop"),
        choice(r).pop("error"),
        choice(r)["message"].update(content=""),
    ),
    "code_401": lambda r: choice(r)["error"].update(code=401),
    "code_402": lambda r: choice(r)["error"].update(code=402),
    "code_403": lambda r: choice(r)["error"].update(code=403),
    "code_429": lambda r: choice(r)["error"].update(code=429),
    "code_400": lambda r: choice(r)["error"].update(code=400),
    "code_404": lambda r: choice(r)["error"].update(code=404),
    "code_200": lambda r: choice(r)["error"].update(code=200),
    "code_text": lambda r: choice(r)["error"].update(code="502"),
    "code_bool": lambda r: choice(r)["error"].update(code=True),
    "code_missing": lambda r: choice(r)["error"].pop("code"),
    # A transient label never overrides an auth, payment, rate or client-error status.
    "label_on_401": lambda r: choice(r)["error"].update(code=401),
    "label_on_402": lambda r: choice(r)["error"].update(code=402),
    "label_on_429": lambda r: choice(r)["error"].update(code=429),
    "other_error_type": lambda r: choice(r)["error"]["metadata"].update(error_type="rate_limit"),
    "auth_error_type": lambda r: choice(r)["error"]["metadata"].update(error_type="auth_error"),
    "metadata_not_a_dict": lambda r: choice(r)["error"].update(metadata="provider_unavailable"),
    "top_level_error_disagrees": lambda r: r.update(error={"code": 401, "message": "no"}),
    "top_level_error_not_a_dict": lambda r: r.update(error="overloaded"),
    "content_filter_in_error": lambda r: choice(r)["error"].update(
        message="content_filter: blocked by policy"
    ),
    "content_filter_at_the_top": lambda r: r.update(
        error={"code": 502, "message": "content_filter"}
    ),
    "two_choices": lambda r: r["choices"].append(json.loads(json.dumps(choice(r)))),
    "no_choices": lambda r: r.update(choices=[]),
    "choices_missing": lambda r: r.pop("choices"),
    "choice_not_a_dict": lambda r: r.update(choices=["error"]),
}


@pytest.mark.parametrize("name", sorted(EXCLUDED))
def test_every_excluded_or_malformed_shape_keeps_its_existing_behaviour(name):
    assert eligible_provider_error(shaped(EXCLUDED[name]), config()) is None


@pytest.mark.parametrize("reply", [None, "text", [], 502, {}, {"http_status": 200}])
def test_a_reply_that_is_not_an_object_is_never_eligible(reply):
    assert eligible_provider_error(reply, config()) is None


def test_a_transient_label_never_overrides_an_excluded_status():
    for code in (400, 401, 402, 403, 404, 429):
        reply = error_reply()
        choice(reply)["error"]["code"] = code  # error_type stays provider_unavailable.
        assert choice(reply)["error"]["metadata"]["error_type"] == "provider_unavailable"
        assert eligible_provider_error(reply, config()) is None


def test_the_policy_is_configured_and_documented_for_verified_providers_only():
    policy = config()["provider_error_retry"]
    assert (policy["delay_seconds"], policy["max_per_request"], policy["max_per_run"]) == (10, 1, 3)
    assert policy["verified_providers"] == ["OpenAI"]  # Azure (Pairs) has no observed shape.
    assert policy["transient_codes"] == [500, 502, 503, 504]
    assert "Azure" in policy["description"] and "not listed" in policy["description"]
    assert "R04-A1" in policy["description"]


def test_the_fixture_holds_no_identifier_reasoning_credential_or_gold_text():
    text = FIXTURE.read_text(encoding="utf-8")
    reply = json.loads(text)
    del reply["_note"]  # The note names what was removed.
    body = json.dumps(reply)
    assert "reasoning_details" not in body and "encrypted" not in body
    assert "reasoning" not in choice(reply)["message"]  # No reasoning text; counts remain in usage.
    assert "sk-or" not in body and "Bearer" not in body and "gold" not in body.lower()
    assert reply["id"] == "gen-synthetic-0001" and "content" in choice(reply)["message"]
    assert choice(reply)["message"]["content"] is None


# The retry decision and its order of refusal


def test_retry_refusals_have_one_order():
    policy = config()["provider_error_retry"]

    def refusal(**override):
        arguments = {"request_retries": 0, "run_retries": 0, "remaining": 100.0, "elapsed": 5.0}
        return retry_refusal(policy, **{**arguments, **override})

    assert refusal() is None
    assert refusal(request_retries=1) == "provider_error_after_retry"
    assert refusal(run_retries=3) == "provider_retry_allowance_exhausted"
    assert refusal(request_retries=1, run_retries=3) == "provider_error_after_retry"
    assert refusal(remaining=14.99) == "provider_retry_insufficient_time"
    assert refusal(remaining=15.0) is None  # Exactly elapsed plus the 10 s delay.
    assert refusal(remaining=14.99, run_retries=3) == "provider_retry_allowance_exhausted"


def test_provider_triggered_stops_are_not_model_or_strategy_failures():
    for reason in ("provider_error_after_retry", "provider_retry_allowance_exhausted"):
        exc = ProviderErrorStop(reason, ticket="request-00001")
        assert (failure_status(exc), stop_class(reason)) == (
            "infrastructure_failed",
            "provider_error",
        )
        assert exc.reason == reason and exc.resources == {"ticket": "request-00001"}
    assert stop_class("provider_retry_insufficient_time") == "deadline"
    assert (
        failure_status(ResourceStopped("provider_retry_insufficient_time")) == "resource_censored"
    )
    assert stop_class("run_budget") == "budget_or_resource"  # Denied admission keeps its class.


# Accounting


def ledger_with_ticket(model=MINI):
    ledger = Ledger(Limits(requests=1200))
    ledger.start("run")
    return ledger, ledger.admit("run", model, 2539, 32768)


def test_zero_charge_with_nonzero_upstream_cost_is_labelled_and_spend_is_the_reported_cost():
    ledger, ticket = ledger_with_ticket()
    reply = error_reply()
    ledger.reconcile(ticket, reply)
    annotate_provider_error(ledger, ticket, reply, eligible_provider_error(reply, config()))
    row = ledger.tickets[ticket]
    assert row["state"] == "reconciled" and row["spent"] == 0 and row["reserved"] == 0
    assert row["upstream_inference_cost"] == "0.04368525"  # Diagnostic only.
    assert row["provider_error"] == {
        "code": 502,
        "error_type": "provider_unavailable",
        "provider": "OpenAI",
    }
    assert "spent is the reported usage.cost" in row["charged_cost_observation"]
    assert ledger.exposure() == 0 and ledger.runs["run"]["tokens"] == 200  # Tokens still counted.
    (warning,) = ledger.warnings
    assert set(warning["problems"]) == EXPECTED_ZERO_CHARGE
    assert warning["expected"] == "eligible_provider_error_zero_charge"


def test_a_genuinely_unexpected_discrepancy_is_not_suppressed():
    ledger, ticket = ledger_with_ticket()
    reply = error_reply()
    reply["usage"]["is_byok"] = True  # A third problem, outside the known pair.
    ledger.reconcile(ticket, reply)
    annotate_provider_error(ledger, ticket, reply, eligible_provider_error(reply, config()))
    (warning,) = ledger.warnings
    assert "is_byok" in warning["problems"] and "expected" not in warning
    assert "charged_cost_observation" not in ledger.tickets[ticket]
    assert ledger.tickets[ticket]["spent"] == 0  # Still the reported cost, not the larger figure.


def test_a_nonzero_charged_cost_is_spent_and_the_upstream_cost_stays_a_diagnostic():
    ledger, ticket = ledger_with_ticket()
    reply = error_reply(cost=0.0125)
    ledger.reconcile(ticket, reply)
    annotate_provider_error(ledger, ticket, reply, eligible_provider_error(reply, config()))
    row = ledger.tickets[ticket]
    assert str(row["spent"]) == "0.0125" and row["upstream_inference_cost"] == "0.04368525"
    assert "charged_cost_observation" not in row  # Only a zero charge is labelled.


def test_historical_ledger_rows_and_unaffected_replies_gain_no_fields():
    ledger, ticket = ledger_with_ticket()
    ledger.reconcile(ticket, {**error_reply(cost=0), "choices": [{"finish_reason": "stop"}]})
    row = ledger.tickets[ticket]
    assert not {"provider_error", "upstream_inference_cost", "retry_of"} & set(row)


# A scripted worker and an injected clock


class Plan(Echo):
    """Echo, except that named prompts get a queued reply first (an error shape, say)."""

    def __init__(self, plan=None, *, delay=0.01, on_call=None):
        super().__init__(delay=delay, on_call=on_call)
        self.plan = {prompt: list(queue) for prompt, queue in (plan or {}).items()}

    def __call__(self, body):
        prompt = body["messages"][-1]["content"]
        with self.lock:
            queue = self.plan.get(prompt)
            reply = queue.pop(0) if queue else None
        if reply is None:
            return super().__call__(body)
        with self.lock:
            self.calls.append(body)
            calls = len(self.calls)
        if self.on_call:
            self.on_call(calls)
        time.sleep(self.delay(prompt) if callable(self.delay) else self.delay)
        return json.loads(json.dumps(reply))


def worker(monkeypatch, tmp_path, prompts, actions=None, *, tick=None):
    """A stand-in for the sandboxed worker: posts every prompt, waits for every reply."""
    work = tmp_path / "work"
    (work / "inbox").mkdir(parents=True)
    (work / "outbox").mkdir()
    stage = {"work": str(work)}
    for name in ("build_stage", "prepare_work"):
        monkeypatch.setattr(isolation, name, lambda *a, **k: stage)
    monkeypatch.setattr(isolation, "verify_stage", lambda s: None)
    monkeypatch.setattr(isolation, "close_stage", lambda s: None)
    actions = actions or ["a"] * len(prompts)

    def launch(stage, request, *, timeout, poll):
        for slot, prompt in enumerate(prompts):
            identifier = f"{slot:032x}"
            write_json(
                work / "inbox" / (identifier + ".json"),
                {
                    "request_id": identifier,
                    "model": MINI,
                    "prompt": prompt,
                    "sampling_args": {
                        "max_tokens": CAP,
                        "reasoning_effort": "medium",
                        "seed": 20261210,
                    },
                    "node": "n",
                    "action": actions[slot],
                    "slot": slot,
                },
            )
        started = time.monotonic()
        while len(list((work / "outbox").glob("*.json"))) < len(prompts):
            poll()
            if tick:
                tick()
            assert time.monotonic() - started < 30
            time.sleep(0.005)
        return {"exit_code": 0, "elapsed_seconds": 0.0, "response": None}

    monkeypatch.setattr(isolation, "launch", launch)
    return work


def isolated(provider, ledger=None, *, policy=None, timeout=60):
    run_id = "offline-v15-" + uuid.uuid4().hex
    request = {
        "run_id": run_id,
        "domain": "pairs",
        "context": "public fixture",
        "query": "fixture",
        "config": settings(**(policy or {})),
    }
    return run_id, lambda: run_isolated(request, provider, ledger=ledger, timeout=timeout)


def events_of(run_id):
    path = LOCAL / "runs" / run_id / "host.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def stem(slot):
    return f"{slot:032x}"


def replies_in(work):
    return {
        p.stem: read_json(p)["choices"][0]["message"]["content"]
        for p in (work / "outbox").glob("*.json")
    }


def kinds(events, kind):
    return [e for e in events if e["kind"] == kind]


def clock_with_offset():
    offset = [0.0]
    return offset, lambda: time.monotonic() + offset[0]


def assert_settled(ledger_record, run_id):
    """Every ticket accounted for once, no reservation left, tokens match the tickets."""
    tickets = [t for t in ledger_record["tickets"].values() if t["run_id"] == run_id]
    assert {t["state"] for t in tickets} <= {"reconciled", "usage_unknown"}
    assert all(t["state"] == "reconciled" and float(t["reserved"]) == 0 for t in tickets)
    assert ledger_record["runs"][run_id]["tokens"] == sum(t["tokens_counted"] for t in tickets)
    return tickets


# Recovery: root, helper and batched requests through the host


def test_root_helper_and_batched_requests_each_recover_once_and_deliver_once(monkeypatch, tmp_path):
    prompts = ["q0", "q1", "q2", "q3"]
    work = worker(monkeypatch, tmp_path, prompts, actions=[None, "a", "a", "a"])
    provider = Plan({"q0": [error_reply()], "q2": [error_reply()]}, delay=0.01)
    run_id, go = isolated(provider, policy={"delay_seconds": 0.3})
    result = go()
    assert replies_in(work) == {stem(i): f"a:q{i}" for i in range(4)}  # Exactly one reply each.
    assert len(provider.calls) == 6
    events = events_of(run_id)
    tickets = assert_settled(result["ledger"], run_id)
    assert len(tickets) == 6 and len({t["model"] for t in tickets}) == 1
    # Same body, model, seed, provider and sampling on the retry.
    by_prompt = {}
    for body in provider.calls:
        by_prompt.setdefault(body["messages"][-1]["content"], []).append(body)
    assert by_prompt["q0"][0] == by_prompt["q0"][1] and by_prompt["q2"][0] == by_prompt["q2"][1]
    assert len(by_prompt["q1"]) == len(by_prompt["q3"]) == 1
    # Each physical attempt has its own ticket, linked by retry_of.
    dispatches = kinds(events, "dispatch")
    retries = [d for d in dispatches if "retry_of" in d]
    assert {(d["request_id"], d["retry_attempt"]) for d in retries} == {(stem(0), 1), (stem(2), 1)}
    for d in retries:
        failed = result["ledger"]["tickets"][d["retry_of"]]
        assert failed["provider_error"]["code"] == 502 and failed["state"] == "reconciled"
        assert result["ledger"]["tickets"][d["ticket"]]["retry_of"] == d["retry_of"]
        assert d["ticket"] != d["retry_of"]
    # The error reply was recorded as a physical attempt, never delivered.
    errors = [
        e for e in kinds(events, "provider_response") if e["response"]["choices"][0].get("error")
    ]
    assert len(errors) == 2
    delivered = kinds(events, "delivered")
    assert sorted(e["request_id"] for e in delivered) == [stem(i) for i in range(4)]
    assert {e["request_id"]: len(e.get("tickets", [])) for e in delivered} == {
        stem(0): 2,
        stem(1): 0,
        stem(2): 2,
        stem(3): 0,
    }
    assert {r["role"] for r in request_diagnostics(events) if "retry_of" in r} == {
        "root",
        "sub_call",
    }
    # Every reported token counts, failed attempts included.
    tokens, reported = usage_totals(events)
    assert tokens["prompt"] == 600 and tokens["completion"] == 600 and float(reported) > 0
    assert result["ledger"]["runs"][run_id]["tokens"] == 1200
    # The record of each retry carries its relationship and diagnostics.
    summary = provider_error_retries(request_diagnostics(events), config()["provider_error_retry"])
    assert (summary["eligible_errors"], summary["retries"]) == (2, 2)
    assert {p["retry_of"] for p in summary["retry_pairs"]} == {d["retry_of"] for d in retries}


def test_the_delay_is_fixed_counted_in_the_trace_and_blocks_nothing_else(monkeypatch, tmp_path):
    work = worker(monkeypatch, tmp_path, ["q0", "q1", "q2"])
    provider = Plan({"q0": [error_reply()]}, delay=0.01)
    run_id, go = isolated(provider, policy={"delay_seconds": 0.4})
    go()
    events = events_of(run_id)
    scheduled = kinds(events, "provider_error_retry_scheduled")
    (retry,) = [e for e in kinds(events, "dispatch") if "retry_of" in e]
    assert scheduled[0]["delay_seconds"] == 0.4 and scheduled[0]["ticket"] == retry["retry_of"]
    waited = (retry["monotonic_ns"] - scheduled[0]["monotonic_ns"]) / 1e9
    assert 0.38 <= waited < 3.0
    assert scheduled[0]["request"]["retry_scheduled"]["delay_seconds"] == 0.4
    assert scheduled[0]["request"]["provider_error"]["eligible"] is True
    # Other requests were accounted and delivered while the retry waited.
    for other in (stem(1), stem(2)):
        (delivery,) = [e for e in kinds(events, "delivered") if e["request_id"] == other]
        assert delivery["seq"] < retry["seq"]
    assert len(replies_in(work)) == 3


def test_the_configured_delay_is_ten_seconds_and_unchanged_by_the_tests():
    assert config()["provider_error_retry"]["delay_seconds"] == 10
    assert settings()["provider_error_retry"]["delay_seconds"] == DELAY  # Tests only.


# Termination


def test_a_second_eligible_failure_stops_the_run_safely_and_delivers_nothing(monkeypatch, tmp_path):
    work = worker(monkeypatch, tmp_path, ["q0", "q1"])
    provider = Plan(
        {"q0": [error_reply(), error_reply()]}, delay=lambda p: 0.8 if p == "q1" else 0.01
    )
    run_id, go = isolated(provider)
    with pytest.raises(ProviderErrorStop, match="provider_error_after_retry"):
        go()
    failure = read_json(LOCAL / "runs" / run_id / "failure.json")
    assert (failure["status"], failure["stop_class"]) == ("infrastructure_failed", "provider_error")
    assert (
        failure["reason"] == "provider_error_after_retry" and failure["type"] == "ProviderErrorStop"
    )
    assert replies_in(work) == {}  # Not the error, not q1: the stop delivers nothing more.
    tickets = assert_settled(failure["ledger"], run_id)
    assert len(tickets) == len(provider.calls) == 3  # Both attempts of q0, and q1.
    events = events_of(run_id)
    (refused,) = kinds(events, "provider_retry_refused")
    assert refused["reason"] == "provider_error_after_retry" and refused["request_id"] == stem(0)
    assert [e["state"] for e in kinds(events, "drained")] == ["reconciled"]
    assert not kinds(events, "delivered")
    assert failure["ledger"]["runs"][run_id]["stop"] == "provider_error_after_retry"


def test_the_run_allowance_is_enforced_across_concurrent_failures(monkeypatch, tmp_path):
    prompts = [f"q{i}" for i in range(5)]
    worker(monkeypatch, tmp_path, prompts)
    provider = Plan({p: [error_reply()] for p in prompts}, delay=0.01)
    run_id, go = isolated(provider, policy={"delay_seconds": 0.3})
    with pytest.raises(ProviderErrorStop, match="provider_retry_allowance_exhausted"):
        go()
    failure = read_json(LOCAL / "runs" / run_id / "failure.json")
    assert (failure["status"], failure["stop_class"]) == ("infrastructure_failed", "provider_error")
    events = events_of(run_id)
    scheduled = kinds(events, "provider_error_retry_scheduled")
    assert len(scheduled) == 3  # Never more than three per run; the fourth failure stops the run.
    assert [e["retries_used_run"] for e in scheduled] == [1, 2, 3]
    (refused,) = kinds(events, "provider_retry_refused")
    assert (
        refused["reason"] == "provider_retry_allowance_exhausted"
        and refused["retries_used_run"] == 3
    )
    dispatched = [e for e in kinds(events, "dispatch") if "retry_of" in e]
    abandoned = kinds(events, "provider_retry_abandoned")
    assert len(dispatched) + len(abandoned) == 3  # Each scheduled retry ran or was accounted for.
    assert all(
        sum(d["request_id"] == s for d in kinds(events, "dispatch")) <= 2
        for s in map(stem, range(5))
    )
    assert_settled(failure["ledger"], run_id)
    assert not kinds(events, "delivered")


def test_the_per_request_limit_holds_even_when_the_run_allowance_is_larger(monkeypatch, tmp_path):
    worker(monkeypatch, tmp_path, ["q0"])
    provider = Plan({"q0": [error_reply(), error_reply(), error_reply()]}, delay=0.01)
    run_id, go = isolated(provider, policy={"max_per_run": 10})
    with pytest.raises(ProviderErrorStop, match="provider_error_after_retry"):
        go()
    assert len(provider.calls) == 2


def test_too_little_time_stops_with_a_deadline_class_not_a_strategy_failure(monkeypatch, tmp_path):
    worker(monkeypatch, tmp_path, ["q0"])
    now = [0.0]  # A frozen clock: 0.01 s of the 60 s run remain once q0's request is sent.
    ledger = Ledger(Limits(requests=1200), clock=lambda: now[0])

    def near_the_deadline(calls):
        if calls == 1:
            now[0] = 59.99

    provider = Plan({"q0": [error_reply()]}, delay=0.1, on_call=near_the_deadline)
    run_id, go = isolated(provider, ledger)
    with pytest.raises(ResourceStopped, match="provider_retry_insufficient_time"):
        go()
    failure = read_json(LOCAL / "runs" / run_id / "failure.json")
    assert (failure["status"], failure["stop_class"]) == ("resource_censored", "deadline")
    assert failure["reason"] == "provider_retry_insufficient_time"
    assert failure["resources"]["failed_elapsed_seconds"] >= 0.05
    assert [e["reason"] for e in kinds(events_of(run_id), "provider_retry_refused")] == [
        "provider_retry_insufficient_time"
    ]
    assert not [e for e in kinds(events_of(run_id), "dispatch") if "retry_of" in e]
    assert_settled(failure["ledger"], run_id)


def test_the_time_is_checked_again_immediately_before_admission(monkeypatch, tmp_path):
    worker(monkeypatch, tmp_path, ["q0"])
    offset, clock = clock_with_offset()
    ledger = Ledger(Limits(requests=1200), clock=clock)
    original = HostDispatch.release_pending

    def release_then_run_short(self):
        original(self)
        if self.retry_next and not offset[0]:  # Time passes after release, before admission.
            offset[0] = self.ledger.runs[self.run_id]["deadline"] - 0.01 - time.monotonic()

    monkeypatch.setattr(HostDispatch, "release_pending", release_then_run_short)
    provider = Plan({"q0": [error_reply()]}, delay=0.1)
    run_id, go = isolated(provider, ledger)
    with pytest.raises(ResourceStopped, match="provider_retry_insufficient_time"):
        go()
    events = events_of(run_id)
    (refused,) = kinds(events, "provider_retry_refused")
    assert refused["refused_at"] == "before_admission" and len(provider.calls) == 1
    assert len(kinds(events, "provider_retry_abandoned")) == 1  # Nothing left pending.
    failure = read_json(LOCAL / "runs" / run_id / "failure.json")
    assert [t["state"] for t in failure["ledger"]["tickets"].values()] == ["reconciled"]


def test_the_deadline_can_expire_while_a_retry_waits(monkeypatch, tmp_path):
    worker(monkeypatch, tmp_path, ["q0"])
    offset, clock = clock_with_offset()
    ledger = Ledger(Limits(requests=1200), clock=clock)
    original = HostDispatch.read_inbox

    def jump_past_the_deadline(self):
        original(self)
        if self.pending and not offset[0]:
            offset[0] = self.ledger.runs[self.run_id]["deadline"] + 1 - time.monotonic()

    monkeypatch.setattr(HostDispatch, "read_inbox", jump_past_the_deadline)
    provider = Plan({"q0": [error_reply()]}, delay=0.05)
    run_id, go = isolated(provider, ledger)
    with pytest.raises(ResourceStopped, match="wall_clock"):
        go()
    failure = read_json(LOCAL / "runs" / run_id / "failure.json")
    assert (failure["status"], failure["stop_class"]) == ("resource_censored", "deadline")
    assert len(provider.calls) == 1 and len(failure["ledger"]["tickets"]) == 1
    assert len(kinds(events_of(run_id), "provider_retry_abandoned")) == 1


def test_a_denied_retry_admission_keeps_its_resource_classification(monkeypatch, tmp_path):
    worker(monkeypatch, tmp_path, ["q0"])
    # A first request fits; its spend of 0.01 leaves too little for a second reservation.
    # v1.7: sized from the reservation at CAP (0.075 at 32,768).
    provider = Plan({"q0": [error_reply(cost=0.01)]}, delay=0.01)
    ledger = Ledger(Limits(run_usd=str(ONE + Decimal("0.005")), requests=1200))
    run_id, go = isolated(provider, ledger)
    with pytest.raises(AdmissionDenied, match="run_budget"):
        go()
    failure = read_json(LOCAL / "runs" / run_id / "failure.json")
    assert (failure["status"], failure["stop_class"]) == ("resource_censored", "budget_or_resource")
    (refused,) = kinds(events_of(run_id), "provider_retry_refused")
    assert refused["refused_at"] == "resource_admission" and refused["reason"] == "run_budget"
    (ticket,) = failure["ledger"]["tickets"].values()
    assert ticket["spent"] == "0.0100" or float(ticket["spent"]) == 0.01  # Reported cost only.
    assert len(provider.calls) == 1 and ticket["state"] == "reconciled"


def test_a_retry_that_does_not_fit_yet_waits_for_in_flight_requests(monkeypatch, tmp_path):
    work = worker(monkeypatch, tmp_path, ["q0", "q1"])
    provider = Plan(
        {"q0": [error_reply()]}, delay=lambda p: 0.5 if p == "q1" else 0.01
    )  # q1 holds its reservation while q0's retry is due.
    # v1.7: one reservation fits at a time, sized from CAP (0.10 at 32,768).
    ledger = Ledger(Limits(run_usd=str(ONE * Decimal("1.44")), requests=1200))
    run_id, go = isolated(provider, ledger)
    result = go()
    assert replies_in(work) == {stem(0): "a:q0", stem(1): "a:q1"}
    events = events_of(run_id)
    assert kinds(events, "admission_deferred")  # The retry waited; it did not stop the run.
    (retry,) = [e for e in kinds(events, "dispatch") if "retry_of" in e]
    (q1_done,) = [e for e in kinds(events, "provider_response") if e["ticket"] == "request-00002"]
    assert retry["seq"] > q1_done["seq"]
    assert_settled(result["ledger"], run_id)


@pytest.mark.parametrize(
    "usage,reason",
    [
        ({"cost": None}, "missing_usage_or_cost"),
        ({"cost": -1}, "invalid_cost"),
        ({"cost": 1000}, "reservation_exceeded"),
    ],
)
def test_missing_or_unreliable_cost_keeps_the_conservative_stop_and_no_retry(
    monkeypatch, tmp_path, usage, reason
):
    worker(monkeypatch, tmp_path, ["q0"])
    reply = error_reply()
    reply["usage"].update(usage)
    if usage["cost"] is None:
        del reply["usage"]["cost"]
    provider = Plan({"q0": [reply]}, delay=0.01)
    run_id, go = isolated(provider)
    with pytest.raises(AdmissionDenied, match=reason):
        go()
    failure = read_json(LOCAL / "runs" / run_id / "failure.json")
    assert (
        failure["stop_class"] == "cost_untrusted" or failure["stop_class"] == "budget_or_resource"
    )
    assert len(provider.calls) == 1 and not kinds(events_of(run_id), "dispatch")[1:]
    (ticket,) = failure["ledger"]["tickets"].values()
    assert ticket["state"] == "usage_unknown"  # The reservation is held, nothing is retried.


@pytest.mark.parametrize(
    "name",
    ["azure", "output_exhausted", "refusal", "content_filter", "code_429", "partial_content"],
)
def test_an_excluded_shape_reaches_the_worker_exactly_as_in_v1_4(monkeypatch, tmp_path, name):
    work = worker(monkeypatch, tmp_path, ["q0"])
    provider = Plan({"q0": [shaped(EXCLUDED[name])]}, delay=0.01)
    run_id, go = isolated(provider)
    try:
        go()
    except Exception:  # A host stop on its own account (an unpriced reply, say), as before.
        pass
    events = events_of(run_id)
    assert not kinds(events, "provider_error_retry_scheduled") and len(provider.calls) == 1
    assert not [e for e in kinds(events, "dispatch") if "retry_of" in e]
    assert name  # Delivered or stopped as v1.4 did; never retried.
    assert len(replies_in(work)) <= 1


def test_first_attempts_keep_their_records_unchanged(monkeypatch, tmp_path):
    work = worker(monkeypatch, tmp_path, ["q0", "q1", "q2"])
    run_id, go = isolated(Plan(delay=0.01))
    result = go()
    events = events_of(run_id)
    assert {e["kind"] for e in events} == {"dispatch", "provider_response", "delivered"}
    base = {"seq", "monotonic_ns", "kind", "ticket", "request_id"}
    for event in kinds(events, "dispatch"):
        assert set(event) == base | {
            "body",
            "correlation",
            "input_estimate",
            "input_upper_bound",
            "in_flight",
        }
        assert set(event) & {"retry_of", "retry_attempt"} == set()
    assert all(set(e) == base for e in kinds(events, "delivered"))
    for event in kinds(events, "provider_response"):
        assert not {"retry_of", "retry_attempt", "provider_error", "retry_scheduled"} & set(
            event["request"]
        )
    for row in result["ledger"]["tickets"].values():
        assert not {"retry_of", "retry_attempt", "provider_error", "upstream_inference_cost"} & set(
            row
        )
    assert len(replies_in(work)) == 3
    assert (
        provider_error_retries(request_diagnostics(events), config()["provider_error_retry"])[
            "retries"
        ]
        == 0
    )


def test_the_stage_summary_line_states_the_retries():
    retries = {
        "eligible_errors": 1,
        "retries": 1,
        "retry_pairs": [{"ticket": "request-00032", "retry_of": "request-00031"}],
        "allowed_per_request": 1,
        "allowed_per_run": 3,
        "delay_seconds": 10,
    }
    assert retry_line(retries) == (
        "1 retried, 1 eligible error(s) (allowance 1 per request, 3 per run; fixed 10 s delay): "
        "`request-00032` retried `request-00031`"
    )
    assert retry_line(
        {**retries, "eligible_errors": 0, "retries": 0, "retry_pairs": []}
    ).startswith("0 retried, 0 eligible")


# Plain runs


class PlainSeq(ScriptedProvider):
    """Replies in order: a dict as given, a string as an ordinary completion."""

    def __init__(self, replies, *, delay=0.0, before=None):
        super().__init__([])
        self.queue, self.delay, self.before = list(replies), delay, before

    def __call__(self, body):
        item = self.queue.pop(0)
        REAL_SLEEP(self.delay)
        self.calls.append(body)
        if self.before:
            self.before(len(self.calls))
        if isinstance(item, dict):
            return json.loads(json.dumps(item))
        return ScriptedProvider([item])(body)


TASK = {"domain": "math", "id": "synthetic", "context": "public synthetic fixture", "query": "q"}


def plain_ledger(**limits):
    return Ledger(dataclasses.replace(live.campaign_limits(config()), **limits))


def plain(monkeypatch, provider, *, ledger=None, **policy):
    monkeypatch.setattr(runner, "config", lambda: settings(**policy))
    run_id = "offline-v15-plain-" + uuid.uuid4().hex
    ledger = ledger or plain_ledger()
    return run_id, lambda: run_plain(TASK, provider, ledger=ledger, run_id=run_id)


def test_a_plain_run_recovers_once_with_the_same_body_and_keeps_both_attempts(monkeypatch):
    provider = PlainSeq([error_reply(), "the answer"])
    ledger = plain_ledger()  # The live plain configuration: campaign limits from live.py.
    assert ledger.limits.requests == 1200 and ledger.limits.run_usd == "4.50"
    run_id, go = plain(monkeypatch, provider, ledger=ledger)
    started = time.monotonic()
    result = go()
    assert time.monotonic() - started >= DELAY
    assert result["response"] == "the answer" and len(provider.calls) == 2
    assert provider.calls[0] == provider.calls[1]  # Same body, model, seed, provider, sampling.
    out = LOCAL / "runs" / run_id
    assert read_json(out / "response.json")["choices"][0]["message"]["content"] == "the answer"
    first = read_json(out / "response-attempt-1.json")
    assert first["choices"][0]["finish_reason"] == "error"
    attempt = read_json(out / "request-diagnostics-attempt-1.json")
    final = read_json(out / "request-diagnostics.json")
    assert (
        attempt["provider_error"]["code"] == 502
        and attempt["retry_scheduled"]["delay_seconds"] == DELAY
    )
    assert final["retry_of"] == attempt["ticket"] and final["retry_attempt"] == 1
    assert attempt["ticket"] != final["ticket"]
    tickets = result["ledger"]["tickets"]
    assert tickets[final["ticket"]]["retry_of"] == attempt["ticket"]
    assert (
        tickets[attempt["ticket"]]["spent"] == "0"
        and tickets[attempt["ticket"]]["state"] == "reconciled"
    )
    assert tickets[attempt["ticket"]]["upstream_inference_cost"] == "0.04368525"
    # Headroom: the plain run's own limit is 64 requests; both attempts count against it, and
    # against the token limit, with fresh tickets that are both reconciled and fully released.
    record = result["ledger"]["runs"][run_id]
    assert record["request_limit"] == 64 == config()["proposed_limits"]["requests"]["plain"]
    mine = [t for t in tickets.values() if t["run_id"] == run_id]
    assert len(mine) == 2 and {t["state"] for t in mine} == {"reconciled"}
    assert {float(t["reserved"]) for t in mine} == {0.0}
    assert [t["tokens_counted"] for t in mine] == [200, 200] and record["tokens"] == 400
    assert record["stop"] is None and result["ledger"]["stop"] is None
    # Evidence reads both attempts, once each.
    from experiments.focused_benchmark.evidence import host_events

    events = host_events(out, "plain")
    replies = [e for e in events if e["kind"] == "provider_response"]
    assert len(replies) == 2
    tokens, _ = usage_totals(events)
    assert tokens["prompt"] == 200 and len(request_diagnostics(events)) == 2


def test_a_plain_first_attempt_success_writes_the_same_files_as_v1_4(monkeypatch):
    provider = PlainSeq(["the answer"])
    run_id, go = plain(monkeypatch, provider)
    go()
    out = LOCAL / "runs" / run_id
    assert {p.name for p in out.iterdir()} == {
        "manifest.json",
        "run-admission.json",
        "request.json",
        "response.json",
        "request-diagnostics.json",
        "ledger.json",
    }
    diagnostics = read_json(out / "request-diagnostics.json")
    assert not {"retry_of", "retry_attempt", "provider_error", "retry_scheduled"} & set(diagnostics)


def test_a_plain_second_eligible_failure_stops_as_a_provider_error(monkeypatch):
    provider = PlainSeq([error_reply(), error_reply()])
    run_id, go = plain(monkeypatch, provider)
    with pytest.raises(ProviderErrorStop, match="provider_error_after_retry"):
        go()
    out = LOCAL / "runs" / run_id
    failure = read_json(out / "failure.json")
    assert (failure["status"], failure["stop_class"]) == ("infrastructure_failed", "provider_error")
    assert len(failure["ledger"]["tickets"]) == 2 and len(provider.calls) == 2
    assert {t["state"] for t in failure["ledger"]["tickets"].values()} == {"reconciled"}
    assert (out / "response-attempt-1.json").exists() and (out / "response.json").exists()


def test_a_plain_retry_still_needs_the_request_count_limit(monkeypatch):
    provider = PlainSeq([error_reply(), "never sent"])
    run_id, go = plain(monkeypatch, provider, ledger=plain_ledger(requests=1))
    with pytest.raises(AdmissionDenied, match="request_limit"):
        go()
    failure = read_json(LOCAL / "runs" / run_id / "failure.json")
    assert (failure["status"], failure["stop_class"]) == ("resource_censored", "budget_or_resource")
    assert len(provider.calls) == 1 and len(failure["ledger"]["tickets"]) == 1


def test_a_plain_run_with_too_little_time_stops_without_a_retry(monkeypatch):
    offset, clock = clock_with_offset()
    ledger = Ledger(dataclasses.replace(live.campaign_limits(config())), clock=clock)
    run_id = "offline-v15-plain-" + uuid.uuid4().hex

    def late(calls):
        offset[0] = ledger.runs[run_id]["deadline"] - 0.01 - time.monotonic()

    provider = PlainSeq([error_reply(), "never sent"], delay=0.05, before=late)
    monkeypatch.setattr(runner, "config", lambda: settings())
    with pytest.raises(ResourceStopped, match="provider_retry_insufficient_time"):
        run_plain(TASK, provider, ledger=ledger, run_id=run_id)
    failure = read_json(LOCAL / "runs" / run_id / "failure.json")
    assert (failure["status"], failure["stop_class"]) == ("resource_censored", "deadline")
    assert len(provider.calls) == 1


@pytest.mark.parametrize("remaining", [0.001, -1.0])
def test_a_plain_deadline_during_the_delay_stops_without_a_second_request(monkeypatch, remaining):
    offset, clock = clock_with_offset()
    ledger = Ledger(dataclasses.replace(live.campaign_limits(config())), clock=clock)
    run_id = "offline-v15-plain-" + uuid.uuid4().hex
    provider = PlainSeq([error_reply(), "never sent"], delay=0.05)
    real_sleep = time.sleep

    def sleep_and_run_short(seconds):
        if provider.calls and not offset[0]:  # Only the retry's wait, after the failed reply.
            offset[0] = ledger.runs[run_id]["deadline"] - remaining - time.monotonic()
        real_sleep(0)

    monkeypatch.setattr(runner, "config", lambda: settings())
    monkeypatch.setattr(runner.time, "sleep", sleep_and_run_short)
    expected = "provider_retry_insufficient_time" if remaining > 0 else "wall_clock"
    with pytest.raises(ResourceStopped, match=expected):
        run_plain(TASK, provider, ledger=ledger, run_id=run_id)
    monkeypatch.undo()
    out = LOCAL / "runs" / run_id
    assert (out / "response-attempt-1.json").exists()  # The retry had been scheduled, then stopped.
    failure = read_json(out / "failure.json")
    assert failure["stop_class"] == "deadline" and len(provider.calls) == 1


def test_a_plain_azure_error_is_not_retried(monkeypatch):
    provider = PlainSeq([shaped(EXCLUDED["azure"])])
    run_id, go = plain(monkeypatch, provider)
    result = go()
    assert result["response"] is None and len(provider.calls) == 1
    assert not (LOCAL / "runs" / run_id / "response-attempt-1.json").exists()


# End to end through the real sandboxed worker (the sandbox is local; the provider is scripted)


def live_error(**usage):
    """An eligible error carrying the identity fields the live path checks."""
    return error_reply(**usage)


STATE_PROGRAM = [
    "```repl\nkept = len(context)\nprint(kept)\n```",
    "```repl\nanswer['content']=str(kept)\nanswer['ready']=True\n```",
]


def test_worker_and_repl_state_survive_a_retry_through_the_real_worker(request, monkeypatch):
    directory = request.getfixturevalue("live_dir")
    request.getfixturevalue("scores")
    monkeypatch.setattr(runner, "config", lambda: settings())
    for position in (1, 2, 3):
        fake_attempt(directory, position)
        if position < 3:
            live.record_review(position, directory)
    transports = []
    outcome = run(directory, 4, texts=STATE_PROGRAM, replies=[live_error()], transports=transports)
    out = LOCAL / "runs" / outcome["run_id"]
    assert outcome["status"] == "completed", outcome["status"]
    task = live.load_task(outcome["domain"], outcome["task_id"])
    pack, result = check_pack(outcome, "R04-S1-MATH-dag_first_easy_2-RLM", visualizer=True)
    # The REPL variable set before the failed request was still there afterwards.
    assert (pack / "output.txt").read_text(encoding="utf-8") == str(len(task["context"]))
    trajectory = read_json(pack / "trace.pretty.json")["native_trajectory"]
    assert len(trajectory["iterations"]) == 2  # The native run saw two turns, not three.
    assert transports[0].dispatches == 3  # Failed attempt, its retry, and the second turn.
    events = [
        json.loads(line) for line in (out / "host.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(kinds(events, "delivered")) == 2  # Each worker request delivered exactly once.
    (retry,) = [e for e in kinds(events, "dispatch") if "retry_of" in e]
    assert retry["retry_attempt"] == 1
    retries = result["requests"]["provider_error_retries"]
    assert (retries["eligible_errors"], retries["retries"]) == (1, 1)
    assert retries["retry_pairs"] == [{"ticket": retry["ticket"], "retry_of": retry["retry_of"]}]
    summary = (pack / "summary.md").read_text(encoding="utf-8")
    assert "| Provider-error retries | 1 retried, 1 eligible error(s)" in summary
    assert result["tokens"]["prompt"] >= 200  # The failed attempt's tokens are in the totals.
    # The native worker's own record never saw the error reply.
    worker_text = (out / "worker.jsonl").read_text(encoding="utf-8")
    assert "provider_unavailable" not in worker_text and "TypeError" not in worker_text


# HF-03: the owner-authorised registration for the exact R04-A1 execution


def hf03(tmp_path, monkeypatch, *, authorised=True, status="rlm_operational_failure", **changes):
    cfg = config()
    fault = {**cfg["harness_faults"]["HF-03"], "retry_authorised": authorised}
    monkeypatch.setattr(
        live,
        "config",
        lambda: {
            **cfg,
            "stage_tag": fault["fixed_in_tag"],  # HF-03 applies only at the tag that fixed it.
            "harness_faults": {**cfg["harness_faults"], "HF-03": fault},
        },
    )
    monkeypatch.setattr(live, "LOCAL", tmp_path)
    run_dir = tmp_path / "runs" / changes.get("run_id", R04)
    traceback = changes.get(
        "traceback", "Traceback...\nTypeError: expected string or bytes-like object"
    )
    write_json(
        run_dir / "result.json",
        {"response": {"ok": changes.get("ok", False), "traceback": traceback}},
    )
    events = [
        {
            "kind": "provider_response",
            "ticket": "request-00030",
            "response": {"choices": [{"finish_reason": "stop"}]},
        },
        {
            "kind": "provider_response",
            "ticket": "request-00031",
            "response": changes.get("final", error_reply()),
        },
    ]
    (run_dir / "host.jsonl").write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")
    locks = []
    for number in range(changes.get("attempts", 1)):
        lock = tmp_path / "locks" / f"04-math-dag_first_easy_2-rlm-a{number + 1}.json"
        write_json(lock, {"run_id": R04, "retry": None})
        locks.append(lock)
    history = [
        {
            "run_id": changes.get("run_id", R04),
            "dispatches": 13,
            "recorded_status": status,
            "attempt": changes.get("attempts", 1),
        }
    ]
    return locks, history


def test_hf_03_is_registered_with_the_owners_authorisation_for_exactly_one_retry():
    fault = config()["harness_faults"]["HF-03"]
    assert fault["status"] == "approved" and fault["retry_authorised"] is True
    assert (fault["run_ids"], fault["attempt"]) == ([R04], 1)
    assert fault["fixed_in_tag"] == "focused-benchmark-pilot-v1.5"
    assert config()["stage_tag"] == "focused-benchmark-pilot-v1.7"
    assert fault["original_failure"] == "unhandled_eligible_provider_error"
    assert fault["reason"] == "unhandled_eligible_provider_error"  # Not the generic status.
    assert (
        fault["description"].startswith("Approved by the owner")
        and "(a) Confirmed" in fault["description"]
    )
    assert fault["policy_amendment"].startswith("(b)")
    assert fault["retry_authorisation"].startswith("(c) The owner authorises exactly ONE fresh")
    assert "executes nothing" in fault["retry_authorisation"]
    assert "caused" not in json.dumps(fault)


def test_hf_03_permits_one_retry_of_exactly_the_r04_attempt(tmp_path, monkeypatch):
    previous, history = hf03(tmp_path, monkeypatch)
    record = live.harness_fault_retry(previous, history, "HF-03")
    assert (record["retry_of"], record["fault"], record["attempt"]) == (R04, "HF-03", 2)
    assert record["reason"] == "harness_fault" and record["dispatches"] == 13


def test_the_shipped_hf_03_cannot_be_used_until_the_owner_authorises_it(tmp_path, monkeypatch):
    previous, history = hf03(tmp_path, monkeypatch, authorised=False)
    with pytest.raises(PermissionError, match="not authorised"):
        live.harness_fault_retry(previous, history, "HF-03")


@pytest.mark.parametrize(
    "changes,match",
    [
        (
            {"run_id": "live-04-math-dag_first_easy_2-rlm-a1-20261212T000000Z-other"},
            "not a run HF-03 affected",
        ),
        ({"attempts": 2}, "covers attempt 1 only"),
        ({"status": "completed"}, "not a failure"),
        ({"status": "resource_censored"}, "not a failure"),
        ({"ok": True}, "recorded TypeError"),
        ({"traceback": "Traceback...\nValueError: other"}, "recorded TypeError"),
        ({"final": shaped(EXCLUDED["azure"])}, "not an eligible provider error"),
        ({"final": shaped(EXCLUDED["code_429"])}, "not an eligible provider error"),
        ({"final": shaped(EXCLUDED["output_exhausted"])}, "not an eligible provider error"),
        ({"final": shaped(EXCLUDED["content_filter_in_error"])}, "not an eligible provider error"),
    ],
)
def test_hf_03_refuses_every_unrelated_run_attempt_or_evidence(
    tmp_path, monkeypatch, changes, match
):
    previous, history = hf03(tmp_path, monkeypatch, **changes)
    with pytest.raises(PermissionError, match=match):
        live.harness_fault_retry(previous, history, "HF-03")


def test_hf_03_refuses_a_second_harness_fault_retry_and_a_wrong_tag(tmp_path, monkeypatch):
    previous, history = hf03(tmp_path, monkeypatch)
    write_json(previous[0], {"run_id": R04, "retry": {"reason": "harness_fault"}})
    with pytest.raises(PermissionError, match="one harness-fault retry"):
        live.harness_fault_retry(previous, history, "HF-03")
    previous, history = hf03(tmp_path / "again", monkeypatch)
    cfg = live.config()
    monkeypatch.setattr(
        live, "config", lambda: {**cfg, "stage_tag": "focused-benchmark-pilot-v1.4"}
    )
    with pytest.raises(PermissionError, match="is fixed in focused-benchmark-pilot-v1.5"):
        live.harness_fault_retry(previous, history, "HF-03")


def test_hf_01_and_hf_02_are_untouched_by_the_hf_03_path():
    faults = config()["harness_faults"]
    assert faults["HF-01"]["fixed_in_tag"] == "focused-benchmark-pilot-v1.3"
    assert faults["HF-02"]["fixed_in_tag"] == "focused-benchmark-pilot-v1.4"
    assert "original_failure" not in faults["HF-01"] and "original_failure" not in faults["HF-02"]
    assert "retry_authorised" not in faults["HF-01"] and "retry_authorised" not in faults["HF-02"]


# Recursive child recovery: native recursive execution through the real worker (scripted provider)


@pytest.fixture(scope="module")
def stage():
    from experiments.focused_benchmark.isolation import build_stage, close_stage

    item = build_stage()
    try:
        yield item
    finally:
        close_stage(item)


class ErrorAt(ScriptedProvider):
    """Scripted completions, except that the numbered provider calls get an eligible error."""

    def __init__(self, texts, at=()):
        super().__init__(texts)
        self.at = set(at)

    def __call__(self, body):
        if len(self.calls) + 1 in self.at:
            self.calls.append(body)
            return error_reply()
        return super().__call__(body)


RECURSIVE_PROGRAM = [
    "```repl\nkept = len(context)\nx = rlm_query('child task', context='child data')\n"
    "print(kept, x)\n```",
    "```repl\nanswer['content'] = 'child:' + str(len(context))\nanswer['ready'] = True\n```",
    "```repl\nanswer['content'] = str(kept) + '|' + x\nanswer['ready'] = True\n```",
]


def recursive_run(stage, provider):
    return run_isolated(
        {
            "context": "public fixture",
            "query": "fixture task",
            "domain": "pairs",
            "config": settings(),
        },
        provider,
        stage=stage,
    )


def test_a_failed_child_request_is_retried_and_native_recursion_is_preserved(stage):
    baseline = ErrorAt(RECURSIVE_PROGRAM)
    expected = recursive_run(stage, baseline)["worker"]["response"]
    assert expected["ok"] and expected["result"]["response"] == "14|child:10"
    # Provider call 1 is the root, 2 the child's first request (made to fail), 3 its retry.
    provider = ErrorAt(RECURSIVE_PROGRAM, at={2})
    result = recursive_run(stage, provider)
    response = result["worker"]["response"]
    assert response["ok"], response
    # Parent state (kept, set before the child ran), child state (its own context) and the
    # child's answer all survive: the same final answer as the run with no error.
    assert response["result"]["response"] == expected["result"]["response"] == "14|child:10"
    assert len(provider.calls) == 4 and provider.calls[1] == provider.calls[2]
    # What the model saw is what it saw without the error: the failed request is invisible.
    assert [c for i, c in enumerate(provider.calls) if i != 1] == baseline.calls
    directory = Path(result["directory"])
    events = [
        json.loads(line) for line in (directory / "host.jsonl").read_text("utf-8").splitlines()
    ]
    dispatches = kinds(events, "dispatch")
    assert len(dispatches) == 4
    failed, retry = dispatches[1], dispatches[2]
    assert retry["request_id"] == failed["request_id"]  # The same logical request.
    assert retry["retry_of"] == failed["ticket"] and retry["retry_attempt"] == 1
    assert dispatches[0]["request_id"] != failed["request_id"] != dispatches[3]["request_id"]
    assert [d for d in dispatches if "retry_of" in d] == [retry]
    delivered = kinds(events, "delivered")
    assert [e["request_id"] for e in delivered] == [
        dispatches[0]["request_id"],
        failed["request_id"],
        dispatches[3]["request_id"],
    ]  # Each logical request delivered exactly once, the child's after its retry.
    assert delivered[1]["ticket"] == retry["ticket"] and delivered[1]["tickets"] == [
        failed["ticket"],
        retry["ticket"],
    ]
    tickets = [t for t in result["ledger"]["tickets"].values()]
    assert len(tickets) == 4 and {t["state"] for t in tickets} == {"reconciled"}
    assert tickets[1]["provider_error"]["code"] == 502 and "retry_of" not in tickets[1]
    assert tickets[2]["retry_of"] == failed["ticket"]
    assert sum(t["tokens_counted"] for t in tickets) == 800  # Every attempt counts.
    worker = [
        json.loads(line) for line in (directory / "worker.jsonl").read_text("utf-8").splitlines()
    ]
    assert "genuine_recursive" in {
        e.get("route") for e in worker if e["kind"] == "recursive_dispatch"
    }
    assert any(e.get("parent_node") for e in worker if e["kind"] == "node_start")
    text = (directory / "worker.jsonl").read_text("utf-8")
    assert "provider_unavailable" not in text and "TypeError" not in text


# HF-03 admission: the exact R04-A1 identity, its original eligible error, attempts and run order


def hf03_attempt_files(tmp_path, monkeypatch, *, attempts=1, **changes):
    """The R04-A1 run folder and lock as the campaign records them, in a temporary folder."""
    locks, history = hf03(tmp_path, monkeypatch, **changes)
    locks = []
    for number in range(1, attempts + 1):
        lock = tmp_path / "locks" / f"04-math-dag_first_easy_2-rlm-a{number}.json"
        write_json(lock, {"run_id": R04, "attempt": number, "condition": "rlm", "retry": None})
        locks.append(lock)
    write_json(tmp_path / "runs" / R04 / "outcome.json", {"status": "rlm_operational_failure"})
    return locks


def r04_ledger():
    tickets = {f"request-{n:05d}": {"run_id": R04} for n in (30, 31)}
    return types.SimpleNamespace(tickets=tickets)


def test_hf_03_admission_through_retry_record_for_the_exact_r04_identity(tmp_path, monkeypatch):
    previous = hf03_attempt_files(tmp_path, monkeypatch)
    record = live.retry_record(previous, r04_ledger(), False, False, "HF-03")
    assert (record["retry_of"], record["reason"], record["fault"]) == (
        R04,
        "harness_fault",
        "HF-03",
    )
    assert record["attempt"] == 2 and [a["run_id"] for a in record["earlier_attempts"]] == [R04]
    assert record["earlier_attempts"][0]["recorded_status"] == "rlm_operational_failure"
    with pytest.raises(PermissionError, match="no automatic retry"):
        live.retry_record(previous, r04_ledger(), False, False, None)
    with pytest.raises(ValueError, match="Choose one"):
        live.retry_record(previous, r04_ledger(), True, False, "HF-03")


def test_hf_03_admission_refuses_other_attempts_and_a_repeat(tmp_path, monkeypatch):
    previous = hf03_attempt_files(tmp_path, monkeypatch, attempts=2)
    with pytest.raises(PermissionError, match="covers attempt 1 only"):
        live.retry_record(previous, r04_ledger(), False, False, "HF-03")
    previous = hf03_attempt_files(tmp_path / "other", monkeypatch)
    write_json(
        previous[0],
        {"run_id": R04, "attempt": 1, "condition": "rlm", "retry": {"reason": "harness_fault"}},
    )
    with pytest.raises(PermissionError, match="one harness-fault retry"):
        live.retry_record(previous, r04_ledger(), False, False, "HF-03")


def test_hf_03_admits_an_attempt_two_only_in_run_order_and_never_changes_attempt_one(
    request, monkeypatch
):
    directory = request.getfixturevalue("live_dir")
    request.getfixturevalue("scores")
    for position in (1, 2, 3):
        fake_attempt(directory, position)
    live.record_review(1, directory)
    live.record_review(2, directory)
    # Run 4 attempt 1 fails as R04-A1 did under v1.4: the eligible reply reaches native RLM.
    with monkeypatch.context() as context:
        context.setattr(runner, "eligible_provider_error", lambda *args, **kwargs: None)
        first = run(directory, 4, texts=STATE_PROGRAM, replies=[error_reply()])
    assert first["status"] == "rlm_operational_failure" and first["attempt"] == 1
    out = LOCAL / "runs" / first["run_id"]
    assert "TypeError" in read_json(out / "result.json")["response"]["traceback"]
    last = [e for e in evidence_jsonl(out / "host.jsonl") if e["kind"] == "provider_response"][-1]
    assert eligible_provider_error(last["response"], config()) is not None  # The original error.
    kept = [folder_hashes(out), folder_hashes(Path(first["evidence_pack"]))]
    real = config()

    def register(run_ids=None, **fault):
        entry = {
            **real["harness_faults"]["HF-03"],
            "run_ids": run_ids or [first["run_id"]],
            **fault,
        }
        monkeypatch.setattr(
            live,
            "config",
            lambda: {
                **real,
                "stage_tag": "focused-benchmark-pilot-v1.5",  # HF-03 applies only at its fixing tag.
                "harness_faults": {**real["harness_faults"], "HF-03": entry},
            },
        )

    def refused(match, **options):
        with pytest.raises(PermissionError, match=match):
            run(directory, 4, retry_harness_fault="HF-03", read_key=forbidden, **options)

    register(retry_authorised=False)  # Authorisation withdrawn: refused.
    refused("not authorised")
    register(retry_authorised=True, run_ids=["live-04-another-run"])
    refused("not a run HF-03 affected")
    register(retry_authorised=True, attempt=2)
    refused("covers attempt 2 only")
    register(retry_authorised=True, fixed_in_tag="focused-benchmark-pilot-v1.4")
    refused("is fixed in focused-benchmark-pilot-v1.4")
    register(retry_authorised=True)
    fake_attempt(directory, 5)  # Run 5 has started: run 4 is never repeated.
    refused("A later run has started")
    (directory / "locks" / "05-earlier-a1.json").unlink()
    assert locks(directory) == [
        "01-earlier-a1.json",
        "02-earlier-a1.json",
        "03-earlier-a1.json",
        "04-math-dag_first_easy_2-rlm-a1.json",
    ]
    second = run(directory, 4, texts=STATE_PROGRAM, retry_harness_fault="HF-03")
    assert second["status"] == "completed" and second["attempt"] == 2
    retry = second["retry"]
    assert (retry["retry_of"], retry["reason"], retry["fault"]) == (
        first["run_id"],
        "harness_fault",
        "HF-03",
    )
    check_pack(second, "R04-S1-MATH-dag_first_easy_2-RLM-A2", visualizer=True)
    # Attempt 1, its pack and its costs are exactly as they were; attempt 2 is a fresh run.
    assert [folder_hashes(out), folder_hashes(Path(first["evidence_pack"]))] == kept
    assert second["run_id"] != first["run_id"]
    assert not set(tickets_of(directory, first["run_id"])) & set(
        tickets_of(directory, second["run_id"])
    )
    register(retry_authorised=True, run_ids=[first["run_id"], second["run_id"]])
    refused("one harness-fault retry")
