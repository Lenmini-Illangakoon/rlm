"""Offline identity regressions: one confirmed endpoint spelling, strict route checks."""

from copy import deepcopy

import pytest

from experiments.focused_benchmark.connectivity import validate_response


def response():
    return {
        "http_status": 200,
        "model": "openai/gpt-5.2",
        "provider": "OpenAI",
        "service_tier": "default",
        "choices": [{"finish_reason": "stop", "message": {"content": "CONNECTIVITY_OK"}}],
        "usage": {
            "prompt_tokens": 13,
            "completion_tokens": 18,
            "total_tokens": 31,
            "cost": 0.00027475,
            "is_byok": False,
        },
        "openrouter_metadata": {
            "requested": "openai/gpt-5.2",
            "attempt": 1,
            "is_byok": False,
            "endpoints": {
                "available": [
                    {"selected": True, "provider": "OpenAI", "model": "openai/gpt-5.2-20251211"}
                ]
            },
        },
    }


@pytest.mark.parametrize(
    "endpoint",
    [
        "openai/gpt-5.2",
        "openai/gpt-5.2-2025-12-11",
        "openai/gpt-5.2-20251211",
    ],
)
def test_confirmed_endpoint_and_existing_spellings(endpoint):
    result = response()
    result["openrouter_metadata"]["endpoints"]["available"][0]["model"] = endpoint
    assert validate_response(result, "openai/gpt-5.2")["status"] == "passed"


@pytest.mark.parametrize(
    "endpoint",
    [
        "openai/gpt-5.2-20251212",
        "openai/gpt-5.2-2025121",
        "openai/gpt-5.2-202512110",
        "openai/gpt-5-20251211",
        "openai/gpt-5-mini-20251211",
        "openai/gpt-5.2-pro-20251211",
        "azure/gpt-5.2-20251211",
        "openai/gpt-5.2-20251211-extra",
        " openai/gpt-5.2-20251211",
        "openai/gpt-5.2-20251211\n",
        None,
    ],
)
def test_unconfirmed_endpoint_names_rejected(endpoint):
    result = response()
    result["openrouter_metadata"]["endpoints"]["available"][0]["model"] = endpoint
    with pytest.raises(ValueError, match="selected_model_identity"):
        validate_response(result, "openai/gpt-5.2")


@pytest.mark.parametrize(
    "field,value,label",
    [
        ("provider", "Azure", "provider_identity"),
        ("model", "openai/gpt-5", "served_model_identity"),
        ("model", "openai/gpt-5.2-20251211", "served_model_identity"),
        ("service_tier", "priority", "service_tier"),
    ],
)
def test_served_identity_and_tier_checks_unchanged(field, value, label):
    result = response()
    result[field] = value
    with pytest.raises(ValueError, match=label):
        validate_response(result, "openai/gpt-5.2")


@pytest.mark.parametrize(
    "field,value,label",
    [
        ("requested", "openai/gpt-5", "route_request_or_attempt"),
        ("attempt", 2, "route_request_or_attempt"),
        ("is_byok", True, "byok_not_allowed"),
    ],
)
def test_route_checks_unchanged(field, value, label):
    result = response()
    result["openrouter_metadata"][field] = value
    with pytest.raises(ValueError, match=label):
        validate_response(result, "openai/gpt-5.2")


def test_selected_provider_and_single_endpoint_checks_unchanged():
    original = response()
    result = deepcopy(original)
    result["openrouter_metadata"]["endpoints"]["available"][0]["provider"] = "Azure"
    with pytest.raises(ValueError, match="selected_provider_identity"):
        validate_response(result, "openai/gpt-5.2")
    original["openrouter_metadata"]["endpoints"]["available"].append(
        deepcopy(original["openrouter_metadata"]["endpoints"]["available"][0])
    )
    with pytest.raises(ValueError, match="selected_provider_identity"):
        validate_response(original, "openai/gpt-5.2")


@pytest.mark.parametrize("model", ["openai/gpt-5", "openai/gpt-5-mini"])
def test_compact_date_exception_does_not_extend_to_other_models(model):
    result = response()
    result["model"] = model
    result["openrouter_metadata"]["requested"] = model
    result["openrouter_metadata"]["endpoints"]["available"][0]["model"] = model + "-20251211"
    with pytest.raises(ValueError, match="selected_model_identity"):
        validate_response(result, model)
