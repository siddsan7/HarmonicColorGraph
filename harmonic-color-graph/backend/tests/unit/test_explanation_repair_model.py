"""Preserve grounded answers when a faster explanation draft fails."""

from decimal import Decimal

import pytest

from app.ai.explanation_constraints import repair_advice
from app.ai.intent_fallback import direct_comparison
from app.ai.usage import request_cost_bound
from app.ai.validators import validate_claims
from app.ai.workflow import AssistantWorkflow
from tests.eval.fixtures import seeded_tools

QUERY = "Explain G C in C major and cite the cadence."
VALID = {
    "text": "The dominant moves to the tonic in an authentic cadence.",
    "fact_ids": ["relationship:authentic:0:1"],
    "theory_labels": ["authentic"],
}


@pytest.mark.parametrize("provider_error", [False, True])
def test_invalid_or_failed_draft_uses_main_model_once(provider_error):
    calls = []

    def draft(prompt):
        calls.append("draft")
        if provider_error:
            raise TimeoutError()
        return {"claims": [{**VALID, "fact_ids": ["invented"]}]}

    def repair(prompt):
        calls.append("main")
        if not provider_error:
            assert "fact_coverage" in prompt
        return {"claims": [VALID]}

    workflow = AssistantWorkflow(
        seeded_tools(), explanation_model=draft, explanation_repair_model=repair
    )
    events = list(workflow.stream(QUERY))

    assert calls == ["draft", "main"]
    assert [payload["text"] for event, payload in events if event == "claim"] == [VALID["text"]]
    response = events[-1][1]["response"]
    assert response["claims"] == [VALID]
    assert response["fallback"] is False


def test_valid_stream_is_retained_without_second_model():
    class Draft:
        def stream(self, prompt):
            yield VALID
            raise TimeoutError()

    def repair(prompt):
        pytest.fail("An already streamed valid claim must not trigger a second model.")

    workflow = AssistantWorkflow(
        seeded_tools(), explanation_model=Draft(), explanation_repair_model=repair
    )
    events = list(workflow.stream(QUERY))
    assert [payload["text"] for event, payload in events if event == "claim"] == [VALID["text"]]
    assert events[-1][1]["response"]["claims"] == [VALID]


def test_provenance_repair_guides_the_model_to_an_alternate_wording():
    advice = repair_advice(("claim:0:chord_provenance", "claim:0:song_provenance"))
    assert "chord positions or harmonic roles" in advice
    assert "No example facts are available" in advice
    assert "omit any mention of songs" in advice


def test_reservation_covers_fast_attempt_at_custom_rates(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("HCG_LLM_FAST_MODEL", "claude-haiku-5-5")
    monkeypatch.setenv("HCG_LLM_MODEL", "claude-sonnet-5-5")
    monkeypatch.setenv("HCG_LLM_FAST_INPUT_USD_PER_MTOK", "12")
    monkeypatch.setenv("HCG_LLM_FAST_OUTPUT_USD_PER_MTOK", "60")
    monkeypatch.setenv("HCG_LLM_INPUT_USD_PER_MTOK", "2")
    monkeypatch.setenv("HCG_LLM_OUTPUT_USD_PER_MTOK", "10")
    monkeypatch.setenv("HCG_LLM_FAST_EXPLANATION", "true")

    # One intent call, one fast draft, and one main-model repair.
    # The three calls have distinct input/output bounds. Include 1-hour writes.
    assert request_cost_bound() == Decimal("5.2304")


@pytest.mark.parametrize(
    ("fast_explanation", "expected"),
    [("false", "1.31048"), ("true", "1.03024")],
)
def test_reservation_covers_mixed_cache_writes_and_missing_usage(
    monkeypatch, fast_explanation, expected
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("HCG_LLM_FAST_MODEL", "claude-haiku-5-5")
    monkeypatch.setenv("HCG_LLM_MODEL", "claude-sonnet-5-5")
    monkeypatch.setenv("HCG_LLM_FAST_EXPLANATION", fast_explanation)
    for prefix, input_rate, output_rate in (
        ("HCG_LLM_FAST", "0.10", "0.50"),
        ("HCG_LLM", "2", "10"),
    ):
        monkeypatch.setenv(f"{prefix}_INPUT_USD_PER_MTOK", input_rate)
        monkeypatch.setenv(f"{prefix}_OUTPUT_USD_PER_MTOK", output_rate)

    assert request_cost_bound() == Decimal(expected)


def test_plain_comparison_answers_both_sides_with_their_own_evidence():
    def unexpected_model(prompt):
        pytest.fail("A plain comparison with sufficient evidence requires no model call.")

    workflow = AssistantWorkflow(
        seeded_tools(),
        intent_model=unexpected_model,
        explanation_model=unexpected_model,
        explanation_repair_model=unexpected_model,
    )
    events = list(workflow.stream("Compare C G Am vs. C F G C in C major."))
    answer = workflow.run("Compare C G Am vs. C F G C in C major.")
    assert not answer.fallback
    assert [claim.theory_labels for claim in answer.claims] == [["deceptive"], ["authentic"]]
    assert "G to Am" in answer.claims[0].text
    assert "G to C" in answer.claims[1].text
    assert [item["text"] for event, item in events if event == "claim"] == [
        claim.text for claim in answer.claims
    ]
    assert not validate_claims(answer.claims, answer.facts, answer.tool_results)


def test_comparison_with_an_explicit_follow_up_uses_the_model_path():
    assert direct_comparison("Compare C G Am vs C F G C in C major for a chorus.") is None


def test_plain_generation_explains_the_validated_suggestion_with_two_distinct_facts():
    def unexpected_model(prompt):
        pytest.fail("The generated progression has enough evidence for a plain request.")

    workflow = AssistantWorkflow(
        seeded_tools(transition_facts=True),
        explanation_model=unexpected_model,
        explanation_repair_model=unexpected_model,
    )
    events = list(workflow.stream("Make a four-chord sequence in E minor."))
    preview = next(item for event, item in events if event == "candidates")
    claims = [item for event, item in events if event == "claim"]
    answer = events[-1][1]["response"]
    assert answer["fallback"] is False
    assert len(claims) == 2
    assert claims[0]["theory_labels"] != claims[1]["theory_labels"]
    assert all(set(c["fact_ids"]) <= set(preview["candidates"][0]["fact_ids"]) for c in claims)
    assert [c["text"] for c in claims] == [c["text"] for c in answer["claims"]]


def test_plain_recommendation_keeps_the_models_strength_and_explains_from_evidence():
    calls = []

    def intent(prompt):
        calls.append(prompt)
        return {
            "task_type": "recommend",
            "chords": ["C", "Am", "F"],
            "key": "C major",
            "intent_axes": {"darker_brighter": 0.6},
        }

    def unexpected_explanation(prompt):
        pytest.fail("The suggestion has enough evidence for a plain request.")

    workflow = AssistantWorkflow(
        seeded_tools(transition_facts=True),
        intent_model=intent,
        explanation_model=unexpected_explanation,
        explanation_repair_model=unexpected_explanation,
        parse_direct_recommendations=True,
    )
    events = list(workflow.stream("Suggest a brighter next chord for C Am F in C major."))
    final = events[-1][1]
    assert len(calls) == 1
    assert final["parsed_intent"]["intent_axes"] == {"darker_brighter": 0.6}
    claims = final["response"]["claims"]
    assert "brighter" in claims[0]["text"]
    assert "corpus" in claims[1]["text"]
    assert len(claims) == 2
    facts = final["response"]["facts"]
    assert {facts[fact_id]["source"] for fact_id in claims[0]["fact_ids"]} == {"color"}
    assert {facts[fact_id]["source"] for fact_id in claims[1]["fact_ids"]} == {"corpus"}


def test_unanswered_recommendation_retains_a_grounded_observation():
    def rejected(prompt):
        return {"claims": [{"text": "This chord is objectively sad.", "fact_ids": ["invented"]}]}

    workflow = AssistantWorkflow(
        seeded_tools(transition_facts=False),
        explanation_model=rejected,
        explanation_repair_model=rejected,
    )
    answer = workflow.run("Recommend a dreamy next chord after C Am F in C major.")
    assert answer.fallback
    assert len(answer.claims) == 1
    assert not validate_claims(answer.claims, answer.facts, answer.tool_results)
    assert "objectively sad" not in answer.message
