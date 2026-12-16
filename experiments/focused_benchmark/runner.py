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


class ProviderErrorStop(RuntimeError):
    """A host stop after an eligible provider error that was not, or could not be, retried (v1.5).

    Provider-triggered: never a model or execution-strategy outcome. Host-only; never model
    feedback. The reasons are listed in STOP_CLASSES."""

    def __init__(self, reason: str, **resources):
        super().__init__(reason)
        self.reason = reason
        self.resources = resources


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


def eligible_provider_error(response, cfg) -> dict | None:
    """The one transient provider-error shape that v1.5 retries; None for every other reply.

    Observed once: OpenAI via OpenRouter, R04-A1 request-00031. Every condition must hold:
    HTTP 200; a provider named in `verified_providers`; exactly one choice with finish_reason
    "error", no native finish reason, a structured `error` object, and null or empty content,
    with no refusal, tool call or content-filter indication; an integer error code in
    `transient_codes`; an error type, if one is given, in `transient_error_types`; and no
    top-level error that disagrees. Anything else, including a transient label next to an
    excluded status such as 401, 402, 403, 429 or 4xx, is not eligible and keeps its existing
    behaviour. Output-token exhaustion (finish_reason length), refusals, content filtering,
    empty successful replies, partial-content errors and unrecognised shapes are all excluded.
    """
    policy = cfg["provider_error_retry"]
    if not isinstance(response, dict) or response.get("http_status") != 200:
        return None
    if response.get("provider") not in policy["verified_providers"]:
        return None
    choices = response.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        return None
    choice = choices[0]
    error, message = choice.get("error"), choice.get("message")
    if choice.get("finish_reason") != "error" or choice.get("native_finish_reason") is not None:
        return None
    if not isinstance(error, dict) or not isinstance(message, dict):
        return None
    if message.get("content") not in (None, ""):
        return None
    if message.get("refusal") or message.get("tool_calls") or message.get("function_call"):
        return None
    if "content_filter" in json.dumps(error) or "content_filter" in json.dumps(
        response.get("error")
    ):
        return None
    code, metadata = error.get("code"), error.get("metadata")
    if type(code) is not int or code not in policy["transient_codes"]:
        return None
    if metadata is not None and not isinstance(metadata, dict):
        return None
    error_type = None if metadata is None else metadata.get("error_type")
    if error_type is not None and error_type not in policy["transient_error_types"]:
        return None
    top = response.get("error")
    if top is not None and not (isinstance(top, dict) and top.get("code") == code):
        return None
    return {"code": code, "error_type": error_type, "provider": response["provider"]}


EXPECTED_ZERO_CHARGE = {
    "cost_details.upstream_inference_cost differs from cost",
    "cost differs from the documented basis at RATES",
}


def annotate_provider_error(ledger, ticket, response, shape):
    """Record an eligible error on its ticket. Spending stays the reported usage.cost.

    The upstream cost is kept as diagnostic metadata only. A zero reported cost with a nonzero
    upstream cost is labelled as expected for this error shape, but only when it is the sole
    accounting problem found; any other discrepancy keeps its unlabelled host warning."""
    usage = response.get("usage") or {}
    upstream = (usage.get("cost_details") or {}).get("upstream_inference_cost")
    with ledger.lock:
        row = ledger.tickets[ticket]
        row["provider_error"] = dict(shape)
        row["upstream_inference_cost"] = None if upstream is None else str(upstream)
        zero = usage.get("cost") is not None and Decimal(str(usage["cost"])) == 0
        if not (zero and upstream is not None and Decimal(str(upstream)) > 0):
            return
        for warning in ledger.warnings:
            if warning.get("ticket") == ticket and warning["kind"] == "cost_check_mismatch":
                if set(warning["problems"]) <= EXPECTED_ZERO_CHARGE:
                    warning["expected"] = "eligible_provider_error_zero_charge"
                    row["charged_cost_observation"] = (
                        "zero reported cost with nonzero upstream cost on an eligible provider "
                        "error; spent is the reported usage.cost"
                    )


def link_retry(ledger, ticket, retry_of, attempt):
    """Record on a retry's own ticket which ticket it retries (v1.5)."""
    with ledger.lock:
        ledger.tickets[ticket]["retry_of"] = retry_of
        ledger.tickets[ticket]["retry_attempt"] = attempt


def retry_refusal(policy, *, request_retries, run_retries, remaining, elapsed) -> str | None:
    """Why a retry may not be scheduled, or None. Checked in this order (v1.5)."""
    if request_retries >= policy["max_per_request"]:
        return "provider_error_after_retry"
    if run_retries >= policy["max_per_run"]:
        return "provider_retry_allowance_exhausted"
    if remaining < elapsed + policy["delay_seconds"]:
        return "provider_retry_insufficient_time"
    return None


def retry_stop(reason, **details):
    """A deadline stop for too little time; otherwise a provider-error stop."""
    return (ResourceStopped if reason == "provider_retry_insufficient_time" else ProviderErrorStop)(
        reason, **details
    )


def wait_out_delay(ledger, run_id, seconds, failed_elapsed):
    """A plain run's retry delay, counted against the run deadline; then the time recheck."""
    deadline = ledger.runs[run_id]["deadline"]
    until = ledger.clock() + seconds
    while ledger.clock() < until:
        if ledger.clock() >= deadline:
            raise ResourceStopped("wall_clock")
        time.sleep(min(0.05, max(0.0, until - ledger.clock())))
    remaining = deadline - ledger.clock()
    if remaining <= 0:
        raise ResourceStopped("wall_clock")
    if remaining < failed_elapsed:
        raise ResourceStopped(
            "provider_retry_insufficient_time",
            remaining_seconds=round(remaining, 3),
            failed_elapsed_seconds=failed_elapsed,
        )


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
    "deadline": ("wall_clock", "request_timeout", "provider_retry_insufficient_time"),
    "identity": ("provider_identity_mismatch",),
    "provider_refusal": (
        "auth_rejected",
        "provider_unavailable",
        "content_filtered",
        "payment_required",
        "rate_limited",
        "provider_error",
    ),
    "provider_error": ("provider_error_after_retry", "provider_retry_allowance_exhausted"),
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
        or args["max_tokens"] != configuration["proposed_limits"]["output_tokens"]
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
        # v1.5 provider-error recovery. Only the polling thread reads or writes these.
        self.policy = request["config"]["provider_error_retry"]
        self.pending = []  # Retries waiting out the delay, in scheduling order.
        self.logical = {}  # Request id -> {"tickets": [...], "retries": n}.
        self.retry_next = {}  # Request id -> its retry, from release until it is dispatched.
        self.retries = 0  # Retries scheduled in this run, pending and queued ones included.
        self.delivered = set()

    def deadline_passed(self) -> bool:
        return self.ledger.clock() >= self.ledger.runs[self.run_id]["deadline"]

    def poll(self):
        if self.deadline_passed():
            raise ResourceStopped("wall_clock")
        self.collect()
        self.read_inbox()
        self.release_pending()
        self.admit()

    def release_pending(self):
        """Move retries whose delay has passed to the front of the queue, in scheduling order."""
        now = self.ledger.clock()
        due = [p for p in self.pending if p["not_before"] <= now]
        self.pending = [p for p in self.pending if p["not_before"] > now]
        for item in reversed(due):
            self.queued.insert(0, item["job"])
            self.retry_next[item["stem"]] = item

    def check_retry_time(self, stem, meta):
        """Recheck the time immediately before a retry is admitted (v1.5)."""
        remaining = self.ledger.runs[self.run_id]["deadline"] - self.ledger.clock()
        if remaining < meta["failed_elapsed"]:
            reason = "wall_clock" if remaining <= 0 else "provider_retry_insufficient_time"
            self.emit(
                "provider_retry_refused",
                request_id=stem,
                retry_of=meta["retry_of"],
                reason=reason,
                refused_at="before_admission",
                failed_elapsed_seconds=meta["failed_elapsed"],
                remaining_seconds=round(remaining, 3),
            )
            raise ResourceStopped(
                reason,
                remaining_seconds=round(remaining, 3),
                failed_elapsed_seconds=meta["failed_elapsed"],
            )

    def schedule_retry(self, ticket, stem, job, shape, trace):
        """Schedule the one retry of an eligible provider error, or stop the run (v1.5)."""
        state = self.logical[stem]
        elapsed = trace["elapsed_seconds"]
        remaining = self.ledger.runs[self.run_id]["deadline"] - self.ledger.clock()
        refusal = retry_refusal(
            self.policy,
            request_retries=state["retries"],
            run_retries=self.retries,
            remaining=remaining,
            elapsed=elapsed,
        )
        if refusal is not None:
            self.emit(
                "provider_retry_refused",
                ticket=ticket,
                request_id=stem,
                reason=refusal,
                retries_used_run=self.retries,
                failed_elapsed_seconds=elapsed,
                remaining_seconds=round(remaining, 3),
                error=shape,
                request=trace,
            )
            raise retry_stop(
                refusal,
                ticket=ticket,
                failed_elapsed_seconds=elapsed,
                remaining_seconds=round(remaining, 3),
                retries_used_run=self.retries,
            )
        state["retries"] += 1
        self.retries += 1
        self.pending.append(
            {
                "stem": stem,
                "job": job,
                "retry_of": ticket,
                "attempt": state["retries"],
                "failed_elapsed": elapsed,
                "not_before": self.ledger.clock() + self.policy["delay_seconds"],
            }
        )
        trace["retry_scheduled"] = {
            "delay_seconds": self.policy["delay_seconds"],
            "failed_elapsed_seconds": elapsed,
            "remaining_seconds": round(remaining, 3),
        }
        self.emit(
            "provider_error_retry_scheduled",
            ticket=ticket,
            request_id=stem,
            retry_attempt=state["retries"],
            retries_used_run=self.retries,
            retries_allowed_run=self.policy["max_per_run"],
            delay_seconds=self.policy["delay_seconds"],
            error=shape,
            request=trace,
        )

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
            meta = self.retry_next.get(stem)
            if meta is not None:
                self.check_retry_time(stem, meta)
            try:
                ticket = self.ledger.admit(
                    self.run_id,
                    body["model"],
                    bound,
                    body["max_completion_tokens"],
                    estimated_input=count,
                )
            except AdmissionDenied as denied:
                if meta is not None:
                    self.emit(
                        "provider_retry_refused",
                        request_id=stem,
                        retry_of=meta["retry_of"],
                        reason=str(denied),
                        refused_at="resource_admission",
                    )
                raise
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
            self.retry_next.pop(stem, None)
            state = self.logical.setdefault(stem, {"tickets": [], "retries": 0})
            state["tickets"].append(ticket)
            if meta is not None:
                link_retry(self.ledger, ticket, meta["retry_of"], meta["attempt"])
            # Present only on a retry, so a first attempt's records are unchanged.
            extra = (
                {}
                if meta is None
                else {"retry_of": meta["retry_of"], "retry_attempt": meta["attempt"]}
            )
            self.emit(
                "dispatch",
                ticket=ticket,
                request_id=stem,
                body=body,
                correlation={k: row[k] for k in ("node", "action", "slot")},
                input_estimate=count,
                input_upper_bound=bound,
                in_flight=len(self.flight) + 1,
                **extra,
            )
            write_json(self.out / "ledger.json", self.ledger.snapshot())
            # "sub_call": a helper or a recursive child call; the mailbox row does not say which.
            trace = {
                "ticket": ticket,
                "role": "root" if row["action"] is None else "sub_call",
                **extra,
            }
            future = self.pool.submit(
                dispatch, self.transport, body, self.ledger, self.run_id, trace, self.advisory
            )
            self.flight[future] = (
                ticket,
                stem,
                body["model"],
                first,
                trace,
                (stem, row, body, count, bound),
            )

    def settle(self, future, *, retry=False):
        """Screen and account one finished request; raises on a stop.

        Returns (ticket, response), or (ticket, None) when the reply was an eligible provider
        error and a retry has been scheduled: nothing is delivered for that ticket. While
        draining (retry False) an eligible error is settled and never delivered."""
        ticket, stem, model, first, trace, job = self.flight.pop(future)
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
        shape = eligible_provider_error(response, self.request["config"])
        if shape is None:
            return ticket, response
        annotate_provider_error(self.ledger, ticket, response, shape)
        trace["provider_error"] = {"eligible": True, **shape}
        if not retry:
            self.emit(
                "provider_error_unretried",
                ticket=ticket,
                request_id=stem,
                reason="run_stopping",
                error=shape,
                request=trace,
            )
            return ticket, None
        self.schedule_retry(ticket, stem, job, shape, trace)
        return ticket, None

    def collect(self):
        """Deliver finished requests in admission order; the worker restores prompt order."""
        done = sorted((f for f in self.flight if f.done()), key=lambda f: self.flight[f][0])
        for future in done:
            stem = self.flight[future][1]
            ticket, response = self.settle(future, retry=True)
            if self.deadline_passed():
                raise ResourceStopped("wall_clock")
            write_json(self.out / "ledger.json", self.ledger.snapshot())
            if response is None:  # A retry is scheduled; the worker is still waiting.
                continue
            if stem in self.delivered:
                raise RuntimeError("Duplicate delivery")
            self.delivered.add(stem)
            temporary = self.work / "outbox" / (stem + ".tmp")
            write_json(temporary, response)
            temporary.replace(temporary.with_suffix(".json"))
            state = self.logical[stem]
            self.emit(
                "delivered",
                ticket=ticket,
                request_id=stem,
                **({"tickets": state["tickets"]} if state["retries"] else {}),
            )

    def drain(self):
        """After a stop or the worker's exit: admit nothing more, settle every in-flight request
        (each ends by its own deadline-bounded timeout) and deliver none."""
        self.queued.clear()
        for item in [*self.pending, *self.retry_next.values()]:
            self.emit(
                "provider_retry_abandoned", request_id=item["stem"], retry_of=item["retry_of"]
            )
        self.pending.clear()
        self.retry_next.clear()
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

    # v1.7: the campaign ledger (live.PersistentLedger) records each retried save here too.
    if hasattr(ledger, "save_retry_sinks"):
        ledger.save_retry_sinks.append(lambda row: emit("ledger_save_retried", **row))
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
    policy = cfg["provider_error_retry"]
    retried = 0  # Attempts that ended in an eligible provider error and were retried (v1.5).
    try:
        count, bound = input_bounds(body["messages"], encoding())
        while True:
            ticket = ledger.admit(
                run_id, body["model"], bound, body["max_completion_tokens"], estimated_input=count
            )
            trace["ticket"] = ticket
            if retried:
                link_retry(ledger, ticket, trace["retry_of"], retried)
            write_json(out / "ledger.json", ledger.snapshot())
            response = dispatch(transport, body, ledger, run_id, trace, advisory)
            write_json(out / "response.json", response)
            screen_reply(
                response,
                ticket,
                ledger,
                first=retried == 0,  # A plain run sends one request unless it is retried.
                live=not isinstance(transport, ScriptedProvider),
                model=body["model"],
                cfg=cfg,
            )
            shape = eligible_provider_error(response, cfg)
            if shape is None:
                break
            annotate_provider_error(ledger, ticket, response, shape)
            trace["provider_error"] = {"eligible": True, **shape}
            elapsed = trace["elapsed_seconds"]
            remaining = ledger.runs[run_id]["deadline"] - ledger.clock()
            refusal = retry_refusal(
                policy,
                request_retries=retried,
                run_retries=retried,
                remaining=remaining,
                elapsed=elapsed,
            )
            if refusal is not None:
                raise retry_stop(
                    refusal,
                    ticket=ticket,
                    failed_elapsed_seconds=elapsed,
                    remaining_seconds=round(remaining, 3),
                )
            retried += 1
            trace["retry_scheduled"] = {
                "delay_seconds": policy["delay_seconds"],
                "failed_elapsed_seconds": elapsed,
                "remaining_seconds": round(remaining, 3),
            }
            # The superseded reply moves aside, so response.json is only ever the final reply.
            (out / "response.json").replace(out / f"response-attempt-{retried}.json")
            write_json(
                out / f"request-diagnostics-attempt-{retried}.json",
                {**trace, "accounting_state": ledger.tickets[ticket]["state"]},
            )
            earlier, ticket = ticket, None
            trace = {"ticket": None, "role": "plain", "retry_of": earlier, "retry_attempt": retried}
            wait_out_delay(ledger, run_id, policy["delay_seconds"], elapsed)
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
