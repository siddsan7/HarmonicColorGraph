from threading import Event

import pytest

from app.ai.state import AssistantResponse
from app.ai.validators import validate_claims
from app.ai.workflow import AssistantWorkflow, heuristic_intent
from tests.eval.fixtures import seeded_tools

RECOMMEND = "Recommend a darker next chord after C G Am in C major"
GENERATE = "Generate a progression in C major"


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (RECOMMEND, "darker than the previous chord change"),
        ("What comes next after Dm G C in C major if I want more tension?", "measured tension"),
        (GENERATE, "authentic cadence"),
    ],
)
@pytest.mark.parametrize("model_fails", [False, True])
def test_opening_is_grounded_streamed_and_retained(query, expected, model_fails):
    tools = seeded_tools(transition_facts=True)
    opening_seen = Event()
    model_saw_opening = []

    def explain(_):
        model_saw_opening.append(opening_seen.wait(3))
        if model_fails:
            raise TimeoutError()
        return {
            "claims": [
                {"text": opening["text"], "fact_ids": opening["fact_ids"]},
                {"text": "This option has tool evidence.", "fact_ids": opening["fact_ids"]},
            ]
        }

    workflow = AssistantWorkflow(
        tools, intent_model=lambda _: heuristic_intent(query), explanation_model=explain
    )
    seen_candidates = False
    streamed = []
    for event, payload in workflow.stream(query):
        if event == "candidates":
            seen_candidates = True
            first_candidate = payload["candidates"][0]
        elif event == "claim":
            assert seen_candidates
            if not streamed:
                opening = payload
                assert expected in opening["text"]
                assert set(opening["fact_ids"]) <= set(first_candidate["fact_ids"])
                opening_seen.set()
            streamed.append(payload["text"])
        elif event == "final":
            final = AssistantResponse.model_validate(payload["response"])

    assert model_saw_opening == [True]
    assert len(streamed) == (1 if model_fails else 2)
    assert streamed == [claim.text for claim in final.claims]
    assert final.message == " ".join(streamed)
    assert final.fallback is model_fails
    assert validate_claims(final.claims, final.facts, final.tool_results) == []


def test_unbacked_candidate_cannot_supply_an_opening():
    tools = seeded_tools(transition_facts=False)
    workflow = AssistantWorkflow(tools, intent_model=lambda _: heuristic_intent(RECOMMEND))
    events = list(workflow.stream(RECOMMEND))

    assert not any(event in {"candidates", "claim"} for event, _ in events)
    assert events[-1][1]["response"]["claims"] == []
