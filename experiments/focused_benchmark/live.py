"""Operator-run live entry point: one approved benchmark run per call, never automatic."""

import argparse
import getpass
import json
import os
import subprocess
import sys
import uuid
import warnings
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .accounting import Ledger, Limits
from .common import LOCAL, REPO, ROOT, config, read_json, sha, write_json
from .connectivity import validate_entry
from .data import load_task
from .evaluate import evaluate
from .evidence import PACK_ROOT, build_pack, jsonl, label
from .provider_transport import OpenRouterHTTP
from .runner import (
    AUTH_STATUSES,
    auth_rejected,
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
        requests=proposed["requests"],
        tokens=proposed["total_tokens"],
        seconds=max(proposed["seconds"].values()),
    )


class PersistentLedger(Ledger):
    """Shared campaign ledger, saved after every change so reservations survive a crash."""

    def __init__(self, path: Path, limits: Limits, provenance: dict):
        super().__init__(limits)
        self.path = path
        self.provenance = provenance
        self.operator_actions = []

    def save(self) -> None:
        with self.lock:
            temporary = self.path.with_name(self.path.name + ".tmp")
            write_json(
                temporary,
                {
                    "limits": self.limits.__dict__,
                    "provenance": self.provenance,
                    "operator_actions": self.operator_actions,
                    **self.snapshot(),
                },
            )
            temporary.replace(self.path)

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


def load_ledger(live_dir: Path, cfg: dict) -> PersistentLedger:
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
    for ticket, row in ledger.tickets.items():
        if row["state"] == "reserved":
            # Loaded only between runs, so an open reservation belongs to a run that ended early.
            ledger.unknown(ticket, "unreconciled_after_run_end")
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
        "dirty": bool(git("status", "--porcelain")),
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


def retry_record(previous: list[Path], ledger, zero_dispatch: bool, auth: bool) -> dict | None:
    """The single permitted retry, or None for a first attempt. Never automatic."""
    if zero_dispatch and auth:
        raise ValueError("Choose one retry reason")
    if not previous:
        if zero_dispatch or auth:
            raise ValueError("There is no earlier attempt to retry")
        return None
    if not (zero_dispatch or auth):
        raise PermissionError("This run was already attempted; there is no automatic retry")
    if len(previous) > 1:
        raise PermissionError("The single retry has already been used")
    earlier = read_json(previous[0])
    tickets = sorted(t for t, row in ledger.tickets.items() if row["run_id"] == earlier["run_id"])
    if zero_dispatch:
        if tickets:
            raise PermissionError("This run dispatched to the provider; it is never retried")
        return {
            "retry_of": earlier["run_id"],
            "reason": "zero_provider_dispatches",
            "dispatches": 0,
        }
    replies = provider_replies(earlier, tickets)
    if not tickets or not all(auth_rejected(replies.get(t)) for t in tickets):
        raise PermissionError(
            "Not every dispatch of this run was an authentication rejection without usage; "
            "a run that may have had model work is never retried"
        )
    outcome = LOCAL / "runs" / earlier["run_id"] / "outcome.json"
    return {
        "retry_of": earlier["run_id"],
        "reason": "auth_rejected",
        "dispatches": len(tickets),
        "rejections": [{"ticket": t, "http_status": replies[t]["http_status"]} for t in tickets],
        # The earlier records are kept as written; this record documents the correction.
        "earlier_recorded_status": read_json(outcome)["status"] if outcome.exists() else None,
        "corrected_status": "infrastructure_blocked",
        "corrected_reason": "auth_rejected",
    }


def run_one(
    domain: str,
    task_id: str,
    condition: str,
    *,
    read_key=read_key,
    read_balance=read_balance,
    retry_zero_dispatch: bool = False,
    retry_auth_rejected: bool = False,
    transport_factory=OpenRouterHTTP,
    identity=code_identity,
    live_dir: Path = LIVE,
    pack_root: Path = PACK_ROOT,
    prefix: str = "live",
) -> dict:
    OpenRouterHTTP(None).authorize()  # Closed gates refuse before any prompt, lock or record.
    cfg = config()
    order = run_order()
    entry = next(
        (
            r
            for r in order
            if (r["domain"], r["task_id"], r["condition"]) == (domain, task_id, condition)
        ),
        None,
    )
    if entry is None:
        raise ValueError("This run is not in the fixed sampled order")
    position = entry["position"]
    if entry["stage"] > cfg["approved_max_stage"]:
        raise PermissionError(f"Stage {entry['stage']} is not approved")
    tag = cfg["stage_tag"]
    code = identity(tag)
    if code["dirty"] or code["tag_commit"] is None or code["head"] != code["tag_commit"]:
        raise PermissionError(f"HEAD must be the clean commit tagged {tag}")
    if any(not attempts(live_dir, r["position"]) for r in order[: position - 1]):
        raise PermissionError("Earlier runs in the fixed order have not been attempted")
    if any(attempts(live_dir, r["position"]) for r in order[position:]):
        raise PermissionError("A later run has started; earlier runs are never repeated")
    for checkpoint in cfg["review_after_runs"]:
        if checkpoint < position and not review_path(live_dir, checkpoint).exists():
            raise PermissionError(f"The owner review after run {checkpoint} is not recorded")
    if not (live_dir / "ledger.json").exists():
        raise FileNotFoundError("Run init-ledger first")
    task = load_task(domain, task_id)
    proposed = cfg["proposed_limits"]
    cap = proposed["plain_run_usd" if condition == "plain" else "run_usd"][domain]
    active = live_dir / "active.lock"
    if active.exists():
        raise FileExistsError("active.lock exists: a run is active, or a launcher crashed")
    create_exclusive(active, {"position": position, "started_utc": now()})
    key = ""
    transport = None
    try:
        ledger = load_ledger(live_dir, cfg)
        if ledger.stopped:
            raise PermissionError(
                f"Campaign ledger stopped ({ledger.stopped}); usage unknown for "
                f"{blocking_unknown(ledger) or 'no run ticket'}; see 'If a run stops the campaign'"
            )
        retry = retry_record(
            attempts(live_dir, position), ledger, retry_zero_dispatch, retry_auth_rejected
        )
        attempt = 1 if retry is None else 2
        console = Console()
        name = label({**entry, "attempt": attempt})
        console.say(f"RootCheck focused benchmark: live run {name}")
        console.say(
            f"Checks passed: {domain} {task_id} {condition}, stage {entry['stage']}, "
            f"attempt {attempt}; HEAD {code['head']} is {tag}"
        )
        console.say(f"Campaign ledger loaded: exposure {ledger.exposure()} USD")
        key, key_source = obtain_key(read_key)
        validate_entry(key)
        console.say(
            "OpenRouter key "
            + ("read from the key file" if key_source == "file" else "entered")
            + " (hidden; held in memory only)"
        )
        transport = transport_factory(lambda: key)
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
        console.say("OpenRouter recognised the key (GET /api/v1/key: free, no model call)")
        credits = {
            "source": "operator_verified_balance",
            "verified_utc": now(),  # Time of entry, as approved.
            "available_usd": str(Decimal(read_balance().strip())),
        }
        console.say(f"Available credits entered: {credits['available_usd']} USD")
        require_run_funding(transport, ledger, cap, credits)  # Refuses before the run is locked.
        # The random suffix keeps run directories unique even within one second.
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        run_id = f"{prefix}-{position:02d}-{domain}-{task_id}-{condition}-a{attempt}-{stamp}"
        lock = {
            **entry,
            "attempt": attempt,
            "retry": retry,
            "run_id": run_id,
            "stage_tag": tag,
            "head": code["head"],
            "key_source": key_source,
            "key_check": key_check,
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
    outcome = {**lock, "status": "completed", "content_missing": None, "evaluation": None}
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
        outcome["status"] = (
            read_json(failure)["status"] if failure.exists() else "infrastructure_failed"
        )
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
    run = commands.add_parser("run")
    run.add_argument("domain", choices=DOMAINS)
    run.add_argument("task_id")
    run.add_argument("condition", choices=CONDITIONS)
    retry = run.add_mutually_exclusive_group()
    retry.add_argument("--retry-zero-dispatch", action="store_true")
    retry.add_argument("--retry-auth-rejected", action="store_true")
    reconcile = commands.add_parser("reconcile")
    reconcile.add_argument("ticket")
    reconcile.add_argument("--actual-usd", required=True)
    reconcile.add_argument("--note")
    commands.add_parser("recover-stale-lock")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.command == "reconcile":
        print(json.dumps(operator_reconcile(args.ticket, args.actual_usd, args.note), indent=2))
        return 0
    if args.command == "recover-stale-lock":
        return 0 if recover_stale_lock() is not None else 1
    if args.command == "order":
        approved = config()["approved_max_stage"]
        for r in run_order():
            state = "attempted" if attempts(LIVE, r["position"]) else "not attempted"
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
    if args.command == "review-ok":
        print(json.dumps({"review": str(record_review(args.position))}))
        return 0
    outcome = run_one(
        args.domain,
        args.task_id,
        args.condition,
        retry_zero_dispatch=args.retry_zero_dispatch,
        retry_auth_rejected=args.retry_auth_rejected,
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
