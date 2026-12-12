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
# Cached-input USD per million tokens: the input_cache_read prices of the approved endpoints
# (Azure for GPT-5 and GPT-5-mini, OpenAI standard for GPT-5.2) in the saved listings
# .local/review/v1.2-captures/endpoints-*.json, captured 2026-12-11T15:08:51Z.
CACHED_RATES = {
    "openai/gpt-5": D("0.125"),
    "openai/gpt-5-mini": D("0.03"),
    "openai/gpt-5.2": D("0.175"),
}
# Below the cheapest single token (a cached GPT-5-mini input token, $0.00000003): a match within
# it is agreement to the token.
COST_TOLERANCE = D("0.000000001")
# Usage fields the cost check reads; any other non-zero field is a price the host does not model.
PRICED_USAGE = {"prompt_tokens", "completion_tokens", "total_tokens", "cost", "is_byok"}
USAGE_DETAILS = {
    "prompt_tokens_details": "cached_tokens",
    "completion_tokens_details": "reasoning_tokens",
}


class AdmissionDenied(RuntimeError):
    pass


class AdmissionDeferred(RuntimeError):
    """The request fits once in-flight requests of its run are reconciled: wait, never stop."""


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


def nonzero(value) -> bool:
    if isinstance(value, dict):
        return any(nonzero(v) for v in value.values())
    if isinstance(value, list):
        return any(nonzero(v) for v in value)
    return value not in (None, 0, False, "", "0")


def counts(usage: dict) -> tuple:
    """Reasoning and cached tokens; an absent detail is 0, a malformed one stays as given."""
    reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
    return reasoning, cached


def cost_check(model: str, usage: dict, cost: Decimal) -> dict:
    """Whether a reported cost is explained by the reported tokens at RATES.

    The documented basis only: reasoning is part of completion_tokens and cached input is billed
    at its cached rate. Completion + reasoning is calculated and recorded, never accepted.
    """
    incoming, outgoing = usage["prompt_tokens"], usage["completion_tokens"]
    reasoning, cached = counts(usage)
    problems = []
    unpriced = set(usage) - PRICED_USAGE - set(USAGE_DETAILS) - {"cost_details"}
    problems += [f"unpriced usage field {k}" for k in sorted(unpriced) if nonzero(usage[k])]
    for details, field in USAGE_DETAILS.items():
        rest = {k: v for k, v in (usage.get(details) or {}).items() if k != field}
        problems += [f"unpriced {details}.{k}" for k in sorted(rest) if nonzero(rest[k])]
    if usage.get("is_byok") not in (None, False):
        problems.append("is_byok")
    upstream = (usage.get("cost_details") or {}).get("upstream_inference_cost")
    if upstream is not None and abs(D(str(upstream)) - cost) > COST_TOLERANCE:
        problems.append("cost_details.upstream_inference_cost differs from cost")
    valid = all(type(v) is int and v >= 0 for v in (reasoning, cached)) and cached <= incoming
    if not valid:
        problems.append("reasoning or cached tokens unusable for pricing")
        return {"verified": False, "problems": problems, "basis": "completion_includes_reasoning"}
    a, b = RATES[model]
    documented = (a * (incoming - cached) + CACHED_RATES[model] * cached + b * outgoing) / D(
        1000000
    )
    with_reasoning = documented + b * reasoning / D(1000000)
    difference = cost - documented
    if abs(difference) > COST_TOLERANCE:
        problems.append("cost differs from the documented basis at RATES")
    return {
        "verified": not problems,
        "problems": problems,
        "basis": "completion_includes_reasoning",
        "expected_usd": str(documented),
        "difference_usd": str(difference),
        "completion_plus_reasoning_usd": str(with_reasoning),
        "matches_completion_plus_reasoning": abs(cost - with_reasoning) <= COST_TOLERANCE,
        "tolerance_usd": str(COST_TOLERANCE),
    }


def anomaly(model: str, response: dict, check: dict) -> dict:
    """A host-only record of contradictory token details; the reported values are kept as is."""
    usage = response["usage"]
    incoming, outgoing = usage["prompt_tokens"], usage["completion_tokens"]
    reasoning, cached = counts(usage)
    violations = []
    if type(reasoning) is not int or reasoning < 0:
        violations.append("reasoning_tokens is not a non-negative integer")
    elif reasoning > outgoing:
        violations.append("reasoning_tokens > completion_tokens")
    if type(cached) is not int or cached < 0:
        violations.append("cached_tokens is not a non-negative integer")
    elif cached > incoming:
        violations.append("cached_tokens > prompt_tokens")
    usable = type(reasoning) is int and reasoning >= 0
    return {
        "kind": "usage_metadata_anomaly",
        "model": model,
        "generation_id": response.get("id"),
        "provider": response.get("provider"),
        "reported": {
            "prompt_tokens": incoming,
            "completion_tokens": outgoing,
            "reasoning_tokens": reasoning,
            "cached_tokens": cached,
            "cost": usage["cost"],
        },
        "violations": violations,
        "interpretations": {
            "completion_includes_reasoning": {
                "output_tokens": outgoing,
                "visible_output_tokens": outgoing - reasoning if usable else None,
                "feasible": usable and reasoning <= outgoing,
                "implied_cost_usd": check.get("expected_usd"),
            },
            "completion_excludes_reasoning": {
                "output_tokens": outgoing + reasoning if usable else None,
                "visible_output_tokens": outgoing,
                "implied_cost_usd": check.get("completion_plus_reasoning_usd"),
            },
        },
        "cost_verified": check["verified"],
        "host_only": True,
    }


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

    def start(self, run_id, *, run_usd=None, seconds=None, requests=None):
        if run_id in self.runs:
            raise ValueError("Run identity already exists")
        self.runs[run_id] = {
            "deadline": self.clock()
            + min(self.limits.seconds, self.limits.seconds if seconds is None else seconds),
            "ceiling_usd": str(
                min(D(self.limits.run_usd), D(self.limits.run_usd if run_usd is None else run_usd))
            ),
            "request_limit": min(
                self.limits.requests, self.limits.requests if requests is None else requests
            ),
            "tokens": 0,
            "stop": None,
            "half_cap_warning": False,
        }

    def stop_run(self, run_id, reason):
        with self.lock:
            self.runs[run_id]["stop"] = reason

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
            if len(rows) >= run["request_limit"]:
                self.deny(run_id, "request_limit")
            outstanding = sum(
                r["input_bound"] + r["output_bound"] for r in rows if r["state"] != "reconciled"
            )
            reservation = price(model, incoming, outgoing) * D("1.05")
            # In flight: reserved and dispatched, so released on reconciliation.
            flight = [r for r in rows if r["state"] == "reserved"]
            freed_usd = sum((r["reserved"] for r in flight), D(0))
            checks = (
                (
                    "total_token_reservation",
                    run["tokens"] + outstanding + incoming + outgoing - self.limits.tokens,
                    sum(r["input_bound"] + r["output_bound"] for r in flight),
                ),
                (
                    "run_budget",
                    self.exposure(run_id) + reservation - D(run["ceiling_usd"]),
                    freed_usd,
                ),
                (
                    "campaign_budget",
                    self.exposure() + reservation - D(self.limits.campaign_usd),
                    freed_usd,
                ),
            )
            for reason, excess, freed in checks:
                if excess > freed:  # Would not fit even with nothing in flight.
                    if reason == "campaign_budget":
                        self.stopped = reason
                    self.deny(run_id, reason)
            for reason, excess, _ in checks:
                if excess > 0:
                    raise AdmissionDeferred(reason)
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
            if (
                incoming > row["input_bound"]
                or outgoing > row["output_bound"]
                or cost > row["reserved"]
            ):
                row["spent"] = cost
                self.unknown(ticket, "reservation_exceeded")
                raise AdmissionDenied(self.stopped)
            # Reasoning is a detail of completion_tokens, not an added token total.
            reasoning, cached = counts(usage)
            check = cost_check(row["model"], usage, cost)
            row["cost_check"] = check
            consistent = (
                type(reasoning) is int
                and 0 <= reasoning <= outgoing
                and type(cached) is int
                and 0 <= cached <= incoming
            )
            counted = incoming + outgoing
            if not consistent:
                row["usage_anomaly"] = anomaly(row["model"], response, check)
                if not check["verified"]:
                    # The cost cannot be trusted: the request-level reservation stays held.
                    self.unknown(ticket, "inconsistent_usage_details")
                    raise AdmissionDenied(self.stopped)
                # Verified cost, anomalous tokens: completion + reasoning counts for the limit.
                counted = incoming + outgoing + reasoning
                if outgoing + reasoning > row["output_bound"]:
                    row["spent"] = cost
                    self.unknown(ticket, "reservation_exceeded")
                    raise AdmissionDenied(self.stopped)
            elif not check["verified"]:
                self.warnings.append(
                    {
                        "kind": "cost_check_mismatch",
                        "run_id": row["run_id"],
                        "ticket": ticket,
                        "problems": check["problems"],
                        "host_only": True,
                    }
                )
            row.update(
                spent=cost,
                reserved=D(0),
                state="reconciled",
                reported_cost=cost,
                estimated_uncached_cost=price(row["model"], incoming, outgoing),
                reasoning_tokens=reasoning,
                cached_tokens=cached,
                tokens_counted=counted,
                tokens_counted_basis="prompt+completion"
                if consistent
                else "prompt+completion+reasoning (anomalous usage, conservative)",
            )
            self.runs[row["run_id"]]["tokens"] += counted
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
