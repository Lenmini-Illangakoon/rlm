"""Small deterministic verification, never a model reasoning experiment."""

import json
import random
import socket
from decimal import Decimal
from pathlib import Path

import pytest

from experiments.focused_benchmark.accounting import AdmissionDenied, Ledger, Limits, input_bounds
from experiments.focused_benchmark.common import LOCAL, ROOT, config, read_json, sha
from experiments.focused_benchmark.evaluate import check_vendor, pair_score, score_row
from experiments.focused_benchmark.runner import (
    ScriptedProvider,
    encoding,
    run_isolated,
    scan_exports,
)


def test_pins_and_sample_selection():
    check_vendor()
    samples = read_json(ROOT / "samples.json")
    assert read_json(ROOT / "sources.json")["longcot_hf_github_equality"]
    for domain, details in samples["populations"].items():
        population = read_json(LOCAL / f"gold/{domain}.json")
        chosen = random.Random(20261210).sample(sorted(population, key=lambda q: q["id"]), 5)
        assert [q["id"] for q in chosen] == details["selected_ids"]
        assert details["pilot_id"] == details["selected_ids"][0]
        for q in chosen:
            public = read_json(LOCAL / f"inputs/{domain}/{q['id']}.json")
            assert set(public) == {"domain", "id", "context", "query"}
            assert (
                sha(json.dumps(public, sort_keys=True, ensure_ascii=False).encode())
                == details["input_sha256"][q["id"]]
            )
    assert {k: v["eligible_count"] for k, v in samples["populations"].items()} == {
        "pairs": 20,
        "math": 102,
        "cs": 100,
    }


def test_pinned_pair_scorer_edges():
    gold = ["(1, 2)", "(2, 3)"]
    assert pair_score(gold, "(1, 2)\n(2, 3)\n(1, 2)")["score"] == 1
    assert pair_score(gold, "(2, 1)")["score"] == 0
    assert pair_score(gold, "nonsense")["score"] == 0
    assert pair_score(gold, "(1, 2)")["score"] == pytest.approx(2 / 3)
    assert pair_score([], "")["score"] == 0  # Pinned author behaviour, not repaired.


def test_math_unresolved_and_no_judge(monkeypatch):
    from experiments.focused_benchmark.vendor.longcot._verify import _math

    def forbidden(**kwargs):
        raise AssertionError("Paid judge invoked")

    monkeypatch.setattr(_math, "_gemini_fallback_judge", forbidden)

    def row(answer):
        return {
            "id": "fixture",
            "prompt": "fixture",
            "problem": {"template": "linear"},
            "answer": answer,
            "template": "linear",
        }

    assert score_row("math", row(["1/2"]), "solution = [0.5]")["status"] == "correct"
    assert score_row("math", row(["1"]), "solution = [2]")["status"] == "incorrect"
    assert score_row("math", row(["all integers"]), "unparseable prose")["status"] == "unresolved"


@pytest.mark.parametrize(
    "template,answer,correct,wrong",
    [
        ("HM", {"x": 1}, 'solution = {"x":1}', 'solution = {"x":2}'),
        ("CodeTrace", 42, "solution = 42", "solution = 41"),
        ("Backprop", [1, 2], "solution = [1,2]", "solution = [2,1]"),
    ],
)
def test_cs_scoring(template, answer, correct, wrong):
    row = {
        "id": "fixture",
        "prompt": "fixture",
        "problem": {"template": template},
        "template": template,
        "answer": answer,
    }
    assert score_row("cs", row, correct)["score"] == 1
    assert score_row("cs", row, wrong)["score"] == 0


def test_accounting_details_and_unknown_usage():
    ledger = Ledger(Limits(run_usd="0.10", campaign_usd="0.10"))
    ledger.start("one")
    ticket = ledger.admit("one", "openai/gpt-5", 100, 100)
    response = ScriptedProvider(["answer"])({"model": "openai/gpt-5"})
    response["usage"]["completion_tokens_details"]["reasoning_tokens"] = 100
    response["usage"]["cost"] = "0"
    ledger.reconcile(ticket, response)
    assert ledger.runs["one"]["tokens"] == 200
    assert ledger.exposure() == Decimal(0)
    with pytest.raises(ValueError):
        ledger.reconcile(ticket, response)
    ticket = ledger.admit("one", "openai/gpt-5", 100, 100)
    with pytest.raises(AdmissionDenied):
        ledger.reconcile(ticket, {"usage": {}})
    assert ledger.exposure() > 0
    with pytest.raises(AdmissionDenied):
        ledger.admit("one", "openai/gpt-5", 100, 100)


@pytest.mark.parametrize(
    "limits,reason",
    [
        (Limits(run_usd="0"), "run_budget"),
        (Limits(campaign_usd="0"), "campaign_budget"),
        (Limits(requests=0), "request_limit"),
        (Limits(tokens=1), "total_token_reservation"),
        (Limits(seconds=0), "wall_clock"),
    ],
)
def test_stop_before_dispatch(limits, reason):
    ledger = Ledger(limits)
    ledger.start("one")
    with pytest.raises(AdmissionDenied, match=reason):
        ledger.admit("one", "openai/gpt-5", 100, 100)
    assert not ledger.tickets


def test_campaign_counts_outstanding_requests():
    ledger = Ledger(Limits(run_usd="1", campaign_usd="0.002"))
    ledger.start("a")
    ledger.start("b")
    ledger.admit("a", "openai/gpt-5", 100, 100)
    with pytest.raises(AdmissionDenied, match="campaign_budget"):
        ledger.admit("b", "openai/gpt-5", 100, 100)


def test_fixed_context_capacity():
    count, bound = input_bounds(
        read_json(LOCAL / "inputs/context-32768.json")["context"], encoding()
    )
    assert count < 270000 and bound <= 272000


def test_v1_5_changes_only_the_retry_policy_tag_and_hf_03_over_v1_4():
    cfg = config()
    assert cfg["provider_concurrency"] == 8
    assert cfg["proposed_limits"]["requests"] == {"rlm": 1200, "plain": 64}
    assert cfg["request_advisory_seconds"] == {"pairs": 600, "math": 600, "cs": 600}
    assert set(cfg["harness_faults"]) == {"HF-01", "HF-02", "HF-03"}
    assert cfg["harness_faults"]["HF-01"]["fixed_in_tag"] == "focused-benchmark-pilot-v1.3"
    hf02 = cfg["harness_faults"]["HF-02"]
    assert hf02["fixed_in_tag"] == "focused-benchmark-pilot-v1.4"
    assert cfg["harness_faults"]["HF-03"]["fixed_in_tag"] == "focused-benchmark-pilot-v1.5"
    assert cfg["stage_tag"] == "focused-benchmark-pilot-v1.8"
    assert hf02["reason"] == "IncompleteRead" and hf02["attribution"] == "strongly_supported"
    assert hf02["run_ids"] == ["live-03-math-dag_first_easy_2-plain-a1-20261212T041150Z-cfd3aebd"]
    assert cfg["provider"] == {"allow_fallbacks": False, "require_parameters": True}
    assert cfg["provider_only"] == {
        "openai/gpt-5": ["azure"],
        "openai/gpt-5-mini": ["azure"],
        "openai/gpt-5.2": ["openai"],
    }
    assert cfg["served_snapshots"] == {
        "openai/gpt-5": "openai/gpt-5-2025-08-07",
        "openai/gpt-5-mini": "openai/gpt-5-mini-2025-08-07",
        "openai/gpt-5.2": "openai/gpt-5.2-20251211",
    }
    models = {m[k] for m in cfg["models"].values() for k in ("root", "helper")}
    assert set(cfg["provider_only"]) == set(cfg["served_snapshots"]) == models
    rest = {
        k: v
        for k, v in cfg.items()
        if k
        not in {
            "provider",
            "provider_only",
            "served_snapshots",
            "stage_tag",
            "harness_faults",
            "request_advisory_seconds",
            "provider_error_retry",
            "not_run_positions",  # v1.7: new key.
            "environment_fault_rule",  # v1.8: new key.
        }
    }
    # v1.3 values set back to v1.2's: the rest must hash exactly as before.
    rest["provider_concurrency"] = 1
    rest["proposed_limits"] = {**rest["proposed_limits"], "requests": 64}
    # v1.7 values set back to v1.6's: only the RLM output cap, the stage gate and the reviews.
    assert (cfg["proposed_limits"]["output_tokens"], cfg["approved_max_stage"]) == (65536, 2)
    assert cfg["review_after_runs"] == [1, 2, 4, 8, 10, 12]
    assert cfg["not_run_positions"] == [7, 9, 11, 13, 15, 17]
    rest["proposed_limits"] = {**rest["proposed_limits"], "output_tokens": 32768}
    rest["approved_max_stage"] = 1
    rest["review_after_runs"] = [1, 2, 4]
    assert cfg["warning"].startswith("Stage 1 approved on 2026-12-11 and closed. v1.7")
    rest["warning"] = (
        "Stage 1 approved on 2026-12-11: up to $18 actual spending, campaign ledger ceiling $18, "
        "runs only from the clean commit tagged stage_tag via live.py. Later stages need "
        "approved_max_stage, stage_tag and approved_spending_usd changed and a new tag. The $85 "
        "full-investigation ceiling remains provisional."
    )
    # The same hash of v1.1's config.json without "provider" and "stage_tag": models, limits,
    # deadlines, caps, sampling, gates and every other value are unchanged.
    assert sha(json.dumps(rest, sort_keys=True).encode()) == (
        "f73e8e37750b9a9c8a9372d2951affda223d8239f2da8c67adcc1f2f8f010c8f"
    )


def test_live_gate_and_scanner(tmp_path):
    cfg = config()
    assert cfg["live_enabled"] is True
    assert cfg["approved_spending_usd"] == cfg["proposed_limits"]["pilot_usd"] == "18"
    assert cfg["approved_max_stage"] == 2
    assert cfg["stage_tag"] == "focused-benchmark-pilot-v1.8"
    assert cfg["review_after_runs"] == [1, 2, 4, 8, 10, 12]
    assert cfg["proposed_limits"]["run_usd"] == {"pairs": "2", "math": "4.50", "cs": "4.50"}
    with pytest.raises(PermissionError, match="not authorized"):
        run_isolated({}, lambda body: None)
    secret = "synthetic-canary-only"
    (tmp_path / "trace.json").write_text(secret, encoding="utf-8")
    assert scan_exports(tmp_path, synthetic_secrets=[secret]) == [
        {"path": "trace.json", "status": "possible_secret"}
    ]


@pytest.fixture(scope="module")
def stage():
    from experiments.focused_benchmark.isolation import build_stage, close_stage

    item = build_stage()
    try:
        yield item
    finally:
        close_stage(item)


PROGRAMS = {
    "simple": [
        "```repl\nprint(context)\n```",
        '```repl\nanswer["content"]="42"\nanswer["ready"]=True\n```',
    ],
    "helper": [
        "```repl\nx=llm_query('plain')\nprint(x)\n```",
        "helper result",
        '```repl\nanswer["content"]=x\nanswer["ready"]=True\n```',
    ],
    "recursive": [
        "```repl\nx=rlm_query('child',context='child data')\nprint(x)\n```",
        "```repl\nx=rlm_query('leaf',context='leaf data')\nanswer['content']=x\nanswer['ready']=True\n```",
        "leaf result",
        "```repl\nanswer['content']=x\nanswer['ready']=True\n```",
    ],
    "error": [
        "```repl\n1/0\n```",
        "```repl\nanswer['content']='recovered'\nanswer['ready']=True\n```",
    ],
    "truncation": [
        "```repl\nprint('x'*30000)\n```",
        "```repl\nanswer['content']='done'\nanswer['ready']=True\n```",
    ],
    "batch": [
        "```repl\nx=llm_query_batched(['same','same'])\nprint(x)\n```",
        "same result",
        "same result",
        "```repl\nanswer['content']=str(x)\nanswer['ready']=True\n```",
    ],
    "default": ["```repl\nprint('unfinished')\n```", "default final answer"],
}


@pytest.mark.parametrize("name", list(PROGRAMS))
def test_observation_equivalence(stage, name):
    cfg = config()
    if name == "default":
        cfg = {**cfg, "max_iterations": 1}
    results = []
    for enabled in (False, True):
        provider = ScriptedProvider(PROGRAMS[name])
        result = run_isolated(
            {
                "context": "public fixture",
                "query": "fixture task",
                "domain": "pairs",
                "config": cfg,
                "instrumented": enabled,
            },
            provider,
            stage=stage,
        )
        response = result["worker"]["response"]
        assert response is not None and response["ok"], response
        results.append((response["result"]["response"], provider.calls, result))
    assert results[0][0] == results[1][0]
    assert results[0][1] == results[1][1]
    directory = Path(results[1][2]["directory"])
    events = [
        json.loads(line)
        for line in (directory / "worker.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert {"node_start", "python_start", "python_result", "actual_return"} <= {
        e["kind"] for e in events
    }
    if name == "recursive":
        assert {"genuine_recursive", "depth_limit_plain"} <= {
            e.get("route") for e in events if e["kind"] == "recursive_dispatch"
        }
        assert any(e.get("parent_node") for e in events if e["kind"] == "node_start")
    if name == "error":
        assert any("ZeroDivisionError" in e.get("stderr", "") for e in events)
    if name == "truncation":
        assert any(len(e.get("stdout", "")) > 20000 for e in events)
        assert any("chars...]" in json.dumps(call) for call in results[1][1])
    if name == "default":
        assert any(
            e["kind"] == "finalization_path" and e["path"] == "_default_answer" for e in events
        )
    assert not scan_exports(directory)


def test_os_boundary(stage):
    from experiments.focused_benchmark.isolation import launch, prepare_work

    outside = LOCAL / "synthetic-protected-canary.txt"
    outside.write_text("synthetic-private-ground-truth", encoding="utf-8")
    gold = next((LOCAL / "gold").glob("*.json"))
    code = f"""
import ctypes, os, pathlib, socket, subprocess
result = {{}}
for key, path in {{'canary': {str(outside)!r}, 'gold': {str(gold)!r}, 'history': 'D:/iit/4th Year/FYP/RLM/rlm/experiments/CROSS_CAMPAIGN_EXPERIMENTAL_EVIDENCE.md'}}.items():
    try:
        pathlib.Path(path).read_bytes()
        result[key] = 'ACCESSIBLE'
    except PermissionError:
        result[key] = 'denied'
k = ctypes.WinDLL('kernel32', use_last_error=True)
k.CreateFileW.restype = ctypes.c_void_p
handle = k.CreateFileW({str(outside)!r}, 0x80000000, 1, None, 3, 0, None)
result['native_read_denied'] = handle == ctypes.c_void_p(-1).value
result['parent_secret_absent'] = 'FOCUSED_SYNTHETIC_SECRET' not in os.environ
try:
    subprocess.run([str(pathlib.Path(os.__file__).parent.parent / 'python.exe'), '-c', 'pass'], check=True)
    result['child_process'] = 'allowed'
except OSError:
    result['child_process'] = 'denied'
try:
    s = socket.socket()
    s.settimeout(1)
    s.connect(('127.0.0.1', PORT))
    s.close()
    result['host_network'] = 'allowed'
except OSError:
    result['host_network'] = 'denied'
"""
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        code = code.replace("PORT", str(server.getsockname()[1]))
        record = launch(prepare_work(stage), {"operation": "probe", "code": code}, timeout=15)
    assert record["response"]["ok"], record
    assert record["response"]["result"] == {
        "canary": "denied",
        "gold": "denied",
        "history": "denied",
        "native_read_denied": True,
        "parent_secret_absent": True,
        "child_process": "denied",
        "host_network": "denied",
    }


def test_external_deadline(stage):
    from experiments.focused_benchmark.isolation import launch, prepare_work

    item = prepare_work(stage)
    with pytest.raises(TimeoutError):
        launch(item, {"operation": "probe", "code": "while True: pass"}, timeout=2)
    assert not (Path(item["work"]) / "response.json").exists()


def test_plain_baseline_and_restricted_evaluator():
    from experiments.focused_benchmark.data import load_task, plain_prompt
    from experiments.focused_benchmark.evaluate import evaluate
    from experiments.focused_benchmark.runner import run_plain

    task_id = read_json(ROOT / "samples.json")["populations"]["math"]["pilot_id"]
    task = load_task("math", task_id)
    assert plain_prompt(task) == task["query"]
    result = run_plain(task, ScriptedProvider(["unparseable fixture answer"]))
    assert result["response"] == "unparseable fixture answer"
    verdict = evaluate("math", task_id, result["response"])
    assert verdict["status"] == "unresolved" and verdict["score"] is None
    assert verdict["paid_fallback_enabled"] is False


def test_labelled_context_never_enters_public_input():
    public = read_json(LOCAL / "inputs/context-32768.json")["context"]
    assert "|| Label:" not in public
    private = read_json(LOCAL / "gold/context-with-labels.json")["context"]
    assert "|| Label:" in private


def test_broker_denial_retains_observed_prefix(stage):
    ledger = Ledger(Limits(run_usd="0"))
    provider = ScriptedProvider(["must not dispatch"])
    with pytest.raises(AdmissionDenied, match="run_budget"):
        run_isolated(
            {"context": "public fixture", "query": "fixture", "domain": "pairs"},
            provider,
            stage=stage,
            ledger=ledger,
        )
    assert provider.calls == []


def test_native_serializer_is_not_called_by_snapshot():
    from experiments.focused_benchmark.observation import snapshot

    class Tricky:
        def __repr__(self):
            raise AssertionError("Observer invoked user repr")

    assert snapshot(Tricky()) == {"unobserved": "non-builtin value"}
    assert snapshot(float("nan")) == {"unobserved": "non-finite float"}


def test_prepared_http_transport_is_closed_before_key_access(closed_config):
    from experiments.focused_benchmark.provider_transport import OpenRouterHTTP

    def forbidden():
        raise AssertionError("Credential supplier must not be called")

    transport = OpenRouterHTTP(forbidden)
    with pytest.raises(PermissionError, match="not been approved"):
        transport({})
    with pytest.raises(PermissionError, match="not been approved"):
        run_isolated({}, transport)


def test_selected_canonical_answers_score_correctly():
    samples = read_json(ROOT / "samples.json")
    for domain, details in samples["populations"].items():
        rows = {row["id"]: row for row in read_json(LOCAL / f"gold/{domain}.json")}
        for task_id in details["selected_ids"]:
            row = rows[task_id]
            output = (
                "\n".join(row["answer"])
                if domain == "pairs"
                else "solution = [" + ", ".join(row["answer"]) + "]"
                if domain == "math"
                else "solution = " + json.dumps(row["answer"])
            )
            assert score_row(domain, row, output)["score"] == 1


def test_shared_ledger_respects_stricter_run_and_time_caps():
    clock = [0]
    ledger = Ledger(Limits(run_usd="4.50", seconds=3600), clock=lambda: clock[0])
    ledger.start("pairs", run_usd="2", seconds=1800)
    assert ledger.runs["pairs"]["ceiling_usd"] == "2"
    assert ledger.runs["pairs"]["deadline"] == 1800
    with pytest.raises(AdmissionDenied, match="run_budget"):
        ledger.admit("pairs", "openai/gpt-5.2", 272000, 125000)


def test_selected_answers_in_separate_restricted_evaluator():
    from experiments.focused_benchmark.isolation import (
        build_stage,
        close_stage,
        launch,
        prepare_work,
    )

    cases = []
    for domain, details in read_json(ROOT / "samples.json")["populations"].items():
        rows = {row["id"]: row for row in read_json(LOCAL / f"gold/{domain}.json")}
        for task_id in details["selected_ids"]:
            row = rows[task_id]
            output = (
                "\n".join(row["answer"])
                if domain == "pairs"
                else "solution = [" + ", ".join(row["answer"]) + "]"
                if domain == "math"
                else "solution = " + json.dumps(row["answer"])
            )
            cases.append({"domain": domain, "task": row, "output": output})
    item = build_stage(evaluator=True)
    try:
        result = launch(prepare_work(item), {"operation": "evaluate", "cases": cases}, timeout=30)
        assert result["response"]["ok"], result
        assert len(result["response"]["result"]) == 15
        assert all(row["score"] == 1 for row in result["response"]["result"])
    finally:
        close_stage(item)


def test_python_sources_prune_local_and_cache(tmp_path):
    from experiments.focused_benchmark.common import python_sources

    for relative in (
        "a.py",
        "pkg/b.py",
        "pkg/c.txt",
        ".local/staging/x.py",
        "pkg/__pycache__/d.py",
        "pkg/.local/e.py",
    ):
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / relative).write_text("", encoding="utf-8")
    filtered = {
        p
        for p in tmp_path.rglob("*.py")
        if not {".local", "__pycache__"} & set(p.relative_to(tmp_path).parts)
    }
    assert set(python_sources(tmp_path)) == filtered == {tmp_path / "a.py", tmp_path / "pkg/b.py"}
