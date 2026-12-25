"""Shared states, decision records and validated policy.

Section references are to the amended Phase 0 record (P0) and the design baseline (v3.3).
"""

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any, TypeVar

SETTINGS_PATH = Path(__file__).resolve().parent / "settings.json"

State = TypeVar("State", bound=StrEnum)


class RelevanceState(StrEnum):
    """Question A (P0 §3)."""

    YES = "YES"
    NO_PATH = "NO_PATH"
    NO_BELOW_THRESHOLD = "NO_BELOW_THRESHOLD"
    INDETERMINATE = "INDETERMINATE"
    NOT_EVALUATED = "NOT_EVALUATED"


class RiskState(StrEnum):
    """Question B (P0 §4)."""

    YES = "YES"
    NO = "NO"
    INDETERMINATE = "INDETERMINATE"
    NOT_EVALUATED = "NOT_EVALUATED"


class CoverageState(StrEnum):
    """Question C. The first six members are declared in precedence order (v3.3 §6.3)."""

    FAILED = "FAILED"
    COVERED = "COVERED"
    INDETERMINATE = "INDETERMINATE"
    PARTIAL = "PARTIAL"
    INCONCLUSIVE = "INCONCLUSIVE"
    UNCHECKED = "UNCHECKED"
    NOT_EVALUATED = "NOT_EVALUATED"


class FeasibilityState(StrEnum):
    """Question D (P0 §6)."""

    YES = "YES"
    NO = "NO"
    INDETERMINATE = "INDETERMINATE"
    NOT_EVALUATED = "NOT_EVALUATED"


class SampleCompletion(StrEnum):
    """Whether a requested audit was carried out, kept apart from coverage (v3.3 §6.3)."""

    YES = "YES"
    NO = "NO"
    UNKNOWN = "UNKNOWN"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class EvidenceStatus(StrEnum):
    """Basis for a recorded or derived fact (v3.3 §3.4)."""

    OBSERVED = "OBSERVED"
    DERIVED = "DERIVED"
    AMBIGUOUS = "AMBIGUOUS"
    UNAVAILABLE = "UNAVAILABLE"


class Action(StrEnum):
    """Outcome at CP5 (v3.3 §6.6)."""

    NATIVE = "NATIVE"
    ALLOW = "ALLOW"
    HOLD = "HOLD"


class ReasonCode(StrEnum):
    """Reasons fixed by the specification. Later steps add theirs with a source section."""

    NO_ROOT_PROPOSAL = "NO_ROOT_PROPOSAL"  # v3.3 §6.6
    ALREADY_HELD = "ALREADY_HELD"  # v3.3 §6.6
    NO_CONFIRMED_FIT = "NO_CONFIRMED_FIT"  # v3.3 §6.6
    MESSAGE_TOO_LONG = "message_too_long"  # P0 §7, spelled as recorded there
    NO_SUPPORTED_RISK_FOUND = "NO_SUPPORTED_RISK_FOUND"  # P0 §7, never "verified"
    SEARCH_INCOMPLETE = "SEARCH_INCOMPLETE"  # P0 §2.2
    UNRECOGNISED_CALL = "UNRECOGNISED_CALL"  # P0 §2.2 and §8
    LATER_SAME_TURN_CHECK = "LATER_SAME_TURN_CHECK"  # v3.3 §6.4


class CheckStatus(StrEnum):
    """Status of a preflight or acceptance assertion."""

    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    NOT_RUN = "NOT RUN"


@dataclass(frozen=True)
class ResultVersion:
    """Run-local identity of one produced result (v3.3 §3.5)."""

    run: str
    turn: int
    block: int
    event: str
    binding: str
    revision: int


@dataclass(frozen=True)
class Share:
    """A count that always travels with its denominator and unit (P0 §3)."""

    numerator: int
    denominator: int
    unit: str

    def __post_init__(self) -> None:
        if not 0 <= self.numerator <= self.denominator:
            raise ValueError(f"invalid share {self.numerator}/{self.denominator}")
        if not self.unit:
            raise ValueError("a share needs a unit")


@dataclass(frozen=True)
class Assessment:
    """One row per run, proposal, result version, risk and scope (v3.3 §3.6)."""

    run: str
    proposal_id: str
    version: ResultVersion
    risk_id: str
    scope: str
    policy_revision: str
    a: RelevanceState = RelevanceState.NOT_EVALUATED
    b: RiskState = RiskState.NOT_EVALUATED
    c: CoverageState = CoverageState.NOT_EVALUATED
    d: FeasibilityState = FeasibilityState.NOT_EVALUATED
    source_event_ids: tuple[str, ...] = ()  # in event order
    helper_slot: str | None = None
    dependency_path: tuple[str, ...] = ()
    exposure: Share | None = None
    fallback_share: Share | None = None  # over classifications, separate from exposure (v3.3 §6.2)
    attribution_basis: EvidenceStatus | None = None
    reasons: tuple[ReasonCode, ...] = ()
    matching_check_ids: tuple[str, ...] = ()
    budget_snapshot: "SimulatedResources | None" = None
    action: Action | None = None

    def __post_init__(self) -> None:
        stages = (
            ("B", self.b, self.a is RelevanceState.YES),
            ("C", self.c, self.b is RiskState.YES),
            ("D", self.d, self.c is CoverageState.UNCHECKED),
        )
        for name, state, reachable in stages:
            if state != "NOT_EVALUATED" and not reachable:
                raise ValueError(f"question {name} was evaluated although an earlier stage stopped")


class SettingsError(ValueError):
    """The settings file is missing a value, has an extra one or holds an invalid one."""


@dataclass(frozen=True)
class Threshold:
    numerator: int
    denominator: int


@dataclass(frozen=True)
class HoldCondition:
    a: RelevanceState
    b: RiskState
    c: CoverageState
    d: FeasibilityState


@dataclass(frozen=True)
class TokenizerSettings:
    package: str
    version: str
    encoding: str
    cache_file: str
    cache_directory: str


@dataclass(frozen=True)
class ResourceAllowance:
    limit: int | Decimal
    used: int | Decimal
    reserve: int | Decimal


@dataclass(frozen=True)
class SimulatedResources:
    time_seconds: ResourceAllowance
    cost_usd: ResourceAllowance
    total_tokens: ResourceAllowance
    requests: ResourceAllowance
    root_iterations: ResourceAllowance


@dataclass(frozen=True)
class Policy:
    """The frozen settings (P0 §8). `revision` is the settings file's SHA-256 with LF endings."""

    revision: str
    exposure_threshold: Threshold
    sample_size_cap: int
    sampling_method: str
    sampling_seed: int
    index_convention: str
    hold_condition: HoldCondition
    holds_per_run: int
    risks_per_message: int
    message_limit_tokens: int
    tokenizer: TokenizerSettings
    recognised_libraries: tuple[str, ...]
    recognised_harness_calls: tuple[str, ...]
    shadow_replay: bool
    simulated_resources: SimulatedResources


# Only these mechanisms are implemented, so any other declared choice is rejected.
SAMPLING_METHOD = "random.Random(seed).sample(sorted_indices, size)"
INDEX_CONVENTION = "zero_based_position_in_applicable_records"

SETTINGS_KEYS = {
    "exposure_threshold",
    "sample_size_cap",
    "sampling",
    "index_convention",
    "hold_condition",
    "holds_per_run",
    "risks_per_message",
    "message_limit_tokens",
    "tokenizer",
    "recognised_libraries",
    "recognised_harness_calls",
    "shadow_replay",
    "simulated_resources",
}
FRACTIONAL_RESOURCES = {"time_seconds", "cost_usd"}


def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """`object_pairs_hook` for JSON files where a repeated key would hide a value."""
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError(f"duplicate key in {sorted(keys)}")
    return dict(pairs)


def reject_constant(name: str) -> None:
    raise ValueError(f"{name} is not allowed")


def require_keys(value: Any, expected: set[str], where: str) -> dict[str, Any]:
    if type(value) is not dict:
        raise SettingsError(f"{where}: expected an object")
    missing, extra = sorted(expected - set(value)), sorted(set(value) - expected)
    if missing or extra:
        raise SettingsError(f"{where}: missing {missing}, extra {extra}")
    return value


def require_int(value: Any, minimum: int, where: str) -> int:
    if type(value) is not int or value < minimum:
        raise SettingsError(f"{where}: expected an integer of at least {minimum}")
    return value


def require_text(value: Any, where: str) -> str:
    if type(value) is not str or not value:
        raise SettingsError(f"{where}: expected non-empty text")
    return value


def require_equal(value: Any, supported: Any, where: str) -> Any:
    if type(value) is not type(supported) or value != supported:
        raise SettingsError(f"{where}: only {supported!r} is supported")
    return value


def require_names(value: Any, where: str) -> tuple[str, ...]:
    if type(value) is not list or not value:
        raise SettingsError(f"{where}: expected a non-empty list")
    names = tuple(require_text(name, where) for name in value)
    if len(names) != len(set(names)):
        raise SettingsError(f"{where}: repeated name")
    return names


def require_state(value: Any, states: type[State], where: str) -> State:
    if value not in list(states) or value == "NOT_EVALUATED":
        raise SettingsError(f"{where}: {value!r} is not an outcome of this question")
    return states(value)


def parse_allowance(value: Any, fractional: bool, where: str) -> ResourceAllowance:
    fields = require_keys(value, {"limit", "used", "reserve"}, where)
    allowed = (int, Decimal) if fractional else (int,)
    for name, amount in fields.items():
        if type(amount) not in allowed or amount < 0:
            raise SettingsError(f"{where}.{name}: expected a non-negative amount")
    return ResourceAllowance(**fields)


def parse_policy(raw: bytes) -> Policy:
    """Validate settings bytes strictly. Nothing is defaulted, coerced or ignored."""
    try:
        # Decimal keeps the boundary rule exact: equality passes, one unit below fails (P0 §6).
        data = json.loads(
            raw.decode("utf-8"),
            parse_float=Decimal,
            parse_constant=reject_constant,
            object_pairs_hook=reject_duplicate_keys,
        )
    except ValueError as exc:
        raise SettingsError(f"settings: {exc}") from exc

    data = require_keys(data, SETTINGS_KEYS, "settings")
    threshold = require_keys(
        data["exposure_threshold"], {"numerator", "denominator"}, "exposure_threshold"
    )
    numerator = require_int(threshold["numerator"], 1, "exposure_threshold.numerator")
    denominator = require_int(threshold["denominator"], numerator, "exposure_threshold.denominator")
    sampling = require_keys(data["sampling"], {"method", "seed"}, "sampling")
    hold = require_keys(data["hold_condition"], {"a", "b", "c", "d"}, "hold_condition")
    tokenizer = require_keys(
        data["tokenizer"], set(TokenizerSettings.__dataclass_fields__), "tokenizer"
    )
    resources = require_keys(
        data["simulated_resources"],
        set(SimulatedResources.__dataclass_fields__),
        "simulated_resources",
    )
    return Policy(
        # Git may convert line endings on checkout, which must not look like a new policy.
        revision=hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest(),
        exposure_threshold=Threshold(numerator, denominator),
        sample_size_cap=require_int(data["sample_size_cap"], 1, "sample_size_cap"),
        sampling_method=require_equal(sampling["method"], SAMPLING_METHOD, "sampling.method"),
        sampling_seed=require_int(sampling["seed"], 0, "sampling.seed"),
        index_convention=require_equal(
            data["index_convention"], INDEX_CONVENTION, "index_convention"
        ),
        hold_condition=HoldCondition(
            a=require_state(hold["a"], RelevanceState, "hold_condition.a"),
            b=require_state(hold["b"], RiskState, "hold_condition.b"),
            c=require_state(hold["c"], CoverageState, "hold_condition.c"),
            d=require_state(hold["d"], FeasibilityState, "hold_condition.d"),
        ),
        holds_per_run=require_equal(data["holds_per_run"], 1, "holds_per_run"),
        risks_per_message=require_int(data["risks_per_message"], 1, "risks_per_message"),
        message_limit_tokens=require_int(data["message_limit_tokens"], 1, "message_limit_tokens"),
        tokenizer=TokenizerSettings(
            **{name: require_text(value, f"tokenizer.{name}") for name, value in tokenizer.items()}
        ),
        recognised_libraries=require_names(data["recognised_libraries"], "recognised_libraries"),
        recognised_harness_calls=require_names(
            data["recognised_harness_calls"], "recognised_harness_calls"
        ),
        shadow_replay=require_equal(data["shadow_replay"], False, "shadow_replay"),
        simulated_resources=SimulatedResources(
            **{
                name: parse_allowance(
                    value, name in FRACTIONAL_RESOURCES, f"simulated_resources.{name}"
                )
                for name, value in resources.items()
            }
        ),
    )


def load_policy(path: Path = SETTINGS_PATH) -> Policy:
    return parse_policy(path.read_bytes())
