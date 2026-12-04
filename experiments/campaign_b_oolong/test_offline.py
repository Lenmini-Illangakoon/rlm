"""Focused B checks; fixture completions are not natural-run evidence."""

import copy
import json
from decimal import Decimal

from experiments.campaign_b_oolong import runtime
from experiments.campaign_b_oolong.prepare import recompute, select, source_identity
from experiments.campaign_b_oolong.score import score
from experiments.official_baseline_h2_h5_h6.runners.budget import AdmissionDenied, Ledger
from experiments.official_baseline_h2_h5_h6.runners.pilot_policy import input_bound, verify_usage


def rows():
    return json.loads((runtime.ROOT / "researcher/candidates.json").read_text(encoding="utf-8"))


def test_actual_selection_and_missing_temporal():
    selected, status = select(rows())
    assert [r["id"] for r in selected] == [15000214, 15000238]
    assert [r["context_window_id"] for r in selected] == [0, 1]
    assert not status["selection_compatible"] and not status["substitution_approved"]
    assert [recompute(r)["recomputed_answer"] for r in selected] == [127, 100]


def test_oracle_rejects_wrong_gold_and_label_leakage():
    row = copy.deepcopy(select(rows())[0][0])
    row["answer"] = "[128]"
    try:
        recompute(row)
    except ValueError:
        pass
    else:
        raise AssertionError("Wrong gold accepted")
    row = copy.deepcopy(select(rows())[0][0])
    row["context_window_text"] = row["context_window_text_with_labels"]
    try:
        recompute(row)
    except ValueError:
        pass
    else:
        raise AssertionError("Label leakage accepted")


def test_score_exact_distance_and_ambiguous():
    assert score("B-O1", "Answer: 127")["exact_correct"]
    assert score("B-O1", "Answer: 126")["numeric_distance_score"] == "0.75"
    assert score("B-O1", "Answer: 127\nAnswer: 128")["parser_status"] == "ambiguous"
    assert score("B-O1", "not known")["parsed_integer"] is None


def test_medium_reasoning_allowlist_and_bounds():
    request = {
        "model": runtime.MODELS[1],
        "prompt": "test",
        "sampling_args": {"max_tokens": 32768, "reasoning_effort": "medium"},
        "node": None,
        "action": None,
        "slot": None,
    }
    body = runtime.routed_body(runtime.provider_body(request, 32768))
    assert body["reasoning"] == {"effort": "medium"}
    assert body["provider"]["only"] == ["openai"]
    assert not body["provider"]["allow_fallbacks"]
    with runtime.scope():
        assert input_bound(runtime.MODELS[1], body["messages"]) < 64000
    ledger = Ledger(runtime.RATES, runtime.limits())
    ledger.start("check")
    ticket = ledger.admit("check", runtime.MODELS[1], 64000, 32768)
    assert ledger.tickets[ticket]["reserved"] == Decimal("0.0896896")
    try:
        ledger.admit("check", runtime.MODELS[1], 64001, 32768)
    except AdmissionDenied:
        pass
    else:
        raise AssertionError("Oversized request admitted")


def test_mini_usage_verification():
    result = {
        "model": runtime.MODELS[1],
        "provider": "OpenAI",
        "id": "fixture-only",
        "openrouter_metadata": {
            "requested": runtime.MODELS[1],
            "attempt": 1,
            "is_byok": False,
            "endpoints": {
                "available": [
                    {
                        "selected": True,
                        "provider": "OpenAI",
                        "model": "openai/gpt-5-mini-2025-08-07",
                    }
                ]
            },
        },
        "choices": [{"finish_reason": "stop", "message": {"content": "fixture"}}],
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 10,
            "total_tokens": 110,
            "completion_tokens_details": {"reasoning_tokens": 5},
            "prompt_tokens_details": {"cached_tokens": 0},
            "is_byok": False,
            "cost": "0.000045",
        },
    }
    with runtime.scope():
        verified = verify_usage(
            result, runtime.MODELS[1], {"input_bound": 200, "output_bound": 100}
        )
    assert verified["native_completion_tokens"] == 10
    assert verified["conservative_output_count"] == 10


def test_live_authorization_is_required_before_credentials():
    from experiments.campaign_b_oolong.run import approval

    try:
        approval(None, "B-O1", "fixture")
    except ValueError as exc:
        assert "authorization" in str(exc)
    else:
        raise AssertionError("Missing authorization accepted")


def test_amended_review_readiness_accepts_separate_ai_conversations():
    from experiments.campaign_b_oolong.run import validate_review_readiness

    fixture = {
        "policy_sha256": "fixture-only",
        "amendment_id": "campaign-b-ai-assessment-2026-11-27-v1",
        "assessment_method": "ai_assisted_chronological_with_human_adjudication",
        "workflow_approved_by_user": True,
        "human_semantic_approval_complete": True,
        "human_semantic_approval_reference": "fixture only; no real approval",
        "evidence_custodian": "fixture custodian",
        "human_final_adjudicator": "fixture human",
        "h2_conversation_id": "fixture-h2",
        "h6_conversation_id": "fixture-h6",
        "prefix_access_control_ready": True,
    }
    validate_review_readiness(fixture, "fixture-only")


def test_amended_review_readiness_rejects_missing_approval_or_shared_conversation():
    from experiments.campaign_b_oolong.run import validate_review_readiness

    pending = json.loads((runtime.ROOT / "researcher/review-readiness.json").read_text())
    for changes in (
        {},
        {"human_semantic_approval_complete": True},
        {"independent_oracle_review_complete": True},
        {
            "human_semantic_approval_complete": True,
            "human_semantic_approval_reference": "fixture",
            "h2_conversation_id": "same",
            "h6_conversation_id": "same",
            "prefix_access_control_ready": True,
        },
    ):
        fixture = {**pending, "policy_sha256": "fixture-only", **changes}
        try:
            validate_review_readiness(fixture, "fixture-only")
        except ValueError:
            pass
        else:
            raise AssertionError("Unready assessment arrangement accepted")


def test_public_hashes_and_protected_sources():
    for name in ("B-O1", "B-O2"):
        context, query = runtime.load_task(name)
        assert " || Label:" not in context
        assert query.startswith("In the above data,")
    before = json.loads((runtime.ROOT / "researcher/protected-before.json").read_text())
    assert source_identity() == before
