"""Operator-run live entry point: one approved benchmark run per call, never automatic."""

import argparse
import getpass
import json
import os
import statistics
import subprocess
import sys
import time
import uuid
import warnings
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import partial
from pathlib import Path

from .accounting import RATES, Ledger, Limits
from .common import LOCAL, REPO, ROOT, config, read_json, sha, write_json
from .connectivity import validate_entry
from .data import load_task
from .evaluate import evaluate
from .evidence import PACK_ROOT, build_pack, jsonl, label
from .provider_transport import OpenRouterHTTP
from .runner import (
    AUTH_STATUSES,
    RETRYABLE_REFUSALS,
    STANDARD_TIERS,
    eligible_provider_error,
    refusal_reason,
    require_run_funding,
    run_isolated,
    run_plain,
    scan_exports,
)

DOMAINS = ("pairs", "math", "cs")
CONDITIONS = ("plain", "rlm")
STAGE_TASKS = (1, 3, 5)  # Cumulative sampled tasks per domain after Stages 1, 2 and 3.
LIVE = LOCAL / "live"
PRIOR = LOCAL / "connectivity-20261210" / "ledger.json"
PRIOR_EXPOSURE = Decimal("0.0161280")
KEY_FILE_VARIABLE = "ROOTCHECK_KEY_FILE"
CARRIED = "carried-"
# The only stop not raised by an unknown-usage ticket; operator reconciliation never clears it.
BUDGET_STOP = "campaign_budget"
MAX_ATTEMPTS = 3  # Per run, whatever the retry grounds.
ZERO_DISPATCH = "zero_provider_dispatches"
PRE_MODEL_REFUSAL = "pre_model_refusal"
HARNESS_FAULT = "harness_fault"
# v1.8: a documented host-network fault. Never registered or reported as a harness fault.
ENVIRONMENT_FAULT = "environment_fault"
AUTHORISATIONS = "retry-authorisations"  # Owner records under .local/live; runs only read them.
INPUT_BOUND = 272000  # The largest prompt bound the host admits (accounting.input_bounds).
TOKEN_PARAMETERS = {"max_completion_tokens", "max_tokens"}  # OpenRouter accepts either name.


def now() -> str:
    return datetime.now(UTC).isoformat()


def run_order() -> list[dict]:
    """All 30 runs in the fixed sampled order: task rank, then domain, then plain before RLM."""
    populations = read_json(ROOT / "samples.json")["populations"]
    runs = []
    for rank in range(STAGE_TASKS[-1]):
        stage = next(s for s, total in enumerate(STAGE_TASKS, 1) if rank < total)
        for domain in DOMAINS:
            for condition in CONDITIONS:
                runs.append(
                    {
                        "position": len(runs) + 1,
                        "stage": stage,
                        "domain": domain,
                        "task_id": populations[domain]["selected_ids"][rank],
                        "condition": condition,
                    }
                )
    return runs


def campaign_limits(cfg: dict) -> Limits:
    proposed = cfg["proposed_limits"]
    caps = [*proposed["run_usd"].values(), *proposed["plain_run_usd"].values()]
    return Limits(
        run_usd=str(max(Decimal(cap) for cap in caps)),
        campaign_usd=cfg["approved_spending_usd"],
        requests=max(proposed["requests"].values()),  # Each run starts with its own limit.
        tokens=proposed["total_tokens"],
        seconds=max(proposed["seconds"].values()),
    )


# v1.7: waits before each retry of a ledger save that Windows refused (PermissionError), as seen
# once during concurrent dispatch in the offline suite. 1.55 s in all; the save then fails.
SAVE_RETRY_DELAYS = (0.05, 0.1, 0.2, 0.4, 0.8)


class PersistentLedger(Ledger):
    """Shared campaign ledger, saved after every change so reservations survive a crash."""

    def __init__(self, path: Path, limits: Limits, provenance: dict):
        super().__init__(limits)
        self.path = path
        self.provenance = provenance
        self.operator_actions = []
        # Called with each retried save (attempt, delay, error): the run's console and host record.
        self.save_retry_sinks = []

    def save(self) -> None:
        """Write the state already in memory to a temporary file, then replace ledger.json.

        Only that write and replace is retried, and only on PermissionError, under the ledger lock
        throughout: no accounting step runs again. If the last attempt fails, the temporary file
        is removed and the error is raised, so the run stops as before (fail closed)."""
        with self.lock:
            temporary = self.path.with_name(self.path.name + ".tmp")
            record = {
                "limits": self.limits.__dict__,
                "provenance": self.provenance,
                "operator_actions": self.operator_actions,
                **self.snapshot(),
            }
            for attempt, delay in enumerate((*SAVE_RETRY_DELAYS, None), 1):
                try:
                    write_json(temporary, record)
                    temporary.replace(self.path)
                    return
                except PermissionError as exc:
                    if delay is None:
                        temporary.unlink(missing_ok=True)
                        raise
                    retry = {
                        "attempt": attempt,
                        "delay_seconds": delay,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                    for sink in self.save_retry_sinks:
                        sink(retry)
                    time.sleep(delay)

    def start(self, run_id, **kwargs):
        try:
            return super().start(run_id, **kwargs)
        finally:
            self.save()

    def admit(self, *args, **kwargs):
        try:
            return super().admit(*args, **kwargs)
        finally:
            self.save()

    def reconcile(self, ticket, response):
        try:
            return super().reconcile(ticket, response)
        finally:
            self.save()

    def unknown(self, ticket, reason):
        try:
            return super().unknown(ticket, reason)
        finally:
            self.save()

    def stop_run(self, run_id, reason):
        try:
            return super().stop_run(run_id, reason)
        finally:
            self.save()


def init_ledger(live_dir: Path = LIVE, prior: Path = PRIOR) -> PersistentLedger:
    """Create the campaign ledger once, carrying the unresolved connectivity reservation."""
    path = live_dir / "ledger.json"
    if path.exists():
        raise FileExistsError("The campaign ledger already exists and is never recreated")
    record = read_json(prior)
    ledger = PersistentLedger(
        path,
        campaign_limits(config()),
        {
            "created_utc": now(),
            "carried_from": prior.parent.name + "/" + prior.name,
            "carried_sha256": sha(prior.read_bytes()),
        },
    )
    for ticket, row in record["tickets"].items():
        # Carried as an outstanding reservation: usage stays unknown and is never released here.
        ledger.tickets[CARRIED + ticket] = {
            **row,
            "run_id": CARRIED + row["run_id"],
            "reserved": Decimal(row["reserved"]),
            "spent": Decimal(row["spent"]),
        }
    if ledger.exposure() != PRIOR_EXPOSURE:
        raise PermissionError("Prior connectivity exposure changed; review required")
    live_dir.mkdir(parents=True, exist_ok=True)
    ledger.save()
    return ledger


def load_ledger(live_dir: Path, cfg: dict, *, persist: bool = True) -> PersistentLedger:
    """The campaign ledger; with persist=False a view that never writes (for preflight)."""
    path = live_dir / "ledger.json"
    record = read_json(path)
    ledger = PersistentLedger(path, campaign_limits(cfg), record["provenance"])
    ledger.runs = record["runs"]
    ledger.tickets = {
        ticket: {**row, "reserved": Decimal(row["reserved"]), "spent": Decimal(row["spent"])}
        for ticket, row in record["tickets"].items()
    }
    ledger.stopped = record["stop"]
    ledger.warnings = record["warnings"]
    ledger.operator_actions = record["operator_actions"]
    mark = ledger.unknown if persist else partial(Ledger.unknown, ledger)
    for ticket, row in ledger.tickets.items():
        if row["state"] == "reserved":
            # Loaded only between runs, so an open reservation belongs to a run that ended early.
            mark(ticket, "unreconciled_after_run_end")
    return ledger


def blocking_unknown(ledger: Ledger) -> list[str]:
    """Tickets whose unknown usage keeps the campaign stopped; the carried one never blocks."""
    return [
        ticket
        for ticket, row in ledger.tickets.items()
        if row["state"] == "usage_unknown" and not ticket.startswith(CARRIED)
    ]


def operator_reconcile(
    ticket: str, actual_usd: str, note: str | None = None, live_dir: Path = LIVE
) -> dict:
    """Record the cost the operator read on the OpenRouter Activity page; never automatic."""
    if (live_dir / "active.lock").exists():
        raise PermissionError("active.lock exists; reconcile only between runs")
    try:
        actual = Decimal(actual_usd.strip())
    except InvalidOperation:
        raise ValueError("The actual cost must be a number in USD") from None
    if not actual.is_finite() or actual.is_signed():
        raise ValueError("The actual cost must be a finite, non-negative number in USD")
    ledger = load_ledger(live_dir, config())
    if ticket not in ledger.tickets:
        raise KeyError(f"There is no ticket {ticket} in the campaign ledger")
    row = ledger.tickets[ticket]
    if row["state"] != "usage_unknown":
        raise PermissionError(f"Ticket {ticket} is {row['state']}, not usage_unknown")
    recorded = now()
    row["operator_evidence"] = {
        "source": "operator_verified_openrouter_activity",
        "recorded_utc": recorded,
        "actual_usd": str(actual),
        "note": note,
        "before": {
            "state": row["state"],
            "spent": str(row["spent"]),
            "reserved": str(row["reserved"]),
        },
    }
    row.update(spent=actual, reserved=Decimal(0), state="reconciled_by_operator")
    stop_cleared = None
    if ledger.stopped not in (None, BUDGET_STOP) and not blocking_unknown(ledger):
        stop_cleared, ledger.stopped = ledger.stopped, None
    action = {
        "action": "reconcile",
        "ticket": ticket,
        "recorded_utc": recorded,
        "actual_usd": str(actual),
        "stop_cleared": stop_cleared,
        "stop_after": ledger.stopped,
    }
    ledger.operator_actions.append(action)
    ledger.save()
    return {
        **action,
        "blocking_unknown": blocking_unknown(ledger),
        "exposure_usd": str(ledger.exposure()),
    }


def confirm_move() -> bool:
    return input("Type MOVE to move active.lock into stale-locks/: ").strip() == "MOVE"


def recover_stale_lock(live_dir: Path = LIVE, *, confirm=confirm_move, show=print) -> Path | None:
    """Move a lock left by a crashed launcher aside, on confirmation; it is never deleted."""
    active = live_dir / "active.lock"
    if not active.exists():
        raise FileNotFoundError("There is no active.lock to recover")
    # Exact text, line endings included: a crash may have cut the write short.
    held = active.read_bytes().decode("utf-8")
    show("active.lock holds:\n" + held)
    show("Confirm only if no launcher window is still running a benchmark run.")
    if not confirm():
        show("Not moved.")
        return None
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    target = live_dir / "stale-locks" / f"active-{stamp}.lock"
    create_exclusive(
        target.with_name(f"active-{stamp}.record.json"),
        {
            "moved_utc": now(),
            "from": "active.lock",
            "to": target.name,
            "held": held,
            "confirmed_by": "operator",
            "next": "Open reservations are marked usage_unknown on the next ledger load.",
        },
    )
    active.rename(target)
    show(f"Moved to {target}")
    return target


def code_identity(tag: str) -> dict:
    def git(*args, check=True):
        return subprocess.run(
            ["git", "-c", "safe.directory=" + REPO.as_posix(), "-C", str(REPO), *args],
            capture_output=True,
            text=True,
            check=check,
        ).stdout.strip()

    return {
        "head": git("rev-parse", "HEAD"),
        # A missing tag prints nothing and exits non-zero; it is reported as None.
        "tag_commit": git("rev-parse", "--verify", "--quiet", tag + "^{commit}", check=False)
        or None,
        # No optional locks: preflight must not rewrite the Git index either.
        "dirty": bool(git("--no-optional-locks", "status", "--porcelain")),
    }


def attempts(live_dir: Path, position: int) -> list[Path]:
    return sorted((live_dir / "locks").glob(f"{position:02d}-*.json"))


def review_path(live_dir: Path, position: int) -> Path:
    return live_dir / "reviews" / f"after-run-{position:02d}.json"


def create_exclusive(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def record_review(position: int, live_dir: Path = LIVE) -> Path:
    """The owner's sign-off that the run at a review checkpoint has been reviewed."""
    if position not in config()["review_after_runs"]:
        raise ValueError("There is no owner review checkpoint after this run")
    if not attempts(live_dir, position):
        raise PermissionError("This run has not been attempted")
    path = review_path(live_dir, position)
    create_exclusive(path, {"after_run": position, "recorded_utc": now()})
    return path


class Console:
    """The launcher's own console record for the evidence pack; it never holds the key."""

    def __init__(self):
        self.lines = []

    def say(self, text: str) -> None:
        line = f"{now()}  {text}"
        print(line, flush=True)
        self.lines.append(line)


def read_key() -> str:
    if not sys.stdin.isatty():
        raise RuntimeError("A local interactive console is required for the hidden key prompt")
    warnings.simplefilter("error", getpass.GetPassWarning)
    return getpass.getpass("OpenRouter API key (hidden; never stored): ")


def read_balance() -> str:
    return input("Available OpenRouter credits in USD, read just now: ")


def obtain_key(read_key) -> tuple[str, str]:
    """The key and its source: a key file named by ROOTCHECK_KEY_FILE, else the hidden prompt.

    The file must lie outside this repository. Neither the key nor the path is recorded.
    """
    named = os.environ.get(KEY_FILE_VARIABLE)
    if not named:
        return read_key(), "prompt"
    path = Path(named).resolve()  # Also follows links, so a link cannot point back inside.
    if path.is_relative_to(REPO.resolve()):
        raise PermissionError(f"{KEY_FILE_VARIABLE} must name a file outside this repository")
    return path.read_text(encoding="utf-8").strip(), "file"


def provider_replies(earlier: dict, tickets: list[str]) -> dict:
    """Saved provider replies of an earlier attempt, by its campaign ledger tickets."""
    run = LOCAL / "runs" / earlier["run_id"]
    if earlier["condition"] == "plain":
        # A plain run sends at most one request, so its single ticket owns response.json.
        reply = run / "response.json"
        return {tickets[0]: read_json(reply)} if len(tickets) == 1 and reply.exists() else {}
    return {
        event["ticket"]: event["response"]
        for event in jsonl(run / "host.jsonl")
        if event["kind"] == "provider_response"
    }


def attempt_record(earlier: dict, ledger) -> dict:
    """What an earlier attempt's saved replies show, without changing its records."""
    tickets = sorted(t for t, row in ledger.tickets.items() if row["run_id"] == earlier["run_id"])
    replies = provider_replies(earlier, tickets)
    reasons = [refusal_reason(replies.get(t), first=i == 0) for i, t in enumerate(tickets)]
    outcome = LOCAL / "runs" / earlier["run_id"] / "outcome.json"
    recorded = read_json(outcome)["status"] if outcome.exists() else None
    record = {
        "attempt": earlier["attempt"],
        "run_id": earlier["run_id"],
        "dispatches": len(tickets),
        "replies": [
            {"ticket": t, "http_status": (replies.get(t) or {}).get("http_status")} for t in tickets
        ],
        # The earlier records are kept as written; status and reason state the reading now.
        "recorded_status": recorded,
        "status": recorded,
        "reason": None,
    }
    if not tickets:
        record["reason"] = ZERO_DISPATCH
    elif all(reason in RETRYABLE_REFUSALS for reason in reasons):
        record.update(status="infrastructure_blocked", reason=reasons[-1])
    return record


def retry_ground(record: dict) -> str | None:
    if record["reason"] == ZERO_DISPATCH:
        return ZERO_DISPATCH
    return PRE_MODEL_REFUSAL if record["reason"] in RETRYABLE_REFUSALS else None


def verify_unhandled_provider_error(run: Path, latest: dict, cfg: dict) -> None:
    """HF-03 (v1.5): the attempt ended on an eligible provider error that reached native parsing.

    That run has no failure.json, so the evidence is read from the run folder itself: the
    recorded status, the worker's own traceback, and the last provider reply in host.jsonl,
    which must satisfy the same predicate the host applies."""
    if latest["recorded_status"] != "rlm_operational_failure":
        raise PermissionError(f"The latest attempt is {latest['recorded_status']}, not a failure")
    result = read_json(run / "result.json") if (run / "result.json").exists() else {}
    response = result.get("response") or {}
    if response.get("ok") is not False or "TypeError" not in (response.get("traceback") or ""):
        raise PermissionError("The worker did not end on the recorded TypeError")
    replies = [e for e in jsonl(run / "host.jsonl") if e["kind"] == "provider_response"]
    if not replies or eligible_provider_error(replies[-1]["response"], cfg) is None:
        raise PermissionError("The final provider reply is not an eligible provider error")


UNHANDLED_PROVIDER_ERROR = "unhandled_eligible_provider_error"


def harness_fault_retry(previous: list[Path], history: list[dict], fault_id: str) -> dict:
    """Once per run, at the tag that fixes a registered harness fault the latest attempt hit."""
    cfg = config()
    fault = cfg["harness_faults"].get(fault_id)
    if fault is None:
        raise PermissionError(f"{fault_id} is not a registered harness fault")
    if fault.get("retry_authorised", True) is not True:
        raise PermissionError(f"{fault_id} is registered but its retry is not authorised")
    if cfg["stage_tag"] != fault["fixed_in_tag"]:
        raise PermissionError(
            f"{fault_id} is fixed in {fault['fixed_in_tag']}, not in the stage tag "
            f"{cfg['stage_tag']}"
        )
    if any(
        (read_json(path).get("retry") or {}).get("reason") == HARNESS_FAULT for path in previous
    ):
        raise PermissionError("This run has already had its one harness-fault retry")
    latest = history[-1]
    if latest["run_id"] not in fault["run_ids"]:
        raise PermissionError(f"The latest attempt is not a run {fault_id} affected")
    if "attempt" in fault and fault["attempt"] != len(previous):
        raise PermissionError(f"{fault_id} covers attempt {fault['attempt']} only")
    run = LOCAL / "runs" / latest["run_id"]
    if fault.get("original_failure") == UNHANDLED_PROVIDER_ERROR:
        verify_unhandled_provider_error(run, latest, cfg)
    else:
        failure = run / "failure.json"
        reason = read_json(failure)["reason"] if failure.exists() else None
        if reason != fault["reason"]:
            raise PermissionError(
                f"The latest attempt stopped with {reason}, not {fault['reason']}"
            )
    return {
        "retry_of": latest["run_id"],
        "reason": HARNESS_FAULT,
        "fault": fault_id,
        "attempt": len(previous) + 1,
        "dispatches": latest["dispatches"],
        "earlier_attempts": history,
    }


def rule_sha256(cfg: dict) -> str:
    """The hash an owner authorisation is bound to: the common rule's exact criterion."""
    return sha(json.dumps(cfg["environment_fault_rule"], sort_keys=True).encode())


def request_timings(run: Path) -> tuple[list[tuple[datetime, float]], int]:
    """Dispatch time and dispatch-to-headers seconds of each request whose headers arrived, and
    the number of requests that never received headers (excluded from medians and shares)."""
    traces = {
        e["request"]["ticket"]: e["request"]
        for e in jsonl(run / "host.jsonl")
        if isinstance(e.get("request"), dict) and "ticket" in e["request"]
    }
    timings = []
    for trace in traces.values():
        if trace.get("headers_received"):
            sent = datetime.fromisoformat(trace["dispatch_utc"])
            gap = (datetime.fromisoformat(trace["headers_utc"]) - sent).total_seconds()
            timings.append((sent, gap))
    return timings, len(traces) - len(timings)


def excess_wait_seconds(timings: list[tuple[datetime, float]], baseline: float) -> float:
    """Wall-clock time in which at least one request waited beyond the baseline; overlapping
    waits count once."""
    spans = sorted((s, s + timedelta(seconds=g - baseline)) for s, g in timings if g > baseline)
    total, reached = 0.0, None
    for start, end in spans:
        begin = start if reached is None else max(start, reached)
        if end > begin:
            total += (end - begin).total_seconds()
            reached = end
    return total


def environment_fault_eligibility(earlier: dict, cfg: dict) -> dict:
    """The common rule (DECISION_RULES v1.0, post hoc), conditions 1 to 3, from the attempt's own
    failure.json and host.jsonl only: never its answer, score or gold. It names no run and never
    admits one; condition 4 is measured when the retry starts. A missing failure.json fails
    condition 1."""
    rule = cfg["environment_fault_rule"]
    run = LOCAL / "runs" / earlier["run_id"]
    failure = read_json(run / "failure.json") if (run / "failure.json").exists() else {}
    timings, without_headers = request_timings(run)
    baseline = float(rule["baseline_dispatch_to_headers_seconds"])
    median = statistics.median(g for _, g in timings) if timings else 0.0  # None timed: ineligible.
    deadline = cfg["proposed_limits"]["seconds"][earlier["domain"]]
    share = excess_wait_seconds(timings, baseline) / deadline
    checks = {
        "censored_at_deadline": (failure.get("status"), failure.get("stop_class"))
        == ("resource_censored", "deadline"),
        "fault_active": median >= rule["min_ratio_to_baseline"] * baseline,
        "fault_share": share >= float(rule["min_share_of_deadline"]),
    }
    return {
        "rule_sha256": rule_sha256(cfg),
        "requests_timed": len(timings),
        "requests_without_headers": without_headers,
        "median_dispatch_to_headers_seconds": round(median, 3),
        "excess_wait_share_of_deadline": round(share, 4),
        "checks": checks,
        "eligible": all(checks.values()),
    }


def authorisation_path(live_dir: Path, position: int, attempt: int) -> Path:
    return live_dir / AUTHORISATIONS / f"{position:02d}-a{attempt}.json"


def used_path(path: Path) -> Path:
    return path.with_name(path.stem + ".used.json")


def authorisation_terms(earlier: dict, attempt: int, cfg: dict) -> dict:
    """What one authorisation binds (tag and rule hash, no date expiry); every field must match
    when the run starts."""
    caps = "plain_run_usd" if earlier["condition"] == "plain" else "run_usd"
    return {
        "position": earlier["position"],
        "domain": earlier["domain"],
        "task_id": earlier["task_id"],
        "condition": earlier["condition"],
        "retry_of": earlier["run_id"],
        "attempt": attempt,
        "stage_tag": cfg["stage_tag"],
        "run_cap_usd": cfg["proposed_limits"][caps][earlier["domain"]],
        "deadline_seconds": cfg["proposed_limits"]["seconds"][earlier["domain"]],
        "rule_sha256": rule_sha256(cfg),
    }


def confirm_authorise() -> bool:
    return input("Type AUTHORISE to authorise exactly this one retry: ").strip() == "AUTHORISE"


def authorise_retry(
    position: int, live_dir: Path = LIVE, *, confirm=confirm_authorise, show=print
) -> Path | None:
    """The owner's write-once authorisation of one environment-fault retry of one run."""
    cfg = config()
    previous = attempts(live_dir, position)
    if not previous:
        raise PermissionError("This run has not been attempted")
    earlier = read_json(previous[-1])
    eligibility = environment_fault_eligibility(earlier, cfg)
    if not eligibility["eligible"]:
        raise PermissionError(f"Not eligible under the environment-fault rule: {eligibility}")
    record = {**authorisation_terms(earlier, len(previous) + 1, cfg), "eligibility": eligibility}
    show(json.dumps(record, indent=2))
    if not confirm():
        show("Not authorised.")
        return None
    path = authorisation_path(live_dir, position, record["attempt"])
    create_exclusive(path, {**record, "authorised_utc": now(), "authorised_by": "owner"})
    return path


def environment_fault_retry(previous: list[Path], history: list[dict], live_dir: Path) -> dict:
    """Once per run: the owner's unused authorisation for exactly this attempt, and the common
    rule still met by the latest attempt's records."""
    cfg = config()
    if any((read_json(p).get("retry") or {}).get("reason") == ENVIRONMENT_FAULT for p in previous):
        raise PermissionError("This run has already had its one environment-fault retry")
    earlier, attempt = read_json(previous[-1]), len(previous) + 1
    path = authorisation_path(live_dir, earlier["position"], attempt)
    if not path.exists():
        raise PermissionError(
            "There is no owner authorisation for this retry; eligibility alone never starts a run"
        )
    if used_path(path).exists():
        raise PermissionError("This owner authorisation has already been used")
    record = read_json(path)
    terms = authorisation_terms(earlier, attempt, cfg)
    differ = [k for k, v in terms.items() if record.get(k) != v]
    if differ:
        raise PermissionError(f"The owner authorisation does not match this retry: {differ}")
    eligibility = environment_fault_eligibility(earlier, cfg)
    if not eligibility["eligible"]:
        raise PermissionError(
            f"Not eligible under the environment-fault rule: {eligibility['checks']}"
        )
    return {
        "retry_of": earlier["run_id"],
        "reason": ENVIRONMENT_FAULT,
        "attempt": attempt,
        "dispatches": history[-1]["dispatches"],
        "earlier_attempts": history,
        "eligibility": eligibility,
        "authorisation": {"file": path.name, "sha256": sha(path.read_bytes())},
    }


def timed_key_check(transport, key_source: str) -> dict:
    """The free key check, timed with its own fresh connection (v1.8: recorded for every run)."""
    started = time.monotonic()
    key_check = require_key(transport, key_source)
    key_check["seconds"] = round(time.monotonic() - started, 3)
    return key_check


def require_fault_removed(key_check: dict, cfg: dict) -> None:
    """Condition 4, measured at the start: the key check, its connection included, under the
    bound; so the connection itself was under it too."""
    bound = cfg["environment_fault_rule"]["max_key_check_seconds"]
    if key_check["seconds"] >= bound:
        raise PermissionError(
            f"The key check took {key_check['seconds']} s, not under {bound} s: "
            "the environment fault is not shown to be gone"
        )


def retry_record(
    previous: list[Path],
    ledger,
    zero_dispatch: bool,
    pre_model_refusal: bool,
    harness_fault: str | None = None,
    environment_fault: bool = False,
    live_dir: Path = LIVE,
) -> dict | None:
    """A permitted retry (at most 3 attempts per run), or None for a first attempt.

    Every earlier attempt must have had no dispatch or only pre-model refusals, unless the retry
    is the run's one harness-fault or environment-fault retry. Never automatic.
    """
    reasons = (zero_dispatch, pre_model_refusal, harness_fault, environment_fault)
    if sum(map(bool, reasons)) > 1:
        raise ValueError("Choose one retry reason")
    if not previous:
        if any(reasons):
            raise ValueError("There is no earlier attempt to retry")
        return None
    if not any(reasons):
        raise PermissionError("This run was already attempted; there is no automatic retry")
    if len(previous) >= MAX_ATTEMPTS:
        raise PermissionError(f"This run has used all {MAX_ATTEMPTS} attempts")
    history = [attempt_record(read_json(path), ledger) for path in previous]
    if harness_fault:
        return harness_fault_retry(previous, history, harness_fault)
    if environment_fault:
        return environment_fault_retry(previous, history, live_dir)
    for record in history:
        if retry_ground(record) is None:
            raise PermissionError(
                f"Attempt {record['attempt']} had a reply that was not a retryable refusal "
                "before model work; a run that may have had model work is never retried"
            )
    wanted = ZERO_DISPATCH if zero_dispatch else PRE_MODEL_REFUSAL
    latest = retry_ground(history[-1])
    if latest != wanted:
        raise PermissionError(
            f"The latest attempt ended as {latest}; use the matching retry option"
        )
    return {
        "retry_of": history[-1]["run_id"],
        "reason": wanted,
        "attempt": len(previous) + 1,
        "dispatches": history[-1]["dispatches"],
        "earlier_attempts": history,
    }


def locate(domain: str, task_id: str, condition: str, cfg: dict) -> dict:
    """The run's place in the fixed order; refused if its stage is not approved."""
    entry = next(
        (
            r
            for r in run_order()
            if (r["domain"], r["task_id"], r["condition"]) == (domain, task_id, condition)
        ),
        None,
    )
    if entry is None:
        raise ValueError("This run is not in the fixed sampled order")
    if entry["position"] in cfg["not_run_positions"]:
        raise PermissionError(
            f"Position {entry['position']} is context only: not run under the RLM-only scope"
        )
    if entry["stage"] > cfg["approved_max_stage"]:
        raise PermissionError(f"Stage {entry['stage']} is not approved")
    return entry


def require_code(tag: str, identity) -> dict:
    code = identity(tag)
    if code["dirty"] or code["tag_commit"] is None or code["head"] != code["tag_commit"]:
        raise PermissionError(f"HEAD must be the clean commit tagged {tag}")
    return code


def require_sequence(position: int, live_dir: Path, *, environment_fault: bool = False) -> None:
    """The fixed order. Only an environment-fault retry may follow a later run; retry_record then
    refuses it, before any lock or ticket, unless the owner authorised exactly that attempt."""
    order = run_order()
    skipped = config()["not_run_positions"]  # v1.7: never attempted, so never required.
    if any(
        not attempts(live_dir, r["position"])
        for r in order[: position - 1]
        if r["position"] not in skipped
    ):
        raise PermissionError("Earlier runs in the fixed order have not been attempted")
    if not environment_fault and any(attempts(live_dir, r["position"]) for r in order[position:]):
        raise PermissionError("A later run has started; earlier runs are never repeated")


def require_reviews(position: int, live_dir: Path, cfg: dict) -> None:
    for checkpoint in cfg["review_after_runs"]:
        if checkpoint < position and not review_path(live_dir, checkpoint).exists():
            raise PermissionError(f"The owner review after run {checkpoint} is not recorded")


def require_open(ledger) -> None:
    if ledger.stopped:
        raise PermissionError(
            f"Campaign ledger stopped ({ledger.stopped}); usage unknown for "
            f"{blocking_unknown(ledger) or 'no run ticket'}; see 'If a run stops the campaign'"
        )


def run_models(domain: str, condition: str, cfg: dict) -> list[str]:
    models = cfg["models"][domain]
    return list(
        dict.fromkeys([models["root"]] + ([models["helper"]] if condition == "rlm" else []))
    )


def output_cap(condition: str, cfg: dict) -> int:
    return cfg["proposed_limits"][
        "plain_output_tokens" if condition == "plain" else "output_tokens"
    ]


def per_million(value) -> Decimal | None:
    try:
        rate = Decimal(str(value)) * 1000000
    except InvalidOperation:
        return None
    return rate if rate.is_finite() else None


def endpoint_failures(endpoint: dict, model: str, cap: int, cfg: dict) -> list[str]:
    """The approved conditions one listed endpoint fails; empty if it can serve the run."""
    pricing = endpoint.get("pricing") or {}
    prices = (per_million(pricing.get("prompt")), per_million(pricing.get("completion")))
    parameters = set(endpoint.get("supported_parameters") or [])
    most, prompt = endpoint.get("max_completion_tokens"), endpoint.get("max_prompt_tokens")
    conditions = {
        "snapshot": str(endpoint.get("name", "")).endswith(cfg["served_snapshots"][model]),
        "status": endpoint.get("status") == 0,
        "parameters": {"seed", "reasoning_effort"} <= parameters
        and bool(parameters & TOKEN_PARAMETERS),
        "completion_limit": type(most) is int and most >= cap,
        "prompt_limit": prompt is None or (type(prompt) is int and prompt >= INPUT_BOUND),
        "price": all(p is not None and p <= r for p, r in zip(prices, RATES[model], strict=True)),
        "tier": endpoint.get("service_tier") in STANDARD_TIERS,
    }
    return [name for name, passed in conditions.items() if not passed]


def routing_check(transport, models: list[str], cap: int, cfg: dict) -> list[dict]:
    """Free public endpoint listings: each model must have an approved endpoint. No key."""
    summaries = []
    for model in models:
        raw = transport.model_endpoints(model)
        allowed = cfg["provider_only"][model]
        checked = [
            (endpoint, endpoint_failures(endpoint, model, cap, cfg))
            for endpoint in json.loads(raw)["data"]["endpoints"]
            if str(endpoint.get("tag", "")).split("/")[0] in allowed
        ]
        passing = [endpoint for endpoint, failed in checked if not failed]
        if not passing:
            found = "; ".join(f"{e.get('tag')} fails {', '.join(f)}" for e, f in checked)
            raise PermissionError(
                f"Routing check failed for {model} (allowed: {', '.join(allowed)}): "
                f"{found or 'no endpoint from an allowed provider is listed'}"
            )
        chosen = passing[0]
        summaries.append(
            {
                "model": model,
                "endpoint": chosen["name"],
                "tag": chosen["tag"],
                "pricing_per_token": {k: chosen["pricing"][k] for k in ("prompt", "completion")},
                "max_completion_tokens": chosen["max_completion_tokens"],
                "max_prompt_tokens": chosen.get("max_prompt_tokens"),
                "output_cap": cap,
                "checked_utc": now(),
                "reply_sha256": sha(raw),
            }
        )
    return summaries


def require_key(transport, key_source: str) -> dict:
    """The free key check; refuses before any lock or reservation."""
    key_check = {"endpoint": "/api/v1/key", "http_status": transport.check_key()}
    key_check["checked_utc"] = now()
    if key_check["http_status"] in AUTH_STATUSES:
        fix = "check the key file" if key_source == "file" else "paste again"
        raise PermissionError(
            f"OpenRouter rejected the key (HTTP {key_check['http_status']}): "
            f"key not recognised - {fix}. No run lock or reservation was made."
        )
    if key_check["http_status"] != 200:
        raise PermissionError(
            f"The key check returned HTTP {key_check['http_status']}. "
            "No run lock or reservation was made."
        )
    return key_check


def entered_credits(read_balance) -> dict:
    return {
        "source": "operator_verified_balance",
        "verified_utc": now(),  # Time of entry, as approved.
        "available_usd": str(Decimal(read_balance().strip())),
    }


def preflight(
    domain: str,
    task_id: str,
    condition: str,
    *,
    read_key=read_key,
    read_balance=read_balance,
    retry_zero_dispatch: bool = False,
    retry_pre_model_refusal: bool = False,
    retry_harness_fault: str | None = None,
    retry_environment_fault: bool = False,
    transport_factory=OpenRouterHTTP,
    identity=code_identity,
    live_dir: Path = LIVE,
    show=print,
) -> bool:
    """Every refusal check of 'run', without starting it: no lock, no ticket, no file written."""
    cfg = config()
    key = ""
    transport = transport_factory(lambda: key)
    report = []

    def check(name, step, *needs):
        if any(need is None for need in needs):
            report.append(False)
            show(f"SKIP  {name}: needs an earlier check to pass")
            return None
        try:
            value = step()
        except Exception as exc:  # Reported, then the next check runs.
            report.append(False)
            show(f"FAIL  {name}: {exc}")
            return None
        report.append(True)
        show(f"PASS  {name}")
        return True if value is None else value

    try:
        gates = check("Gates (live_enabled, approved spending)", transport.authorize)
        entry = check("Order and stage", lambda: locate(domain, task_id, condition, cfg), gates)
        check("HEAD is the stage tag", lambda: require_code(cfg["stage_tag"], identity), gates)
        check(
            "Run sequence",
            lambda: require_sequence(
                entry["position"], live_dir, environment_fault=retry_environment_fault
            ),
            entry,
        )
        check("Owner reviews", lambda: require_reviews(entry["position"], live_dir, cfg), entry)

        def no_active_run():
            if (live_dir / "active.lock").exists():
                raise FileExistsError("active.lock exists: a run is active, or a launcher crashed")

        def ledger_view():
            if not (live_dir / "ledger.json").exists():
                raise FileNotFoundError("Run init-ledger first")
            return load_ledger(live_dir, cfg, persist=False)

        check("No active run", no_active_run)
        ledger = check("Campaign ledger", ledger_view)
        check("Campaign not stopped", lambda: require_open(ledger), ledger)
        check(
            "Attempt and retry",
            lambda: retry_record(
                attempts(live_dir, entry["position"]),
                ledger,
                retry_zero_dispatch,
                retry_pre_model_refusal,
                retry_harness_fault,
                retry_environment_fault,
                live_dir,
            ),
            entry,
            ledger,
        )
        check(
            "Routing",
            lambda: routing_check(
                transport,
                run_models(domain, condition, cfg),
                output_cap(condition, cfg),
                cfg,
            ),
            gates,
        )

        def key_recognised():
            nonlocal key
            key, source = obtain_key(read_key)
            validate_entry(key)
            key_check = timed_key_check(transport, source)
            if retry_environment_fault:
                require_fault_removed(key_check, cfg)

        recognised = check("Key", key_recognised, gates)
        check(
            "Funding",
            lambda: require_run_funding(
                transport,
                ledger,
                cfg["proposed_limits"]["plain_run_usd" if condition == "plain" else "run_usd"][
                    domain
                ],
                entered_credits(read_balance),
            ),
            recognised,
            ledger,
        )
    finally:
        transport.key_supplier = lambda: ""
        key = ""
    passed = all(report)
    show("Preflight " + ("passed" if passed else "FAILED") + "; nothing was written.")
    return passed


def run_one(
    domain: str,
    task_id: str,
    condition: str,
    *,
    read_key=read_key,
    read_balance=read_balance,
    retry_zero_dispatch: bool = False,
    retry_pre_model_refusal: bool = False,
    retry_harness_fault: str | None = None,
    retry_environment_fault: bool = False,
    transport_factory=OpenRouterHTTP,
    identity=code_identity,
    live_dir: Path = LIVE,
    pack_root: Path = PACK_ROOT,
    prefix: str = "live",
) -> dict:
    OpenRouterHTTP(None).authorize()  # Closed gates refuse before any prompt, lock or record.
    cfg = config()
    entry = locate(domain, task_id, condition, cfg)
    position = entry["position"]
    tag = cfg["stage_tag"]
    code = require_code(tag, identity)
    require_sequence(position, live_dir, environment_fault=retry_environment_fault)
    require_reviews(position, live_dir, cfg)
    if not (live_dir / "ledger.json").exists():
        raise FileNotFoundError("Run init-ledger first")
    task = load_task(domain, task_id)
    proposed = cfg["proposed_limits"]
    cap = proposed["plain_run_usd" if condition == "plain" else "run_usd"][domain]
    key = ""
    # The supplier reads key when called, so the key prompt can come after the routing check.
    transport = transport_factory(lambda: key)
    routing = routing_check(
        transport, run_models(domain, condition, cfg), output_cap(condition, cfg), cfg
    )  # Before any lock, ledger change or key prompt.
    active = live_dir / "active.lock"
    if active.exists():
        raise FileExistsError("active.lock exists: a run is active, or a launcher crashed")
    create_exclusive(active, {"position": position, "started_utc": now()})
    try:
        ledger = load_ledger(live_dir, cfg)
        require_open(ledger)
        retry = retry_record(
            attempts(live_dir, position),
            ledger,
            retry_zero_dispatch,
            retry_pre_model_refusal,
            retry_harness_fault,
            retry_environment_fault,
            live_dir,
        )
        attempt = 1 if retry is None else retry["attempt"]
        console = Console()
        ledger.save_retry_sinks.append(
            lambda row: console.say(
                f"Campaign ledger save retried: attempt {row['attempt']} failed "
                f"({row['error']}); retrying after {row['delay_seconds']} s"
            )
        )
        name = label({**entry, "attempt": attempt})
        console.say(f"RootCheck focused benchmark: live run {name}")
        console.say(
            f"Checks passed: {domain} {task_id} {condition}, stage {entry['stage']}, "
            f"attempt {attempt}; HEAD {code['head']} is {tag}"
        )
        console.say(
            "Routing check passed (free endpoint listing, no key): "
            + "; ".join(f"{r['model']} -> {r['endpoint']}" for r in routing)
        )
        console.say(f"Campaign ledger loaded: exposure {ledger.exposure()} USD")
        key, key_source = obtain_key(read_key)
        validate_entry(key)
        console.say(
            "OpenRouter key "
            + ("read from the key file" if key_source == "file" else "entered")
            + " (hidden; held in memory only)"
        )
        key_check = timed_key_check(transport, key_source)
        console.say(
            "OpenRouter recognised the key (GET /api/v1/key: free, no model call) in "
            f"{key_check['seconds']} s"
        )
        if retry_environment_fault:
            require_fault_removed(key_check, cfg)
        credits = entered_credits(read_balance)
        console.say(f"Available credits entered: {credits['available_usd']} USD")
        require_run_funding(transport, ledger, cap, credits)  # Refuses before the run is locked.
        # The random suffix keeps run directories unique even within one second.
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        run_id = f"{prefix}-{position:02d}-{domain}-{task_id}-{condition}-a{attempt}-{stamp}"
        if retry_environment_fault:
            # Consumed just before the attempt's lock: one authorisation starts at most one run.
            create_exclusive(
                used_path(authorisation_path(live_dir, position, attempt)),
                {"run_id": run_id, "used_utc": now()},
            )
        lock = {
            **entry,
            "attempt": attempt,
            "retry": retry,
            "run_id": run_id,
            "stage_tag": tag,
            "head": code["head"],
            "key_source": key_source,
            "key_check": key_check,
            "routing_check": routing,
            "created_utc": now(),
        }
        create_exclusive(
            live_dir / "locks" / f"{position:02d}-{domain}-{task_id}-{condition}-a{attempt}.json",
            lock,
        )
        seconds = proposed["seconds"][domain]
        console.say(f"Run admitted: cap {cap} USD, deadline {seconds} s, run ID {run_id}")
        outcome, stop = execute(task, condition, transport, ledger, credits, lock)
        score = (outcome["evaluation"] or {}).get("score", "not scored")
        console.say(f"Run finished: status {outcome['status']}, score {score}")
        finish(outcome, key, live_dir, pack_root, console)
        if stop is not None:
            raise stop
        return outcome
    finally:
        if transport is not None:
            transport.key_supplier = lambda: ""
        key = ""
        active.unlink()


def execute(task, condition, transport, ledger, credits, lock) -> tuple[dict, BaseException | None]:
    """Run, evaluate independently and record; every outcome is kept.

    An interrupt (such as Ctrl+C) is returned, not raised, so the leak scan and evidence pack
    still follow; the caller raises it afterwards.
    """
    domain, task_id, run_id = task["domain"], task["id"], lock["run_id"]
    out = LOCAL / "runs" / run_id
    outcome = {
        **lock,
        "status": "completed",
        "stop_class": None,
        "content_missing": None,
        "evaluation": None,
    }
    answer = None
    stop = None
    try:
        if condition == "plain":
            result = run_plain(
                task,
                transport,
                ledger=ledger,
                credits=credits,
                run_id=run_id,
                pilot_tag=lock["stage_tag"],
            )
            outcome["content_missing"] = result["response"] in (None, "")
            answer = result["response"] or ""  # Raw response stays in response.json.
        else:
            result = run_isolated(
                {**task, "task_id": task_id, "run_id": run_id, "pilot_tag": lock["stage_tag"]},
                transport,
                ledger=ledger,
                timeout=config()["proposed_limits"]["seconds"][domain],
                credits=credits,
            )
            response = result["worker"]["response"]
            if response is None or not response["ok"]:
                outcome["status"] = "rlm_operational_failure"
            else:
                answer = response["result"]["response"]
    except BaseException as exc:
        stop = None if isinstance(exc, Exception) else exc
        failure = out / "failure.json"
        recorded = read_json(failure) if failure.exists() else {}
        outcome["status"] = recorded.get("status", "infrastructure_failed")
        outcome["stop_class"] = recorded.get("stop_class", "infrastructure")
    if answer is not None:
        try:
            evaluation = evaluate(domain, task_id, answer)
            write_json(out / "independent-evaluation.json", evaluation)
            # The raw model text stays in the evaluation file, never in the outcome summary.
            outcome["evaluation"] = {k: v for k, v in evaluation.items() if k != "raw_return"}
        except Exception as exc:
            outcome["evaluation"] = {"status": "evaluation_failed", "type": type(exc).__name__}
    outcome["ledger_exposure_usd"] = str(ledger.exposure())
    outcome["credit_evidence"] = credits
    outcome["finished_utc"] = now()
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "outcome.json", outcome)
    return outcome, stop


def finish(outcome: dict, key: str, live_dir: Path, pack_root: Path, console: Console) -> None:
    """After the run: leak scan, evidence pack from saved records, then a scan of the pack.

    Only whether a leak was found is recorded: never the key, a hash of it or matched text.
    """
    out = LOCAL / "runs" / outcome["run_id"]
    leaked = bool(
        scan_exports(out, synthetic_secrets=[key])
        or scan_exports(live_dir, synthetic_secrets=[key])
    )
    outcome["leak_scan"] = {"leak_found": leaked}
    write_json(out / "outcome.json", outcome)
    console.say("Leak scan of run records and live state: " + ("LEAK FOUND" if leaked else "clean"))
    pack = pack_root / label(outcome)
    console.say(f"Evidence pack: {pack}")
    build_pack(outcome, console.lines, live_dir, pack_root)
    outcome["evidence_pack"] = str(pack)
    write_json(out / "outcome.json", outcome)
    if scan_exports(pack, synthetic_secrets=[key]) and not leaked:
        # The pack is built from records already scanned, so this would be a defect.
        outcome["leak_scan"] = {"leak_found": True}
        write_json(out / "outcome.json", outcome)
        raise RuntimeError("The evidence pack contains the key; quarantine it")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="live", description="One approved run per call.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("order")
    commands.add_parser("init-ledger")
    review = commands.add_parser("review-ok")
    review.add_argument("position", type=int)
    authorise = commands.add_parser("authorise-retry")
    authorise.add_argument("position", type=int)
    for name in ("run", "preflight"):
        run = commands.add_parser(name)
        run.add_argument("domain", choices=DOMAINS)
        run.add_argument("task_id")
        run.add_argument("condition", choices=CONDITIONS)
        retry = run.add_mutually_exclusive_group()
        retry.add_argument("--retry-zero-dispatch", action="store_true")
        retry.add_argument("--retry-pre-model-refusal", action="store_true")
        retry.add_argument("--retry-harness-fault", metavar="FAULT_ID")
        retry.add_argument("--retry-environment-fault", action="store_true")
    reconcile = commands.add_parser("reconcile")
    reconcile.add_argument("ticket")
    reconcile.add_argument("--actual-usd", required=True)
    reconcile.add_argument("--note")
    commands.add_parser("recover-stale-lock")
    selftest = commands.add_parser("selftest")
    selftest.add_argument("task_id", nargs="*")
    selftest.add_argument("--report")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.command == "reconcile":
        print(json.dumps(operator_reconcile(args.ticket, args.actual_usd, args.note), indent=2))
        return 0
    if args.command == "recover-stale-lock":
        return 0 if recover_stale_lock() is not None else 1
    if args.command == "selftest":
        from .selftest import run_selftest

        return run_selftest(args.task_id, args.report)
    if args.command == "order":
        approved = config()["approved_max_stage"]
        skipped = config()["not_run_positions"]
        for r in run_order():
            state = "attempted" if attempts(LIVE, r["position"]) else "not attempted"
            state = "context only, not run" if r["position"] in skipped else state
            gate = "(approved)" if r["stage"] <= approved else "(not approved)"
            print(
                f"{r['position']:>2}  stage {r['stage']} {gate:<14}  {r['domain']:<5}  "
                f"{r['task_id']:<20}  {r['condition']:<5}  {state}"
            )
        return 0
    if args.command == "init-ledger":
        ledger = init_ledger()
        print(json.dumps({"ledger": str(ledger.path), "exposure_usd": str(ledger.exposure())}))
        return 0
    if args.command == "authorise-retry":
        path = authorise_retry(args.position)
        print(json.dumps({"authorisation": None if path is None else str(path)}))
        return 0 if path is not None else 1
    if args.command == "review-ok":
        print(json.dumps({"review": str(record_review(args.position))}))
        return 0
    if args.command == "preflight":
        return (
            0
            if preflight(
                args.domain,
                args.task_id,
                args.condition,
                retry_zero_dispatch=args.retry_zero_dispatch,
                retry_pre_model_refusal=args.retry_pre_model_refusal,
                retry_harness_fault=args.retry_harness_fault,
                retry_environment_fault=args.retry_environment_fault,
            )
            else 1
        )
    outcome = run_one(
        args.domain,
        args.task_id,
        args.condition,
        retry_zero_dispatch=args.retry_zero_dispatch,
        retry_pre_model_refusal=args.retry_pre_model_refusal,
        retry_harness_fault=args.retry_harness_fault,
        retry_environment_fault=args.retry_environment_fault,
    )
    print(
        json.dumps(
            {
                "run_id": outcome["run_id"],
                "status": outcome["status"],
                "content_missing": outcome["content_missing"],
                "leak_scan": outcome["leak_scan"],
                "outcome": str(LOCAL / "runs" / outcome["run_id"] / "outcome.json"),
                "evidence_pack": outcome["evidence_pack"],
            }
        )
    )
    scored = "score" in (outcome["evaluation"] or {})
    clean = not outcome["leak_scan"]["leak_found"]
    return 0 if outcome["status"] == "completed" and scored and clean else 1


if __name__ == "__main__":
    raise SystemExit(main())
