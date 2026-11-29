import pytest

from app.ai.intent_fallback import direct_recommendation
from app.ai.state import ParsedIntent
from app.ai.workflow import AssistantWorkflow
from tests.eval.fixtures import seeded_tools

DIRECT_QUERY = "Suggest a darker next chord for Ebmaj7 Ab Cm in Eb major."


def test_explicit_request_keeps_ranked_candidates_and_citations(monkeypatch):
    confirmed = ParsedIntent(
        task_type="recommend",
        chords=["Ebmaj7", "Ab", "Cm"],
        key="Eb major",
        intent_axes={"darker_brighter": -1.0},
    )
    baseline = AssistantWorkflow(
        seeded_tools(transition_facts=True), intent_model=lambda _: confirmed
    )
    expected = baseline.run(DIRECT_QUERY)

    def unexpected_model_call(_):
        pytest.fail("An explicit request should skip the intent model")

    monkeypatch.setattr("app.ai.workflow._llm_calls", lambda _: (unexpected_model_call, None))
    actual = AssistantWorkflow.from_environment(seeded_tools(transition_facts=True)).run(
        DIRECT_QUERY
    )
    exclude = {"tool_results": {"recommend_next": {"meta": {"latency_ms"}}}}
    assert actual.candidates and actual.candidates[0].fact_ids
    assert actual.model_dump(exclude=exclude) == expected.model_dump(exclude=exclude)


@pytest.mark.parametrize(
    "query",
    [
        "Recommend a slightly darker next chord after C G Am in C major",
        "Recommend a darker or simpler next chord after C G Am in C major",
        "Recommend a darker next chord after C G Am in C major for the chorus",
        "Recommend a darker next chord after C G Am in C major and make it playable",
        "Suggest a darker next chord after C G Am",
        "Suggest two darker next chords after C G Am in C major",
        "Suggest a darker next chord after C, G, Am in C major",
        "Suggest a darker next chord after C H7 Am in C major",
        "Suggest a darker next chord after C G Am in C major. Then explain why",
        "Suggest a darker next chord after C G Am or F in C major",
        "Recommend an open ending after C F G in C major",
        "Recommend a darker next chord after " + "C " * 17 + "in C major",
        "Generate a bright progression in C major",
        "Suggest a brighter next chord for E B C#m A in E major.",
        "Suggest a surprising next chord for D A Bm G in D major.",
        "What comes next after D A Bm G in D major if I want more tension or less complexity?",
        "What next chord after D A Bm G in D major would feel more resolved in the chorus?",
        "Recommend a smoother next chord after Cm Ab Eb Bb in C minor",
        "Suggest a famİliar next chord after C G Am in C major",
        "Suggest a ſimpler next chord after C G Am in C major",
    ],
)
def test_model_handles_requests_outside_direct_grammar(query, monkeypatch):
    assert direct_recommendation(query) is None
    seen = []

    def model(prompt):
        seen.append(prompt)
        return {"task_type": "clarify"}

    monkeypatch.setattr("app.ai.workflow._llm_calls", lambda _: (model, None))
    answer = AssistantWorkflow.from_environment(seeded_tools()).run(query)
    assert answer.route == "clarify"
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("query", "axes"),
    [
        (
            "What comes next after F C Dm in F major if I want more tension?",
            {"tense_relaxed": -1.0},
        ),
        (
            "What next chord after F C Dm in F major would feel more resolved?",
            {"resolved_open": -1.0},
        ),
    ],
)
def test_direct_question_requires_a_complete_chord_sequence(query, axes):
    intent = direct_recommendation(query)
    assert intent == ParsedIntent(
        task_type="recommend", chords=["F", "C", "Dm"], key="F major", intent_axes=axes
    )


def test_full_length_recommendation_clarifies_before_building_a_candidate():
    workflow = AssistantWorkflow(seeded_tools(), parse_direct_recommendations=True)
    query = "Recommend a darker next chord after " + "C G Am F " * 4 + "in C major."
    events = list(workflow.stream(query))
    assert not any(event == "candidates" for event, _ in events)
    response = events[-1][1]["response"]
    assert response["route"] == "clarify"
    assert "15 chords" in response["message"]
