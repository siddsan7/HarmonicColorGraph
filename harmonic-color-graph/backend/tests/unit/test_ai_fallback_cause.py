from app.ai.fallback import fallback_cause


def test_fallback_cause_separates_design_outage_rejection_prompt_limit_and_evidence():
    assert fallback_cause("recommend", False, []) is None
    assert fallback_cause("clarify", True, []) == "clarify"
    assert fallback_cause("explain", True, ["explanation_model_failed:TimeoutError"]) == "outage"
    assert fallback_cause("explain", True, ["explanation_model_unavailable"]) == "outage"
    assert (
        fallback_cause("explain", True, ["explanation_validation_failed:ClaimValidationError:x"])
        == "rejected"
    )
    assert fallback_cause("explain", True, ["explanation_prompt_too_large"]) == "prompt_limit"
    assert fallback_cause("explain", True, ["explain_transition:corpus_unavailable"]) == (
        "no_evidence"
    )


def test_dependency_errors_only_count_when_they_cause_the_fallback():
    database = "recommend_next:database_unavailable"
    assert fallback_cause("recommend", True, [database]) == "outage"
    assert fallback_cause("recommend", False, [database]) is None
    assert fallback_cause("clarify", True, ["analyze:database_unavailable"]) == "outage"
    assert fallback_cause("clarify", True, ["analyze:invalid_input"]) == "clarify"
    assert fallback_cause("recommend", True, [database, "explanation_validation_failed:x"]) == (
        "rejected"
    )
    assert fallback_cause("recommend", True, ["format_playback:database_unavailable"]) == (
        "no_evidence"
    )
