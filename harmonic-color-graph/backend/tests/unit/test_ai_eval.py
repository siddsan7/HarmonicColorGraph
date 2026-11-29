"""F76 benchmark integrity and scoring behavior."""

from contextlib import contextmanager
from decimal import Decimal

from app.ai.state import AssistantCandidate, AssistantResponse, Claim, ParsedIntent
from tests.eval.ai import _candidate_axes, _measure, load_cases, run, summarize
from tests.eval.fallback_report import summarize as summarize_fallbacks
from tests.eval.fixtures import seeded_tools


def test_benchmark_has_distinct_routes_axes_and_constraints():
    cases = load_cases()
    assert len(cases) >= 40
    assert {case["intent"]["route"] for case in cases} == {
        "recommend",
        "explain",
        "generate",
        "similar",
        "compare",
        "clarify",
    }
    assert sum(bool(case["intent"]["axes"]) for case in cases) >= 10
    assert any(case["required_theory_tags"] for case in cases)


def test_scoring_rejects_unsupported_claim_and_unexpected_tool():
    case = {
        "intent": {"route": "recommend", "axes": {"darker_brighter": -0.7}},
        "constraints": {
            "expected_tools": ["recommend_next"],
            "max_extra_tools": 0,
            "must_not": ["(?i)Beatles"],
        },
        "required_theory_tags": [],
    }
    response = AssistantResponse(
        route="recommend",
        message="The Beatles use C.",
        claims=[Claim(text="The Beatles use C.", fact_ids=["invented:1"])],
    )
    parsed = ParsedIntent(task_type="recommend", intent_axes={"darker_brighter": 0.7})
    row = _measure(case, response, parsed, ["recommend_next", "get_examples"])
    assert row["schema_valid"]
    assert not row["must_not"]
    assert not row["intent_match"]
    assert not row["tool_correct"]
    assert not row["theory_valid"]
    assert row["valid_claims"] == 0
    assert row["parsed_intent_axes"] == {"darker_brighter": 0.7}
    assert row["error_codes"] == []


def test_intent_schema_documents_every_supported_axis_and_direction():
    from app.recommend.scorer import INTENT_AXES

    description = ParsedIntent.model_json_schema()["properties"]["intent_axes"]["description"]
    assert all(axis in description for axis in INTENT_AXES)
    assert "negative tense, positive relaxed" in description
    assert "negative resolved, positive open" in description


def test_thresholds_require_completed_cases_and_claims():
    row = {
        "schema_valid": True,
        "must_not": True,
        "routing": True,
        "intent_match": True,
        "intent_scored": True,
        "tool_correct": True,
        "theory_valid": True,
        "required_tags": True,
        "valid_claims": 1,
        "claim_count": 1,
    }
    assert summarize([row], 1, Decimal("0.01"))["passed"]
    assert not summarize([row], 2, Decimal("0.01"))["passed"]
    assert not summarize([{**row, "claim_count": 0, "valid_claims": 0}], 1, Decimal(0))["passed"]
    assert not summarize([{**row, "required_tags": False}], 1, Decimal(0))["passed"]
    assert not summarize([{**row, "tool_correct": False}], 1, Decimal(0))["passed"]


def test_live_cost_cap_stops_before_model_invocation(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    report = run(cases=load_cases()[:1], live=True, max_cost_usd=Decimal("0.01"))
    assert report["cases_completed"] == 0
    assert report["cost_usd"] == "0"
    assert not report["passed"]


def test_provider_failure_reserves_request_bound(monkeypatch):
    class FailingWorkflow:
        def stream(self, query):
            raise TimeoutError("provider response lost")

    @contextmanager
    def scope(*, fixture):
        yield object()

    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    monkeypatch.setattr("tests.eval.ai._tool_scope", scope)
    monkeypatch.setattr(
        "tests.eval.ai.AssistantWorkflow.from_environment",
        lambda tools, meter: FailingWorkflow(),
    )
    from app.ai.usage import request_cost_bound

    bound = request_cost_bound()
    report = run(cases=load_cases()[:2], live=True, max_cost_usd=bound)
    assert report["cases_completed"] == 1
    assert report["unknown_cost_cases"] == ["recommend-01"]
    assert Decimal(report["cost_usd"]) == bound
    assert report["metered_cost_usd"] == "0"


def test_scoring_failure_preserves_the_final_fallback_cause(monkeypatch):
    def fail_scoring(*args):
        raise ValueError("scoring failed")

    monkeypatch.setattr("tests.eval.ai._measure", fail_scoring)
    clarify = next(case for case in load_cases() if case["intent"]["route"] == "clarify")
    report = run(cases=[clarify], live=False, max_cost_usd=Decimal("1"), fixture=True)
    assert not report["passed"]
    assert report["cases"][0]["error"] == "ValueError"
    assert report["cases"][0]["fallback"]
    assert summarize_fallbacks(report["cases"])["by_cause"]["clarify"] == 1
    assert summarize_fallbacks(report["cases"])["by_cause"]["outage"] == 0


def test_intent_axis_uses_authoritative_recommendation_delta():
    result = (
        seeded_tools()
        .call(
            "recommend_next",
            {
                "progression": ["C", "G", "Am"],
                "key": "C major",
                "intent": {"common_surprising": 0.7},
                "limit": 2,
            },
        )
        .model_dump(mode="json")
    )
    data = result["data"]["data"]
    top = data["recommendations"][0]
    response = AssistantResponse(
        route="recommend",
        message="Tool backed recommendation",
        candidates=[
            AssistantCandidate(chords=["C", "G", "Am", top["chord"]], source_tool="recommend_next")
        ],
        tool_results={"recommend_next": result["data"]},
    )
    measured = _candidate_axes(response)
    assert measured["common_surprising"] == top["color"]["surprise"] - 0.5
    assert set(measured) == {
        "darker_brighter",
        "tense_relaxed",
        "common_surprising",
        "simple_complex",
        "resolved_open",
        "smooth",
        "dreamy",
    }


def test_missing_usage_is_reserved_without_poisoning_later_cases(monkeypatch):
    from app.ai.workflow import AssistantWorkflow

    calls = 0

    def workflow(tools, meter):
        nonlocal calls
        calls += 1
        if calls == 1:
            meter.record(object(), "claude-sonnet-5")
        return AssistantWorkflow(tools)

    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    monkeypatch.setattr("tests.eval.ai.request_cost_bound", lambda: Decimal("0.90"))
    monkeypatch.setattr("tests.eval.ai.AssistantWorkflow.from_environment", workflow)
    report = run(cases=load_cases()[:3], live=True, fixture=True, max_cost_usd=Decimal("1.80"))
    assert report["cases_completed"] == 3
    assert report["unknown_cost_cases"] == ["recommend-01"]
    assert Decimal(report["cost_usd"]) == Decimal("0.90")
    assert Decimal(report["metered_cost_usd"]) == Decimal("0.25")


def test_judge_samples_collect_claims_in_memory_only(monkeypatch):
    import json

    from app.ai.state import AssistantResponse, Claim, ParsedIntent

    class Workflow:
        def stream(self, query):
            response = AssistantResponse(
                route="explain",
                message="private generated text",
                claims=[Claim(text="private claim text", fact_ids=["f1"])],
                tool_results={"analyze_progression": {"fact_ids": ["f1"]}},
            )
            parsed = ParsedIntent(task_type="explain", chords=["C"])
            yield "final", {"response": response.model_dump(), "parsed_intent": parsed.model_dump()}

    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    monkeypatch.setattr("tests.eval.ai.request_cost_bound", lambda: Decimal("0.10"))
    monkeypatch.setattr(
        "tests.eval.ai.AssistantWorkflow.from_environment", lambda tools, meter: Workflow()
    )
    samples = []
    report = run(
        cases=load_cases()[:1],
        live=True,
        fixture=True,
        max_cost_usd=Decimal("1"),
        judge_samples=samples,
    )
    assert len(samples) == 1
    assert samples[0]["claims"] == [
        {"text": "private claim text", "fact_ids": ["f1"], "theory_labels": []}
    ]
    assert '"f1"' in samples[0]["evidence"] and samples[0]["evidence_truncated"] is False
    assert "private claim text" not in json.dumps(report, default=str)
