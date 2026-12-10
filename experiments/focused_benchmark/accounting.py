"""Host-owned reservations. Prices/caps are proposals, never live authorization."""

import json
import time
from dataclasses import dataclass
from decimal import Decimal
from threading import RLock

D = Decimal
RATES = {
    "openai/gpt-5": (D("1.25"), D("10")),
    "openai/gpt-5-mini": (D("0.25"), D("2")),
    "openai/gpt-5.2": (D("1.75"), D("14")),
}


class AdmissionDenied(RuntimeError):
    pass


class ResourceStopped(TimeoutError):
    """Host stop; never deliver this exception as model feedback."""

    def __init__(self, reason, **resources):
        super().__init__(reason)
        self.reason = reason
        self.resources = resources


@dataclass(frozen=True)
class Limits:
    run_usd: str = "4.50"
    campaign_usd: str = "85"
    requests: int = 64
    tokens: int = 1000000
    seconds: float = 3600


def price(model: str, incoming: int, outgoing: int) -> Decimal:
    a, b = RATES[model]
    return (a * incoming + b * outgoing) / D(1000000)


def messages(prompt):
    if isinstance(prompt, str):
        return [{"role": "user", "content": prompt}]
    if not isinstance(prompt, list) or not all(
        isinstance(m, dict)
        and set(m) == {"role", "content"}
        and m["role"] in {"system", "user", "assistant"}
        and isinstance(m["content"], str)
        for m in prompt
    ):
        raise ValueError("Only exact text messages are supported")
    return prompt


def input_bounds(prompt, encoding) -> tuple[int, int]:
    rows = messages(prompt)
    # Tokenizer count for feasibility; framing headroom is explicit. Financial
    # reservation uses a byte upper bound, capped at endpoint maximum accepted input.
    count = (
        sum(len(encoding.encode(m["content"], disallowed_special=())) for m in rows)
        + 2048
        + 16 * len(rows)
    )
    upper = len(json.dumps(rows, ensure_ascii=False).encode()) + 2048 + 128 * len(rows)
    return count, min(upper, 272000)


class Ledger:
    def __init__(self, limits=None, *, clock=time.monotonic):
        self.limits, self.clock = limits if limits is not None else Limits(), clock
        self.lock = RLock()
        self.runs = {}
        self.tickets = {}
        self.stopped = None
        self.warnings = []

    def start(self, run_id, *, run_usd=None, seconds=None):
        if run_id in self.runs:
            raise ValueError("Run identity already exists")
        self.runs[run_id] = {
            "deadline": self.clock()
            + min(self.limits.seconds, self.limits.seconds if seconds is None else seconds),
            "ceiling_usd": str(
                min(D(self.limits.run_usd), D(self.limits.run_usd if run_usd is None else run_usd))
            ),
            "tokens": 0,
            "stop": None,
            "half_cap_warning": False,
        }

    def exposure(self, run_id=None):
        return sum(
            (
                r["spent"] + r["reserved"]
                for r in self.tickets.values()
                if run_id is None or r["run_id"] == run_id
            ),
            D(0),
        )

    def deny(self, run_id, reason):
        self.runs[run_id]["stop"] = reason
        raise AdmissionDenied(reason)

    def admit(self, run_id, model, incoming, outgoing, *, estimated_input=None):
        with self.lock:
            run = self.runs[run_id]
            if self.stopped or run["stop"]:
                raise AdmissionDenied(self.stopped or run["stop"])
            if self.clock() >= run["deadline"]:
                self.deny(run_id, "wall_clock")
            if (
                model not in RATES
                or type(incoming) is not int
                or type(outgoing) is not int
                or not (0 <= incoming <= 272000 and 0 < outgoing <= 128000)
            ):
                self.deny(run_id, "model_or_token_bound")
            if estimated_input is not None and estimated_input > 270000:
                self.deny(run_id, "input_capacity")
            rows = [r for r in self.tickets.values() if r["run_id"] == run_id]
            if len(rows) >= self.limits.requests:
                self.deny(run_id, "request_limit")
            outstanding = sum(
                r["input_bound"] + r["output_bound"] for r in rows if r["state"] != "reconciled"
            )
            if run["tokens"] + outstanding + incoming + outgoing > self.limits.tokens:
                self.deny(run_id, "total_token_reservation")
            reservation = price(model, incoming, outgoing) * D("1.05")
            if self.exposure(run_id) + reservation > D(run["ceiling_usd"]):
                self.deny(run_id, "run_budget")
            if self.exposure() + reservation > D(self.limits.campaign_usd):
                self.stopped = "campaign_budget"
                self.deny(run_id, self.stopped)
            ticket = f"request-{len(self.tickets) + 1:05d}"
            self.tickets[ticket] = {
                "run_id": run_id,
                "model": model,
                "input_bound": incoming,
                "output_bound": outgoing,
                "reserved": reservation,
                "spent": D(0),
                "state": "reserved",
            }
            self.warn_half_cap(run_id)
            return ticket

    def warn_half_cap(self, run_id):
        run = self.runs[run_id]
        cap = D(run["ceiling_usd"])
        if not run["half_cap_warning"] and cap > 0 and self.exposure(run_id) >= cap / 2:
            run["half_cap_warning"] = True
            self.warnings.append(
                {
                    "kind": "financial_half_cap",
                    "run_id": run_id,
                    "exposure_usd": str(self.exposure(run_id)),
                    "ceiling_usd": str(cap),
                    "basis": "spent_plus_outstanding_reservations",
                    "host_only": True,
                }
            )

    def unknown(self, ticket, reason):
        with self.lock:
            self.tickets[ticket]["state"] = "usage_unknown"
            self.stopped = self.stopped or reason

    def reconcile(self, ticket, response):
        with self.lock:
            row = self.tickets[ticket]
            if row["state"] == "reconciled":
                raise ValueError("Duplicate reconciliation")
            usage = response.get("usage") or {}
            incoming, outgoing = usage.get("prompt_tokens"), usage.get("completion_tokens")
            actual = usage.get("cost")
            if any(type(v) is not int or v < 0 for v in (incoming, outgoing)) or actual is None:
                self.unknown(ticket, "missing_usage_or_cost")
                raise AdmissionDenied(self.stopped)
            cost = D(str(actual))
            if not cost.is_finite() or cost < 0:
                self.unknown(ticket, "invalid_cost")
                raise AdmissionDenied(self.stopped)
            # Reasoning is a detail of completion_tokens, not an added token total.
            reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
            cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
            if (
                type(reasoning) is not int
                or not 0 <= reasoning <= outgoing
                or type(cached) is not int
                or not 0 <= cached <= incoming
            ):
                self.unknown(ticket, "inconsistent_usage_details")
                raise AdmissionDenied(self.stopped)
            if (
                incoming > row["input_bound"]
                or outgoing > row["output_bound"]
                or cost > row["reserved"]
            ):
                row["spent"] = cost
                self.unknown(ticket, "reservation_exceeded")
                raise AdmissionDenied(self.stopped)
            row.update(
                spent=cost,
                reserved=D(0),
                state="reconciled",
                reported_cost=cost,
                estimated_uncached_cost=price(row["model"], incoming, outgoing),
                reasoning_tokens=reasoning,
                cached_tokens=cached,
            )
            self.runs[row["run_id"]]["tokens"] += incoming + outgoing
            self.warn_half_cap(row["run_id"])

    def snapshot(self):
        return json.loads(
            json.dumps(
                {
                    "runs": self.runs,
                    "tickets": self.tickets,
                    "stop": self.stopped,
                    "exposure_usd": self.exposure(),
                    "warnings": self.warnings,
                },
                default=str,
            )
        )
