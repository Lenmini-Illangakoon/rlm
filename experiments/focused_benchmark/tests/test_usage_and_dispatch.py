"""v1.3 regressions: verified-cost reconciliation, back-pressure and bounded concurrent dispatch.

All replies are synthetic. The R02 reply keeps its exact usage values (11 December 2026) under a
synthetic generation id.
"""

import json
import time
import uuid
from decimal import Decimal
from threading import Event, Lock

import pytest

from experiments.focused_benchmark import isolation, live
from experiments.focused_benchmark.accounting import (
    CACHED_RATES,
    AdmissionDeferred,
    AdmissionDenied,
    Ledger,
    Limits,
    ResourceStopped,
    price,
)
from experiments.focused_benchmark.common import LOCAL, config, read_json, write_json
from experiments.focused_benchmark.runner import (
    HostDispatch,
    ScriptedProvider,
    encoding,
    run_isolated,
    run_plain,
    stop_class,
)

MINI, GPT5, GPT52 = "openai/gpt-5-mini", "openai/gpt-5", "openai/gpt-5.2"
CAP = config()["proposed_limits"]["output_tokens"]  # v1.7: the one RLM output cap, 65,536.

# The R02 helper reply's usage, exactly as Azure returned it via OpenRouter.
R02_USAGE = {
    "prompt_tokens": 74,
    "completion_tokens": 58,
    "total_tokens": 132,
    "cost": 0.0001345,
    "is_byok": False,
    "prompt_tokens_details": {
        "cached_tokens": 0,
        "cache_write_tokens": 0,
        "audio_tokens": 0,
        "video_tokens": 0,
    },
    "cost_details": {
        "upstream_inference_cost": 0.0001345,
        "upstream_inference_prompt_cost": 1.85e-05,
        "upstream_inference_completions_cost": 0.000116,
    },
    "completion_tokens_details": {"reasoning_tokens": 104, "image_tokens": 0, "audio_tokens": 0},
}


def r02_reply(**usage):
    return {
        "id": "gen-test-r02-anomaly",
        "model": MINI,
        "provider": "Azure",
        "service_tier": "default",
        "choices": [
            {"finish_reason": "stop", "message": {"role": "assistant", "content": "numeric value"}}
        ],
        "usage": {**json.loads(json.dumps(R02_USAGE)), **usage},
        "http_status": 200,
    }


# Every real reply on record before v1.3: model, prompt, completion, reasoning, reported cost.
REAL_REPLIES = [
    (MINI, 13, 128, 64, 0.00025925),
    (GPT5, 13, 142, 128, 0.00143625),
    (GPT52, 13, 18, 9, 0.00027475),
    (GPT5, 23067, 3837, 3776, 0.06720375),
    (GPT5, 868, 874, 704, 0.009825),
    (GPT5, 960, 1757, 1664, 0.01877),
    (GPT5, 999, 649, 192, 0.00773875),
    (GPT5, 2108, 3145, 1856, 0.034085),
    (MINI, 74, 58, 104, 0.0001345),
]


def usage_reply(model, prompt, completion, reasoning, cost, cached=0):
    return {
        "id": "gen-test",
        "model": model,
        "choices": [{"finish_reason": "stop", "message": {"content": "x"}}],
        "usage": {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
            "cost": cost,
            "is_byok": False,
            "prompt_tokens_details": {"cached_tokens": cached},
            "completion_tokens_details": {"reasoning_tokens": reasoning},
        },
    }


def ledger_with(model=MINI, incoming=2539, outgoing=32768, **limits):
    ledger = Ledger(Limits(**limits))
    ledger.start("run")
    return ledger, ledger.admit("run", model, incoming, outgoing)


# Verified-cost reconciliation


def test_r02_anomaly_with_verified_cost_reconciles_and_is_recorded():
    ledger, ticket = ledger_with()
    assert ledger.tickets[ticket]["reserved"] == Decimal("0.0694792875")
    ledger.reconcile(ticket, r02_reply())
    row = ledger.tickets[ticket]
    assert row["state"] == "reconciled" and ledger.stopped is None
    assert row["spent"] == Decimal("0.0001345") and row["reserved"] == 0
    assert ledger.exposure() == Decimal("0.0001345")  # The reservation is released.
    # Reported values are kept exactly; the conservative count is separate.
    assert (row["reasoning_tokens"], row["cached_tokens"]) == (104, 0)
    assert row["tokens_counted"] == 74 + 58 + 104 and ledger.runs["run"]["tokens"] == 236
    assert "conservative" in row["tokens_counted_basis"]
    anomaly = row["usage_anomaly"]
    assert anomaly["violations"] == ["reasoning_tokens > completion_tokens"]
    assert anomaly["reported"] == {
        "prompt_tokens": 74,
        "completion_tokens": 58,
        "reasoning_tokens": 104,
        "cached_tokens": 0,
        "cost": 0.0001345,
    }
    assert anomaly["generation_id"] == "gen-test-r02-anomaly" and anomaly["cost_verified"]
    includes, excludes = (
        anomaly["interpretations"]["completion_includes_reasoning"],
        anomaly["interpretations"]["completion_excludes_reasoning"],
    )
    assert includes == {
        "output_tokens": 58,
        "visible_output_tokens": -46,
        "feasible": False,
        "implied_cost_usd": "0.0001345",
    }
    assert excludes == {
        "output_tokens": 162,
        "visible_output_tokens": 58,
        "implied_cost_usd": "0.0003425",
    }
    assert row["cost_check"]["verified"] and Decimal(row["cost_check"]["difference_usd"]) == 0


def test_r02_tokens_with_unverified_cost_hold_the_reservation_and_stop():
    ledger, ticket = ledger_with()
    with pytest.raises(AdmissionDenied, match="inconsistent_usage_details"):
        ledger.reconcile(ticket, r02_reply(cost=0.0003))
    row = ledger.tickets[ticket]
    assert row["state"] == "usage_unknown" and ledger.stopped == "inconsistent_usage_details"
    assert row["reserved"] == Decimal("0.0694792875") and row["spent"] == 0
    assert row["usage_anomaly"]["cost_verified"] is False
    assert ledger.runs["run"]["tokens"] == 0  # Nothing estimated is recorded as measured.


def test_cost_matching_only_completion_plus_reasoning_is_not_verified():
    # 74 x 0.25 + 162 x 2 per million: billed as if reasoning came on top of completion.
    ledger, ticket = ledger_with()
    reply = r02_reply(cost=0.0003425, cost_details={"upstream_inference_cost": 0.0003425})
    with pytest.raises(AdmissionDenied, match="inconsistent_usage_details"):
        ledger.reconcile(ticket, reply)
    row = ledger.tickets[ticket]
    assert row["state"] == "usage_unknown" and row["reserved"] == Decimal("0.0694792875")
    check = row["cost_check"]
    assert check["matches_completion_plus_reasoning"] is True and check["verified"] is False
    assert check["expected_usd"] == "0.0001345"
    assert check["completion_plus_reasoning_usd"] == "0.0003425"
    interpretations = row["usage_anomaly"]["interpretations"]
    assert interpretations["completion_excludes_reasoning"]["implied_cost_usd"] == "0.0003425"


@pytest.mark.parametrize(
    "offset,verified", [("0.000000001", True), ("-0.000000001", True), ("0.00000003", False)]
)
def test_cost_tolerance_is_below_one_token(offset, verified):
    # 0.00000003 is one cached GPT-5-mini input token, the cheapest token there is.
    cost = float(Decimal("0.0001345") + Decimal(offset))
    ledger, ticket = ledger_with()
    reply = r02_reply(cost=cost, cost_details={"upstream_inference_cost": cost})
    if verified:
        ledger.reconcile(ticket, reply)
        assert ledger.tickets[ticket]["state"] == "reconciled"
    else:
        with pytest.raises(AdmissionDenied, match="inconsistent_usage_details"):
            ledger.reconcile(ticket, reply)


@pytest.mark.parametrize(
    "change",
    [
        {"prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 5}},
        {"prompt_tokens_details": {"cached_tokens": 0, "audio_tokens": 3}},
        {"completion_tokens_details": {"reasoning_tokens": 104, "image_tokens": 2}},
        {"is_byok": True},
        {"server_tool_use": {"web_search_requests": 1}},
        {"cost_details": {"upstream_inference_cost": 0.0002}},
    ],
)
def test_unpriced_components_or_disagreeing_upstream_cost_are_not_verified(change):
    ledger, ticket = ledger_with()
    with pytest.raises(AdmissionDenied, match="inconsistent_usage_details"):
        ledger.reconcile(ticket, r02_reply(**change))
    assert ledger.tickets[ticket]["cost_check"]["problems"]


def test_cached_input_is_priced_at_the_cached_rate():
    # 200 uncached x 0.25 + 800 cached x 0.03 + 10 output x 2, per million.
    ledger, ticket = ledger_with()
    ledger.reconcile(ticket, usage_reply(MINI, 1000, 10, 0, 0.000094, cached=800))
    row = ledger.tickets[ticket]
    assert row["state"] == "reconciled" and row["cost_check"]["verified"]
    assert not ledger.warnings and "usage_anomaly" not in row


def test_cached_above_prompt_is_an_anomaly_that_cannot_be_verified():
    ledger, ticket = ledger_with()
    with pytest.raises(AdmissionDenied, match="inconsistent_usage_details"):
        ledger.reconcile(ticket, usage_reply(MINI, 100, 10, 0, 0.000045, cached=200))
    assert ledger.tickets[ticket]["usage_anomaly"]["violations"] == [
        "cached_tokens > prompt_tokens"
    ]


def test_cached_rates_are_the_saved_endpoint_prices():
    captures = LOCAL / "review" / "v1.2-captures"
    approved = {GPT5: "azure", MINI: "azure", GPT52: "openai"}
    for model, tag in approved.items():
        listing = read_json(captures / f"endpoints-{model.split('/')[1]}.json")
        (endpoint,) = [e for e in listing["data"]["endpoints"] if e["tag"] == tag]
        read = Decimal(endpoint["pricing"]["input_cache_read"]) * 1000000
        assert CACHED_RATES[model] == read
        assert price(model, 1000000, 0) == Decimal(endpoint["pricing"]["prompt"]) * 1000000


@pytest.mark.parametrize(
    "usage,output_bound",
    [
        ({"completion_tokens": 40000}, 32768),  # Completion alone is over the output bound.
        ({"completion_tokens": 100}, 200),  # Within it, but 100 + 104 reasoning is not.
    ],
)
def test_bounds_are_enforced_before_and_after_the_anomaly_check(usage, output_bound):
    ledger, ticket = ledger_with(MINI, 2539, output_bound)
    expected = price(MINI, 74, usage["completion_tokens"])
    reply = r02_reply(
        **usage, cost=float(expected), cost_details={"upstream_inference_cost": float(expected)}
    )
    with pytest.raises(AdmissionDenied, match="reservation_exceeded"):
        ledger.reconcile(ticket, reply)
    assert ledger.stopped == "reservation_exceeded"


def test_conservative_tokens_drive_the_token_limit():
    ledger, ticket = ledger_with(MINI, 100, 200, tokens=500)
    ledger.reconcile(ticket, r02_reply())
    assert ledger.runs["run"]["tokens"] == 236
    # 132 + 301 would fit in 500; 236 + 301 does not.
    with pytest.raises(AdmissionDenied, match="total_token_reservation"):
        ledger.admit("run", MINI, 100, 201)


def test_unknown_usage_keeps_the_request_level_token_bound():
    ledger, ticket = ledger_with(MINI, 2539, 32768, tokens=2539 + 32768 + 1000)
    with pytest.raises(AdmissionDenied):
        ledger.reconcile(ticket, {"usage": {}})
    ledger.stopped = None  # Only to show the token bound; the operator clears stops in practice.
    with pytest.raises(AdmissionDenied, match="total_token_reservation"):
        ledger.admit("run", MINI, 600, 600)


@pytest.mark.parametrize("model,prompt,completion,reasoning,cost", REAL_REPLIES)
def test_every_real_reply_on_record_reconciles_with_its_cost_verified(
    model, prompt, completion, reasoning, cost
):
    ledger, ticket = ledger_with(model, 30000, 32768)
    ledger.reconcile(ticket, usage_reply(model, prompt, completion, reasoning, cost))
    row = ledger.tickets[ticket]
    assert row["state"] == "reconciled" and row["cost_check"]["verified"]
    assert ("usage_anomaly" in row) == (reasoning > completion)  # Only the R02 helper reply.
    assert not ledger.warnings


def test_rate_mismatch_on_a_consistent_reply_is_a_host_only_warning():
    ledger, ticket = ledger_with()
    ledger.reconcile(ticket, usage_reply(MINI, 74, 58, 10, 0.0002))
    assert ledger.tickets[ticket]["state"] == "reconciled" and ledger.stopped is None
    (warning,) = ledger.warnings
    assert warning["kind"] == "cost_check_mismatch" and warning["host_only"] is True


def test_run_stop_is_saved_to_the_campaign_ledger(tmp_path):
    ledger = live.PersistentLedger(tmp_path / "ledger.json", Limits(), {})
    ledger.start("run")
    ledger.stop_run("run", "inconsistent_usage_details")
    assert read_json(tmp_path / "ledger.json")["runs"]["run"]["stop"] == (
        "inconsistent_usage_details"
    )


@pytest.mark.parametrize(
    "reason,family",
    [
        ("inconsistent_usage_details", "cost_untrusted"),
        ("request_limit", "budget_or_resource"),
        ("wall_clock", "deadline"),
        ("provider_identity_mismatch", "identity"),
        ("auth_rejected", "provider_refusal"),
        ("ValueError", "infrastructure"),
    ],
)
def test_stop_classes(reason, family):
    assert stop_class(reason) == family


# Request limit (decision 1) and back-pressure


def test_request_limit_is_1200_for_rlm_runs_and_64_for_plain_runs():
    limits = live.campaign_limits(config())
    assert limits.requests == 1200
    ledger = Ledger(limits)
    ledger.start("rlm", requests=config()["proposed_limits"]["requests"]["rlm"])
    ledger.start("plain", requests=config()["proposed_limits"]["requests"]["plain"])
    for _ in range(65):  # Request 65 was refused under v1.2.
        ticket = ledger.admit("rlm", MINI, 100, 100)
        ledger.reconcile(ticket, usage_reply(MINI, 10, 10, 0, float(price(MINI, 10, 10))))
    assert ledger.runs["rlm"]["request_limit"] == 1200
    assert ledger.runs["plain"]["request_limit"] == 64
    small = Ledger(Limits(requests=1200))
    small.start("rlm", requests=2)
    small.admit("rlm", MINI, 10, 10)
    small.admit("rlm", MINI, 10, 10)
    with pytest.raises(AdmissionDenied, match="request_limit"):
        small.admit("rlm", MINI, 10, 10)  # Still a hard stop once reached.


@pytest.mark.parametrize("domain", ["math", "cs"])
def test_plain_math_and_cs_runs_keep_their_limits(domain):
    from experiments.focused_benchmark.data import load_task
    from experiments.focused_benchmark.live import run_order

    task_id = next(r["task_id"] for r in run_order() if r["domain"] == domain)
    ledger = Ledger(live.campaign_limits(config()))
    run_plain(load_task(domain, task_id), ScriptedProvider(["answer"]), ledger=ledger)
    (run,) = ledger.runs.values()
    assert run["request_limit"] == 64
    assert run["ceiling_usd"] == config()["proposed_limits"]["plain_run_usd"][domain]


def test_back_pressure_waits_while_in_flight_and_stops_only_when_nothing_could_fit():
    one = price(MINI, 2539, 32768) * Decimal("1.05")
    ledger = Ledger(Limits(run_usd=str(one * 2 + Decimal("0.001"))))
    ledger.start("run")
    first = ledger.admit("run", MINI, 2539, 32768)
    ledger.admit("run", MINI, 2539, 32768)
    with pytest.raises(AdmissionDeferred, match="run_budget"):
        ledger.admit("run", MINI, 2539, 32768)
    assert ledger.runs["run"]["stop"] is None and len(ledger.tickets) == 2
    ledger.reconcile(first, r02_reply())
    ledger.admit("run", MINI, 2539, 32768)  # Admitted once one in-flight request settled.
    with pytest.raises(AdmissionDenied, match="run_budget"):
        ledger.admit("run", GPT52, 2539, 32768)  # Would not fit even with nothing in flight.


def test_gpt_5_2_helper_back_pressure_under_the_4_50_cap():
    each = price(GPT52, 2539, 32768) * Decimal("1.05")
    assert each == Decimal("0.4863550125")
    ledger = Ledger(Limits(run_usd="4.50"))
    ledger.start("run")
    for _ in range(9):  # Eight in flight hold $3.89; a ninth still fits ($4.38).
        ledger.admit("run", GPT52, 2539, 32768)
    with pytest.raises(AdmissionDeferred, match="run_budget"):
        ledger.admit("run", GPT52, 2539, 32768)  # A tenth waits.
    # After $1.00 of reconciled spending, only 7 fit alongside it.
    ledger = Ledger(Limits(run_usd="4.50"))
    ledger.start("run")
    for _ in range(2):
        root = ledger.admit("run", GPT52, 30000, 32768)
        ledger.reconcile(root, usage_reply(GPT52, 30000, 10, 0, 0.5))
    assert ledger.exposure("run") == Decimal("1.0")
    for _ in range(7):
        ledger.admit("run", GPT52, 2539, 32768)
    with pytest.raises(AdmissionDeferred, match="run_budget"):
        ledger.admit("run", GPT52, 2539, 32768)
    assert ledger.runs["run"]["stop"] is None


def test_token_reservation_back_pressure():
    ledger = Ledger(Limits(tokens=3 * (2539 + 32768) + 1000))  # Room for what the first uses.
    ledger.start("run")
    first = ledger.admit("run", MINI, 2539, 32768)
    ledger.admit("run", MINI, 2539, 32768)
    ledger.admit("run", MINI, 2539, 32768)
    with pytest.raises(AdmissionDeferred, match="total_token_reservation"):
        ledger.admit("run", MINI, 2539, 32768)
    ledger.reconcile(first, r02_reply())
    ledger.admit("run", MINI, 2539, 32768)


# Bounded concurrent dispatch, with a scripted worker in place of the sandbox


class Echo(ScriptedProvider):
    """Answers each prompt with 'a:<prompt>'; tracks how many calls run at once."""

    def __init__(self, *, delay=0.05, replies=None, on_call=None):
        super().__init__([])
        self.lock = Lock()
        self.active = self.peak = 0
        self.delay, self.replies, self.on_call = delay, replies or {}, on_call

    def __call__(self, body):
        prompt = body["messages"][-1]["content"]
        with self.lock:
            self.calls.append(body)
            self.active += 1
            self.peak = max(self.peak, self.active)
            calls = len(self.calls)
        try:
            if self.on_call:
                self.on_call(calls)
            time.sleep(self.delay(prompt) if callable(self.delay) else self.delay)
            if prompt in self.replies:
                return json.loads(json.dumps(self.replies[prompt]))
            cost = str(price(body["model"], 100, 100))
            return {
                "id": "fake-" + prompt,
                "model": body["model"],
                "choices": [{"finish_reason": "stop", "message": {"content": "a:" + prompt}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 100, "cost": cost},
            }
        finally:
            with self.lock:
                self.active -= 1


def scripted_worker(monkeypatch, tmp_path, prompts, model=MINI, *, exit_early=False):
    """A stand-in for the sandboxed worker: posts every prompt at once, then waits for replies."""
    work = tmp_path / "work"
    (work / "inbox").mkdir(parents=True)
    (work / "outbox").mkdir()
    stage = {"work": str(work)}
    for name in ("build_stage", "prepare_work"):
        monkeypatch.setattr(isolation, name, lambda *a, **k: stage)
    monkeypatch.setattr(isolation, "verify_stage", lambda s: None)
    monkeypatch.setattr(isolation, "close_stage", lambda s: None)

    def launch(stage, request, *, timeout, poll):
        for slot, prompt in enumerate(prompts):
            identifier = f"{slot:032x}"
            write_json(
                work / "inbox" / (identifier + ".json"),
                {
                    "request_id": identifier,
                    "model": model,
                    "prompt": prompt,
                    "sampling_args": {
                        "max_tokens": CAP,
                        "reasoning_effort": "medium",
                        "seed": 20261210,
                    },
                    "node": "n",
                    "action": "a",
                    "slot": slot,
                },
            )
        started = time.monotonic()
        while len(list((work / "outbox").glob("*.json"))) < len(prompts):
            poll()
            if exit_early and len(list((work / "outbox").glob("*.json"))) >= 2:
                break
            assert time.monotonic() - started < 60
            time.sleep(0.005)
        return {"exit_code": 0, "elapsed_seconds": 0.0, "response": None}

    monkeypatch.setattr(isolation, "launch", launch)
    return work


def outbox(work):
    return {
        p.stem: read_json(p)["choices"][0]["message"]["content"]
        for p in (work / "outbox").glob("*.json")
    }


def host_events(run_id):
    path = LOCAL / "runs" / run_id / "host.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def isolated(provider, ledger=None, *, concurrency=8, domain="pairs"):
    run_id = "offline-dispatch-" + uuid.uuid4().hex
    cfg = {**config(), "provider_concurrency": concurrency}
    request = {
        "run_id": run_id,
        "domain": domain,
        "context": "public fixture",
        "query": "fixture",
        "config": cfg,
    }
    return run_id, lambda: run_isolated(request, provider, ledger=ledger, timeout=60)


def test_dispatch_is_bounded_by_k_and_maps_every_reply_to_its_request(monkeypatch, tmp_path):
    prompts = [f"q{i}" for i in range(20)]
    work = scripted_worker(monkeypatch, tmp_path, prompts)
    provider = Echo(delay=lambda p: 0.05 + 0.02 * (int(p[1:]) % 5))  # Completion order varies.
    run_id, go = isolated(provider)
    result = go()
    assert provider.peak == 8 and len(provider.calls) == 20
    assert outbox(work) == {f"{i:032x}": f"a:q{i}" for i in range(20)}  # No mix-ups.
    events = host_events(run_id)
    dispatched = [e["request_id"] for e in events if e["kind"] == "dispatch"]
    assert sorted(dispatched) == [f"{i:032x}" for i in range(20)]  # Each sent exactly once.
    assert max(e["in_flight"] for e in events if e["kind"] == "dispatch") == 8
    tickets = result["ledger"]["tickets"]
    assert len(tickets) == 20 and {t["state"] for t in tickets.values()} == {"reconciled"}
    assert Decimal(result["ledger"]["exposure_usd"]) == price(MINI, 100, 100) * 20


def test_k_1_reproduces_sequential_dispatch(monkeypatch, tmp_path):
    scripted_worker(monkeypatch, tmp_path, ["q0", "q1", "q2"])
    provider = Echo(delay=0.01)
    run_id, go = isolated(provider, concurrency=1)
    go()
    kinds = [e["kind"] for e in host_events(run_id)]
    assert kinds == ["dispatch", "provider_response", "delivered"] * 3
    assert provider.peak == 1


def test_dispatch_waits_for_budget_instead_of_stopping(monkeypatch, tmp_path):
    work = scripted_worker(monkeypatch, tmp_path, [f"q{i}" for i in range(10)])
    one = price(MINI, 2539, CAP) * Decimal("1.05")
    provider = Echo(delay=0.03)
    ledger = Ledger(Limits(run_usd=str(one * 3), requests=1200))
    run_id, go = isolated(provider, ledger)
    go()
    assert len(outbox(work)) == 10 and ledger.runs[run_id]["stop"] is None
    assert provider.peak <= 3  # Only three reservations fit at once.
    assert any(e["kind"] == "admission_deferred" for e in host_events(run_id))


@pytest.mark.parametrize("domain", ["math", "cs"])
def test_gpt_5_2_dispatch_under_the_4_50_cap(monkeypatch, tmp_path, domain):
    work = scripted_worker(monkeypatch, tmp_path, [f"q{i}" for i in range(12)], model=GPT52)
    provider = Echo(delay=0.05)
    ledger = Ledger(live.campaign_limits(config()))
    run_id, go = isolated(provider, ledger, domain=domain)
    go()
    # v1.7: at the 65,536 cap each GPT-5.2 reservation is about $0.97, so four fit under $4.50
    # (eight at 32,768). The rest wait their turn; nothing stops and every reply is delivered.
    bound = max(row["input_bound"] for row in ledger.tickets.values())
    assert int(Decimal("4.50") / (price(GPT52, bound, CAP) * Decimal("1.05"))) == 4
    assert len(outbox(work)) == 12 and provider.peak == 4
    run = ledger.runs[run_id]
    assert run["request_limit"] == 1200 and run["ceiling_usd"] == "4.50"


def test_true_budget_exhaustion_stops_with_nothing_in_flight(monkeypatch, tmp_path):
    scripted_worker(monkeypatch, tmp_path, ["q0", "q1"])
    provider = Echo()
    ledger = Ledger(Limits(run_usd="0.01", requests=1200))
    run_id, go = isolated(provider, ledger)
    with pytest.raises(AdmissionDenied, match="run_budget"):
        go()
    assert not provider.calls
    failure = read_json(LOCAL / "runs" / run_id / "failure.json")
    assert (failure["status"], failure["stop_class"]) == ("resource_censored", "budget_or_resource")


def test_a_hard_stop_drains_in_flight_requests_and_delivers_nothing_more(monkeypatch, tmp_path):
    prompts = [f"q{i}" for i in range(20)]
    work = scripted_worker(monkeypatch, tmp_path, prompts)
    # q3 returns at once with an unverifiable anomaly; the others are still in flight.
    provider = Echo(delay=lambda p: 0 if p == "q3" else 0.3, replies={"q3": r02_reply(cost=0.0003)})
    run_id, go = isolated(provider)
    with pytest.raises(AdmissionDenied, match="inconsistent_usage_details"):
        go()
    events = host_events(run_id)
    replies = [e for e in events if e["kind"] == "provider_response"]
    (stop,) = [e for e in replies if e["response"]["usage"]["cost"] == 0.0003]
    assert not [e for e in events if e["seq"] > stop["seq"] and e["kind"] == "dispatch"]
    assert not [e for e in events if e["seq"] > stop["seq"] and e["kind"] == "delivered"]
    drained = [e for e in events if e["kind"] == "drained"]
    assert len(drained) == 7 and {e["state"] for e in drained} == {"reconciled"}
    failure = read_json(LOCAL / "runs" / run_id / "failure.json")
    assert failure["stop_class"] == "cost_untrusted" and len(failure["drained"]) == 7
    tickets = failure["ledger"]["tickets"]
    assert {t["state"] for t in tickets.values()} <= {"reconciled", "usage_unknown"}
    assert len(tickets) == len(provider.calls) == 8  # No duplicate or extra request.
    assert failure["ledger"]["runs"][run_id]["stop"] == "inconsistent_usage_details"
    assert "q3" not in {v[2:] for v in outbox(work).values()}  # Never delivered.


def test_the_deadline_drains_in_flight_requests(monkeypatch, tmp_path):
    work = scripted_worker(monkeypatch, tmp_path, [f"q{i}" for i in range(20)])
    now = [0.0]

    def jump(calls):
        if calls == 10:
            now[0] = 10000.0  # Past every deadline.

    provider = Echo(delay=0.05, on_call=jump)
    ledger = Ledger(Limits(requests=1200), clock=lambda: now[0])
    run_id, go = isolated(provider, ledger)
    with pytest.raises((AdmissionDenied, ResourceStopped), match="wall_clock"):
        go()
    failure = read_json(LOCAL / "runs" / run_id / "failure.json")
    assert failure["reason"] == "wall_clock" and failure["stop_class"] == "deadline"
    tickets = failure["ledger"]["tickets"]
    assert {t["state"] for t in tickets.values()} <= {"reconciled", "usage_unknown"}
    assert len(outbox(work)) < 20
    # Requests already sent are settled; one refused at the deadline before sending stays unknown.
    assert len(provider.calls) <= len(tickets) <= 20
    dispatched = [e["request_id"] for e in host_events(run_id) if e["kind"] == "dispatch"]
    assert len(dispatched) == len(set(dispatched)) == len(tickets)


def test_a_worker_that_exits_early_gets_nothing_more(monkeypatch, tmp_path):
    work = scripted_worker(monkeypatch, tmp_path, [f"q{i}" for i in range(12)], exit_early=True)
    provider = Echo(delay=lambda p: 0 if p in ("q0", "q1") else 0.2)
    run_id, go = isolated(provider)
    result = go()
    drained = [e for e in host_events(run_id) if e["kind"] == "drained"]
    assert drained and {e["state"] for e in drained} == {"reconciled"}
    assert len(outbox(work)) == 2
    assert {t["state"] for t in result["ledger"]["tickets"].values()} == {"reconciled"}


def test_poll_never_blocks_on_a_provider_call(tmp_path):
    release = Event()

    class Held(Echo):
        def __call__(self, body):
            assert release.wait(10)
            return super().__call__(body)

    work = tmp_path / "work"
    (work / "inbox").mkdir(parents=True)
    (work / "outbox").mkdir()
    ledger = Ledger(Limits(requests=1200))
    ledger.start("run")
    request = {"run_id": "run", "config": {**config(), "provider_concurrency": 8}}
    host = HostDispatch(
        request,
        Held(delay=0),
        ledger,
        work=work,
        out=tmp_path,
        emit=lambda *a, **k: None,
        enc=encoding(),
    )
    write_json(
        work / "inbox" / ("0" * 32 + ".json"),
        {
            "request_id": "0" * 32,
            "model": MINI,
            "prompt": "q0",
            "sampling_args": {"max_tokens": CAP, "reasoning_effort": "medium", "seed": 20261210},
            "node": "n",
            "action": "a",
            "slot": 0,
        },
    )
    try:
        started = time.monotonic()
        host.poll()
        host.poll()
        assert time.monotonic() - started < 1 and len(host.flight) == 1  # Memory checks go on.
        release.set()
        while not (work / "outbox" / ("0" * 32 + ".json")).exists():
            host.poll()
            time.sleep(0.005)
    finally:
        release.set()
        host.drain()
        host.pool.shutdown()
    assert ledger.tickets["request-00001"]["state"] == "reconciled"


def mailbox_with_host(tmp_path, monkeypatch, held, deadline=None):
    """A worker Mailbox and a host thread answering its one request; reads fail `held` times."""
    import pathlib
    import threading

    from experiments.focused_benchmark.observation import Observer
    from experiments.focused_benchmark.runtime import Mailbox

    (tmp_path / "inbox").mkdir()
    (tmp_path / "outbox").mkdir()
    original = pathlib.Path.read_text
    failures = []

    def read_text(self, *args, **kwargs):
        if self.parent.name == "outbox" and len(failures) < held:
            failures.append(self.name)
            raise PermissionError(13, "Permission denied", str(self))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "read_text", read_text)

    def host():
        while not list((tmp_path / "inbox").glob("*.json")):
            time.sleep(0.005)
        (request,) = (tmp_path / "inbox").glob("*.json")
        write_json(tmp_path / "outbox" / request.name, {"reply": "a:q0"})

    thread = threading.Thread(target=host)
    thread.start()
    observer = Observer()
    return Mailbox(tmp_path, observer, deadline), observer, thread


def test_mailbox_rereads_a_briefly_held_reply_and_records_it(tmp_path, monkeypatch):
    mailbox, observer, thread = mailbox_with_host(tmp_path, monkeypatch, held=2)
    assert mailbox({"prompt": "q0"}) == {"reply": "a:q0"}
    thread.join()
    (event,) = [e for e in observer.events if e["kind"] == "mailbox_read_retried"]
    assert event["retries"] == 2
    assert len(list((tmp_path / "inbox").glob("*.json"))) == 1  # Nothing was resent.


def test_mailbox_fails_loudly_when_a_reply_stays_unreadable(tmp_path, monkeypatch):
    mailbox, observer, thread = mailbox_with_host(tmp_path, monkeypatch, held=10)
    monkeypatch.setattr(type(mailbox), "READ_RETRIES", 3)
    with pytest.raises(PermissionError):
        mailbox({"prompt": "q0"})
    thread.join()
    assert not [e for e in observer.events if e["kind"] == "mailbox_read_retried"]
    (failed,) = [e for e in observer.events if e["kind"] == "mailbox_read_failed"]
    assert (failed["retries"], failed["ended"]) == (3, "retries")  # Recorded, then loud.
    assert len(list((tmp_path / "inbox").glob("*.json"))) == 1  # Nothing was resent.


def test_mailbox_rereads_stop_at_the_run_deadline(tmp_path, monkeypatch):
    # A reply that stays unreadable must not keep the worker past the run deadline, although
    # the re-read allowance (10 s) is far longer.
    deadline = time.monotonic() + 0.3
    mailbox, observer, thread = mailbox_with_host(tmp_path, monkeypatch, 10**6, deadline)
    started = time.monotonic()
    with pytest.raises(PermissionError):
        mailbox({"prompt": "q0"})
    thread.join()
    assert time.monotonic() - started < 2  # Ended by the deadline, not the 10 s allowance.
    assert time.monotonic() >= deadline  # Re-read until then, not given up at once.
    (failed,) = [e for e in observer.events if e["kind"] == "mailbox_read_failed"]
    assert failed["ended"] == "deadline" and 0 < failed["retries"] < type(mailbox).READ_RETRIES
    assert len(list((tmp_path / "inbox").glob("*.json"))) == 1  # Nothing was resent.


def test_mailbox_does_not_reread_once_the_deadline_has_passed(tmp_path, monkeypatch):
    mailbox, observer, thread = mailbox_with_host(
        tmp_path, monkeypatch, 10**6, deadline=time.monotonic() - 1
    )
    with pytest.raises(PermissionError):
        mailbox({"prompt": "q0"})
    thread.join()
    (failed,) = [e for e in observer.events if e["kind"] == "mailbox_read_failed"]
    assert (failed["retries"], failed["ended"]) == (0, "deadline")


def test_mailbox_read_succeeds_before_the_deadline(tmp_path, monkeypatch):
    mailbox, observer, thread = mailbox_with_host(
        tmp_path, monkeypatch, 2, deadline=time.monotonic() + 30
    )
    assert mailbox({"prompt": "q0"}) == {"reply": "a:q0"}
    thread.join()
    (event,) = [e for e in observer.events if e["kind"] == "mailbox_read_retried"]
    assert event["retries"] == 2


def test_the_host_sends_the_worker_the_time_left_to_the_deadline(monkeypatch, tmp_path):
    launched = []
    scripted_worker(monkeypatch, tmp_path, ["q0"])
    original = isolation.launch

    def spy(stage, request, **kwargs):
        launched.append((request, kwargs["timeout"]))
        return original(stage, request, **kwargs)

    monkeypatch.setattr(isolation, "launch", spy)
    _, go = isolated(Echo(delay=0))
    go()
    ((request, timeout),) = launched
    assert request["operation"] == "runtime" and 0 < request["deadline_seconds"] <= timeout


def test_the_worker_builds_its_mailbox_from_the_deadline(tmp_path, monkeypatch):
    # runtime.run takes the time left from the request and anchors it to its own clock.
    from experiments.focused_benchmark import runtime

    made = []

    class Stop(Exception):
        pass

    def fake_mailbox(work, observer, deadline=None):
        made.append(deadline)
        raise Stop

    monkeypatch.setattr(runtime, "Mailbox", fake_mailbox)
    before = time.monotonic()
    for left in (None, 120.0):
        request = {"run_id": "r", "config": config(), "domain": "pairs", "instrumented": False}
        if left is not None:
            request["deadline_seconds"] = left
        work = tmp_path / str(left)
        work.mkdir()
        with pytest.raises(Stop):
            runtime.run(request, work)
    assert made[0] is None
    assert before + 120 <= made[1] <= time.monotonic() + 120


def test_the_r02_reconcile_command_parses_as_written(monkeypatch):
    """The operator command for R02's ticket in the v1.3 report; nothing is reconciled here."""
    called = {}

    def fake(ticket, actual, note):
        called.update(ticket=ticket, actual=actual, note=note)
        return {}

    monkeypatch.setattr(live, "operator_reconcile", fake)
    arguments = ["reconcile", "request-00009", "--actual-usd", "0.0001345", "--note", "x"]
    assert live.main(arguments) == 0
    assert called == {"ticket": "request-00009", "actual": "0.0001345", "note": "x"}
