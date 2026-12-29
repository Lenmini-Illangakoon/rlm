"""Settings validation and decision-record invariants."""

import copy
import json
from dataclasses import replace
from decimal import Decimal

import pytest

from experiments.focused_benchmark.rootcheck.models import (
    SETTINGS_PATH,
    Assessment,
    CoverageState,
    FeasibilityState,
    RelevanceState,
    ResourceAllowance,
    ResultVersion,
    RiskState,
    SettingsError,
    Share,
    load_policy,
    parse_policy,
)

SETTINGS = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
VERSION = ResultVersion(run="run", turn=1, block=0, event="e1", binding="items", revision=0)


def key_paths(value, prefix=()):
    """Every key in the settings file, nested ones included."""
    if isinstance(value, dict):
        for key, child in value.items():
            yield (*prefix, key)
            yield from key_paths(child, (*prefix, key))


def value_at(path):
    value = SETTINGS
    for key in path:
        value = value[key]
    return value


OBJECT_PATHS = [
    (),
    *(path for path in key_paths(SETTINGS) if isinstance(value_at(path), dict)),
]


def changed(path, value):
    data = copy.deepcopy(SETTINGS)
    parent = data
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    return json.dumps(data).encode()


def without(path):
    data = copy.deepcopy(SETTINGS)
    parent = data
    for key in path[:-1]:
        parent = parent[key]
    del parent[path[-1]]
    return json.dumps(data).encode()


def assessment(**states):
    return Assessment(
        run="run",
        proposal_id="p1",
        version=VERSION,
        risk_type="r1",
        classifier_id="block:d1",
        scope="all",
        policy_revision="0",
        **states,
    )


def test_settings_equal_phase0_section_8():
    policy = load_policy()
    threshold, hold = policy.exposure_threshold, policy.hold_condition
    assert (threshold.numerator, threshold.denominator) == (1, 4)
    assert policy.sample_size_cap == 10
    assert policy.sampling_method == "random.Random(seed).sample(sorted_indices, size)"
    assert policy.sampling_seed == 20261225
    assert policy.index_convention == "zero_based_position_in_applicable_records"
    assert (hold.a, hold.b, hold.c, hold.d) == ("YES", "YES", "UNCHECKED", "YES")
    assert policy.holds_per_run == 1
    assert policy.risks_per_message == 3
    assert policy.message_limit_tokens == 600
    assert (policy.tokenizer.package, policy.tokenizer.version) == ("tiktoken", "0.12.0")
    assert policy.tokenizer.encoding == "o200k_base"
    assert policy.tokenizer.cache_file == "fb374d419588a4632f3f557e76b4b70aebbca790"
    assert policy.tokenizer.cache_directory == ".local/tokenizer"
    assert policy.recognised_libraries == (
        *("builtins", "re", "datetime", "collections", "json", "sys"),
        *("typing", "dataclasses", "copy", "math", "textwrap"),
    )
    assert policy.recognised_harness_calls == ("llm_query", "SHOW_VARS")
    assert policy.shadow_replay is False


def test_simulated_resources_equal_phase0_section_8():
    resources = load_policy().simulated_resources
    assert resources.time_seconds == ResourceAllowance(1800, 600, 300)
    assert resources.cost_usd == ResourceAllowance(
        Decimal("2.00"), Decimal("0.80"), Decimal("0.40")
    )
    assert resources.total_tokens == ResourceAllowance(1_000_000, 300_000, 100_000)
    assert resources.requests == ResourceAllowance(1200, 20, 2)
    assert resources.root_iterations == ResourceAllowance(30, 6, 1)


@pytest.mark.parametrize("path", list(key_paths(SETTINGS)), ids=".".join)
def test_missing_value_rejected(path):
    with pytest.raises(SettingsError, match="missing"):
        parse_policy(without(path))


@pytest.mark.parametrize("path", OBJECT_PATHS, ids=lambda path: ".".join(path) or "top")
def test_extra_value_rejected(path):
    with pytest.raises(SettingsError, match="extra .'unexpected'"):
        parse_policy(changed((*path, "unexpected"), 1))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("exposure_threshold", "numerator"), 0),
        (("exposure_threshold", "numerator"), 5),
        (("exposure_threshold", "denominator"), 4.0),
        (("sample_size_cap",), 0),
        (("sample_size_cap",), "10"),
        (("sample_size_cap",), True),
        (("sampling", "method"), "random.choices"),
        (("sampling", "seed"), None),
        (("index_convention",), "one_based"),
        (("hold_condition", "c"), "NOT_EVALUATED"),
        (("hold_condition", "a"), "UNCHECKED"),
        (("holds_per_run",), 2),
        (("holds_per_run",), True),
        (("message_limit_tokens",), -1),
        (("tokenizer", "encoding"), ""),
        (("recognised_libraries",), []),
        (("recognised_libraries",), ["re", "re"]),
        (("recognised_harness_calls",), "llm_query"),
        (("shadow_replay",), True),
        (("shadow_replay",), 0),
        (("simulated_resources", "requests", "used"), 20.5),
        (("simulated_resources", "cost_usd", "reserve"), -0.4),
        (("simulated_resources", "time_seconds", "limit"), None),
        (("simulated_resources", "cost_usd", "limit"), float("nan")),
        (("simulated_resources", "cost_usd", "limit"), float("inf")),
    ],
)
def test_invalid_value_rejected(path, value):
    with pytest.raises(SettingsError):
        parse_policy(changed(path, value))


@pytest.mark.parametrize(
    "raw",
    [b"", b"[]", b"{", b"\xff", b'{"holds_per_run": 1, "holds_per_run": 1}'],
    ids=["empty", "list", "truncated", "not-utf8", "duplicate-key"],
)
def test_malformed_settings_rejected(raw):
    with pytest.raises(SettingsError):
        parse_policy(raw)


def test_cost_boundary_is_exact():
    cost = load_policy().simulated_resources.cost_usd
    assert Decimal("2.00") - Decimal("1.60") == cost.reserve
    assert 2.00 - 1.60 != 0.40  # the float result that exact amounts avoid


def test_policy_revision_tracks_values_not_line_endings():
    lf = SETTINGS_PATH.read_bytes().replace(b"\r\n", b"\n")
    revision = parse_policy(lf).revision
    assert parse_policy(lf.replace(b"\n", b"\r\n")).revision == revision
    assert parse_policy(changed(("message_limit_tokens",), 601)).revision != revision


def test_skipped_questions_default_to_not_evaluated():
    row = assessment(a=RelevanceState.NO_PATH)
    assert (row.b, row.c, row.d) == ("NOT_EVALUATED",) * 3


@pytest.mark.parametrize(
    "states",
    [
        {"a": RelevanceState.INDETERMINATE, "b": RiskState.YES},
        {"a": RelevanceState.YES, "b": RiskState.NO, "c": CoverageState.UNCHECKED},
        {
            "a": RelevanceState.YES,
            "b": RiskState.YES,
            "c": CoverageState.PARTIAL,
            "d": FeasibilityState.YES,
        },
    ],
    ids=["b-after-a-stopped", "c-after-b-stopped", "d-after-c-stopped"],
)
def test_question_cannot_be_evaluated_after_a_stop(states):
    with pytest.raises(ValueError, match="earlier stage stopped"):
        assessment(**states)


def test_full_sequence_is_accepted():
    row = assessment(
        a=RelevanceState.YES,
        b=RiskState.YES,
        c=CoverageState.UNCHECKED,
        d=FeasibilityState.YES,
    )
    assert row.d is FeasibilityState.YES


@pytest.mark.parametrize("args", [(-1, 4, "users"), (5, 4, "users"), (1, 4, "")])
def test_invalid_share_rejected(args):
    with pytest.raises(ValueError):
        Share(*args)


def test_coverage_states_keep_the_specified_precedence():
    assert [state.value for state in CoverageState][:6] == [
        "FAILED",
        "COVERED",
        "INDETERMINATE",
        "PARTIAL",
        "INCONCLUSIVE",
        "UNCHECKED",
    ]


def test_the_risk_id_names_the_type_and_the_definition():
    first = assessment()
    assert first.risk_type in first.risk_id and first.classifier_id in first.risk_id
    other = replace(first, classifier_id="block:d2")
    assert (other.risk_type, other.risk_id == first.risk_id) == (first.risk_type, False)
