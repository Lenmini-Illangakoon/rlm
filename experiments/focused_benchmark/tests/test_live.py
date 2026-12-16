"""Offline checks of the live entry point. Completions, keys and balances are synthetic."""

import hashlib
import json
import threading
import time
from decimal import Decimal
from pathlib import Path

import pytest

from experiments.focused_benchmark import evidence, live, provider_transport, runner
from experiments.focused_benchmark.accounting import AdmissionDenied
from experiments.focused_benchmark.common import LOCAL, config, read_json, sha, write_json
from experiments.focused_benchmark.data import load_task
from experiments.focused_benchmark.provider_transport import OpenRouterHTTP
from experiments.focused_benchmark.runner import ScriptedProvider
from rlm.core.types import (
    CodeBlock,
    ModelUsageSummary,
    REPLResult,
    RLMChatCompletion,
    RLMIteration,
    RLMMetadata,
    UsageSummary,
)
from rlm.logger import RLMLogger

CAP = config()["proposed_limits"]["output_tokens"]  # v1.7: the one RLM output cap, 65,536.

KEY = "synthetic-live-key-0123456789abcdef"
TAG = "focused-benchmark-pilot-v1.7"
PREFIX = "offline-live-check"
RLM_PROGRAM = [
    "```repl\nprint(len(context))\n```",
    "```repl\nanswer['content']='(1, 2)'\nanswer['ready']=True\n```",
]
HELPER_PROGRAM = [
    "```repl\nx=llm_query('plain')\nprint(x)\n```",
    "helper result",
    "```repl\nanswer['content']='(1, 2)'\nanswer['ready']=True\n```",
]


REJECTED = {"error": {"message": "User not found.", "code": 401}, "http_status": 401}
# Run 1 attempt 2's reply (11 December 2026, 14:32 UTC), as saved; the request region is omitted.
NO_ALLOWED_PROVIDERS = {
    "error": {
        "message": "No allowed providers are available for the selected model. Providers serving "
        "openai/gpt-5-2025-08-07: azure, but your request's provider.only preference permits "
        "only: openai.",
        "code": 404,
        "metadata": {
            "available_providers": ["azure"],
            "requested_providers": ["openai"],
            "routing_funnel": [
                {"step": "Initial Endpoints", "endpoint_count": 2},
                {"step": "Filter by Regional Surcharge", "endpoint_count": 1},
            ],
            "failed_routing_step": "Filter by Allowed Providers",
        },
    },
    "openrouter_metadata": {
        "requested": "openai/gpt-5",
        "strategy": "direct",
        "summary": "available=2",
        "attempt": 0,
        "is_byok": False,
        "endpoints": {
            "total": 2,
            "available": [
                {"provider": "Azure", "model": "openai/gpt-5-2025-08-07", "selected": False},
                {"provider": "Azure", "model": "openai/gpt-5-2025-08-07", "selected": False},
            ],
        },
    },
    "http_status": 404,
}
PROMPT_FILTERED = {
    "error": {
        "message": "The response was filtered due to the prompt triggering content management "
        "policy.",
        "code": 400,
        "metadata": {"raw": {"error": {"code": "content_filter", "status": 400}}},
    },
    "http_status": 400,
}


def failed(status):
    return {"error": {"message": f"Synthetic HTTP {status}", "code": status}, "http_status": status}


AZURE_PARAMETERS = ("max_completion_tokens", "seed", "reasoning_effort", "tools")
OPENAI_PARAMETERS = ("max_tokens", "seed", "reasoning_effort", "tools")


def listed(name, tag, prompt, completion, **fields):
    endpoint = {
        "name": name,
        "tag": tag,
        "service_tier": None,
        "pricing": {"prompt": prompt, "completion": completion},
        "supported_parameters": list(AZURE_PARAMETERS),
        "max_completion_tokens": 128000,
        "max_prompt_tokens": 272000,
        "status": 0,
    }
    return {**endpoint, **fields}


# The 11 December 2026 listings (15:08 UTC captures), trimmed to the fields the check reads.
ENDPOINTS = {
    "openai/gpt-5": [
        listed("Azure | openai/gpt-5-2025-08-07", "azure", "0.00000125", "0.00001"),
    ],
    "openai/gpt-5-mini": [
        listed(
            "Azure | openai/gpt-5-mini-2025-08-07",
            "azure",
            "0.00000025",
            "0.000002",
            max_completion_tokens=360000,
            max_prompt_tokens=None,
        ),
    ],
    "openai/gpt-5.2": [
        listed(
            "OpenAI | openai/gpt-5.2-20251211",
            "openai/flex",
            "0.000000875",
            "0.000007",
            service_tier="flex",
            supported_parameters=list(OPENAI_PARAMETERS),
        ),
        listed("Azure | openai/gpt-5.2-20251211", "azure", "0.00000175", "0.000014"),
        listed(
            "OpenAI | openai/gpt-5.2-20251211",
            "openai",
            "0.00000175",
            "0.000014",
            supported_parameters=list(OPENAI_PARAMETERS),
        ),
        listed(
            "OpenAI | openai/gpt-5.2-20251211",
            "openai/fast",
            "0.0000035",
            "0.000028",
            service_tier="priority",
            supported_parameters=list(OPENAI_PARAMETERS),
        ),
    ],
}
DISPLAY = {"azure": "Azure", "openai": "OpenAI"}


def identified(
    reply, body, *, provider=None, snapshot=None, tier="default", finish=None, bare=False
):
    """A scripted reply with the identity fields OpenRouter returns with metadata enabled."""
    provider = provider or DISPLAY[body["provider"]["only"][0]]
    reply = {
        **reply,
        "provider": provider,
        "service_tier": tier,
        "openrouter_metadata": {
            "requested": body["model"],
            "endpoints": {
                "available": [
                    {
                        "provider": provider,
                        "model": snapshot or config()["served_snapshots"][body["model"]],
                        "selected": True,
                    }
                ]
            },
        },
    }
    if bare:  # No routing metadata at all.
        del reply["openrouter_metadata"]
    if finish is not None:
        reply["choices"][0]["finish_reason"] = finish
    return reply


class ScriptedLive(OpenRouterHTTP):
    """The real gate and key-supplier path with scripted completions; never opens a socket."""

    def __init__(
        self,
        key_supplier,
        texts,
        *,
        key_status=200,
        reply=None,
        replies=(),
        served=None,
        endpoints=None,
    ):
        super().__init__(key_supplier)
        self.scripted = ScriptedProvider(texts)
        self.key_status = key_status
        self.reply = reply  # A fixed provider reply, such as an authentication rejection.
        self.replies = list(replies)  # Per dispatch: a fixed reply, or None for a scripted one.
        self.served = served or {}  # Identity overrides per model, such as another provider.
        self.endpoints = ENDPOINTS if endpoints is None else endpoints
        self.key_checks = 0
        self.dispatches = 0
        self.listings = []

    def check_key(self):
        self.authorize()
        assert self.key_supplier() == KEY
        self.key_checks += 1
        return self.key_status

    def model_endpoints(self, model):
        self.authorize()
        self.listings.append(model)
        return json.dumps({"data": {"id": model, "endpoints": self.endpoints[model]}}).encode()

    def __call__(self, body, *, deadline=None, clock=None, trace=None):
        assert deadline is not None and clock is not None  # Every request has the run deadline.
        self.authorize()
        assert self.key_supplier() == KEY
        self.dispatches += 1
        fixed = self.replies.pop(0) if self.replies else self.reply
        if fixed is not None:
            return dict(fixed)
        return identified(self.scripted(body), body, **self.served.get(body["model"], {}))


def clean(tag):
    return {"head": "a" * 40, "tag_commit": "a" * 40, "dirty": False}


def forbidden():
    raise AssertionError("This prompt must not be reached")


@pytest.fixture
def live_dir(tmp_path):
    prior = tmp_path / "connectivity-20261210" / "ledger.json"
    ticket = {
        "run_id": "connectivity-gpt-5",
        "model": "openai/gpt-5",
        "input_bound": 4096,
        "output_bound": 1024,
        "reserved": "0.0161280",
        "spent": "0",
        "state": "usage_unknown",
    }
    write_json(prior, {"runs": {}, "tickets": {"request-00001": ticket}, "stop": "x"})
    directory = tmp_path / "live"
    live.init_ledger(directory, prior)
    return directory


@pytest.fixture
def scores(monkeypatch):
    """Fast stand-in for the sandboxed evaluator, recording what it was given."""
    seen = []

    def evaluate(domain, task_id, output):
        seen.append(output)
        return {"status": "scored", "score": 0, "raw_return": output}

    monkeypatch.setattr(live, "evaluate", evaluate)
    return seen


def run(
    live_dir,
    position,
    *,
    texts=("(1, 2)",),
    transports=None,
    key_status=200,
    reply=None,
    replies=(),
    served=None,
    endpoints=None,
    **overrides,
):
    entry = live.run_order()[position - 1]
    made = [] if transports is None else transports

    def factory(supplier):
        made.append(
            ScriptedLive(
                supplier,
                list(texts),
                key_status=key_status,
                reply=reply,
                replies=replies,
                served=served,
                endpoints=endpoints,
            )
        )
        return made[-1]

    options = {
        "read_key": lambda: KEY,
        "read_balance": lambda: "10",
        "transport_factory": factory,
        "identity": clean,
        "live_dir": live_dir,
        "pack_root": live_dir.parent / "evidence",
        "prefix": PREFIX,
        **overrides,
    }
    return live.run_one(entry["domain"], entry["task_id"], entry["condition"], **options)


PACK_FILES = {
    "console.txt",
    "query.txt",
    "context.txt",
    "output.txt",
    "trace.jsonl",
    "trace.pretty.json",
    "result.json",
    "evaluation.json",
    "summary.md",
    "SHA256SUMS.txt",
}
OWNER_HEADINGS = [
    "## Root strategy",
    "## Key decisions and observations",
    "## Faults",
    "### Confirmed",
    "### Suspected",
    "### Indeterminate",
    "## Result",
    "## Interpretation",
    "## Conclusion",
    "## Open questions",
]


def check_pack(outcome, name, *, visualizer=False):
    """Checks every pack must pass; returns the pack folder and its result.json."""
    pack = Path(outcome["evidence_pack"])
    expected = PACK_FILES | ({"rlm_visualizer.jsonl"} if visualizer else set())
    assert pack.name == name and {p.name for p in pack.iterdir()} == expected
    sums = dict(
        reversed(line.split("  ", 1))
        for line in (pack / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
    )
    assert sums == {
        p.name: sha(p.read_bytes()) for p in pack.iterdir() if p.name != "SHA256SUMS.txt"
    }
    task = load_task(outcome["domain"], outcome["task_id"])
    assert (pack / "query.txt").read_bytes() == task["query"].encode()
    assert (pack / "context.txt").read_bytes() == task["context"].encode()
    assert "|| Label:" not in (pack / "context.txt").read_text(encoding="utf-8")
    summary = (pack / "summary.md").read_text(encoding="utf-8")
    assert f"| Run ID | `{outcome['run_id']}` |" in summary
    owner = summary[summary.index("## Root strategy") :].splitlines()
    assert [line for line in owner if line] == OWNER_HEADINGS  # Headed and left empty.
    console = (pack / "console.txt").read_text(encoding="utf-8")
    assert name in console and "hidden" in console and KEY not in console
    result = read_json(pack / "result.json")
    assert result["run_id"] == outcome["run_id"] and result["status"] == outcome["status"]
    assert result["leak_found"] == outcome["leak_scan"]["leak_found"]
    assert result["visualizer_file"] == ("rlm_visualizer.jsonl" if visualizer else None)
    return pack, result


PARSER = Path(__file__).resolve().parents[3] / "visualizer" / "src" / "lib" / "parse-logs.ts"


def parse_jsonl(content):
    """Mirror of parseJSONL and computeMetadata in the official visualizer's parse-logs.ts."""
    config_keys = (
        "root_model",
        "max_depth",
        "max_iterations",
        "backend",
        "backend_kwargs",
        "environment_type",
        "environment_kwargs",
        "other_backends",
    )
    parsed = {"iterations": [], "config": dict.fromkeys(config_keys), "final_answer": None}
    for line in content.strip().split("\n"):
        if not line.strip():
            continue
        entry = json.loads(line)  # The visualizer skips lines that fail; here they fail the test.
        if entry.get("type") == "metadata":
            parsed["config"] = {key: entry.get(key) for key in config_keys}
            continue
        parsed["iterations"].append(entry)
        assert isinstance(entry["iteration"], int) and isinstance(entry["timestamp"], str)
        assert all(set(m) >= {"role", "content"} for m in entry["prompt"])
        assert isinstance(entry["response"], str)
        for block in entry["code_blocks"]:
            assert isinstance(block["code"], str)
            result = block["result"]
            assert {"stdout", "stderr", "locals", "execution_time", "rlm_calls"} <= set(result)
        if entry["final_answer"]:
            answer = entry["final_answer"]
            parsed["final_answer"] = answer[1] if isinstance(answer, list) else answer
    return parsed


def fake_attempt(live_dir, position):
    live.create_exclusive(
        live_dir / "locks" / f"{position:02d}-earlier-a1.json",
        {"run_id": f"{PREFIX}-earlier-{position:02d}"},
    )


def locks(live_dir):
    return sorted(p.name for p in (live_dir / "locks").glob("*.json"))


def text_of(directory):
    return "".join(p.read_text(encoding="utf-8") for p in directory.rglob("*") if p.is_file())


def test_run_order_holds_all_30_runs_in_sampled_order():
    tasks = [
        (1, "pairs", "7"),
        (1, "math", "dag_first_easy_2"),
        (1, "cs", "HM_easy_50"),
        (2, "pairs", "18"),
        (2, "math", "conditional_easy_6"),
        (2, "cs", "HM_easy_21"),
        (2, "pairs", "5"),
        (2, "math", "dag_first_easy_11"),
        (2, "cs", "HM_easy_42"),
        (3, "pairs", "9"),
        (3, "math", "dag_first_easy_10"),
        (3, "cs", "HM_easy_41"),
        (3, "pairs", "16"),
        (3, "math", "conditional_easy_18"),
        (3, "cs", "HM_easy_15"),
    ]
    expected = [
        {"stage": s, "domain": d, "task_id": t, "condition": c}
        for s, d, t in tasks
        for c in ("plain", "rlm")
    ]
    order = live.run_order()
    assert [r["position"] for r in order] == list(range(1, 31))
    assert [{k: r[k] for k in ("stage", "domain", "task_id", "condition")} for r in order] == (
        expected
    )
    assert [r for r in order if r["stage"] <= config()["approved_max_stage"]] == order[:18]


def test_closed_gates_refuse_before_any_prompt(closed_config, live_dir):
    with pytest.raises(PermissionError, match="not been approved"):
        run(live_dir, 1, read_key=forbidden, read_balance=forbidden)
    assert not (live_dir / "locks").exists() and not (live_dir / "active.lock").exists()


def test_init_ledger_carries_prior_reservation_once(tmp_path):
    ledger = live.init_ledger(tmp_path / "live")  # Reads the real prior ledger; never writes it.
    record = read_json(ledger.path)
    assert ledger.exposure() == Decimal("0.0161280")
    assert record["stop"] is None and record["limits"]["campaign_usd"] == "18"
    assert record["provenance"]["carried_from"] == "connectivity-20261210/ledger.json"
    carried = record["tickets"]["carried-request-00001"]
    assert carried["state"] == "usage_unknown" and carried["reserved"] == "0.0161280"
    with pytest.raises(FileExistsError):
        live.init_ledger(tmp_path / "live")


def test_open_reservation_after_crash_stops_campaign(live_dir):
    ledger = live.load_ledger(live_dir, config())
    ledger.start("crashed")
    ledger.admit("crashed", "openai/gpt-5", 100, 100)  # Saved before dispatch; then no reconcile.
    reloaded = live.load_ledger(live_dir, config())
    assert reloaded.stopped == "unreconciled_after_run_end"
    assert read_json(live_dir / "ledger.json")["stop"] == "unreconciled_after_run_end"
    assert reloaded.exposure() > Decimal("0.0161280")
    with pytest.raises(PermissionError, match="stopped"):
        run(live_dir, 1, read_key=forbidden)
    assert not locks(live_dir) and not (live_dir / "active.lock").exists()


@pytest.mark.parametrize(
    "position,earlier,overrides,error,match",
    [
        (7, [], {}, PermissionError, "Position 7 is context only: not run under the RLM-only"),
        (9, [], {}, PermissionError, "Position 9 is context only"),
        (19, [], {}, PermissionError, "Stage 3 is not approved"),
        (1, [], {"identity": lambda t: {**clean(t), "dirty": True}}, PermissionError, "clean"),
        (1, [], {"identity": lambda t: {**clean(t), "tag_commit": None}}, PermissionError, "clean"),
        (1, [], {"identity": lambda t: {**clean(t), "head": "b" * 40}}, PermissionError, "clean"),
        (3, [], {}, PermissionError, "Earlier runs"),
        (2, [1], {}, PermissionError, "review after run 1"),
        (1, [], {"read_balance": lambda: "1.00"}, PermissionError, "Available credits"),
        (1, [], {"read_balance": lambda: "NaN"}, PermissionError, "Invalid or stale"),
        (1, [], {"read_key": lambda: "Bearer x"}, ValueError, "Malformed"),
    ],
)
def test_preflight_refusals_take_no_lock(live_dir, position, earlier, overrides, error, match):
    for p in earlier:
        fake_attempt(live_dir, p)
    before = locks(live_dir)
    transports = []
    with pytest.raises(error, match=match):
        run(live_dir, position, transports=transports, **overrides)
    assert locks(live_dir) == before and not (live_dir / "active.lock").exists()
    assert all(t.key_supplier() == "" for t in transports)


def test_runs_outside_the_sampled_order_are_refused(live_dir):
    with pytest.raises(ValueError, match="not in the fixed sampled order"):
        live.run_one("pairs", "3", "plain", read_key=forbidden, live_dir=live_dir)


def attempted(live_dir, *positions):
    for position in positions:
        write_json(live_dir / "locks" / f"{position:02d}-a1.json", {})


def test_v1_7_stage_2_is_rlm_only_and_keeps_the_30_position_numbering():
    cfg = config()
    entry = live.locate("pairs", "18", "rlm", cfg)
    assert (entry["position"], entry["stage"], entry["condition"]) == (8, 2, "rlm")
    assert live.locate("math", "conditional_easy_6", "rlm", cfg)["position"] == 10
    assert live.locate("cs", "HM_easy_21", "rlm", cfg)["position"] == 12
    for task in ("18", "5"):
        with pytest.raises(PermissionError, match="context only: not run under the RLM-only"):
            live.locate("pairs", task, "plain", cfg)  # Positions 7 and 13.
    with pytest.raises(PermissionError, match="Position 9 is context only"):
        live.locate("math", "conditional_easy_6", "plain", cfg)
    with pytest.raises(PermissionError, match="Stage 3 is not approved"):
        live.locate("pairs", "9", "rlm", cfg)  # Position 20.


def test_r08_needs_runs_1_to_6_but_not_the_context_only_position_7(tmp_path):
    attempted(tmp_path, 1, 2, 3, 4, 5)
    with pytest.raises(PermissionError, match="Earlier runs"):
        live.require_sequence(8, tmp_path)  # Run 6 is still required.
    attempted(tmp_path, 6)
    live.require_sequence(8, tmp_path)  # Position 7 was never attempted.
    with pytest.raises(PermissionError, match="Earlier runs"):
        live.require_sequence(10, tmp_path)  # Skipping 9 never skips the RLM run 8.
    attempted(tmp_path, 8)
    live.require_sequence(10, tmp_path)
    attempted(tmp_path, 10)
    live.require_sequence(12, tmp_path)


def test_r08_cannot_be_retried_once_r10_has_started(tmp_path):
    attempted(tmp_path, 1, 2, 3, 4, 5, 6, 8)
    live.require_sequence(8, tmp_path)  # R08 may be retried while R10 has not started.
    attempted(tmp_path, 10)
    with pytest.raises(PermissionError, match="earlier runs are never repeated"):
        live.require_sequence(8, tmp_path)


def test_plain_live_path_end_to_end(live_dir):
    transports = []
    outcome = run(live_dir, 1, transports=transports)
    out = LOCAL / "runs" / outcome["run_id"]
    assert outcome["run_id"].startswith(PREFIX + "-01-pairs-7-plain-a1-")
    assert outcome["status"] == "completed" and outcome["content_missing"] is False
    assert outcome["evaluation"]["metric"] == "set_f1" and "raw_return" not in outcome["evaluation"]
    assert read_json(out / "independent-evaluation.json")["raw_return"] == "(1, 2)"
    assert outcome["leak_scan"] == {"leak_found": False}
    manifest = read_json(out / "manifest.json")
    assert manifest["mode"] == "live" and manifest["pilot_tag"] == TAG
    funding = read_json(out / "run-admission.json")["funding"]
    assert funding["source"] == "operator_verified_balance" and funding["run_cap_usd"] == "1.60"
    record = read_json(live_dir / "ledger.json")
    mine = [t for t in record["tickets"].values() if t["run_id"] == outcome["run_id"]]
    assert len(mine) == 1 and mine[0]["state"] == "reconciled" and Decimal(mine[0]["spent"]) > 0
    assert record["tickets"]["carried-request-00001"]["state"] == "usage_unknown"
    assert locks(live_dir) == ["01-pairs-7-plain-a1.json"]
    lock = read_json(live_dir / "locks" / "01-pairs-7-plain-a1.json")
    key_check = lock["key_check"]
    assert key_check["endpoint"] == "/api/v1/key" and key_check["http_status"] == 200
    (routing,) = lock["routing_check"]
    assert (routing["model"], routing["tag"], routing["output_cap"]) == (
        "openai/gpt-5",
        "azure",
        125000,
    )
    assert routing["endpoint"] == "Azure | openai/gpt-5-2025-08-07"
    assert routing["reply_sha256"] == sha(
        json.dumps(
            {"data": {"id": "openai/gpt-5", "endpoints": ENDPOINTS["openai/gpt-5"]}}
        ).encode()
    )
    assert transports[0].listings == ["openai/gpt-5"]
    assert read_json(out / "request.json")["provider"] == {
        "only": ["azure"],
        "allow_fallbacks": False,
        "require_parameters": True,
    }
    assert outcome["key_source"] == "prompt"
    assert read_json(out / "outcome.json")["key_source"] == "prompt"
    assert transports[0].key_checks == 1 and transports[0].dispatches == 1
    assert not (live_dir / "active.lock").exists()
    assert transports[0].key_supplier() == ""
    pack, result = check_pack(outcome, "R01-S1-PAIRS-7-PLAIN")
    assert (pack / "output.txt").read_text(encoding="utf-8") == "(1, 2)"
    assert read_json(pack / "evaluation.json") == read_json(out / "independent-evaluation.json")
    (diagnostics,) = result["requests"].pop("diagnostics")
    assert result["requests"] == {
        "provider_requests": 1,
        "reconciled": 1,
        "usage_unknown": 0,
        "request_limit": 64,
        "provider_concurrency": 1,
        "request_deadline": "run deadline",
        "request_advisory_seconds": 600,
        # v1.5: the one new documented field; a first-attempt success shows no retries.
        "provider_error_retries": {
            "eligible_errors": 0,
            "retries": 0,
            "retry_pairs": [],
            "allowed_per_request": 1,
            "allowed_per_run": 3,
            "delay_seconds": 10,
            "source": "request diagnostics (host.jsonl, or the plain run's attempt files)",
        },
    }
    assert diagnostics["role"] == "plain" and diagnostics["advisory_seconds"] == 600
    assert diagnostics["advisory_exceeded"] is False and diagnostics["elapsed_seconds"] >= 0
    assert diagnostics["accounting_state"] == "reconciled" and "exception" not in diagnostics
    assert result["tokens"] == {
        "prompt": 100,
        "completion": 100,
        "reasoning": 40,
        "cached": 0,
        "total": 200,
    }
    assert (
        result["cost_usd"]["spent"] == mine[0]["spent"] == result["cost_usd"]["provider_reported"]
    )
    assert result["models"]["helper"] is None and result["time"]["deadline_seconds"] == 1800
    assert result["censoring"]["censored"] is False and result["score"] is not None
    served = result["served"]
    assert (served["providers"], served["snapshots"], served["service_tiers"]) == (
        ["Azure"],
        ["openai/gpt-5-2025-08-07"],
        ["default"],
    )
    assert served["finish_reasons"] == {"stop": 1} and served["content_filter"]["flag"] is False
    summary = (pack / "summary.md").read_text(encoding="utf-8")
    assert "| Served by | Azure; snapshot openai/gpt-5-2025-08-07; tier default |" in summary
    assert "| Content filter | none |" in summary


def test_rlm_live_path_uses_domain_deadline(live_dir):
    fake_attempt(live_dir, 1)
    live.record_review(1, live_dir)
    outcome = run(live_dir, 2, texts=RLM_PROGRAM)
    out = LOCAL / "runs" / outcome["run_id"]
    assert outcome["status"] == "completed" and "score" in outcome["evaluation"]
    assert read_json(out / "actual-limits.json")["external_timeout_seconds"] == 1800
    assert read_json(out / "manifest.json")["pilot_tag"] == TAG
    assert outcome["leak_scan"] == {"leak_found": False}
    pack, result = check_pack(outcome, "R02-S1-PAIRS-7-RLM", visualizer=True)
    assert (pack / "output.txt").read_text(encoding="utf-8") == "(1, 2)"
    trajectory = read_json(pack / "trace.pretty.json")["native_trajectory"]
    parsed = parse_jsonl((pack / "rlm_visualizer.jsonl").read_text(encoding="utf-8"))
    assert parsed["iterations"] == trajectory["iterations"] and len(parsed["iterations"]) == 2
    assert parsed["config"]["root_model"] == "openai/gpt-5" and parsed["config"]["max_depth"] == 2
    assert parsed["final_answer"] == "(1, 2)"
    trace = (pack / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    worker = (out / "worker.jsonl").read_text(encoding="utf-8").splitlines()
    assert sum('"source": "worker"' in line for line in trace) == len(worker)
    assert sum('"source": "host"' in line for line in trace) == 6  # 2 dispatch/return/delivery.
    pretty = read_json(pack / "trace.pretty.json")
    assert pretty["native_trajectory"]["iterations"] and len(pretty["host_events"]) == 6
    assert result["requests"]["provider_requests"] == 2
    assert result["models"]["helper"] == "openai/gpt-5-mini"
    assert result["time"]["worker_elapsed_seconds"] > 0


@pytest.mark.parametrize("content", [None, ""])
def test_empty_plain_answer_is_scored_as_empty(live_dir, scores, content):
    outcome = run(live_dir, 1, texts=[content])
    out = LOCAL / "runs" / outcome["run_id"]
    assert outcome["content_missing"] is True and scores == [""]
    assert read_json(out / "response.json")["choices"][0]["message"]["content"] == content
    pack, result = check_pack(outcome, "R01-S1-PAIRS-7-PLAIN")
    assert (pack / "output.txt").read_text(encoding="utf-8") == ""
    assert result["content_missing"] is True


def blocked_before_dispatch(task, transport, *, ledger, credits, run_id, pilot_tag):
    out = LOCAL / "runs" / run_id
    out.mkdir(parents=True)
    write_json(out / "failure.json", {"status": "operationally_blocked", "dispatches": 0})
    raise PermissionError("Synthetic block before any dispatch")


def test_single_retry_only_after_zero_dispatches(live_dir, scores, monkeypatch):
    monkeypatch.setattr(live, "run_plain", blocked_before_dispatch)
    first = run(live_dir, 1)
    assert first["status"] == "operationally_blocked" and first["retry"] is None
    pack, result = check_pack(first, "R01-S1-PAIRS-7-PLAIN")
    assert read_json(pack / "evaluation.json") == {
        "status": "not_evaluated",
        "reason": "operationally_blocked",
    }
    assert (pack / "output.txt").read_text(encoding="utf-8") == ""
    assert result["requests"]["provider_requests"] == 0 and result["censoring"]["censored"] is False
    monkeypatch.setattr(live, "run_plain", runner.run_plain)
    with pytest.raises(PermissionError, match="no automatic retry"):
        run(live_dir, 1, read_key=forbidden)
    with pytest.raises(PermissionError, match="matching retry option"):
        run(live_dir, 1, retry_pre_model_refusal=True, read_key=forbidden)
    second = run(live_dir, 1, retry_zero_dispatch=True)
    retry = {
        "retry_of": first["run_id"],
        "reason": "zero_provider_dispatches",
        "attempt": 2,
        "dispatches": 0,
        "earlier_attempts": [
            {
                "attempt": 1,
                "run_id": first["run_id"],
                "dispatches": 0,
                "replies": [],
                "recorded_status": "operationally_blocked",
                "status": "operationally_blocked",
                "reason": "zero_provider_dispatches",
            }
        ],
    }
    assert second["status"] == "completed" and second["attempt"] == 2 and second["retry"] == retry
    assert read_json(live_dir / "locks" / "01-pairs-7-plain-a2.json")["retry"] == retry
    _, result = check_pack(second, "R01-S1-PAIRS-7-PLAIN-A2")
    assert result["retry"] == retry
    with pytest.raises(PermissionError, match="Attempt 2 .* never retried"):
        run(live_dir, 1, retry_zero_dispatch=True, read_key=forbidden)


def test_dispatched_run_is_never_retried(live_dir, scores):
    assert run(live_dir, 1)["status"] == "completed"
    with pytest.raises(PermissionError, match="never retried"):
        run(live_dir, 1, retry_zero_dispatch=True, read_key=forbidden)
    assert locks(live_dir) == ["01-pairs-7-plain-a1.json"]


def test_retry_refused_once_a_later_run_started(live_dir, scores, monkeypatch):
    monkeypatch.setattr(live, "run_plain", blocked_before_dispatch)
    run(live_dir, 1)
    fake_attempt(live_dir, 2)
    with pytest.raises(PermissionError, match="later run has started"):
        run(live_dir, 1, retry_zero_dispatch=True, read_key=forbidden)


@pytest.mark.parametrize("leak", [False, True])
def test_outcome_records_only_whether_a_leak_was_found(live_dir, leak):
    answer = "(1, 2) " + KEY if leak else "(1, 2)"
    outcome = run(live_dir, 1, texts=[answer])  # Real sandboxed evaluator echoes raw_return.
    out = LOCAL / "runs" / outcome["run_id"]
    assert outcome["status"] == "completed" and "score" in outcome["evaluation"]
    assert outcome["leak_scan"] == {"leak_found": leak}
    secrets = [KEY] + [
        hashlib.new(name, KEY.encode()).hexdigest()
        for name in ("md5", "sha1", "sha256", "sha512", "blake2b")
    ]
    pack, result = check_pack(outcome, "R01-S1-PAIRS-7-PLAIN")
    assert result["leak_found"] is leak
    summaries = ("result.json", "summary.md", "console.txt", "SHA256SUMS.txt")
    recorded = (out / "outcome.json").read_text(encoding="utf-8") + text_of(live_dir)
    recorded += "".join((pack / name).read_text(encoding="utf-8") for name in summaries)
    assert not any(s in recorded for s in secrets)
    assert leak == (KEY in text_of(out))  # The scan found exactly the planted leak.
    if not leak:
        assert not any(s in text_of(pack) for s in secrets)  # Nowhere in the whole pack.


def test_pack_scan_catches_a_key_only_in_the_pack(live_dir, scores, monkeypatch):
    original = evidence.build_pack

    def planted(outcome, console, live_dir, pack_root):
        pack = original(outcome, console, live_dir, pack_root)
        (pack / "console.txt").write_text(KEY, encoding="utf-8")  # Simulated defect.
        return pack

    monkeypatch.setattr(live, "build_pack", planted)
    with pytest.raises(RuntimeError, match="quarantine"):
        run(live_dir, 1)
    run_id = read_json(live_dir / "locks" / "01-pairs-7-plain-a1.json")["run_id"]
    outcome = read_json(LOCAL / "runs" / run_id / "outcome.json")
    assert outcome["leak_scan"] == {"leak_found": True}
    assert not (live_dir / "active.lock").exists()


def test_censored_run_pack(live_dir, monkeypatch):
    def censored(request, transport, *, ledger, timeout, credits):
        out = LOCAL / "runs" / request["run_id"]
        out.mkdir(parents=True)
        write_json(
            out / "failure.json",
            {
                "status": "resource_censored",
                "stop_class": "budget_or_resource",
                "reason": "request_limit",
            },
        )
        raise AdmissionDenied("request_limit")

    monkeypatch.setattr(live, "run_isolated", censored)
    fake_attempt(live_dir, 1)
    live.record_review(1, live_dir)
    outcome = run(live_dir, 2)
    assert outcome["status"] == "resource_censored" and outcome["evaluation"] is None
    pack, result = check_pack(outcome, "R02-S1-PAIRS-7-RLM")
    assert result["censoring"] == {
        "censored": True,
        "category": "resource_censored",
        "reason": "request_limit",
        "stop_class": "budget_or_resource",
        "resources": {},
    }
    assert "| Censoring | censored (request_limit) |" in (pack / "summary.md").read_text(
        encoding="utf-8"
    )


def test_pack_reads_saved_records_only(live_dir, scores, tmp_path):
    outcome = run(live_dir, 1)
    out = LOCAL / "runs" / outcome["run_id"]

    def snapshot():
        return {
            p: sha(p.read_bytes()) for d in (out, live_dir) for p in d.rglob("*") if p.is_file()
        }

    before = snapshot()
    again = evidence.build_pack(outcome, ["synthetic console"], live_dir, tmp_path / "packs")
    assert snapshot() == before  # Building a pack never changes run or ledger records.
    assert {p.name for p in again.iterdir()} == PACK_FILES
    with pytest.raises(FileExistsError):
        evidence.build_pack(outcome, [], live_dir, tmp_path / "packs")  # Never overwritten.


def test_review_sign_off_rules(live_dir):
    with pytest.raises(ValueError, match="no owner review checkpoint"):
        live.record_review(3, live_dir)
    with pytest.raises(PermissionError, match="not been attempted"):
        live.record_review(1, live_dir)
    fake_attempt(live_dir, 1)
    assert live.record_review(1, live_dir).name == "after-run-01.json"
    with pytest.raises(FileExistsError):
        live.record_review(1, live_dir)


def stopped_by_crash(live_dir, tickets=2):
    """A run that admitted reservations and never reconciled them, as after a crash."""
    ledger = live.load_ledger(live_dir, config())
    ledger.start("crashed")
    made = [ledger.admit("crashed", "openai/gpt-5", 100, 100) for _ in range(tickets)]
    assert live.load_ledger(live_dir, config()).stopped == "unreconciled_after_run_end"
    return made


def test_operator_reconcile_clears_stop_only_when_resolved(live_dir, scores):
    first, second = stopped_by_crash(live_dir)
    done = live.operator_reconcile(first, "0.0021", "Activity page, 12:01 UTC", live_dir)
    assert done["stop_cleared"] is None and done["blocking_unknown"] == [second]
    row = read_json(live_dir / "ledger.json")["tickets"][first]
    assert row["state"] == "reconciled_by_operator"
    assert (row["spent"], row["reserved"]) == ("0.0021", "0")
    evidence = row["operator_evidence"]
    assert evidence["actual_usd"] == "0.0021" and evidence["note"] == "Activity page, 12:01 UTC"
    assert evidence["recorded_utc"] and evidence["before"]["state"] == "usage_unknown"
    with pytest.raises(PermissionError, match="stopped"):
        run(live_dir, 1, read_key=forbidden)  # One unknown ticket still blocks.
    done = live.operator_reconcile(second, "0", None, live_dir)
    assert done["stop_cleared"] == "unreconciled_after_run_end" and done["stop_after"] is None
    record = read_json(live_dir / "ledger.json")
    assert record["stop"] is None and done["blocking_unknown"] == []
    assert record["tickets"]["carried-request-00001"]["state"] == "usage_unknown"  # Never blocks.
    assert Decimal(record["exposure_usd"]) == Decimal("0.0161280") + Decimal("0.0021")
    assert [a["ticket"] for a in record["operator_actions"]] == [first, second]
    assert run(live_dir, 1)["status"] == "completed"  # The campaign continues.


@pytest.mark.parametrize(
    "ticket,actual,error,match",
    [
        ("request-00003", "NaN", ValueError, "finite"),
        ("request-00003", "sNaN", ValueError, "finite"),
        ("request-00003", "Infinity", ValueError, "finite"),
        ("request-00003", "-0.01", ValueError, "non-negative"),
        ("request-00003", "-0", ValueError, "non-negative"),
        ("request-00003", "about 2 cents", ValueError, "number"),
        ("request-99999", "0.01", KeyError, "no ticket"),
        ("request-00002", "0.01", PermissionError, "not usage_unknown"),
        ("active-lock", "0.01", PermissionError, "active.lock"),
    ],
)
def test_operator_reconcile_refusals_change_nothing(live_dir, ticket, actual, error, match):
    ledger = live.load_ledger(live_dir, config())
    ledger.start("finished")
    done = ledger.admit("finished", "openai/gpt-5", 100, 100)
    ledger.reconcile(done, {"usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": 0.0001}})
    assert done == "request-00002"  # Reconciled normally; the crash below leaves 00003 and 00004.
    stopped_by_crash(live_dir)
    if ticket == "active-lock":
        live.create_exclusive(live_dir / "active.lock", {"position": 1})
        ticket = "request-00003"
    before = (live_dir / "ledger.json").read_bytes()
    with pytest.raises(error, match=match):
        live.operator_reconcile(ticket, actual, None, live_dir)
    assert (live_dir / "ledger.json").read_bytes() == before


def test_operator_reconcile_never_clears_a_budget_stop(live_dir):
    (ticket,) = stopped_by_crash(live_dir, tickets=1)
    record = read_json(live_dir / "ledger.json")
    write_json(live_dir / "ledger.json", {**record, "stop": "campaign_budget"})
    done = live.operator_reconcile(ticket, "0.001", None, live_dir)
    assert done["stop_cleared"] is None and done["stop_after"] == "campaign_budget"
    assert read_json(live_dir / "ledger.json")["stop"] == "campaign_budget"


def test_carried_ticket_may_be_reconciled_by_operator(live_dir):
    done = live.operator_reconcile("carried-request-00001", "0", "Not billed", live_dir)
    assert done["stop_cleared"] is None and done["stop_after"] is None
    record = read_json(live_dir / "ledger.json")
    assert record["tickets"]["carried-request-00001"]["state"] == "reconciled_by_operator"
    assert Decimal(record["exposure_usd"]) == 0


def test_recover_stale_lock_moves_never_deletes(live_dir):
    shown = []
    with pytest.raises(FileNotFoundError):
        live.recover_stale_lock(live_dir, confirm=forbidden, show=shown.append)
    ledger = live.load_ledger(live_dir, config())
    ledger.start("crashed")
    ledger.admit("crashed", "openai/gpt-5", 100, 100)  # Open when the launcher died.
    active = live_dir / "active.lock"
    live.create_exclusive(active, {"position": 1, "started_utc": "2026-12-11T00:00:00+00:00"})
    held = active.read_bytes()
    with pytest.raises(FileExistsError, match="active.lock exists"):
        run(live_dir, 1, read_key=forbidden)
    with pytest.raises(PermissionError, match="active.lock"):
        live.operator_reconcile("request-00002", "0", None, live_dir)
    assert live.recover_stale_lock(live_dir, confirm=lambda: False, show=shown.append) is None
    assert active.read_bytes() == held and not (live_dir / "stale-locks").exists()
    assert '"position": 1' in shown[0]
    moved = live.recover_stale_lock(live_dir, confirm=lambda: True, show=shown.append)
    assert not active.exists() and moved.read_bytes() == held
    (record,) = (live_dir / "stale-locks").glob("*.record.json")
    record = read_json(record)
    assert record["held"] == held.decode() and record["to"] == moved.name
    assert record["confirmed_by"] == "operator" and record["moved_utc"]
    reloaded = live.load_ledger(live_dir, config())  # The open reservation is marked unknown.
    assert reloaded.tickets["request-00002"]["state"] == "usage_unknown" and reloaded.stopped
    live.operator_reconcile("request-00002", "0.0005", "After a crash", live_dir)
    assert read_json(live_dir / "ledger.json")["stop"] is None


def test_visualizer_file_matches_the_official_logger(tmp_path):
    usage = UsageSummary({"openai/gpt-5-mini": ModelUsageSummary(1, 10, 5, 0.0001)})
    call = RLMChatCompletion("openai/gpt-5-mini", "sub-prompt", "sub-answer", usage, 0.5)
    iterations = [
        RLMIteration(
            [{"role": "system", "content": "s"}, {"role": "user", "content": "q – é"}],
            "```repl\nprint(len(context))\n```",
            [CodeBlock("print(len(context))", REPLResult("5\n", "", {"n": 5}, 0.01, [call]))],
            None,
            1.5,
        ),
        RLMIteration([{"role": "user", "content": "q"}], "done", [], "(1, 2)", 0.7),
    ]
    metadata = RLMMetadata(
        "openai/gpt-5", 2, 30, "openrouter", {"model_name": "openai/gpt-5"}, "local", {}, ["x"]
    )
    official = RLMLogger(log_dir=str(tmp_path / "official"))
    official.log_metadata(metadata)
    for iteration in iterations:
        official.log(iteration)
    expected = Path(official.log_file_path).read_text(encoding="utf-8").splitlines()
    # The worker's trajectory travels through result.json, so the test does the same.
    trajectory = json.loads(json.dumps(official.get_trajectory()))
    written = evidence.visualizer_jsonl(trajectory)
    lines = written.splitlines()
    assert written.endswith("\n") and len(lines) == len(expected) == 3
    assert lines[1:] == expected[1:]  # Iteration lines are byte-for-byte the logger's own.
    head, official_head = json.loads(lines[0]), json.loads(expected[0])
    assert list(head) == list(official_head) and head["type"] == "metadata"
    assert {**head, "timestamp": None} == {**official_head, "timestamp": None}
    assert head["timestamp"] == trajectory["iterations"][0]["timestamp"]
    parsed = parse_jsonl(written)
    assert parsed["config"]["root_model"] == "openai/gpt-5" and parsed["config"]["max_depth"] == 2
    assert [i["iteration"] for i in parsed["iterations"]] == [1, 2]
    assert parsed["final_answer"] == "(1, 2)"
    # The mirror follows the official parser; fail loudly if that parser changes shape.
    source = PARSER.read_text(encoding="utf-8")
    assert "content.trim().split('\\n')" in source and "parsed.type === 'metadata'" in source


WORKED = {"usage": {"prompt_tokens": 1, "completion_tokens": 0, "cost": 0}}


@pytest.mark.parametrize(
    "reply,first,later",
    [
        (REJECTED, "auth_rejected", "auth_rejected"),
        (failed(403), "auth_rejected", "auth_rejected"),
        (NO_ALLOWED_PROVIDERS, "provider_unavailable", "provider_unavailable"),
        (
            {"error": {"message": "No allowed providers are available"}, "http_status": 404},
            "provider_unavailable",
            "provider_unavailable",
        ),
        (failed(404), None, None),  # A 404 that is not a routing failure.
        (PROMPT_FILTERED, "content_filtered", "content_filtered"),
        (failed(400), None, None),
        (failed(402), "payment_required", None),  # Mid-run: stays resource_censored.
        (failed(429), "rate_limited", None),
        (failed(500), "provider_error", None),
        (failed(502), "provider_error", None),
        (failed(503), "provider_error", None),
        ({**REJECTED, **WORKED}, None, None),
        ({**NO_ALLOWED_PROVIDERS, **WORKED}, None, None),
        ({**PROMPT_FILTERED, **WORKED}, None, None),
        ({**failed(429), **WORKED}, None, None),
        ({**REJECTED, "choices": [{"message": {"content": "x"}}]}, None, None),
        ({**failed(503), "choices": [{"message": {"content": "x"}}]}, None, None),
        ({"choices": [], "http_status": 200}, None, None),
        (None, None, None),
    ],
)
def test_pre_model_refusal_classification(reply, first, later):
    assert runner.refusal_reason(reply, first=True) == first
    assert runner.refusal_reason(reply, first=False) == later


def test_only_content_filter_refusals_are_never_retried():
    assert set(runner.RETRYABLE_REFUSALS) == {
        "auth_rejected",
        "provider_unavailable",
        "payment_required",
        "rate_limited",
        "provider_error",
    }
    assert "content_filtered" not in runner.RETRYABLE_REFUSALS


def worker_request(model):
    return {
        "request_id": "a" * 32,
        "model": model,
        "prompt": "p",
        "sampling_args": {"max_tokens": CAP, "reasoning_effort": "high", "seed": 20261210},
        "node": "n",
        "action": "a",
        "slot": 0,
    }


@pytest.mark.parametrize(
    "model,only",
    [("openai/gpt-5", "azure"), ("openai/gpt-5-mini", "azure"), ("openai/gpt-5.2", "openai")],
)
def test_request_body_routes_each_model_to_its_provider(model, only):
    body = runner.provider_body(worker_request(model), config())
    assert body["provider"] == {
        "only": [only],
        "allow_fallbacks": False,
        "require_parameters": True,
    }
    assert set(body) == {
        "model",
        "messages",
        "max_completion_tokens",
        "reasoning_effort",
        "seed",
        "provider",
    }  # Never a service_tier.
    with pytest.raises(ValueError, match="Unexpected worker request"):
        runner.provider_body({**worker_request(model), "provider": {"only": ["x"]}}, config())


@pytest.mark.parametrize("model", ["openai/gpt-5", "openai/gpt-5-mini", "openai/gpt-5.2"])
def test_host_sends_the_configured_cap_and_refuses_any_other(model):
    assert runner.provider_body(worker_request(model), config())["max_completion_tokens"] == 65536
    for other in (32768, 65535, 65537, 125000, "65536", None):
        request = worker_request(model)
        request["sampling_args"] = {**request["sampling_args"], "max_tokens": other}
        with pytest.raises(ValueError, match="Worker changed provisional sampling configuration"):
            runner.provider_body(request, config())


def test_rlm_root_and_helper_requests_go_to_azure(live_dir, scores):
    fake_attempt(live_dir, 1)
    live.record_review(1, live_dir)
    transports = []
    outcome = run(live_dir, 2, texts=HELPER_PROGRAM, transports=transports)
    assert outcome["status"] == "completed"
    out = LOCAL / "runs" / outcome["run_id"]
    bodies = [e["body"] for e in evidence.jsonl(out / "host.jsonl") if e["kind"] == "dispatch"]
    assert [b["model"] for b in bodies] == ["openai/gpt-5", "openai/gpt-5-mini", "openai/gpt-5"]
    assert all(b["provider"]["only"] == ["azure"] and "service_tier" not in b for b in bodies)
    # v1.7: the worker asks for 65,536 for root and helper alike, and the host sends it.
    assert CAP == 65536 and [b["max_completion_tokens"] for b in bodies] == [CAP] * 3
    requests = [e for e in evidence.jsonl(out / "worker.jsonl") if e["kind"] == "provider_request"]
    assert [(e["model"], e["sampling_args"]["max_tokens"]) for e in requests] == [
        ("openai/gpt-5", CAP),
        ("openai/gpt-5-mini", CAP),
        ("openai/gpt-5", CAP),
    ]
    assert transports[0].listings == ["openai/gpt-5", "openai/gpt-5-mini"]
    routing = read_json(live_dir / "locks" / "02-pairs-7-rlm-a1.json")["routing_check"]
    assert [(r["model"], r["output_cap"]) for r in routing] == [
        ("openai/gpt-5", CAP),
        ("openai/gpt-5-mini", CAP),
    ]
    _, result = check_pack(outcome, "R02-S1-PAIRS-7-RLM", visualizer=True)
    assert result["served"]["snapshots"] == [
        "openai/gpt-5-2025-08-07",
        "openai/gpt-5-mini-2025-08-07",
    ]


@pytest.mark.parametrize(
    "model,cap,tag",
    [
        ("openai/gpt-5", 125000, "azure"),
        ("openai/gpt-5-mini", CAP, "azure"),
        ("openai/gpt-5", CAP, "azure"),  # v1.7: every RLM model listing allows 65,536.
        ("openai/gpt-5.2", CAP, "openai"),
        (
            "openai/gpt-5.2",
            125000,
            "openai",
        ),  # Standard, not the cheaper flex endpoint listed first.
    ],
)
def test_routing_check_passes_on_the_captured_listings(model, cap, tag):
    transport = ScriptedLive(lambda: "", [])
    (summary,) = live.routing_check(transport, [model], cap, config())
    assert summary["tag"] == tag and summary["endpoint"].endswith(
        config()["served_snapshots"][model]
    )
    assert summary["pricing_per_token"] == next(
        e["pricing"] for e in ENDPOINTS[model] if e["tag"] == tag
    )


GPT5 = ENDPOINTS["openai/gpt-5"][0]


@pytest.mark.parametrize(
    "model,listing,match",
    [
        ("openai/gpt-5", [], "no endpoint from an allowed provider"),
        ("openai/gpt-5", [{**GPT5, "tag": "openai"}], "no endpoint from an allowed provider"),
        ("openai/gpt-5", [{**GPT5, "name": "Azure | openai/gpt-5-2027-02-10"}], "snapshot"),
        ("openai/gpt-5", [{**GPT5, "status": -2}], "status"),
        ("openai/gpt-5", [{**GPT5, "supported_parameters": ["seed", "max_tokens"]}], "parameters"),
        ("openai/gpt-5", [{**GPT5, "supported_parameters": ["seed", "reasoning_effort"]}], "param"),
        ("openai/gpt-5", [{**GPT5, "max_completion_tokens": 100000}], "completion_limit"),
        ("openai/gpt-5", [{**GPT5, "max_completion_tokens": None}], "completion_limit"),
        ("openai/gpt-5", [{**GPT5, "max_prompt_tokens": 128000}], "prompt_limit"),
        (
            "openai/gpt-5",
            [{**GPT5, "pricing": {"prompt": "0.0000025", "completion": "0.00001"}}],
            "price",
        ),
        ("openai/gpt-5", [{**GPT5, "pricing": {"prompt": "0.00000125"}}], "price"),
        ("openai/gpt-5", [{**GPT5, "service_tier": "flex"}], "tier"),
        ("openai/gpt-5.2", [ENDPOINTS["openai/gpt-5.2"][i] for i in (0, 3)], "tier"),  # Flex, fast.
    ],
)
def test_routing_check_refuses_before_key_lock_or_ledger(live_dir, model, listing, match):
    endpoints = {**ENDPOINTS, model: listing}
    with pytest.raises(PermissionError, match=f"Routing check failed for {model}.*{match}"):
        live.routing_check(
            ScriptedLive(lambda: "", [], endpoints=endpoints), [model], 125000, config()
        )
    if model == "openai/gpt-5":
        before = (live_dir / "ledger.json").read_bytes()
        transports = []
        with pytest.raises(PermissionError, match="Routing check failed"):
            run(
                live_dir,
                1,
                endpoints=endpoints,
                transports=transports,
                read_key=forbidden,
                read_balance=forbidden,
            )
        assert transports[0].key_checks == 0 and transports[0].dispatches == 0
        assert not locks(live_dir) and not (live_dir / "active.lock").exists()
        assert (live_dir / "ledger.json").read_bytes() == before


def test_model_endpoints_is_one_public_get_without_the_key(monkeypatch):
    calls = []

    class Reply:
        def __init__(self, status):
            self.status = status

        def read(self, limit):
            return b'{"data": {"endpoints": []}}'

    class Connection:
        status = 200

        def __init__(self, host, timeout):
            calls.append(("open", host))

        def request(self, method, path, body=None, headers=None):
            calls.append((method, path, body, headers))

        def getresponse(self):
            return Reply(Connection.status)

        def close(self):
            calls.append(("close",))

    monkeypatch.setattr(provider_transport.http.client, "HTTPSConnection", Connection)
    assert OpenRouterHTTP(forbidden).model_endpoints("openai/gpt-5") == (
        b'{"data": {"endpoints": []}}'
    )
    assert calls == [
        ("open", "openrouter.ai"),
        ("GET", "/api/v1/models/openai/gpt-5/endpoints", None, None),  # No Authorization.
        ("close",),
    ]
    Connection.status = 503
    with pytest.raises(PermissionError, match="HTTP 503"):
        OpenRouterHTTP(forbidden).model_endpoints("openai/gpt-5")


def test_model_endpoints_refuses_with_closed_gates(closed_config):
    with pytest.raises(PermissionError, match="not been approved"):
        OpenRouterHTTP(forbidden).model_endpoints("openai/gpt-5")


@pytest.mark.parametrize(
    "raw,expected",
    [
        (b"<html>Bad gateway</html>", {"message": "Reply was not JSON", "bytes": 24}),
        (b"[1, 2]", {"message": "Reply was not a JSON object"}),
    ],
)
def test_non_json_reply_keeps_only_its_status(monkeypatch, raw, expected):
    class Reply:
        status = 502

        def read(self, limit):
            return raw

    class Connection:
        sock = None

        def __init__(self, host, timeout):
            pass

        def connect(self):
            pass

        def request(self, method, path, body=None, headers=None):
            pass

        def getresponse(self):
            return Reply()

        def close(self):
            pass

    monkeypatch.setattr(provider_transport.http.client, "HTTPSConnection", Connection)
    reply = OpenRouterHTTP(lambda: KEY)({"model": "openai/gpt-5"}, deadline=time.monotonic() + 5)
    assert reply == {"error": expected, "http_status": 502}
    assert runner.refusal_reason(reply, first=True) == "provider_error"


def test_key_check_is_one_free_get_and_no_model_call(monkeypatch):
    calls = []

    class Reply:
        status = 401

        def read(self, limit):
            return b'{"error": {"message": "User not found.", "code": 401}}'

    class Connection:
        def __init__(self, host, timeout):
            calls.append(("open", host))

        def request(self, method, path, body=None, headers=None):
            assert headers == {"Authorization": "Bearer " + KEY}
            calls.append((method, path, body))

        def getresponse(self):
            return Reply()

        def close(self):
            calls.append(("close",))

    monkeypatch.setattr(provider_transport.http.client, "HTTPSConnection", Connection)
    assert OpenRouterHTTP(lambda: KEY).check_key() == 401
    assert calls == [("open", "openrouter.ai"), ("GET", "/api/v1/key", None), ("close",)]


def test_key_check_refuses_with_closed_gates_before_key_access(closed_config):
    with pytest.raises(PermissionError, match="not been approved"):
        OpenRouterHTTP(forbidden).check_key()


@pytest.mark.parametrize(
    "status,match",
    [(401, "key not recognised - paste again"), (403, "key not recognised"), (500, "HTTP 500")],
)
def test_key_check_refuses_before_any_lock_or_reservation(live_dir, status, match):
    before = (live_dir / "ledger.json").read_bytes()
    transports = []
    with pytest.raises(PermissionError, match=match):
        run(live_dir, 1, key_status=status, read_balance=forbidden, transports=transports)
    assert transports[0].key_checks == 1 and transports[0].dispatches == 0
    assert not locks(live_dir) and not (live_dir / "active.lock").exists()
    assert (live_dir / "ledger.json").read_bytes() == before  # No ticket, no run.
    assert transports[0].key_supplier() == ""


def tickets_of(live_dir, run_id):
    record = read_json(live_dir / "ledger.json")
    return {t: row for t, row in record["tickets"].items() if row["run_id"] == run_id}


def test_auth_rejected_rlm_run_is_infrastructure_blocked(live_dir):
    fake_attempt(live_dir, 1)
    live.record_review(1, live_dir)
    transports = []
    outcome = run(live_dir, 2, reply=REJECTED, transports=transports)
    out = LOCAL / "runs" / outcome["run_id"]
    assert outcome["status"] == "infrastructure_blocked" and outcome["evaluation"] is None
    failure = read_json(out / "failure.json")
    assert (failure["status"], failure["reason"]) == ("infrastructure_blocked", "auth_rejected")
    assert transports[0].dispatches == 1  # Nothing further is sent after the rejection.
    replies = [e for e in evidence.jsonl(out / "host.jsonl") if e["kind"] == "provider_response"]
    assert [e["response"]["http_status"] for e in replies] == [401]
    check_pack(outcome, "R02-S1-PAIRS-7-RLM")


def folder_hashes(directory):
    return {p: sha(p.read_bytes()) for p in directory.rglob("*") if p.is_file()}


def reconcile_at_zero(live_dir, outcome):
    """The operator confirms on the Activity page that the refused request was not charged."""
    (ticket,) = tickets_of(live_dir, outcome["run_id"])
    live.operator_reconcile(ticket, "0", "Activity page: not charged", live_dir)
    return ticket


def earlier(outcome, ticket, status, recorded, reason):
    return {
        "attempt": outcome["attempt"],
        "run_id": outcome["run_id"],
        "dispatches": 1,
        "replies": [{"ticket": ticket, "http_status": status}],
        "recorded_status": recorded,
        "status": "infrastructure_blocked",
        "reason": reason,
    }


@pytest.mark.parametrize(
    "reply,reason",
    [
        (REJECTED, "auth_rejected"),
        (failed(403), "auth_rejected"),
        (NO_ALLOWED_PROVIDERS, "provider_unavailable"),
        (failed(402), "payment_required"),
        (failed(429), "rate_limited"),
        (failed(503), "provider_error"),
    ],
)
def test_pre_model_refusal_is_blocked_and_retried(live_dir, scores, reply, reason):
    first = run(live_dir, 1, reply=reply)
    out = LOCAL / "runs" / first["run_id"]
    assert first["status"] == "infrastructure_blocked" and first["evaluation"] is None
    failure = read_json(out / "failure.json")
    assert (failure["status"], failure["reason"]) == ("infrastructure_blocked", reason)
    assert read_json(out / "response.json") == reply
    assert read_json(live_dir / "ledger.json")["stop"] == reason
    # The cost stays unknown until the operator confirms it on the Activity page.
    assert [row["state"] for row in tickets_of(live_dir, first["run_id"]).values()] == [
        "usage_unknown"
    ]
    _, result = check_pack(first, "R01-S1-PAIRS-7-PLAIN")
    assert result["censoring"] == {
        "censored": False,
        "category": "infrastructure_blocked",
        "reason": reason,
        "stop_class": "provider_refusal",
        "resources": {},
    }
    assert (
        result["served"]["providers"] == [] and result["served"]["content_filter"]["flag"] is False
    )
    with pytest.raises(PermissionError, match="stopped"):
        run(live_dir, 1, retry_pre_model_refusal=True, read_key=forbidden)
    ticket = reconcile_at_zero(live_dir, first)
    with pytest.raises(PermissionError, match="no automatic retry"):
        run(live_dir, 1, read_key=forbidden)
    with pytest.raises(PermissionError, match="matching retry option"):
        run(live_dir, 1, retry_zero_dispatch=True, read_key=forbidden)
    before = folder_hashes(out)
    second = run(live_dir, 1, retry_pre_model_refusal=True)
    expected = {
        "retry_of": first["run_id"],
        "reason": "pre_model_refusal",
        "attempt": 2,
        "dispatches": 1,
        "earlier_attempts": [
            earlier(first, ticket, reply["http_status"], "infrastructure_blocked", reason)
        ],
    }
    assert second["status"] == "completed" and second["attempt"] == 2
    assert second["retry"] == expected
    assert read_json(live_dir / "locks" / "01-pairs-7-plain-a2.json")["retry"] == expected
    pack, result = check_pack(second, "R01-S1-PAIRS-7-PLAIN-A2")
    assert result["retry"] == expected
    assert "2 (retry of" in (pack / "summary.md").read_text(encoding="utf-8")
    assert folder_hashes(out) == before  # The earlier records are never rewritten.
    with pytest.raises(PermissionError, match="Attempt 2 .* never retried"):
        run(live_dir, 1, retry_pre_model_refusal=True, read_key=forbidden)


def test_run_1_history_gives_attempt_3_both_corrections(live_dir, scores, monkeypatch):
    """Attempts 1 (401) and 2 (404) recorded the v1.0 and v1.1 way, as run 1 actually was."""
    original = runner.refusal_reason
    # Neither reply was classified when it was recorded: both became resource_censored.
    monkeypatch.setattr(runner, "refusal_reason", lambda response, first: None)
    first = run(live_dir, 1, reply=REJECTED)
    one = reconcile_at_zero(live_dir, first)
    second = run(live_dir, 1, reply=NO_ALLOWED_PROVIDERS, retry_pre_model_refusal=True)
    two = reconcile_at_zero(live_dir, second)
    for outcome in (first, second):
        failure = read_json(LOCAL / "runs" / outcome["run_id"] / "failure.json")
        assert outcome["status"] == "resource_censored"
        assert failure["reason"] == "missing_usage_or_cost"
    monkeypatch.setattr(runner, "refusal_reason", original)
    folders = [LOCAL / "runs" / o["run_id"] for o in (first, second)]
    packs = [Path(o["evidence_pack"]) for o in (first, second)]
    before = [folder_hashes(d) for d in folders + packs]
    third = run(live_dir, 1, retry_pre_model_refusal=True)
    expected = {
        "retry_of": second["run_id"],
        "reason": "pre_model_refusal",
        "attempt": 3,
        "dispatches": 1,
        "earlier_attempts": [
            earlier(first, one, 401, "resource_censored", "auth_rejected"),
            earlier(second, two, 404, "resource_censored", "provider_unavailable"),
        ],
    }
    assert third["status"] == "completed" and third["retry"] == expected
    assert locks(live_dir) == [f"01-pairs-7-plain-a{n}.json" for n in (1, 2, 3)]
    pack, result = check_pack(third, "R01-S1-PAIRS-7-PLAIN-A3")
    assert result["retry"] == expected and result["attempt"] == 3
    summary = (pack / "summary.md").read_text(encoding="utf-8")
    assert f"| Attempt | 3 (retry of `{second['run_id']}`; reason pre_model_refusal) |" in summary
    assert [folder_hashes(d) for d in folders + packs] == before
    with pytest.raises(PermissionError, match="all 3 attempts"):
        run(live_dir, 1, retry_pre_model_refusal=True, read_key=forbidden)


def test_a_fourth_attempt_is_refused_after_three_refusals(live_dir, scores):
    first = run(live_dir, 1, reply=REJECTED)
    reconcile_at_zero(live_dir, first)
    second = run(live_dir, 1, reply=NO_ALLOWED_PROVIDERS, retry_pre_model_refusal=True)
    reconcile_at_zero(live_dir, second)
    third = run(live_dir, 1, reply=failed(503), retry_pre_model_refusal=True)
    assert [o["status"] for o in (first, second, third)] == ["infrastructure_blocked"] * 3
    check_pack(third, "R01-S1-PAIRS-7-PLAIN-A3")
    reconcile_at_zero(live_dir, third)
    with pytest.raises(PermissionError, match="all 3 attempts"):
        run(live_dir, 1, retry_pre_model_refusal=True, read_key=forbidden)
    assert len(locks(live_dir)) == 3


def test_mixed_zero_dispatch_and_refusal_history(live_dir, scores, monkeypatch):
    monkeypatch.setattr(live, "run_plain", blocked_before_dispatch)
    assert run(live_dir, 1)["status"] == "operationally_blocked"
    monkeypatch.setattr(live, "run_plain", runner.run_plain)
    second = run(live_dir, 1, reply=REJECTED, retry_zero_dispatch=True)
    two = reconcile_at_zero(live_dir, second)
    with pytest.raises(PermissionError, match="matching retry option"):
        run(live_dir, 1, retry_zero_dispatch=True, read_key=forbidden)
    third = run(live_dir, 1, retry_pre_model_refusal=True)
    assert third["status"] == "completed"
    assert [e["reason"] for e in third["retry"]["earlier_attempts"]] == [
        "zero_provider_dispatches",
        "auth_rejected",
    ]
    assert third["retry"]["earlier_attempts"][1] == earlier(
        second, two, 401, "infrastructure_blocked", "auth_rejected"
    )


def test_prompt_content_filter_is_blocked_flagged_and_never_retried(live_dir, scores):
    first = run(live_dir, 1, reply=PROMPT_FILTERED)
    failure = read_json(LOCAL / "runs" / first["run_id"] / "failure.json")
    assert first["status"] == "infrastructure_blocked"
    assert failure["reason"] == "content_filtered"
    pack, result = check_pack(first, "R01-S1-PAIRS-7-PLAIN")
    assert result["censoring"]["censored"] is False
    assert result["censoring"]["reason"] == "content_filtered"
    assert result["served"]["content_filter"] == {
        "flag": True,
        "completions_filtered": 0,
        "prompt_refused": True,
    }
    summary = (pack / "summary.md").read_text(encoding="utf-8")
    assert "| Content filter | FLAGGED: 0 completion(s)" in summary
    assert "prompt refused: True. A provider safety filter, not a strategy fault |" in summary
    reconcile_at_zero(live_dir, first)
    with pytest.raises(PermissionError, match="Attempt 1 .* never retried"):
        run(live_dir, 1, retry_pre_model_refusal=True, read_key=forbidden)
    assert locks(live_dir) == ["01-pairs-7-plain-a1.json"]


def test_filtered_completion_is_kept_and_flagged(live_dir, scores):
    outcome = run(live_dir, 1, texts=[""], served={"openai/gpt-5": {"finish": "content_filter"}})
    assert outcome["status"] == "completed" and outcome["content_missing"] is True
    assert scores == [""]  # Scored as the empty answer it is.
    pack, result = check_pack(outcome, "R01-S1-PAIRS-7-PLAIN")
    assert result["served"]["finish_reasons"] == {"content_filter": 1}
    assert result["served"]["content_filter"] == {
        "flag": True,
        "completions_filtered": 1,
        "prompt_refused": False,
    }
    assert result["censoring"]["censored"] is False
    summary = (pack / "summary.md").read_text(encoding="utf-8")
    assert "| Content filter | FLAGGED: 1 completion(s) ended with finish_reason" in summary


@pytest.mark.parametrize("status", [402, 429, 503])
def test_mid_run_refusal_stays_censored_and_is_never_retried(live_dir, scores, status):
    fake_attempt(live_dir, 1)
    live.record_review(1, live_dir)
    outcome = run(live_dir, 2, texts=RLM_PROGRAM, replies=[None, failed(status)])
    out = LOCAL / "runs" / outcome["run_id"]
    failure = read_json(out / "failure.json")
    assert outcome["status"] == "resource_censored"
    assert failure["reason"] == "missing_usage_or_cost"
    states = [r["state"] for r in tickets_of(live_dir, outcome["run_id"]).values()]
    assert states == ["reconciled", "usage_unknown"]
    _, result = check_pack(outcome, "R02-S1-PAIRS-7-RLM")
    assert result["censoring"]["censored"] is True
    (ticket,) = [
        t for t, r in tickets_of(live_dir, outcome["run_id"]).items() if r["state"] != "reconciled"
    ]
    live.operator_reconcile(ticket, "0", None, live_dir)
    with pytest.raises(PermissionError, match="never retried"):
        run(live_dir, 2, retry_pre_model_refusal=True, read_key=forbidden)


def test_rlm_first_request_refusal_is_blocked_and_retried(live_dir, scores):
    fake_attempt(live_dir, 1)
    live.record_review(1, live_dir)
    transports = []
    first = run(live_dir, 2, reply=failed(429), transports=transports)
    out = LOCAL / "runs" / first["run_id"]
    assert first["status"] == "infrastructure_blocked"
    assert read_json(out / "failure.json")["reason"] == "rate_limited"
    assert transports[0].dispatches == 1  # Nothing further is sent after the refusal.
    events = evidence.jsonl(out / "host.jsonl")
    # Never delivered to the worker; v1.4 records the failed request's host diagnostics.
    assert [e["kind"] for e in events] == ["dispatch", "provider_response", "request_failed"]
    assert events[2]["ticket"] == events[0]["ticket"]
    assert events[2]["request"] == events[1]["request"] and events[2]["request"]["role"] == "root"
    ticket = reconcile_at_zero(live_dir, first)
    second = run(live_dir, 2, texts=RLM_PROGRAM, retry_pre_model_refusal=True)
    assert second["status"] == "completed"
    assert second["retry"]["earlier_attempts"] == [
        earlier(first, ticket, 429, "infrastructure_blocked", "rate_limited")
    ]
    check_pack(second, "R02-S1-PAIRS-7-RLM-A2", visualizer=True)


@pytest.mark.parametrize(
    "served",
    [
        {"provider": "OpenAI"},
        {"snapshot": "openai/gpt-5-2027-02-10"},
        {"tier": "priority"},
        {"tier": "flex"},
        {"bare": True},
    ],
)
def test_reply_from_an_unapproved_endpoint_stops_the_run(live_dir, scores, served):
    outcome = run(live_dir, 1, served={"openai/gpt-5": served})
    out = LOCAL / "runs" / outcome["run_id"]
    assert outcome["status"] == "infrastructure_blocked" and outcome["evaluation"] is None
    assert scores == []  # The reply never reaches the evaluator.
    failure = read_json(out / "failure.json")
    assert failure["reason"] == "provider_identity_mismatch"
    # The reply is kept and its cost reconciled as usual.
    assert [r["state"] for r in tickets_of(live_dir, outcome["run_id"]).values()] == ["reconciled"]
    assert read_json(out / "response.json")["usage"]["cost"]
    _, result = check_pack(outcome, "R01-S1-PAIRS-7-PLAIN")
    assert result["censoring"]["category"] == "infrastructure_blocked"


def test_rlm_helper_reply_from_another_snapshot_is_not_delivered(live_dir, scores):
    fake_attempt(live_dir, 1)
    live.record_review(1, live_dir)
    outcome = run(
        live_dir,
        2,
        texts=HELPER_PROGRAM,
        served={"openai/gpt-5-mini": {"snapshot": "openai/gpt-5-mini-2027-07-14"}},
    )
    out = LOCAL / "runs" / outcome["run_id"]
    assert outcome["status"] == "infrastructure_blocked"
    assert read_json(out / "failure.json")["reason"] == "provider_identity_mismatch"
    events = evidence.jsonl(out / "host.jsonl")
    assert [e["kind"] for e in events].count("delivered") == 1  # Only the root's first reply.
    assert [e["kind"] for e in events[-2:]] == ["provider_response", "request_failed"]  # v1.4
    assert events[-2]["response"]["openrouter_metadata"]["endpoints"]["available"][0]["model"] == (
        "openai/gpt-5-mini-2027-07-14"
    )
    assert (
        events[-1]["request"]["role"] == "sub_call" and events[-1]["ticket"] == events[-2]["ticket"]
    )


@pytest.mark.parametrize(
    "reply",
    [None, {**REJECTED, "usage": {"prompt_tokens": 5, "completion_tokens": 0, "cost": 0.0001}}],
)
def test_retry_refused_when_the_provider_may_have_worked(live_dir, scores, reply):
    first = run(live_dir, 1, reply=reply)
    assert all(r["state"] == "reconciled" for r in tickets_of(live_dir, first["run_id"]).values())
    with pytest.raises(ValueError, match="Choose one"):
        run(live_dir, 1, retry_pre_model_refusal=True, retry_zero_dispatch=True, read_key=forbidden)
    with pytest.raises(PermissionError, match="never retried"):
        run(live_dir, 1, retry_pre_model_refusal=True, read_key=forbidden)
    assert locks(live_dir) == ["01-pairs-7-plain-a1.json"]


def preflight(live_dir, position, *, transports=None, shown=None, endpoints=None, **overrides):
    entry = live.run_order()[position - 1]
    made = [] if transports is None else transports

    def factory(supplier):
        made.append(ScriptedLive(supplier, [], endpoints=endpoints))
        return made[-1]

    options = {
        "read_key": lambda: KEY,
        "read_balance": lambda: "10",
        "transport_factory": factory,
        "identity": clean,
        "live_dir": live_dir,
        "show": (shown if shown is not None else []).append,
        **overrides,
    }
    return live.preflight(entry["domain"], entry["task_id"], entry["condition"], **options)


def run_folders():
    return {p.name: folder_hashes(p) for p in (LOCAL / "runs").iterdir()}


def test_preflight_passes_and_writes_nothing(live_dir, scores):
    first = run(live_dir, 1, reply=NO_ALLOWED_PROVIDERS)
    shown, transports = [], []
    before = (folder_hashes(live_dir), run_folders())
    assert not preflight(live_dir, 1, shown=shown, retry_pre_model_refusal=True)
    assert (
        "FAIL  Campaign not stopped: Campaign ledger stopped (provider_unavailable)"
        in "\n".join(shown)
    )
    assert "PASS  Attempt and retry" in shown
    assert (folder_hashes(live_dir), run_folders()) == before
    reconcile_at_zero(live_dir, first)
    before = (folder_hashes(live_dir), run_folders())
    shown = []
    assert preflight(live_dir, 1, shown=shown, transports=transports, retry_pre_model_refusal=True)
    assert [line.split(":")[0] for line in shown] == [
        "PASS  Gates (live_enabled, approved spending)",
        "PASS  Order and stage",
        "PASS  HEAD is the stage tag",
        "PASS  Run sequence",
        "PASS  Owner reviews",
        "PASS  No active run",
        "PASS  Campaign ledger",
        "PASS  Campaign not stopped",
        "PASS  Attempt and retry",
        "PASS  Routing",
        "PASS  Key",
        "PASS  Funding",
        "Preflight passed; nothing was written.",
    ]
    assert (folder_hashes(live_dir), run_folders()) == before
    assert transports[0].key_checks == 1 and transports[0].dispatches == 0
    assert transports[0].listings == ["openai/gpt-5"] and transports[0].key_supplier() == ""
    assert not (live_dir / "active.lock").exists() and KEY not in "\n".join(shown)


def test_preflight_reports_each_failing_check_without_writing(live_dir):
    ledger = live.load_ledger(live_dir, config())
    ledger.start("crashed")
    ledger.admit("crashed", "openai/gpt-5", 100, 100)  # Left reserved, as after a crash.
    live.create_exclusive(live_dir / "active.lock", {"position": 1})
    before = (folder_hashes(live_dir), run_folders())
    shown = []
    assert not preflight(
        live_dir,
        1,
        shown=shown,
        endpoints={**ENDPOINTS, "openai/gpt-5": []},
        read_key=lambda: "Bearer x",
        retry_zero_dispatch=True,
    )
    report = "\n".join(shown)
    assert "FAIL  No active run: active.lock exists" in report
    assert (
        "FAIL  Campaign not stopped: Campaign ledger stopped (unreconciled_after_run_end)" in report
    )
    assert "FAIL  Attempt and retry: There is no earlier attempt to retry" in report
    assert "FAIL  Routing: Routing check failed for openai/gpt-5" in report
    assert "FAIL  Key: Malformed" in report
    assert "SKIP  Funding" in report and report.endswith("Preflight FAILED; nothing was written.")
    # The view marked the open reservation unknown in memory only.
    assert (folder_hashes(live_dir), run_folders()) == before
    assert read_json(live_dir / "ledger.json")["tickets"]["request-00002"]["state"] == "reserved"


def test_preflight_with_closed_gates_skips_the_rest(closed_config, live_dir):
    shown = []
    assert not preflight(live_dir, 1, shown=shown, read_key=forbidden, read_balance=forbidden)
    assert shown[0].startswith("FAIL  Gates") and shown[-1].endswith("FAILED; nothing was written.")
    assert all(
        line.startswith(("FAIL", "SKIP", "PASS  No active", "PASS  Campaign", "Pre"))
        for line in shown
    )


@pytest.fixture
def key_file(tmp_path, monkeypatch):
    """A synthetic key file outside a stand-in repository (the real one holds tmp_path)."""
    monkeypatch.setattr(live, "REPO", tmp_path / "repo")
    path = tmp_path / "outside" / "openrouter-key.txt"
    path.parent.mkdir()
    path.write_bytes(f"  {KEY}\r\n".encode())  # Whitespace and line ending are stripped.
    monkeypatch.setenv("ROOTCHECK_KEY_FILE", str(path))
    return path


def test_key_file_outside_the_repository_is_used(live_dir, scores, key_file):
    transports = []
    outcome = run(live_dir, 1, read_key=forbidden, transports=transports)
    out = LOCAL / "runs" / outcome["run_id"]
    assert outcome["status"] == "completed" and outcome["key_source"] == "file"
    assert read_json(out / "outcome.json")["key_source"] == "file"
    assert transports[0].key_checks == 1  # The same free pre-check as a prompted key.
    assert (
        read_json(live_dir / "locks" / "01-pairs-7-plain-a1.json")["key_check"]["http_status"]
        == 200
    )
    assert outcome["leak_scan"] == {"leak_found": False}
    pack, _ = check_pack(outcome, "R01-S1-PAIRS-7-PLAIN")
    console = (pack / "console.txt").read_text(encoding="utf-8")
    assert "read from the key file" in console
    recorded = text_of(out) + text_of(live_dir) + text_of(pack)
    assert KEY not in recorded
    assert str(key_file) not in recorded and key_file.name not in recorded  # Path never kept.
    assert key_file.read_bytes() == f"  {KEY}\r\n".encode()  # Read only, never changed.


@pytest.mark.parametrize("status,match", [(401, "check the key file"), (403, "check the key file")])
def test_key_file_gets_the_same_pre_check(live_dir, key_file, status, match):
    before = (live_dir / "ledger.json").read_bytes()
    with pytest.raises(PermissionError, match=match):
        run(live_dir, 1, key_status=status, read_key=forbidden, read_balance=forbidden)
    assert not locks(live_dir) and not (live_dir / "active.lock").exists()
    assert (live_dir / "ledger.json").read_bytes() == before


@pytest.mark.parametrize(
    "named",
    [
        str(live.REPO / "experiments" / "openrouter-key.txt"),
        "openrouter-key.txt",  # Relative to the worktree root, where the launcher runs.
        str(live.REPO),
    ],
)
def test_key_file_inside_the_repository_is_refused(live_dir, monkeypatch, named):
    monkeypatch.chdir(live.REPO)
    monkeypatch.setenv("ROOTCHECK_KEY_FILE", named)
    with pytest.raises(PermissionError, match="outside this repository"):
        run(live_dir, 1, read_key=forbidden, read_balance=forbidden)
    assert not locks(live_dir) and not (live_dir / "active.lock").exists()


def test_missing_key_file_fails_loudly(live_dir, monkeypatch, tmp_path):
    monkeypatch.setattr(live, "REPO", tmp_path / "repo")
    monkeypatch.setenv("ROOTCHECK_KEY_FILE", str(tmp_path / "absent.txt"))
    with pytest.raises(FileNotFoundError):
        run(live_dir, 1, read_key=forbidden)  # Never a silent fall-back to the prompt.
    assert not locks(live_dir) and not (live_dir / "active.lock").exists()


def test_empty_key_file_variable_falls_back_to_the_prompt(live_dir, scores, monkeypatch):
    monkeypatch.setenv("ROOTCHECK_KEY_FILE", "")
    assert run(live_dir, 1)["key_source"] == "prompt"


# v1.3: the R02 helper reply, retried runs and concurrent helper calls through the real worker.

HELPER_ONCE = [HELPER_PROGRAM[0], HELPER_PROGRAM[2]]  # Root texts; the helper reply is fixed.


def r02_helper(cost=0.0001345):
    """R02's GPT-5-mini reply (11 December 2026) with its exact usage; synthetic id."""
    return {
        "id": "gen-test-r02-anomaly",
        "model": "openai/gpt-5-mini",
        "provider": "Azure",
        "service_tier": "default",
        "openrouter_metadata": {
            "requested": "openai/gpt-5-mini",
            "endpoints": {
                "available": [
                    {
                        "provider": "Azure",
                        "model": "openai/gpt-5-mini-2025-08-07",
                        "selected": True,
                    }
                ]
            },
        },
        "choices": [
            {"finish_reason": "stop", "message": {"role": "assistant", "content": "numeric value"}}
        ],
        "usage": {
            "prompt_tokens": 74,
            "completion_tokens": 58,
            "total_tokens": 132,
            "cost": cost,
            "is_byok": False,
            "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
            "cost_details": {"upstream_inference_cost": cost},
            "completion_tokens_details": {"reasoning_tokens": 104, "image_tokens": 0},
        },
        "http_status": 200,
    }


def test_r02_helper_reply_is_delivered_reconciled_and_flagged(live_dir, scores):
    fake_attempt(live_dir, 1)
    live.record_review(1, live_dir)
    outcome = run(live_dir, 2, texts=HELPER_ONCE, replies=[None, r02_helper(), None])
    out = LOCAL / "runs" / outcome["run_id"]
    assert outcome["status"] == "completed" and outcome["stop_class"] is None
    events = evidence.jsonl(out / "host.jsonl")
    assert [e["kind"] for e in events].count("delivered") == 3  # The helper reply included.
    worker = (out / "worker.jsonl").read_text(encoding="utf-8")
    assert "numeric value" in worker  # The model received the reply unchanged.
    (helper,) = [
        row
        for row in tickets_of(live_dir, outcome["run_id"]).values()
        if row["model"] == "openai/gpt-5-mini"
    ]
    assert helper["state"] == "reconciled" and Decimal(helper["spent"]) == Decimal("0.0001345")
    assert helper["tokens_counted"] == 236 and helper["usage_anomaly"]["cost_verified"]
    assert read_json(live_dir / "ledger.json")["stop"] is None
    pack, result = check_pack(outcome, "R02-S1-PAIRS-7-RLM", visualizer=True)
    assert result["usage_anomaly_count"] == 1
    (anomaly,) = result["usage_anomalies"]
    assert anomaly["generation_id"] == "gen-test-r02-anomaly"
    assert anomaly["violations"] == ["reasoning_tokens > completion_tokens"]
    summary = (pack / "summary.md").read_text(encoding="utf-8")
    assert "| Usage metadata anomalies | 1: request-" in summary
    assert "reasoning_tokens > completion_tokens; cost 0.0001345 verified at RATES" in summary
    assert result["requests"]["request_limit"] == 1200
    assert result["requests"]["provider_concurrency"] == 8


def test_plain_pack_records_no_anomaly_and_its_own_limits(live_dir, scores):
    outcome = run(live_dir, 1)
    pack, result = check_pack(outcome, "R01-S1-PAIRS-7-PLAIN")
    assert result["usage_anomalies"] == [] and result["usage_anomaly_count"] == 0
    assert result["requests"]["request_limit"] == 64
    assert result["requests"]["provider_concurrency"] == 1
    summary = (pack / "summary.md").read_text(encoding="utf-8")
    assert "| Usage metadata anomalies | none |" in summary
    assert "| Stop class | none (no host stop) |" in summary


class EchoHelpers(ScriptedLive):
    """Scripted root texts; each helper prompt answered as 'a:<prompt>', slowly, to overlap.
    Prompts in `wrong` are answered at once, from another snapshot."""

    def __init__(self, *args, wrong=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.lock = threading.Lock()
        self.active = self.peak = 0
        self.wrong = set(wrong)

    def __call__(self, body, **limits):
        if body["model"] != "openai/gpt-5-mini":
            return super().__call__(body, **limits)
        self.authorize()
        assert self.key_supplier() == KEY
        with self.lock:
            self.dispatches += 1
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            prompt = body["messages"][-1]["content"]
            wrong = prompt in self.wrong
            time.sleep(0 if wrong else 0.4)
            scripted = ScriptedProvider(["a:" + prompt])(body)
            return identified(scripted, body, snapshot=OTHER_MINI if wrong else None)
        finally:
            with self.lock:
                self.active -= 1


def test_batched_helpers_run_concurrently_and_return_in_prompt_order(live_dir, scores):
    fake_attempt(live_dir, 1)
    live.record_review(1, live_dir)
    program = [
        "```repl\nr = llm_query_batched([f'q{i}' for i in range(10)])\nprint(r)\n```",
        "```repl\nanswer['content'] = repr(r)\nanswer['ready'] = True\n```",
    ]
    made = []

    def factory(supplier):
        made.append(EchoHelpers(supplier, program))
        return made[-1]

    outcome = run(live_dir, 2, transport_factory=factory)
    assert outcome["status"] == "completed"
    assert scores == [
        repr([f"a:q{i}" for i in range(10)])
    ]  # Prompt order, whatever finished first.
    assert made[0].peak == 8  # The host's bound, below the worker's own.
    out = LOCAL / "runs" / outcome["run_id"]
    events = evidence.jsonl(out / "host.jsonl")
    assert max(e["in_flight"] for e in events if e["kind"] == "dispatch") == 8
    states = {r["state"] for r in tickets_of(live_dir, outcome["run_id"]).values()}
    assert states == {"reconciled"} and len(tickets_of(live_dir, outcome["run_id"])) == 12


OTHER_MINI = "openai/gpt-5-mini-2027-07-14"


def test_identity_mismatch_mid_batch_drains_the_other_helpers(live_dir, scores):
    fake_attempt(live_dir, 1)
    live.record_review(1, live_dir)
    program = ["```repl\nr = llm_query_batched([f'q{i}' for i in range(10)])\nprint(r)\n```"]
    made = []

    def factory(supplier):
        made.append(EchoHelpers(supplier, program, wrong={"q3"}))
        return made[-1]

    outcome = run(live_dir, 2, transport_factory=factory)
    assert outcome["status"] == "infrastructure_blocked" and outcome["stop_class"] == "identity"
    assert scores == []  # Nothing reaches the evaluator.
    out = LOCAL / "runs" / outcome["run_id"]
    failure = read_json(out / "failure.json")
    assert failure["reason"] == "provider_identity_mismatch"
    events = evidence.jsonl(out / "host.jsonl")
    (stop,) = [
        e
        for e in events
        if e["kind"] == "provider_response"
        and e["response"]["openrouter_metadata"]["endpoints"]["available"][0]["model"] == OTHER_MINI
    ]
    after = [e for e in events if e["seq"] > stop["seq"]]
    assert not [e for e in after if e["kind"] in ("dispatch", "delivered")]
    assert not [e for e in events if e["kind"] == "delivered" and e["ticket"] == stop["ticket"]]
    # Every helper still in flight at the stop was settled and listed; none was delivered.
    drained = {e["ticket"] for e in after if e["kind"] == "drained"}
    assert drained == {d["ticket"] for d in failure["drained"]}
    assert drained == {e["ticket"] for e in after if e["kind"] == "provider_response"}
    tickets = tickets_of(live_dir, outcome["run_id"])
    assert len(tickets) == made[0].dispatches  # No duplicate or extra request.
    assert {r["state"] for r in tickets.values()} == {"reconciled"}  # Mismatched cost kept.


def registered(monkeypatch, run_ids, **fault):
    cfg = config()
    entry = {
        "status": "confirmed",
        "description": "synthetic",
        "run_ids": run_ids,
        "reason": "inconsistent_usage_details",
        "fixed_in_tag": cfg["stage_tag"],
        **fault,
    }
    monkeypatch.setattr(live, "config", lambda: {**cfg, "harness_faults": {"HF-T": entry}})


def test_harness_fault_retry_rules(live_dir, scores, monkeypatch):
    fake_attempt(live_dir, 1)
    live.record_review(1, live_dir)
    first = run(live_dir, 2, texts=HELPER_ONCE, replies=[None, r02_helper(cost=0.0003), None])
    out = LOCAL / "runs" / first["run_id"]
    assert first["status"] == "resource_censored" and first["stop_class"] == "cost_untrusted"
    record = read_json(live_dir / "ledger.json")
    assert record["stop"] == "inconsistent_usage_details"
    assert record["runs"][first["run_id"]]["stop"] == "inconsistent_usage_details"  # Saved now.
    _, result = check_pack(first, "R02-S1-PAIRS-7-RLM")
    assert result["usage_anomalies"][0]["cost_verified"] is False
    assert result["censoring"]["stop_class"] == "cost_untrusted"
    kept = [folder_hashes(out), folder_hashes(Path(first["evidence_pack"]))]
    registered(monkeypatch, [first["run_id"]])
    with pytest.raises(PermissionError, match="stopped"):  # The ledger must be reconciled.
        run(live_dir, 2, retry_harness_fault="HF-T", read_key=forbidden)
    (ticket,) = [
        t for t, r in tickets_of(live_dir, first["run_id"]).items() if r["state"] != "reconciled"
    ]
    live.operator_reconcile(ticket, "0.0003", "synthetic Activity page", live_dir)
    refusals = [
        ({}, PermissionError, "no automatic retry"),
        ({"retry_pre_model_refusal": True}, PermissionError, "never retried"),
        (
            {"retry_harness_fault": "HF-T", "retry_zero_dispatch": True},
            ValueError,
            "Choose one",
        ),
        ({"retry_harness_fault": "HF-X"}, PermissionError, "not a registered harness fault"),
    ]
    for options, error, match in refusals:
        with pytest.raises(error, match=match):
            run(live_dir, 2, read_key=forbidden, **options)
    registered(monkeypatch, [first["run_id"]], fixed_in_tag="focused-benchmark-pilot-v9")
    with pytest.raises(PermissionError, match="is fixed in focused-benchmark-pilot-v9"):
        run(live_dir, 2, retry_harness_fault="HF-T", read_key=forbidden)
    registered(monkeypatch, [first["run_id"]], reason="wall_clock")
    with pytest.raises(PermissionError, match="stopped with inconsistent_usage_details"):
        run(live_dir, 2, retry_harness_fault="HF-T", read_key=forbidden)
    registered(monkeypatch, ["another-run"])
    with pytest.raises(PermissionError, match="not a run HF-T affected"):
        run(live_dir, 2, retry_harness_fault="HF-T", read_key=forbidden)
    registered(monkeypatch, [first["run_id"]])
    with pytest.raises(PermissionError, match="Available credits"):  # Funding still required.
        run(live_dir, 2, retry_harness_fault="HF-T", read_balance=lambda: "1")
    assert locks(live_dir) == ["01-earlier-a1.json", "02-pairs-7-rlm-a1.json"]
    second = run(
        live_dir,
        2,
        texts=HELPER_ONCE,
        replies=[None, r02_helper(), None],
        retry_harness_fault="HF-T",
    )
    assert second["status"] == "completed" and second["attempt"] == 2
    retry = second["retry"]
    assert (retry["retry_of"], retry["reason"], retry["fault"]) == (
        first["run_id"],
        "harness_fault",
        "HF-T",
    )
    assert [e["run_id"] for e in retry["earlier_attempts"]] == [first["run_id"]]
    check_pack(second, "R02-S1-PAIRS-7-RLM-A2", visualizer=True)
    # The first attempt, its pack and its costs are untouched.
    assert [folder_hashes(out), folder_hashes(Path(first["evidence_pack"]))] == kept
    assert Decimal(tickets_of(live_dir, first["run_id"])[ticket]["spent"]) == Decimal("0.0003")
    registered(monkeypatch, [first["run_id"], second["run_id"]])
    with pytest.raises(PermissionError, match="one harness-fault retry"):
        run(live_dir, 2, retry_harness_fault="HF-T", read_key=forbidden)


# v1.7: a campaign ledger save that Windows refuses is retried, briefly and visibly


def persistent(directory):
    ledger = live.PersistentLedger(
        directory / "ledger.json", live.campaign_limits(config()), {"created_utc": "test"}
    )
    ledger.save()
    return ledger


def refuse_ledger_replace(monkeypatch, refused):
    """Path.replace onto ledger.json raises PermissionError on the calls numbered in `refused`
    (all calls if None), as Windows did once in the full suite. Other files are untouched."""
    original = Path.replace
    calls = []

    def replace(self, target):
        if Path(target).name == "ledger.json":
            calls.append(self.name)
            if refused is None or len(calls) in refused:
                raise PermissionError(13, "Access is denied (synthetic)", str(self))
        return original(self, target)

    monkeypatch.setattr(Path, "replace", replace)
    return calls


def mini_reply(cost="0.000125"):
    usage = {
        "prompt_tokens": 100,
        "completion_tokens": 50,
        "total_tokens": 150,
        "cost": cost,
        "is_byok": False,
        "prompt_tokens_details": {"cached_tokens": 0},
        "completion_tokens_details": {"reasoning_tokens": 10},
    }
    return {"id": "gen-test", "model": "openai/gpt-5-mini", "choices": [], "usage": usage}


def admitted(directory):
    ledger = persistent(directory)
    ledger.start("run")
    return ledger, ledger.admit("run", "openai/gpt-5-mini", 2539, CAP)


def test_a_refused_ledger_save_is_retried_without_repeating_accounting(tmp_path, monkeypatch):
    ledger, ticket = admitted(tmp_path)
    sleeps, rows, others = [], [], []
    monkeypatch.setattr(live.time, "sleep", sleeps.append)

    def other_thread_tries_the_lock():
        taken = ledger.lock.acquire(blocking=False)
        others.append(taken)
        if taken:
            ledger.lock.release()

    def sink(row):
        rows.append(row)
        probe = threading.Thread(target=other_thread_tries_the_lock)
        probe.start()
        probe.join()

    ledger.save_retry_sinks.append(sink)
    calls = refuse_ledger_replace(monkeypatch, {1, 2})
    ledger.reconcile(ticket, mini_reply())
    assert calls == ["ledger.json.tmp"] * 3 and sleeps == [0.05, 0.1]
    assert [(r["attempt"], r["delay_seconds"]) for r in rows] == [(1, 0.05), (2, 0.1)]
    assert all(r["error"].startswith("PermissionError: [Errno 13] Access is denied") for r in rows)
    assert others == [False, False]  # The ledger lock was held throughout the retries.
    saved = read_json(tmp_path / "ledger.json")
    assert saved["tickets"] == ledger.snapshot()["tickets"]  # The state already in memory.
    assert saved["tickets"][ticket]["state"] == "reconciled"
    assert Decimal(saved["tickets"][ticket]["spent"]) == Decimal("0.000125")  # Counted once.
    assert ledger.runs["run"]["tokens"] == 150 and len(ledger.tickets) == 1
    assert not (tmp_path / "ledger.json.tmp").exists()


def test_a_ledger_save_that_keeps_failing_stops_after_1_55_s_and_fails_closed(
    tmp_path, monkeypatch
):
    ledger, ticket = admitted(tmp_path)
    before = (tmp_path / "ledger.json").read_bytes()
    sleeps, rows = [], []
    monkeypatch.setattr(live.time, "sleep", sleeps.append)
    ledger.save_retry_sinks.append(rows.append)
    calls = refuse_ledger_replace(monkeypatch, None)
    with pytest.raises(PermissionError, match="synthetic"):
        ledger.reconcile(ticket, mini_reply())
    assert len(calls) == 6 and sleeps == list(live.SAVE_RETRY_DELAYS)
    assert sum(sleeps) == pytest.approx(1.55) and [r["attempt"] for r in rows] == [1, 2, 3, 4, 5]
    assert not (tmp_path / "ledger.json.tmp").exists()  # The temporary file is removed.
    assert (tmp_path / "ledger.json").read_bytes() == before  # The last good save stands.
    monkeypatch.undo()
    # Fail closed: the reservation on disk is still open, so the next load stops the campaign.
    reloaded = live.load_ledger(tmp_path, config(), persist=False)
    assert reloaded.tickets[ticket]["state"] == "usage_unknown"
    assert reloaded.stopped == "unreconciled_after_run_end"


def test_only_a_permission_error_is_retried(tmp_path, monkeypatch):
    ledger, ticket = admitted(tmp_path)
    rows = []
    ledger.save_retry_sinks.append(rows.append)

    def replace(self, target):
        raise FileNotFoundError(2, "synthetic", str(self))

    monkeypatch.setattr(Path, "replace", replace)
    with pytest.raises(FileNotFoundError):
        ledger.reconcile(ticket, mini_reply())
    assert rows == []


def test_a_retried_save_during_a_run_is_in_the_host_record_and_console(live_dir, monkeypatch):
    fake_attempt(live_dir, 1)
    live.record_review(1, live_dir)
    calls = refuse_ledger_replace(monkeypatch, {2})  # The save after the first admission.
    outcome = run(live_dir, 2, texts=HELPER_PROGRAM)
    assert outcome["status"] == "completed" and len(calls) > 2
    out = LOCAL / "runs" / outcome["run_id"]
    events = evidence.jsonl(out / "host.jsonl")
    (retried,) = [e for e in events if e["kind"] == "ledger_save_retried"]
    assert (retried["attempt"], retried["delay_seconds"]) == (1, 0.05)
    assert retried["error"].startswith("PermissionError")
    console = (Path(outcome["evidence_pack"]) / "console.txt").read_text(encoding="utf-8")
    assert "Campaign ledger save retried: attempt 1 failed (PermissionError" in console
    saved = read_json(live_dir / "ledger.json")
    states = {r["state"] for r in saved["tickets"].values() if r["run_id"] == outcome["run_id"]}
    assert states == {"reconciled"}
    assert not (live_dir / "ledger.json.tmp").exists()
