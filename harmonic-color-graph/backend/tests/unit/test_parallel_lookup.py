"""Speculative lookups must overlap parsing and use the confirmed tool arguments."""

from contextlib import contextmanager
from threading import Event, get_ident

import pytest

from app.ai.tools import ToolError
from app.ai.workflow import AssistantWorkflow, heuristic_intent
from app.recommend.generate import ProgressionGenerator
from app.services import recommend as recommendation_service
from tests.eval.ai import RecordingTools
from tests.eval.fixtures import seeded_tools

RECOMMEND = "Recommend the next chord after C G Am in C major"
GENERATE = "Generate a four chord progression in C major"


@pytest.mark.parametrize(
    ("query", "tool_name"), [(RECOMMEND, "recommend_next"), (GENERATE, "generate_progression")]
)
def test_lookup_overlaps_model_and_reuses_matching_result(query, tool_name, monkeypatch):
    tools = seeded_tools(transition_facts=True)
    call_tool = tools.call
    model_started = Event()
    lookup_started = Event()
    model_saw_lookup = []
    lookup_threads = []

    def model(_prompt):
        model_started.set()
        model_saw_lookup.append(lookup_started.wait(timeout=3))
        return heuristic_intent(query)

    def call(name, args):
        if name == tool_name:
            assert model_started.wait(timeout=3)
            lookup_threads.append(get_ident())
            lookup_started.set()
        return call_tool(name, args)

    monkeypatch.setattr(tools, "call", call)
    recorded = RecordingTools(tools)
    workflow = AssistantWorkflow(recorded, intent_model=model)
    state = workflow._initial_state(query)
    for node in (workflow._intent_parser, workflow._analyze, workflow._router, workflow._retrieve):
        state.update(node(state))

    assert model_saw_lookup == [True]
    assert lookup_threads == [get_ident()]
    assert recorded.called.count(tool_name) == 1
    assert state["retrieved_candidates"]


@pytest.mark.parametrize(
    ("query", "tool_name"), [(RECOMMEND, "recommend_next"), (GENERATE, "generate_progression")]
)
def test_matching_lookup_is_redone_if_corpus_changes(query, tool_name, monkeypatch):
    speculative = seeded_tools(transition_facts=True)
    confirmed = seeded_tools()
    store = confirmed.services.recommendations.predictor.store

    @contextmanager
    def lookup_scope():
        yield speculative
        monkeypatch.setattr(store, "active_version", lambda: "new-snapshot")

    recorded = RecordingTools(confirmed)
    workflow = AssistantWorkflow(
        recorded, intent_model=lambda _: heuristic_intent(query), lookup_scope=lookup_scope
    )
    events = list(workflow.stream(query))
    result = events[-1][1]["response"]["tool_results"][tool_name]

    assert recorded.called.count(tool_name) == 1
    if tool_name == "recommend_next":
        assert result["meta"]["corpus_version"] == "new-snapshot"
        assert all(kind != "candidates" for kind, _ in events)
    else:
        assert result["corpus_version"] == "new-snapshot"


@pytest.mark.parametrize(
    ("changes", "expected_args"),
    [
        ({"count": 1}, {"limit": 1}),
        ({"section": "chorus"}, {"section": "chorus"}),
        ({"intent_axes": {"darker_brighter": 1.0}}, {"intent": {"darker_brighter": 1.0}}),
    ],
)
def test_conflicting_lookup_is_redone_using_confirmed_intent(changes, expected_args, monkeypatch):
    tools = seeded_tools(transition_facts=True)
    call_tool = tools.call
    calls = []

    def call(name, args):
        if name == "recommend_next":
            calls.append(args)
        return call_tool(name, args)

    monkeypatch.setattr(tools, "call", call)
    parsed = heuristic_intent(RECOMMEND).model_copy(update=changes)
    answer = AssistantWorkflow(tools, intent_model=lambda _: parsed).run(RECOMMEND)
    assert len(calls) == 2
    for key, expected in expected_args.items():
        assert calls[0][key] != expected
        assert calls[1][key] == expected

    class SerialWorkflow(AssistantWorkflow):
        _intent_parser = AssistantWorkflow._parse_intent

    baseline = SerialWorkflow(seeded_tools(transition_facts=True), intent_model=lambda _: parsed)
    timing = {"tool_results": {"recommend_next": {"meta": {"latency_ms"}}}}
    assert answer.model_dump(exclude=timing) == baseline.run(RECOMMEND).model_dump(exclude=timing)


def test_discarded_lookup_never_reaches_stream(monkeypatch):
    tools = seeded_tools(transition_facts=True)
    call_tool = tools.call
    calls = []

    def call(name, args):
        calls.append(name)
        return call_tool(name, args)

    monkeypatch.setattr(tools, "call", call)
    parsed = heuristic_intent(RECOMMEND).model_copy(update={"task_type": "explain"})
    events = list(AssistantWorkflow(tools, intent_model=lambda _: parsed).stream(RECOMMEND))
    assert calls.count("recommend_next") == 1
    assert not any(kind == "candidates" for kind, _ in events)
    final = events[-1][1]["response"]
    assert final["route"] == "explain"
    assert "recommend_next" not in final["tool_results"]
    assert not final["candidates"]


def test_failed_speculative_lookup_retries_normally(monkeypatch):
    tools = seeded_tools(transition_facts=True)
    call_tool = tools.call
    attempts = []

    def call(name, args):
        if name == "recommend_next":
            attempts.append(args)
            if len(attempts) == 1:
                raise ToolError("corpus_unavailable", "temporary failure")
        return call_tool(name, args)

    monkeypatch.setattr(tools, "call", call)
    answer = AssistantWorkflow(tools, intent_model=lambda _: heuristic_intent(RECOMMEND)).run(
        RECOMMEND
    )
    assert len(attempts) == 2
    assert attempts[0] == attempts[1]
    assert answer.candidates
    assert "recommend_next:corpus_unavailable" not in answer.errors


def test_offline_intent_parser_performs_no_early_lookup(monkeypatch):
    tools = seeded_tools(transition_facts=True)
    monkeypatch.setattr(tools, "call", lambda *_: pytest.fail("unexpected speculative lookup"))
    workflow = AssistantWorkflow(tools)
    result = workflow._intent_parser(workflow._initial_state(RECOMMEND))
    assert result["parsed_intent"] == heuristic_intent(RECOMMEND)


def test_failed_lookup_scope_closes_before_authoritative_retry(monkeypatch):
    tools = seeded_tools(transition_facts=True)
    speculative = seeded_tools(transition_facts=True)
    events = []
    original = tools.call

    def fail_lookup(name, args):
        raise ToolError("database_unavailable", "read failed")

    @contextmanager
    def lookup_scope():
        try:
            yield speculative
        finally:
            events.append("closed")

    def confirmed(name, args):
        if name == "recommend_next":
            events.append("retried")
        return original(name, args)

    monkeypatch.setattr(speculative, "call", fail_lookup)
    monkeypatch.setattr(tools, "call", confirmed)
    answer = AssistantWorkflow(
        tools, intent_model=lambda _: heuristic_intent(RECOMMEND), lookup_scope=lookup_scope
    ).run(RECOMMEND)
    assert answer.candidates
    assert events == ["closed", "retried"]


def test_model_can_rerank_speculative_features_without_extracting_them_twice(monkeypatch):
    query = "Recommend a darker next chord after C G Am in C major"
    guess = heuristic_intent(query)
    parsed = guess.model_copy(update={"intent_axes": {"darker_brighter": -1.0}, "count": 1})
    extract = recommendation_service.extract_features_many
    extractions = []

    def counted(*args, **kwargs):
        extractions.append(1)
        return extract(*args, **kwargs)

    monkeypatch.setattr(recommendation_service, "extract_features_many", counted)
    workflow = AssistantWorkflow(seeded_tools(transition_facts=True), intent_model=lambda _: parsed)
    events = list(workflow.stream(query))
    assert extractions == [1]
    assert len(events[-1][1]["response"]["candidates"]) == 1
    assert events[-1][1]["parsed_intent"]["intent_axes"] == parsed.intent_axes


def test_confirmed_generation_count_reuses_search_without_changing_previews(monkeypatch):
    parsed = heuristic_intent(GENERATE).model_copy(update={"count": 1})

    class SerialWorkflow(AssistantWorkflow):
        _intent_parser = AssistantWorkflow._parse_intent

    baseline = SerialWorkflow(seeded_tools(transition_facts=True), intent_model=lambda _: parsed)
    expected = list(baseline.stream(GENERATE))
    searched = []
    search = ProgressionGenerator._search

    def count_search(self, request, *args):
        searched.append(request.k)
        return search(self, request, *args)

    monkeypatch.setattr(ProgressionGenerator, "_search", count_search)
    workflow = AssistantWorkflow(seeded_tools(transition_facts=True), intent_model=lambda _: parsed)
    actual = list(workflow.stream(GENERATE))
    assert searched == [3]
    assert next(p for event, p in actual if event == "candidates") == next(
        p for event, p in expected if event == "candidates"
    )
    assert actual[-1][1]["response"]["candidates"] == expected[-1][1]["response"]["candidates"]
