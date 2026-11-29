"""Preserve grounded answers when a faster explanation draft fails."""

from decimal import Decimal

import pytest

from app.ai.explanation_constraints import repair_advice
from app.ai.usage import request_cost_bound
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
    assert request_cost_bound() >= Decimal("2.6664")
