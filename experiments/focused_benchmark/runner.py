"""Host broker with a prepared HTTP seam; live dispatch only through the config gates."""

import importlib.metadata
import json
import re
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from .accounting import (
    AdmissionDeferred,
    AdmissionDenied,
    Ledger,
    Limits,
    ResourceStopped,
    input_bounds,
    messages,
    price,
)
from .common import LOCAL, REPO, ROOT, config, python_sources, read_json, sha, write_json


class ScriptedProvider:
    """Predetermined completions, with explicitly synthetic usage and cost."""

    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def __call__(self, body):
        self.calls.append(body)
        text = next(self.responses)
        incoming, outgoing = 100, 100
        return {
            "id": "fake-" + uuid.uuid4().hex,
            "model": body["model"],
            "provider": "offline-scripted",
            "choices": [
                {"finish_reason": "stop", "message": {"role": "assistant", "content": text}}
            ],
            "usage": {
                "prompt_tokens": incoming,
                "completion_tokens": outgoing,
                "total_tokens": incoming + outgoing,
                "completion_tokens_details": {"reasoning_tokens": 40},
                "prompt_tokens_details": {"cached_tokens": 0},
                "cost": str(price(body["model"], incoming, outgoing)),
            },
            "synthetic_only": True,
        }


def require_transport(transport):
    from .provider_transport import OpenRouterHTTP

    if isinstance(transport, ScriptedProvider):
        return
    if isinstance(transport, OpenRouterHTTP):
        transport.authorize()  # Closed gates fail here, before key access.
        return
    raise PermissionError("Live execution is not authorized or enabled")


def require_campaign_budget(transport, ledger):
    if not isinstance(transport, ScriptedProvider):
        approved = transport.authorize()["approved_spending_usd"]
        if Decimal(ledger.limits.campaign_usd) > Decimal(approved):
            raise PermissionError("Ledger ceiling exceeds approved spending")


def require_run_funding(transport, ledger, run_cap, credits):
    """Fail closed before a live run; never fetch a balance or discover credentials."""
    if isinstance(transport, ScriptedProvider):
        return None
    require_campaign_budget(transport, ledger)
    if credits is None or credits.get("source") not in {
        "provider_balance",
        "operator_verified_balance",
    }:
        raise PermissionError("Fresh verified available credits required before run admission")
    checked = datetime.fromisoformat(credits["verified_utc"])
    age = (datetime.now(UTC) - checked).total_seconds()
    available = Decimal(str(credits["available_usd"]))
    if not available.is_finite() or not 0 <= age <= 300:
        raise PermissionError("Invalid or stale available-credit evidence")
    cap = Decimal(run_cap)
    reserved = sum((r["reserved"] for r in ledger.tickets.values()), Decimal(0))
    approved = Decimal(transport.authorize()["approved_spending_usd"])
    if min(approved, Decimal(ledger.limits.campaign_usd)) - ledger.exposure() < cap:
        raise PermissionError("Authorized remaining budget cannot cover the configured run cap")
    if available - reserved < cap:
        raise PermissionError(
            "Available credits cannot cover the configured run cap and reservations"
        )
    return {
        "source": credits["source"],
        "verified_utc": credits["verified_utc"],
        "available_usd": str(available),
        "run_cap_usd": str(cap),
        "outstanding_reservations_usd": str(reserved),
    }


def record_run_admission(transport, ledger, run_cap, credits, directory):
    try:
        return require_run_funding(transport, ledger, run_cap, credits)
    except PermissionError as exc:
        write_json(
            directory / "failure.json",
            {
                "status": "operationally_blocked",
                "stop_class": "gate",
                "reason": str(exc),
                "dispatches": 0,
                "ledger": ledger.snapshot(),
            },
        )
        raise


AUTH_STATUSES = (401, 403)
# Refusals before any model work that the operator may retry (at most 3 attempts per run).
RETRYABLE_REFUSALS = (
    "auth_rejected",
    "provider_unavailable",
    "payment_required",
    "rate_limited",
    "provider_error",
)
STANDARD_TIERS = (None, "default", "standard")


class HostBlocked(RuntimeError):
    """A host stop recorded as infrastructure_blocked. Host-only; never model feedback."""

    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason


def routing_failure(error: dict) -> bool:
    metadata = error.get("metadata") or {}
    message = str(error.get("message", ""))
    return bool(metadata.get("failed_routing_step")) or "No allowed providers" in message


def refusal_reason(response, *, first: bool) -> str | None:
    """Why a reply refused the request before any model work; None if not such a refusal.

    Only replies with no usage and no choices qualify. HTTP 402, 429 and 5xx count only on a
    run's first request; later in a run they stay resource-censoring stops.
    """
    if not isinstance(response, dict) or response.get("usage") or response.get("choices"):
        return None
    status = response.get("http_status")
    error = response.get("error") if isinstance(response.get("error"), dict) else {}
    if status in AUTH_STATUSES:
        return "auth_rejected"
    if status == 404 and routing_failure(error):
        return "provider_unavailable"
    if status == 400 and "content_filter" in json.dumps(error):
        return "content_filtered"  # Content-dependent: recorded, never retried.
    if first and status == 402:
        return "payment_required"
    if first and status == 429:
        return "rate_limited"
    if first and isinstance(status, int) and 500 <= status <= 599:
        return "provider_error"
    return None


def provider_for(model: str, configuration: dict) -> dict:
    """The routing block for one model: its allowed providers plus the shared flags."""
    return {"only": configuration["provider_only"][model], **configuration["provider"]}


def slug(name) -> str:
    return str(name).lower().replace(" ", "-")


def served_identity(response) -> dict:
    """Who served a reply, from the fields OpenRouter returns with metadata enabled."""
    endpoints = ((response.get("openrouter_metadata") or {}).get("endpoints") or {}).get(
        "available"
    ) or []
    selected = [e for e in endpoints if e.get("selected")]
    choices = response.get("choices") or []
    return {
        "provider": response.get("provider"),
        "selected_provider": selected[0].get("provider") if len(selected) == 1 else None,
        "snapshot": selected[0].get("model") if len(selected) == 1 else None,
        "service_tier": response.get("service_tier"),
        "finish_reason": choices[0].get("finish_reason") if choices else None,
    }


def check_identity(response, model: str, configuration: dict) -> None:
    """Stop if a reply came from an unapproved provider, snapshot or service tier."""
    identity = served_identity(response)
    allowed = configuration["provider_only"][model]
    if (
        slug(identity["provider"]) not in allowed
        or slug(identity["selected_provider"]) not in allowed
        or identity["snapshot"] != configuration["served_snapshots"][model]
        or identity["service_tier"] not in STANDARD_TIERS
    ):
        raise HostBlocked(
            "provider_identity_mismatch",
            f"Reply for {model} served by {identity['selected_provider']} "
            f"{identity['snapshot']} (tier {identity['service_tier']}), not as approved",
        )


def screen_reply(response, ticket, ledger, *, first: bool, live: bool, model: str, cfg: dict):
    """Classify a provider reply before it can reach the model or the evaluator."""
    reason = refusal_reason(response, first=first)
    if reason is not None:
        ledger.unknown(ticket, reason)  # No usage: the operator confirms the cost.
        raise HostBlocked(reason, f"Provider refused the request (HTTP {response['http_status']})")
    ledger.reconcile(ticket, response)
    if live:
        check_identity(response, model, cfg)  # After reconciliation, so the cost is kept.


def failure_status(exc: BaseException) -> str:
    if isinstance(exc, HostBlocked):
        return "infrastructure_blocked"
    if isinstance(exc, (AdmissionDenied, TimeoutError)):
        return "resource_censored"
    return "infrastructure_failed"


# Why a run stopped, by reason; statuses stay as in v1.2 so earlier records remain comparable.
STOP_CLASSES = {
    "cost_untrusted": (
        "missing_usage_or_cost",
        "invalid_cost",
        "inconsistent_usage_details",
        "transport_or_accounting_failure",
        "plain_transport_failure",
        "unreconciled_after_run_end",
    ),
    "budget_or_resource": (
        "request_limit",
        "total_token_reservation",
        "run_budget",
        "campaign_budget",
        "input_capacity",
        "reservation_exceeded",
        "memory_limit",
    ),
    "deadline": ("wall_clock", "request_timeout"),
    "identity": ("provider_identity_mismatch",),
    "provider_refusal": (
        "auth_rejected",
        "provider_unavailable",
        "content_filtered",
        "payment_required",
        "rate_limited",
        "provider_error",
    ),
    "safety": ("model_or_token_bound",),
}


def stop_class(reason) -> str:
    """The family of a stop reason; anything unlisted is a harness or infrastructure failure."""
    return next((c for c, reasons in STOP_CLASSES.items() if reason in reasons), "infrastructure")


def dispatch(transport, body, ledger, run_id, trace=None, advisory=None):
    """Send one request, bounded only by the run's absolute deadline (v1.4: no per-request limit).

    `advisory` (seconds) is diagnostic only: it is compared with the elapsed time after the
    request ends, and never cuts, delays or changes the request."""
    trace = {} if trace is None else trace
    deadline = ledger.runs[run_id]["deadline"]
    remaining = deadline - ledger.clock()
    trace.update(run_remaining_seconds=round(remaining, 3), advisory_seconds=advisory)
    if remaining <= 0:
        raise ResourceStopped("wall_clock")
    started = time.monotonic()
    try:
        if isinstance(transport, ScriptedProvider):
            return transport(body)
        return transport(body, deadline=deadline, clock=ledger.clock, trace=trace)
    except TimeoutError as exc:
        # The run deadline arrived during the request: resource_censored, stop class deadline.
        raise ResourceStopped(
            "request_timeout",
            timeout_seconds=round(remaining, 3),
            ticket=trace.get("ticket"),
            original_exception=trace.get("exception", type(exc).__name__),
        ) from exc
    finally:
        trace["elapsed_seconds"] = round(time.monotonic() - started, 3)
        trace["advisory_exceeded"] = advisory is not None and trace["elapsed_seconds"] > advisory


def manifest(request, directory):
    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "safe.directory=" + REPO.as_posix(), "-C", str(REPO), *args], text=True
        ).strip()

    return {
        "run_id": request["run_id"],
        "created_utc": datetime.now(UTC).isoformat(),
        "mode": "offline-scripted",
        "live_authorized": False,
        "source_commit": git("rev-parse", "HEAD"),
        "dirty": bool(git("status", "--porcelain")),
        "official_commit": config()["official_commit"],
        "config": request["config"],
        "config_sha256": sha((ROOT / "config.json").read_bytes()),
        "source_manifest_sha256": sha((ROOT / "sources.json").read_bytes()),
        "sample_manifest_sha256": sha((ROOT / "samples.json").read_bytes()),
        "experiment_lock_sha256": sha((ROOT / "requirements.lock").read_bytes()),
        "official_lock_sha256": sha((REPO / "uv.lock").read_bytes()),
        "source_hashes": {
            p.relative_to(REPO).as_posix(): sha(p.read_bytes())
            for base in (REPO / "rlm", ROOT)
            for p in python_sources(base)
        },
        "benchmark_sources": read_json(ROOT / "sources.json")["revisions"]
        if (ROOT / "sources.json").exists()
        else None,
        "domain": request.get("domain"),
        "task_id": request.get("task_id"),
        "input_sha256": sha(
            json.dumps(
                {k: request.get(k) for k in ("context", "query")},
                sort_keys=True,
                ensure_ascii=False,
            ).encode()
        ),
        "python": __import__("sys").version,
        "packages": {d.metadata["Name"]: d.version for d in importlib.metadata.distributions()},
        "events": "Worker sequence is causal within a worker; host dispatch order is separate.",
        "directory": str(directory),
        "pilot_tag": request.get("pilot_tag"),
        "frozen_tag": None,
    }


def encoding():
    import os

    import tiktoken

    # Library cache placement only; this does not configure model behaviour.
    os.environ["TIKTOKEN_CACHE_DIR"] = str(LOCAL / "tokenizer")
    return tiktoken.get_encoding("o200k_base")


def provider_body(request, configuration):
    allowed = {m[k] for m in configuration["models"].values() for k in ("root", "helper")}
    if (
        set(request) != {"request_id", "model", "prompt", "sampling_args", "node", "action", "slot"}
        or request["model"] not in allowed
    ):
        raise ValueError("Unexpected worker request")
    args = request["sampling_args"]
    if (
        set(args) != {"max_tokens", "reasoning_effort", "seed"}
        or args["max_tokens"] != 32768
        or args["reasoning_effort"] not in {"medium", "high"}
        or args["seed"] != 20261210
    ):
        raise ValueError("Worker changed provisional sampling configuration")
    model = request["model"]
    return {
        "model": model,
        "messages": messages(request["prompt"]),
        "max_completion_tokens": args["max_tokens"],
        "reasoning_effort": args["reasoning_effort"],
        "seed": args["seed"],
        "provider": provider_for(model, configuration),
    }


class HostDispatch:
    """Bounded concurrent provider dispatch for one isolated run.

    The thread that calls poll and drain does all admission, screening, accounting and delivery;
    pool threads only call the transport. Requests are admitted one at a time in inbox order, each
    against every reservation already outstanding, so all limits hold with requests in flight. A
    request that fits only once in-flight requests are reconciled waits; it never stops the run.
    """

    def __init__(self, request, transport, ledger, *, work, out, emit, enc):
        self.request, self.transport, self.ledger = request, transport, ledger
        self.run_id = request["run_id"]
        self.work, self.out, self.emit, self.enc = work, out, emit, enc
        self.concurrency = request["config"]["provider_concurrency"]
        # Diagnostic only (v1.4): compared with each request's elapsed time after it ends.
        self.advisory = request["config"]["request_advisory_seconds"][
            request.get("domain", "pairs")
        ]
        self.pool = ThreadPoolExecutor(max_workers=self.concurrency, thread_name_prefix="provider")
        self.seen = set()  # Inbox files read, whether admitted yet or still queued.
        self.queued = []  # Read and not yet admitted, in inbox order.
        self.flight = {}  # Dispatched future -> (ticket, request_id, model, first).
        self.waiting = None  # The limit an admission waits on, if any.
        self.drained = []

    def deadline_passed(self) -> bool:
        return self.ledger.clock() >= self.ledger.runs[self.run_id]["deadline"]

    def poll(self):
        if self.deadline_passed():
            raise ResourceStopped("wall_clock")
        self.collect()
        self.read_inbox()
        self.admit()

    def read_inbox(self):
        from .isolation import read_worker_file, strict_json

        for path in sorted((self.work / "inbox").glob("*.json")):
            if path.stem in self.seen:
                continue
            if not re.fullmatch("[0-9a-f]{32}", path.stem):
                raise ValueError("Invalid mailbox identifier")
            row = strict_json(read_worker_file(path, 32 * 1024 * 1024))
            if row["request_id"] != path.stem:
                raise ValueError("Mailbox identity mismatch")
            body = provider_body(row, self.request["config"])
            count, bound = input_bounds(row["prompt"], self.enc)
            self.seen.add(path.stem)
            self.queued.append((path.stem, row, body, count, bound))

    def admit(self):
        while self.queued and len(self.flight) < self.concurrency:
            stem, row, body, count, bound = self.queued[0]
            try:
                ticket = self.ledger.admit(
                    self.run_id,
                    body["model"],
                    bound,
                    body["max_completion_tokens"],
                    estimated_input=count,
                )
            except AdmissionDeferred as wait:
                if self.waiting != stem:
                    self.waiting = stem
                    self.emit(
                        "admission_deferred",
                        request_id=stem,
                        limit=str(wait),
                        in_flight=len(self.flight),
                    )
                return
            self.queued.pop(0)
            self.waiting = None
            first = sum(r["run_id"] == self.run_id for r in self.ledger.tickets.values()) == 1
            self.emit(
                "dispatch",
                ticket=ticket,
                request_id=stem,
                body=body,
                correlation={k: row[k] for k in ("node", "action", "slot")},
                input_estimate=count,
                input_upper_bound=bound,
                in_flight=len(self.flight) + 1,
            )
            write_json(self.out / "ledger.json", self.ledger.snapshot())
            # "sub_call": a helper or a recursive child call; the mailbox row does not say which.
            trace = {"ticket": ticket, "role": "root" if row["action"] is None else "sub_call"}
            future = self.pool.submit(
                dispatch, self.transport, body, self.ledger, self.run_id, trace, self.advisory
            )
            self.flight[future] = (ticket, stem, body["model"], first, trace)

    def settle(self, future):
        """Screen and account one finished request; raises on a stop."""
        ticket, stem, model, first, trace = self.flight.pop(future)
        try:
            response = future.result()
            self.emit("provider_response", ticket=ticket, response=response, request=trace)
            screen_reply(
                response,
                ticket,
                self.ledger,
                first=first,
                live=not isinstance(self.transport, ScriptedProvider),
                model=model,
                cfg=self.request["config"],
            )
        except BaseException:
            if self.ledger.tickets[ticket]["state"] != "reconciled":
                self.ledger.unknown(ticket, "transport_or_accounting_failure")
            self.emit("request_failed", ticket=ticket, request_id=stem, request=trace)
            raise
        return ticket, response

    def collect(self):
        """Deliver finished requests in admission order; the worker restores prompt order."""
        done = sorted((f for f in self.flight if f.done()), key=lambda f: self.flight[f][0])
        for future in done:
            stem = self.flight[future][1]
            ticket, response = self.settle(future)
            if self.deadline_passed():
                raise ResourceStopped("wall_clock")
            write_json(self.out / "ledger.json", self.ledger.snapshot())
            temporary = self.work / "outbox" / (stem + ".tmp")
            write_json(temporary, response)
            temporary.replace(temporary.with_suffix(".json"))
            self.emit("delivered", ticket=ticket, request_id=stem)

    def drain(self):
        """After a stop or the worker's exit: admit nothing more, settle every in-flight request
        (each ends by its own deadline-bounded timeout) and deliver none."""
        self.queued.clear()
        while self.flight:
            future = min(self.flight, key=lambda f: self.flight[f][0])
            wait([future])
            ticket, stem = self.flight[future][:2]
            try:
                self.settle(future)
                error = None
            except Exception as exc:  # Recorded on the ticket and here; the first stop stands.
                error = getattr(exc, "reason", type(exc).__name__)
            state = self.ledger.tickets[ticket]["state"]
            self.drained.append({"ticket": ticket, "state": state, "error": error})
            self.emit("drained", ticket=ticket, request_id=stem, state=state, error=error)
        write_json(self.out / "ledger.json", self.ledger.snapshot())


def run_isolated(request, transport, *, stage=None, ledger=None, timeout=30, credits=None):
    require_transport(transport)
    from .isolation import (
        build_stage,
        close_stage,
        launch,
        prepare_work,
        read_worker_file,
        verify_stage,
    )

    request = {
        **request,
        "operation": "runtime",
        "run_id": request.get("run_id", "offline-" + uuid.uuid4().hex),
        "config": request.get("config", config()),
    }
    out = LOCAL / "runs" / request["run_id"]
    out.mkdir(parents=True, exist_ok=False)
    identity = manifest(request, out)
    identity["mode"] = "offline-scripted" if isinstance(transport, ScriptedProvider) else "live"
    identity["live_authorized"] = not isinstance(transport, ScriptedProvider)
    write_json(out / "manifest.json", identity)
    proposed = request["config"]["proposed_limits"]
    ledger = ledger or Ledger(
        Limits(
            run_usd=proposed["run_usd"][request.get("domain", "pairs")],
            campaign_usd=proposed["campaign_usd"],
            requests=proposed["requests"]["rlm"],
            tokens=proposed["total_tokens"],
            seconds=timeout,
        )
    )
    timeout = min(timeout, proposed["seconds"][request.get("domain", "pairs")])
    funding = record_run_admission(
        transport, ledger, proposed["run_usd"][request.get("domain", "pairs")], credits, out
    )
    ledger.start(
        request["run_id"],
        run_usd=proposed["run_usd"][request.get("domain", "pairs")],
        seconds=min(timeout, proposed["seconds"][request.get("domain", "pairs")]),
        requests=proposed["requests"]["rlm"],
    )
    write_json(
        out / "actual-limits.json",
        {
            "limits": ledger.limits.__dict__,
            "request_limit": ledger.runs[request["run_id"]]["request_limit"],
            "provider_concurrency": request["config"]["provider_concurrency"],
            "external_timeout_seconds": timeout,
            "request_deadline": "the run's absolute deadline (v1.4; no per-request limit)",
            "request_advisory_seconds": request["config"]["request_advisory_seconds"][
                request.get("domain", "pairs")
            ],
            "memory_limit_bytes": 2 * 1024**3,
            "run_admission": funding,
            "mode": "synthetic_only" if isinstance(transport, ScriptedProvider) else "live",
            "live_spending_authorized": not isinstance(transport, ScriptedProvider),
        },
    )
    enc = encoding()
    host_events = []

    def emit(kind, **data):
        row = {
            "seq": len(host_events) + 1,
            "monotonic_ns": time.perf_counter_ns(),
            "kind": kind,
            **data,
        }
        with (out / "host.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        host_events.append(row)

    result = None
    own_stage = stage is None
    stage = stage or build_stage()
    work = None
    host = HostDispatch(request, transport, ledger, work=None, out=out, emit=emit, enc=enc)
    try:
        stage = prepare_work(stage)
        work = host.work = Path(stage["work"])
        verify_stage(stage)
        remaining = ledger.runs[request["run_id"]]["deadline"] - ledger.clock()
        result = launch(
            stage, {**request, "deadline_seconds": remaining}, timeout=remaining, poll=host.poll
        )
        host.drain()  # A worker that exits with requests in flight never receives them.
        write_json(out / "result.json", result)
        return {
            "worker": result,
            "host_events": host_events,
            "ledger": ledger.snapshot(),
            "directory": str(out),
        }
    except BaseException as exc:
        host.drain()
        reason = getattr(
            exc, "reason", str(exc) if isinstance(exc, AdmissionDenied) else type(exc).__name__
        )
        ledger.stop_run(request["run_id"], reason)
        write_json(
            out / "failure.json",
            {
                "status": failure_status(exc),
                "stop_class": stop_class(reason),
                "type": type(exc).__name__,
                "reason": reason,
                "resources": getattr(exc, "resources", {}),
                "elapsed_seconds": timeout
                - max(0, ledger.runs[request["run_id"]]["deadline"] - ledger.clock()),
                "drained": host.drained,
                "ledger": ledger.snapshot(),
            },
        )
        raise
    finally:
        try:
            host.pool.shutdown()
            if work is not None and (work / "events.jsonl").exists():
                (out / "worker.jsonl").write_bytes(
                    read_worker_file(work / "events.jsonl", 64 * 1024 * 1024)
                )
            write_json(out / "ledger.json", ledger.snapshot())
        finally:
            if own_stage:
                close_stage(stage)


def scan_exports(directory: Path, *, synthetic_secrets=()):
    findings = []
    patterns = [
        re.compile(r"sk-or-v1-[A-Za-z0-9]{16,}"),
        re.compile(r"(?i)Bearer\s+[A-Za-z0-9._-]{16,}"),
    ]
    for path in directory.rglob("*"):
        if path.is_file():
            data = path.read_text(encoding="utf-8")
            if any(secret and secret in data for secret in synthetic_secrets) or any(
                pattern.search(data) for pattern in patterns
            ):
                findings.append(
                    {"path": path.relative_to(directory).as_posix(), "status": "possible_secret"}
                )
    return findings


def run_plain(
    task: dict, transport, *, ledger=None, credits=None, run_id=None, pilot_tag=None
) -> dict:
    """One direct inference over the same public task, subject to the live gates."""
    from .data import plain_prompt

    require_transport(transport)
    cfg = config()
    domain = task["domain"]
    model = cfg["models"][domain]
    run_id = run_id or "offline-plain-" + uuid.uuid4().hex
    out = LOCAL / "runs" / run_id
    out.mkdir(parents=True, exist_ok=False)
    request = {
        "run_id": run_id,
        "config": cfg,
        "context": task["context"],
        "query": task["query"],
        "domain": domain,
        "task_id": task["id"],
        "pilot_tag": pilot_tag,
    }
    record = manifest(request, out)
    record["condition"] = "plain"
    record["mode"] = "offline-scripted" if isinstance(transport, ScriptedProvider) else "live"
    record["live_authorized"] = not isinstance(transport, ScriptedProvider)
    write_json(out / "manifest.json", record)
    body = {
        "model": model["root"],
        "messages": [{"role": "user", "content": plain_prompt(task)}],
        "max_completion_tokens": cfg["proposed_limits"]["plain_output_tokens"],
        "reasoning_effort": model["reasoning_effort"],
        "seed": cfg["sampling_seed"],
        "provider": provider_for(model["root"], cfg),
    }
    ledger = ledger or Ledger(
        Limits(
            run_usd=cfg["proposed_limits"]["plain_run_usd"][domain],
            campaign_usd=cfg["proposed_limits"]["campaign_usd"],
            requests=1,
        )
    )
    funding = record_run_admission(
        transport, ledger, cfg["proposed_limits"]["plain_run_usd"][domain], credits, out
    )
    ledger.start(
        run_id,
        run_usd=cfg["proposed_limits"]["plain_run_usd"][domain],
        seconds=cfg["proposed_limits"]["seconds"][domain],
        requests=cfg["proposed_limits"]["requests"]["plain"],
    )
    advisory = cfg["request_advisory_seconds"][domain]
    write_json(
        out / "run-admission.json",
        {
            "funding": funding,
            # This run's own limits (v1.4); the campaign ledger's maxima are kept separately.
            "limits": {
                "run_usd": ledger.runs[run_id]["ceiling_usd"],
                "requests": ledger.runs[run_id]["request_limit"],
                "output_tokens": body["max_completion_tokens"],
                "seconds": cfg["proposed_limits"]["seconds"][domain],
                "request_deadline": "the run's absolute deadline (v1.4; no per-request limit)",
                "request_advisory_seconds": advisory,
            },
            "campaign_limits": ledger.limits.__dict__,
        },
    )
    write_json(out / "request.json", body)
    ticket = None
    trace = {"ticket": None, "role": "plain"}
    try:
        count, bound = input_bounds(body["messages"], encoding())
        ticket = ledger.admit(
            run_id, body["model"], bound, body["max_completion_tokens"], estimated_input=count
        )
        trace["ticket"] = ticket
        write_json(out / "ledger.json", ledger.snapshot())
        response = dispatch(transport, body, ledger, run_id, trace, advisory)
        write_json(out / "response.json", response)
        screen_reply(
            response,
            ticket,
            ledger,
            first=True,  # A plain run sends one request.
            live=not isinstance(transport, ScriptedProvider),
            model=body["model"],
            cfg=cfg,
        )
        if ledger.clock() >= ledger.runs[run_id]["deadline"]:
            raise ResourceStopped("wall_clock")
    except BaseException as exc:
        if ticket is not None and ledger.tickets[ticket]["state"] != "reconciled":
            ledger.unknown(ticket, "plain_transport_failure")
        reason = getattr(
            exc, "reason", str(exc) if isinstance(exc, AdmissionDenied) else type(exc).__name__
        )
        ledger.stop_run(run_id, reason)
        write_json(
            out / "failure.json",
            {
                "status": failure_status(exc),
                "stop_class": stop_class(reason),
                "type": type(exc).__name__,
                "reason": reason,
                "resources": getattr(exc, "resources", {}),
                "request": trace,
                "ledger": ledger.snapshot(),
            },
        )
        raise
    finally:
        if ticket is not None:
            state = ledger.tickets[ticket]["state"]
            write_json(out / "request-diagnostics.json", {**trace, "accounting_state": state})
        write_json(out / "ledger.json", ledger.snapshot())
    return {
        "response": response["choices"][0]["message"]["content"],
        "directory": str(out),
        "ledger": ledger.snapshot(),
    }


def execute_offline_task(
    domain: str, task_id: str, condition: str, responses: list, *, ledger: Ledger
) -> dict:
    """Prepared end-to-end path; synthetic outputs never count as benchmark runs."""
    from .data import load_task
    from .evaluate import evaluate

    task = load_task(domain, task_id)
    provider = ScriptedProvider(responses)
    if condition == "plain":
        result = run_plain(task, provider, ledger=ledger)
        answer = result["response"]
    elif condition == "rlm":
        result = run_isolated({**task, "task_id": task_id}, provider, ledger=ledger)
        response = result["worker"]["response"]
        if response is None or not response["ok"]:
            raise RuntimeError("RLM failed operationally; no task correctness verdict")
        answer = response["result"]["response"]
    else:
        raise ValueError("Condition must be plain or rlm")
    result["evaluation"] = evaluate(domain, task_id, answer)
    write_json(Path(result["directory"]) / "independent-evaluation.json", result["evaluation"])
    return result
