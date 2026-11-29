from app.ai.fallback import fallback_cause


def test_fallback_cause_separates_design_outage_rejection_and_evidence():
    assert fallback_cause("recommend", False, []) is None
    assert fallback_cause("clarify", True, []) == "clarify"
    assert fallback_cause("explain", True, ["explanation_model_failed:TimeoutError"]) == "outage"
    assert fallback_cause("explain", True, ["explanation_model_unavailable"]) == "outage"
    assert (
        fallback_cause("explain", True, ["explanation_validation_failed:ClaimValidationError:x"])
        == "rejected"
    )
    assert fallback_cause("explain", True, ["explanation_prompt_too_large"]) == "rejected"
    assert fallback_cause("explain", True, ["explain_transition:corpus_unavailable"]) == (
        "no_evidence"
    )
