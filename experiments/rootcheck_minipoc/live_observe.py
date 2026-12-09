"""Plain terminal tee and exports of existing runtime/broker observations.

Host arrival order is recorded separately from the worker's original event order.
This module neither validates outcomes nor selects or repairs model actions.
"""

import json
import re
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from threading import RLock


def plain(text: str) -> str:
    """Make terminal control characters visible; keep Unicode and ordinary newlines."""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", lambda m: f"\\x{ord(m[0]):02x}", text)


class Tee:
    def __init__(self, terminal, transcript, lock, secrets):
        self.terminal, self.transcript = terminal, transcript
        self.lock, self.secrets = lock, secrets

    def write(self, value):
        text = plain(value)
        for secret in self.secrets:
            text = text.replace(secret, "[REDACTED]")
        with self.lock:
            self.transcript.write(text)
            self.transcript.flush()
            self.terminal.write(text)
            self.terminal.flush()
        return len(value)

    def flush(self):
        with self.lock:
            self.transcript.flush()
            self.terminal.flush()

    def isatty(self):
        return False

    @property
    def encoding(self):
        return "utf-8"


class RunObservation:
    def __init__(self, results: Path, scenario: str, *, offline: bool = False):
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        self.run_id = f"{'OFFLINE-' if offline else ''}{scenario}-{stamp}-{uuid.uuid4().hex[:8]}"
        self.directory = results / self.run_id
        self.directory.mkdir(parents=True, exist_ok=False)
        self.broker_id = "broker-" + uuid.uuid4().hex
        self.scenario, self.offline = scenario, offline
        self.started = time.monotonic()
        self.secrets: list[str] = []
        self.events: list[dict] = []
        self.configuration: dict = {}
        self.export_details: dict = {}
        self.rootcheck_ledger: dict = {"nodes": [], "actions": [], "status": "not_started"}
        self.worker_ids: set[str] = set()
        self.depths: dict[str, int] = {}
        self.iterations: dict[str, int] = {}
        self.provider_states: dict[str, str] = {}
        self.last_broker_record: dict = {}
        self.offset = 0
        self.partial = b""
        self.stream = (self.directory / "trace.jsonl").open("x", encoding="utf-8")
        self.export("initializing")

    @contextmanager
    def capture(self):
        with (self.directory / "terminal-output.txt").open(
            "x", encoding="utf-8", newline="\n"
        ) as log:
            original_out, original_err = sys.stdout, sys.stderr
            lock = RLock()
            sys.stdout = Tee(original_out, log, lock, self.secrets)
            sys.stderr = Tee(original_err, log, lock, self.secrets)
            try:
                print(f"[RUN] {self.run_id} scenario={self.scenario} offline={self.offline}")
                print(f"[ARTIFACTS] {self.directory}")
                print(f"[BROKER] {self.broker_id}; worker observer uses this run identity")
                yield self
            except BaseException as exc:
                self.note(
                    "termination",
                    status="interrupted" if isinstance(exc, KeyboardInterrupt) else "failed",
                    failure_type=type(exc).__name__,
                )
                self.export(
                    "interrupted" if isinstance(exc, KeyboardInterrupt) else "failed",
                    failure_type=type(exc).__name__,
                )
                raise
            finally:
                sys.stdout.flush()
                sys.stderr.flush()
                sys.stdout, sys.stderr = original_out, original_err
                self.stream.close()

    def note(self, kind, **details):
        self.event("host", {"kind": kind, **details})

    def event(self, source, event):
        row = {
            "arrival_seq": len(self.events) + 1,
            "source": source,
            "elapsed_seconds": time.monotonic() - self.started,
            "event": event,
        }
        # All input is credential-free evidence, never transport headers or environment.
        encoded = json.dumps(row, ensure_ascii=False, allow_nan=False)
        for secret in self.secrets:
            encoded = encoded.replace(secret, "[REDACTED]")
        row = json.loads(encoded)
        self.stream.write(encoded + "\n")
        self.stream.flush()
        self.events.append(row)
        event = row["event"]
        if "h2_ledger" in event:
            self.rootcheck_ledger = event["h2_ledger"]
        if event["kind"] == "h2_ledger_final":
            self.rootcheck_ledger = event["ledger"]
        self.display(event)

    def display(self, event):
        kind = event["kind"]
        node = event.get("node")
        if kind == "node_start":
            self.depths[event["event_id"]] = event["depth"]
        depth = self.depths.get(node, event.get("depth", 0))
        if kind == "provider_dispatch" and isinstance(event.get("request"), list):
            self.iterations[node] = self.iterations.get(node, 0) + 1
        label = f"{'  ' * depth}[{kind}] node={node or '-'} depth={depth} turn={self.iterations.get(node, '-')}"
        # Full raw payloads remain in trace.json. These events contain requested
        # message lists or redundant full namespaces; avoid repeating them on screen.
        if kind in {"socket_request", "formatted_results"}:
            return
        if kind == "provider_dispatch":
            details = {k: event.get(k) for k in ("request_id", "model", "action")}
            details["note"] = "admitted request; dispatch observation is not a returned response"
        elif kind == "rootcheck_cp1":
            details = {
                k: event["record"].get(k)
                for k in (
                    "id",
                    "node",
                    "route",
                    "contract",
                    "source_bound",
                    "source_hash",
                    "input_hash",
                    "contract_hash",
                    "replacement_of",
                    "feedback_status",
                )
            }
        elif kind in {"rootcheck_cp2", "rootcheck_cp3"}:
            details = {
                k: event["record"].get(k)
                for k in (
                    "id",
                    "result_id",
                    "verdict",
                    "checks",
                    "execution_status",
                    "child_nodes",
                    "replacement_of",
                    "replaced_by",
                    "same_support_binding",
                    "feedback_status",
                )
            }
            details["policy"] = "advisory; raw result proceeds to caller"
        elif kind.startswith("rootcheck_cp5_"):
            record = event["record"]
            details = {
                "action": record["id"],
                "feedback_status": record["feedback_status"],
                "attempt": record["delivery_attempts"][-1],
                "meaning": "Returned client response acknowledges delivery, not understanding.",
            }
        elif kind == "rootcheck_node_open":
            details = {
                k: event["record"].get(k)
                for k in ("id", "parent", "parent_action", "depth", "status")
            }
        elif kind == "rootcheck_nodes_update":
            details = {
                "nodes": [
                    {k: n[k] for k in ("id", "parent", "parent_action", "depth", "status")}
                    for n in event["nodes"]
                ]
            }
        elif kind == "h2_ledger_final":
            details = {
                "nodes": len(event["ledger"]["nodes"]),
                "actions": len(event["ledger"]["actions"]),
                "feedback": {a["id"]: a["feedback_status"] for a in event["ledger"]["actions"]},
            }
        else:
            details = {
                k: v
                for k, v in event.items()
                if k
                not in {
                    "kind",
                    "node",
                    "seq",
                    "event_id",
                    "monotonic_ns",
                    "h2_ledger",
                    "locals",
                    "source_hashes",
                    "runtime_hashes",
                }
            }
        print(label, flush=True)
        for key, value in details.items():
            if value is not None:
                text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                print(f"{'  ' * depth}  {key}: {text}", flush=True)

    def pump(self, path):
        """Tail only complete UTF-8 JSONL records; broker retains any incomplete line."""
        if not path.exists():
            return
        with path.open("rb") as stream:
            stream.seek(self.offset)
            data = stream.read()
            self.offset += len(data)
        lines = (self.partial + data).split(b"\n")
        self.partial = lines.pop()
        for line in lines:
            if line:
                event = json.loads(line)
                if event["event_id"] not in self.worker_ids:
                    self.worker_ids.add(event["event_id"])
                    self.event("worker", event)

    def broker_state(self, broker):
        """Called on the host polling thread, never on a provider transport thread."""
        self.last_broker_record = {
            "ledger": broker.ledger.snapshot(),
            "provider_records": json.loads(json.dumps(broker.records)),
        }
        for record in broker.records:
            identifier = record["request_id"]
            state = json.dumps(record, sort_keys=True)
            if self.provider_states.get(identifier) == state:
                continue
            self.provider_states[identifier] = state
            response = record.get("provider_response", {})
            self.note(
                "broker_request_update",
                request_id=identifier,
                ticket=record["ticket"],
                requested_model=record["body"]["model"],
                reported_model=response.get("model", "not reported"),
                correlation=record["worker_correlation"],
                delivered=record["delivered"],
                usage=response.get("usage"),
                verification=record.get("verification"),
                failure_type=record.get("failure_type"),
                accounting=broker.ledger.snapshot(),
            )

    def finish(self, record, assessment):
        # Retain events observed after the last poll, preserving original worker sequence.
        for event in record.get("observed_prefix", []):
            if event["event_id"] not in self.worker_ids:
                self.worker_ids.add(event["event_id"])
                self.event("worker", event)
        self.rootcheck_ledger = assessment["ledger"]
        if self.scenario == "A-control":
            self.rootcheck_ledger = {**self.rootcheck_ledger, "validation_enabled": False}
        worker_response = (record.get("result") or {}).get("response") or {}
        if worker_response.get("ok") is False:
            self.note("worker_failure", traceback=worker_response.get("traceback"))
        self.note(
            "final_evaluation_host_only", **{k: v for k, v in assessment.items() if k != "ledger"}
        )
        self.note(
            "termination",
            status=record["status"],
            reason=record.get("reason"),
            accounting=record["ledger"],
            cleanup=record.get("cleanup"),
            duration_seconds=time.monotonic() - self.started,
            request_count=len(record["ledger"]["tickets"]),
        )
        self.export(record["status"], broker_record=record, assessment_evaluator_only=assessment)

    def export(self, status, **extra):
        self.status = status
        self.export_details.update(extra)
        extra = dict(self.export_details)
        if "broker_record" not in extra and self.last_broker_record:
            extra["broker_record"] = self.last_broker_record
        ledger = extra.get("broker_record", {}).get("ledger", {})
        tickets = list(ledger.get("tickets", {}).values())
        provider = extra.get("broker_record", {}).get("provider_records", [])
        assessment = extra.get("assessment_evaluator_only", {})
        accounting = {
            "requests": len(tickets),
            "accounted_spending_usd": str(sum((Decimal(t["spent"]) for t in tickets), Decimal(0))),
            "outstanding_reservations_usd": str(
                sum((Decimal(t["reserved"]) for t in tickets), Decimal(0))
            ),
            "reported_charges_usd": [
                r.get("provider_response", {}).get("usage", {}).get("cost") for r in provider
            ],
            "reported_usage": [r.get("provider_response", {}).get("usage") for r in provider],
            "known_prompt_tokens": sum(
                r.get("provider_response", {}).get("usage", {}).get("prompt_tokens", 0)
                for r in provider
            ),
            "known_completion_tokens": sum(
                r.get("provider_response", {}).get("usage", {}).get("completion_tokens", 0)
                for r in provider
            ),
            "requests_without_reported_usage": sum(
                not r.get("provider_response", {}).get("usage") for r in provider
            ),
        }
        trace = {
            "run_id": self.run_id,
            "broker_run_id": self.broker_id,
            "scenario": self.scenario,
            "offline": self.offline,
            "status": status,
            "configuration": self.configuration,
            "chronological_host_arrivals": self.events,
            "ordering": "Host arrival order; worker seq/event_id retain worker order. Sources are not globally synchronized.",
            **extra,
        }
        summary = {
            "run_id": self.run_id,
            "broker_run_id": self.broker_id,
            "scenario": self.scenario,
            "offline": self.offline,
            "status": status,
            "duration_seconds": time.monotonic() - self.started,
            "accounting": accounting,
            "evidence_summary": {k: v for k, v in assessment.items() if k != "ledger"},
            "actual_delegation_paths": sorted(
                {
                    r["event"]["path"]
                    for r in self.events
                    if r["event"]["kind"] == "delegation_model_routing"
                }
            ),
            "python_blocks": sum(r["event"]["kind"] == "python_start" for r in self.events),
            "checkpoints": {
                kind: sum(r["event"]["kind"] == kind for r in self.events)
                for kind in (
                    "rootcheck_cp1",
                    "rootcheck_cp2",
                    "rootcheck_cp3",
                    "rootcheck_cp5_dispatch",
                    "rootcheck_cp5_delivery",
                )
            },
            "failure_type": extra.get("failure_type"),
            "limitations": "Coverage indexes and returned feedback do not establish model understanding, autonomous recovery or causal propagation. Inspect the exact actions and requests.",
            "artifacts": {
                name: str(self.directory / name)
                for name in (
                    "terminal-output.txt",
                    "trace.jsonl",
                    "trace.json",
                    "trace.pretty.json",
                    "ledger.json",
                    "summary.json",
                )
            },
            "raw_broker_artifacts": extra.get("broker_record", {}).get("trace_files", {}),
        }
        for name, value, indent in (
            ("trace.json", trace, None),
            ("trace.pretty.json", trace, 2),
            ("ledger.json", self.rootcheck_ledger, 2),
            ("summary.json", summary, 2),
        ):
            data = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=indent)
            for secret in self.secrets:
                data = data.replace(secret, "[REDACTED]")
            temporary = self.directory / (name + ".tmp")
            temporary.write_text(data + "\n", encoding="utf-8")
            temporary.replace(self.directory / name)
