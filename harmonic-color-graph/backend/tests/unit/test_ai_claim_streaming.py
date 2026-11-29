"""Claim-by-claim explanation streaming: only validated claims ever reach a client."""

from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessageChunk

from app.ai.state import ParsedIntent
from app.ai.workflow import AssistantWorkflow, StructuredOutputError, _partial_claims
from tests.unit.test_mcp_server import _tools

VALID = {"text": "The transition is supported.", "fact_ids": ["relationship:deceptive:1:2"]}
INVENTED_CHORD = {
    "text": "Add F#7 for a dramatic turn.",
    "fact_ids": ["relationship:deceptive:1:2"],
}


class StreamingModel:
    """Injected explanation model with the streaming interface used in production."""

    def __init__(self, *attempts):
        self.attempts = list(attempts)
        self.calls = 0

    def __call__(self, _prompt):
        raise AssertionError("A streaming model must be streamed")

    def stream(self, _prompt):
        self.calls += 1
        claims = self.attempts.pop(0)
        for claim in claims:
            if isinstance(claim, Exception):
                raise claim
            yield claim


def _workflow(model):
    return AssistantWorkflow(
        _tools(),
        intent_model=lambda _: ParsedIntent(
            task_type="recommend", chords=["C", "G", "Am"], key="C major"
        ),
        explanation_model=model,
    )


def _events(workflow):
    return list(workflow.stream("Recommend the next chord after C G Am in C major"))


def test_valid_claims_stream_before_explain_completes_and_match_final():
    events = _events(_workflow(StreamingModel([VALID, VALID])))
    kinds = [kind for kind, _ in events]
    explain_done = events.index(("step", {"node": "explain", "status": "completed"}))
    claim_positions = [index for index, kind in enumerate(kinds) if kind == "claim"]
    assert len(claim_positions) == 2
    assert claim_positions[-1] < explain_done
    final = events[-1][1]["response"]
    assert [event["text"] for kind, event in events if kind == "claim"] == [
        claim["text"] for claim in final["claims"]
    ]
    assert [event["index"] for kind, event in events if kind == "claim"] == [0, 1]
    partials = [event["text"] for kind, event in events if kind == "partial"]
    assert partials[-1] == final["message"]
    assert not final["fallback"]


def test_invalid_claim_is_dropped_and_never_sent():
    model = StreamingModel([VALID, INVENTED_CHORD, VALID])
    events = _events(_workflow(model))
    assert model.calls == 1
    sent = [payload for kind, payload in events if kind != "final"]
    assert all("F#7" not in str(payload) for payload in sent)
    final = events[-1][1]["response"]
    assert len(final["claims"]) == 2
    assert "F#7" not in final["message"]
    assert any(
        code.startswith("explanation_claims_dropped:") and "claim:1:chord_provenance" in code
        for code in final["errors"]
    )


def test_no_valid_claim_triggers_repair_with_codes():
    prompts = []

    class Recording(StreamingModel):
        def stream(self, prompt):
            prompts.append(prompt)
            return super().stream(prompt)

    model = Recording([INVENTED_CHORD], [VALID])
    events = _events(_workflow(model))
    assert model.calls == 2
    assert "claim:0:chord_provenance" in prompts[1]
    final = events[-1][1]["response"]
    assert not final["fallback"]
    assert [claim["text"] for claim in final["claims"]] == [VALID["text"]]


def test_failure_after_a_valid_claim_keeps_what_was_sent():
    model = StreamingModel([VALID, TimeoutError("provider")])
    events = _events(_workflow(model))
    final = events[-1][1]["response"]
    assert model.calls == 1
    assert [claim["text"] for claim in final["claims"]] == [VALID["text"]]
    assert "explanation_model_failed:TimeoutError" in final["errors"]


def test_failure_before_any_claim_uses_deterministic_fallback():
    model = StreamingModel([TimeoutError("provider")])
    events = _events(_workflow(model))
    final = events[-1][1]["response"]
    assert final["fallback"]
    assert not [kind for kind, _ in events if kind == "claim"]


def test_partial_claims_reports_complete_and_open_objects():
    text = '{"claims":[{"text":"a","fact_ids":["x"]},{"text":"b'
    claims = _partial_claims(text)
    assert claims[0] == {"text": "a", "fact_ids": ["x"]}
    assert len(claims) == 2
    assert _partial_claims("") == []
    assert _partial_claims('{"claims": 3') == []


def _streaming_main(monkeypatch, chunks, stop_reason="end_turn"):
    import langchain_anthropic

    from app.ai.usage import UsageMeter
    from app.ai.workflow import _llm_calls

    class Bound:
        def stream(self, _prompt):
            for index, piece in enumerate(chunks):
                last = index == len(chunks) - 1
                yield AIMessageChunk(
                    content=[{"type": "text", "text": piece, "index": 0}],
                    usage_metadata={
                        "input_tokens": 100 if index == 0 else 0,
                        "output_tokens": 5,
                        "total_tokens": 105 if index == 0 else 5,
                    },
                    response_metadata={"stop_reason": stop_reason} if last else {},
                )

    class Model:
        def __init__(self, **kwargs):
            pass

        def with_structured_output(self, schema, *, include_raw, method):
            return SimpleNamespace(first=Bound(), invoke=None)

    monkeypatch.setenv("ANTHROPIC_API_KEY", "unit-test-placeholder")
    monkeypatch.setattr(langchain_anthropic, "ChatAnthropic", Model)
    meter = UsageMeter()
    _, main = _llm_calls(meter)
    return main, meter


def test_provider_stream_yields_each_claim_once_complete_and_meters_usage(monkeypatch):
    pieces = [
        '{"claims":[{"text":"one","fact_ids":["a"]}',
        ',{"text":"tw',
        'o","fact_ids":["b"]}]}',
    ]
    main, meter = _streaming_main(monkeypatch, pieces)
    seen = []
    stream = main.stream("prompt")
    seen.append(next(stream))
    # The first claim is released when the second one starts, before the stream ends.
    assert seen == [{"text": "one", "fact_ids": ["a"]}]
    seen.extend(stream)
    assert seen[1] == {"text": "two", "fact_ids": ["b"]}
    assert meter.tokens_in == 100
    assert meter.tokens_out == 15


def test_provider_stream_cut_at_token_limit_reports_output_limit(monkeypatch):
    main, meter = _streaming_main(
        monkeypatch, ['{"claims":[{"text":"one","fact_ids":["a"]}', ',{"text":"tw'], "max_tokens"
    )
    stream = main.stream("prompt")
    assert next(stream)["text"] == "one"
    with pytest.raises(StructuredOutputError, match="^output_limit$"):
        list(stream)
    assert meter.tokens_out == 10


def test_partly_invalid_explain_draft_keeps_registered_relationship_claims():
    import json

    class FromPrompt(StreamingModel):
        def stream(self, prompt):
            self.calls += 1
            facts = json.loads(prompt.split("Context: ", 1)[1])["facts"]
            relationship = next(fact for fact in facts if fact.startswith("relationship:"))
            yield {"text": "The progression ends on C.", "fact_ids": [relationship]}
            yield INVENTED_CHORD

    workflow = AssistantWorkflow(
        _tools(),
        intent_model=lambda _: ParsedIntent(task_type="explain", chords=["G", "C"], key="C major"),
        explanation_model=FromPrompt(),
    )
    events = list(workflow.stream("Explain G C in C major"))
    final = events[-1][1]["response"]
    streamed = [payload["text"] for kind, payload in events if kind == "claim"]
    assert streamed == [claim["text"] for claim in final["claims"]]
    assert final["claims"][0]["text"] == "The progression ends on C."
    assert any(claim["theory_labels"] for claim in final["claims"][1:])
    assert not final["fallback"]
