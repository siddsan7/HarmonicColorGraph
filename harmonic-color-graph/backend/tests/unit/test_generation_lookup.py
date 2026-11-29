"""A request-local generation lookup preserves confirmed selection."""

import pytest

from app.recommend.generate import GenerationLookup, ProgressionGenerator
from app.schemas.generate_v2 import GenerateRequest
from tests.unit.test_generate_v2 import _seeded_service


@pytest.mark.parametrize(("speculative_count", "confirmed_count"), [(1, 5), (5, 1), (3, 4)])
def test_reuse_matches_standalone_selection(monkeypatch, speculative_count, confirmed_count):
    params = {"key": "C major", "length": 4, "start": "C"}
    confirmed = GenerateRequest(**params, k=confirmed_count)
    expected = ProgressionGenerator(_seeded_service(12)).generate(confirmed)
    calls = []
    original = ProgressionGenerator._search

    def search(generator, request, *args):
        calls.append(request.k)
        return original(generator, request, *args)

    monkeypatch.setattr(ProgressionGenerator, "_search", search)
    lookup = GenerationLookup()
    with lookup.activate():
        ProgressionGenerator(_seeded_service(12)).generate(
            GenerateRequest(**params, k=speculative_count)
        )
    with lookup.activate():
        actual = ProgressionGenerator(_seeded_service(12)).generate(confirmed)
    assert actual.model_dump(exclude={"latency_ms"}) == expected.model_dump(exclude={"latency_ms"})
    assert calls == [speculative_count]

    ProgressionGenerator(_seeded_service(12)).generate(confirmed)
    assert calls == [speculative_count, confirmed_count]


@pytest.mark.parametrize(
    ("updated_seed", "updates"),
    [
        (13, {}),
        (12, {"length": 3}),
        (12, {"genre": "pop"}),
        (12, {"key": "G major"}),
        (12, {"end": "G"}),
        (12, {"cadence": "authentic"}),
        (12, {"color_target": {"tension": 0.2}}),
    ],
)
def test_changed_evidence_or_constraints_matches_a_fresh_lookup(updated_seed, updates):
    initial = GenerateRequest(key="C major", length=4, k=1, start="C")
    updated = initial.model_copy(update={"k": 3, **updates})
    expected = ProgressionGenerator(_seeded_service(updated_seed)).generate(updated)
    lookup = GenerationLookup()
    with lookup.activate():
        ProgressionGenerator(_seeded_service(12)).generate(initial)
        actual = ProgressionGenerator(_seeded_service(updated_seed)).generate(updated)
    assert actual.model_dump(exclude={"latency_ms"}) == expected.model_dump(exclude={"latency_ms"})


def test_warning_preserves_confirmed_count_when_terminal_states_are_empty():
    request = GenerateRequest(key="C major", length=2, end="C", cadence="half", k=1)
    lookup = GenerationLookup()
    with lookup.activate():
        speculative = ProgressionGenerator(_seeded_service(12)).generate(request)
        actual = ProgressionGenerator(_seeded_service(12)).generate(
            request.model_copy(update={"k": 5})
        )

    assert speculative.paths == actual.paths == []
    assert speculative.warnings == ["Only 0 distinct paths satisfy the constraints (requested 1)."]
    assert actual.warnings == ["Only 0 distinct paths satisfy the constraints (requested 5)."]
