"""Offline checks of the live entry point. Completions, keys and balances are synthetic."""

import hashlib
import json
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

KEY = "synthetic-live-key-0123456789abcdef"
TAG = "focused-benchmark-pilot-v1.1"
PREFIX = "offline-live-check"
RLM_PROGRAM = [
    "```repl\nprint(len(context))\n```",
    "```repl\nanswer['content']='(1, 2)'\nanswer['ready']=True\n```",
]


REJECTED = {"error": {"message": "User not found.", "code": 401}, "http_status": 401}


class ScriptedLive(OpenRouterHTTP):
    """The real gate and key-supplier path with scripted completions; never opens a socket."""

    def __init__(self, key_supplier, texts, *, key_status=200, reply=None):
        super().__init__(key_supplier)
        self.scripted = ScriptedProvider(texts)
        self.key_status = key_status
        self.reply = reply  # A fixed provider reply, such as an authentication rejection.
        self.key_checks = 0
        self.dispatches = 0

    def check_key(self):
        self.authorize()
        assert self.key_supplier() == KEY
        self.key_checks += 1
        return self.key_status

    def __call__(self, body, *, timeout=None):
        self.authorize()
        assert self.key_supplier() == KEY
        self.dispatches += 1
        return dict(self.reply) if self.reply is not None else self.scripted(body)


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
    **overrides,
):
    entry = live.run_order()[position - 1]
    made = [] if transports is None else transports

    def factory(supplier):
        made.append(ScriptedLive(supplier, list(texts), key_status=key_status, reply=reply))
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
    assert [r for r in order if r["stage"] <= config()["approved_max_stage"]] == order[:6]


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
        (7, [], {}, PermissionError, "Stage 2 is not approved"),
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
    key_check = read_json(live_dir / "locks" / "01-pairs-7-plain-a1.json")["key_check"]
    assert key_check["endpoint"] == "/api/v1/key" and key_check["http_status"] == 200
    assert outcome["key_source"] == "prompt"
    assert read_json(out / "outcome.json")["key_source"] == "prompt"
    assert transports[0].key_checks == 1 and transports[0].dispatches == 1
    assert not (live_dir / "active.lock").exists()
    assert transports[0].key_supplier() == ""
    pack, result = check_pack(outcome, "R01-S1-PAIRS-7-PLAIN")
    assert (pack / "output.txt").read_text(encoding="utf-8") == "(1, 2)"
    assert read_json(pack / "evaluation.json") == read_json(out / "independent-evaluation.json")
    assert result["requests"] == {"provider_requests": 1, "reconciled": 1, "usage_unknown": 0}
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
    second = run(live_dir, 1, retry_zero_dispatch=True)
    retry = {"retry_of": first["run_id"], "reason": "zero_provider_dispatches", "dispatches": 0}
    assert second["status"] == "completed" and second["attempt"] == 2 and second["retry"] == retry
    assert read_json(live_dir / "locks" / "01-pairs-7-plain-a2.json")["retry"] == retry
    _, result = check_pack(second, "R01-S1-PAIRS-7-PLAIN-A2")
    assert result["retry"] == retry
    with pytest.raises(PermissionError, match="already been used"):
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
        write_json(out / "failure.json", {"status": "resource_censored", "reason": "request_limit"})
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


@pytest.mark.parametrize(
    "reply,expected",
    [
        (REJECTED, True),
        ({"error": {"code": 403}, "http_status": 403}, True),
        ({**REJECTED, "usage": {"prompt_tokens": 1, "completion_tokens": 0, "cost": 0}}, False),
        ({**REJECTED, "choices": [{"message": {"content": "x"}}]}, False),
        ({"error": {"code": 402}, "http_status": 402}, False),
        ({"error": {"code": 429}, "http_status": 429}, False),
        ({"choices": [], "http_status": 200}, False),
        (None, False),
    ],
)
def test_only_401_or_403_without_usage_is_an_auth_rejection(reply, expected):
    assert runner.auth_rejected(reply) is expected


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


def test_auth_rejected_plain_run_is_infrastructure_blocked(live_dir):
    outcome = run(live_dir, 1, reply=REJECTED)
    out = LOCAL / "runs" / outcome["run_id"]
    assert outcome["status"] == "infrastructure_blocked" and outcome["evaluation"] is None
    failure = read_json(out / "failure.json")
    assert (failure["status"], failure["reason"]) == ("infrastructure_blocked", "auth_rejected")
    assert read_json(out / "response.json") == REJECTED
    assert read_json(live_dir / "ledger.json")["stop"] == "auth_rejected"
    # The cost stays unknown until the operator confirms it on the Activity page.
    assert [row["state"] for row in tickets_of(live_dir, outcome["run_id"]).values()] == [
        "usage_unknown"
    ]
    _, result = check_pack(outcome, "R01-S1-PAIRS-7-PLAIN")
    assert result["censoring"] == {
        "censored": False,
        "category": "infrastructure_blocked",
        "reason": "auth_rejected",
        "resources": {},
    }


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


def retry_after_auth_rejection(live_dir, first, earlier_status):
    """Operator confirms no charge, then the single auth_rejected retry; returns the retry."""
    earlier = LOCAL / "runs" / first["run_id"]
    (ticket,) = tickets_of(live_dir, first["run_id"])
    with pytest.raises(PermissionError, match="stopped"):
        run(live_dir, 1, retry_auth_rejected=True, read_key=forbidden)
    live.operator_reconcile(ticket, "0", "Activity page: not charged", live_dir)
    with pytest.raises(PermissionError, match="no automatic retry"):
        run(live_dir, 1, read_key=forbidden)
    with pytest.raises(PermissionError, match="never retried"):
        run(live_dir, 1, retry_zero_dispatch=True, read_key=forbidden)
    before = folder_hashes(earlier)
    second = run(live_dir, 1, retry_auth_rejected=True)
    expected = {
        "retry_of": first["run_id"],
        "reason": "auth_rejected",
        "dispatches": 1,
        "rejections": [{"ticket": ticket, "http_status": 401}],
        "earlier_recorded_status": earlier_status,
        "corrected_status": "infrastructure_blocked",
        "corrected_reason": "auth_rejected",
    }
    assert second["status"] == "completed" and second["attempt"] == 2
    assert second["retry"] == expected
    assert read_json(live_dir / "locks" / "01-pairs-7-plain-a2.json")["retry"] == expected
    pack, result = check_pack(second, "R01-S1-PAIRS-7-PLAIN-A2")
    assert result["retry"] == expected
    assert "reason auth_rejected" in (pack / "summary.md").read_text(encoding="utf-8")
    assert folder_hashes(earlier) == before  # The earlier records are never rewritten.
    with pytest.raises(PermissionError, match="already been used"):
        run(live_dir, 1, retry_auth_rejected=True, read_key=forbidden)
    return second


def test_single_retry_after_auth_rejection(live_dir, scores):
    first = run(live_dir, 1, reply=REJECTED)
    retry_after_auth_rejection(live_dir, first, "infrastructure_blocked")


def test_auth_retry_accepts_a_run_recorded_before_the_fix(live_dir, scores, monkeypatch):
    original = runner.auth_rejected
    monkeypatch.setattr(runner, "auth_rejected", lambda response: False)  # As run 1 was recorded.
    first = run(live_dir, 1, reply=REJECTED)
    failure = read_json(LOCAL / "runs" / first["run_id"] / "failure.json")
    assert first["status"] == "resource_censored"
    assert failure["reason"] == "missing_usage_or_cost"
    monkeypatch.setattr(runner, "auth_rejected", original)
    retry_after_auth_rejection(live_dir, first, "resource_censored")


@pytest.mark.parametrize(
    "reply",
    [None, {**REJECTED, "usage": {"prompt_tokens": 5, "completion_tokens": 0, "cost": 0.0001}}],
)
def test_auth_retry_refused_when_the_provider_may_have_worked(live_dir, scores, reply):
    first = run(live_dir, 1, reply=reply)
    assert all(r["state"] == "reconciled" for r in tickets_of(live_dir, first["run_id"]).values())
    with pytest.raises(ValueError, match="Choose one"):
        run(live_dir, 1, retry_auth_rejected=True, retry_zero_dispatch=True, read_key=forbidden)
    with pytest.raises(PermissionError, match="never retried"):
        run(live_dir, 1, retry_auth_rejected=True, read_key=forbidden)
    assert locks(live_dir) == ["01-pairs-7-plain-a1.json"]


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
