"""States, records and the validated policy shared by RootCheck (Step 1).
The A to D states follow P0 §3 to §6 and v3.3 §6. P0 is the amended Phase 0 record,
v3.3 the design report. An ALLOW outcome never shows that an answer is correct.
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
    """Question A: does the answer depend enough on the result? (P0 §3)"""

    YES = "YES"  # Supported path, exposure at or above threshold.
    NO_PATH = "NO_PATH"  # Dependency shown to be absent.
    NO_BELOW_THRESHOLD = "NO_BELOW_THRESHOLD"  # Supported path, exposure below threshold.
    INDETERMINATE = "INDETERMINATE"  # Path or exposure cannot be established.
    NOT_EVALUATED = "NOT_EVALUATED"  # No result row to assess.


class RiskState(StrEnum):
    """Question B: is there evidence of the fallback risk? (P0 §4)"""

    YES = "YES"  # All six fallback conditions hold.
    NO = "NO"  # A complete search shows the risk is absent.
    INDETERMINATE = "INDETERMINATE"  # Evidence is insufficient either way.
    NOT_EVALUATED = "NOT_EVALUATED"  # Question A was not YES.


class CoverageState(StrEnum):
    """Question C. The first six members are declared in precedence order (v3.3 §6.3)."""

    FAILED = "FAILED"  # An applicable independent comparison disagrees.
    COVERED = "COVERED"  # Independent checks matched every affected record.
    INDETERMINATE = "INDETERMINATE"  # Evidence cannot settle the coverage.
    PARTIAL = "PARTIAL"  # Some records matched; the rest are known unchecked.
    INCONCLUSIVE = "INCONCLUSIVE"  # An independent check ran, with no decisive result.
    UNCHECKED = "UNCHECKED"  # Visible window holds no applicable independent check.
    NOT_EVALUATED = "NOT_EVALUATED"  # Question A or B stopped the sequence.


class FeasibilityState(StrEnum):
    """Question D: could a useful check still run? (P0 §6). Computed from Step 7."""

    YES = "YES"  # Every feasibility condition passes.
    NO = "NO"  # A condition is shown to fail.
    INDETERMINATE = "INDETERMINATE"  # None fails, but information is missing.
    NOT_EVALUATED = "NOT_EVALUATED"  # Question C was not UNCHECKED.


class SampleCompletion(StrEnum):
    """Whether a requested audit was carried out, kept apart from coverage (v3.3 §6.3)."""

    YES = "YES"  # Every sampled record has a decisive comparison.
    NO = "NO"  # A sampled record is known to lack one.
    UNKNOWN = "UNKNOWN"  # The evidence cannot tell.
    NOT_APPLICABLE = "NOT_APPLICABLE"  # No sample was requested.


class EvidenceStatus(StrEnum):
    """Basis for a recorded or derived fact (v3.3 §3.4)."""

    OBSERVED = "OBSERVED"  # Recorded by the observer.
    DERIVED = "DERIVED"  # Worked out from recorded evidence.
    AMBIGUOUS = "AMBIGUOUS"  # More than one reading fits.
    UNAVAILABLE = "UNAVAILABLE"  # Not in the evidence.


class Action(StrEnum):
    """Outcome at CP5, the end-of-turn decision point (v3.3 §6.6). Used from Step 8."""

    NATIVE = "NATIVE"  # No root proposal; native flow continues.
    ALLOW = "ALLOW"  # Answer passes. This does not show it is correct.
    HOLD = "HOLD"  # Hold proposed. Suppression and delivery are recorded apart.


class ReasonCode(StrEnum):
    """Reason codes of the decision record (v3.3 §3.6). The first eight are fixed by the records.
    Steps 2 to 7 keep their own, more detailed reason enums beside their logic.
    """

    NO_ROOT_PROPOSAL = "NO_ROOT_PROPOSAL"  # Not root, or no explicit answer (v3.3 §6.6).
    ALREADY_HELD = "ALREADY_HELD"  # The one hold is already used (v3.3 §6.6).
    NO_CONFIRMED_FIT = "NO_CONFIRMED_FIT"  # No plan is shown to fit (v3.3 §6.6).
    MESSAGE_TOO_LONG = "message_too_long"  # Top risk alone is too long (P0 §7 spelling).
    NO_SUPPORTED_RISK_FOUND = "NO_SUPPORTED_RISK_FOUND"  # Never reported as "verified" (P0 §7).
    SEARCH_INCOMPLETE = "SEARCH_INCOMPLETE"  # A classifier could be hidden (P0 §2.2).
    UNRECOGNISED_CALL = "UNRECOGNISED_CALL"  # Call outside the settings list (P0 §2.2, §8).
    LATER_SAME_TURN_CHECK = "LATER_SAME_TURN_CHECK"  # Risk resolved later that turn (v3.3 §6.4).
    # Added in Step 8, so that different reasons for silence stay apart
    QUALIFYING_RISK = "QUALIFYING_RISK"  # All four questions meet the hold condition.
    NO_CURRENT_RESULT = "NO_CURRENT_RESULT"  # Every found result was settled and set aside.
    NO_DEPENDENCY = "NO_DEPENDENCY"  # A: the answer is shown not to use the result.
    BELOW_THRESHOLD = "BELOW_THRESHOLD"  # A: used, but by too few members.
    RISK_NOT_PRESENT = "RISK_NOT_PRESENT"  # B: a condition is disproven. Never "verified".
    CHECK_COVERED = "CHECK_COVERED"  # C: independent checks matched every record.
    CHECK_DISAGREES = "CHECK_DISAGREES"  # C: a check found a mismatch.
    CHECK_PARTIAL = "CHECK_PARTIAL"  # C: only some records were checked.
    CHECK_INCONCLUSIVE = "CHECK_INCONCLUSIVE"  # C: a check ran without a decisive result.
    NOT_FEASIBLE = "NOT_FEASIBLE"  # D: a check is shown not to be possible.
    EVIDENCE_UNCERTAIN = "EVIDENCE_UNCERTAIN"  # Some question or boundary is not settled.


class CheckStatus(StrEnum):
    """Status of a preflight or acceptance assertion.
    `verification.CheckStatus` is a different enum, about Question C.
    """

    PASS = "PASS"  # The assertion holds.
    FAIL = "FAIL"  # The assertion does not hold.
    BLOCKED = "BLOCKED"  # A prerequisite is missing.
    NOT_RUN = "NOT RUN"  # Not attempted.


@dataclass(frozen=True)
class ResultVersion:
    """Run-local identity of one produced result (v3.3 §3.5)."""

    run: str
    turn: int  # root turn
    block: int  # block within the turn
    event: str  # the block that produced it
    binding: str  # variable name
    revision: int  # advances on each replacement or change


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


def risk_identity(risk_type: str, classifier_id: str) -> str:
    """One risk of one classifier. Two classifiers can fill the same result version, and a
    function name can be used again, so the ID of the definition takes part.
    """
    return f"{risk_type}@{classifier_id}"


@dataclass(frozen=True)
class Assessment:
    """One record per run, proposal, result version, risk and scope (v3.3 §3.6).
    The detailed rows of Steps 3 to 7 are kept beside it. A stage that is not reached stays
    NOT_EVALUATED.
    """

    run: str
    proposal_id: str
    version: ResultVersion | None  # None when the evidence shows no version
    risk_type: str
    classifier_id: str  # ID of the definition, never its name alone
    scope: str
    policy_revision: str
    a: RelevanceState = RelevanceState.NOT_EVALUATED
    b: RiskState = RiskState.NOT_EVALUATED
    c: CoverageState = CoverageState.NOT_EVALUATED
    d: FeasibilityState = FeasibilityState.NOT_EVALUATED
    source_event_ids: tuple[str, ...] = ()  # in event order, up to the capture
    helper_slot: str | None = None
    dependency_path: tuple[str, ...] = ()
    exposure: Share | None = None  # Question A: F of U
    fallback_share: Share | None = None  # over classifications, separate from exposure (v3.3 §6.2)
    attribution_basis: EvidenceStatus | None = None
    reasons: tuple[ReasonCode, ...] = ()
    matching_check_ids: tuple[str, ...] = ()
    budget_snapshot: "SimulatedResources | None" = None
    action: Action | None = None  # for the whole proposal

    @property
    def risk_id(self) -> str:
        return risk_identity(self.risk_type, self.classifier_id)

    def __post_init__(self) -> None:
        # A question is answered only if the one before it passed.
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
    """A fraction kept as whole numbers, so that comparisons are exact."""

    numerator: int
    denominator: int


@dataclass(frozen=True)
class HoldCondition:
    """The A to D outcomes that together allow a hold (P0 §8)."""

    a: RelevanceState
    b: RiskState
    c: CoverageState
    d: FeasibilityState


@dataclass(frozen=True)
class TokenizerSettings:
    """The pinned local tokenizer used to count the feedback message."""

    package: str
    version: str
    encoding: str
    cache_file: str
    cache_directory: str


@dataclass(frozen=True)
class ResourceAllowance:
    """One simulated resource: cap, use at the proposal and reserve (P0 §6)."""

    limit: int | Decimal
    used: int | Decimal
    reserve: int | Decimal


@dataclass(frozen=True)
class SimulatedResources:
    """Simulated resources for Question D, not measured run totals."""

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

# The settings file must hold exactly these keys.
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
# Only these resources may be decimals; the others are counts.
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
    """Read and validate the settings file."""
    return parse_policy(path.read_bytes())
