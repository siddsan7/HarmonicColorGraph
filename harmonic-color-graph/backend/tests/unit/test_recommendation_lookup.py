"""A speculative tool run may share evidence, but confirmed preferences own ranking."""

import pytest

from app.predict.ngram import KNPredictor
from app.schemas.recommend_v2 import RecommendRequest
from app.services.recommend import RecommendationLookup, RecommendationService
from tests.eval.fixtures import seeded_tools


def service():
    return seeded_tools(transition_facts=True).services.recommendations


def request(**changes):
    return RecommendRequest.model_validate(
        {
            "progression": ["C", "G"],
            "key": "C major",
            "intent": {"darker_brighter": -0.7},
            **changes,
        }
    )


def without_clock(response):
    return response.model_dump(exclude={"meta": {"latency_ms"}})


def count_preparation(monkeypatch):
    calls = {"predict": 0, "features": 0}
    predict = KNPredictor.predict
    candidate_pool = RecommendationService._candidate_pool

    def counted_prediction(self, *args, **kwargs):
        calls["predict"] += 1
        return predict(self, *args, **kwargs)

    def counted_pool(self, *args, **kwargs):
        calls["features"] += 1
        return candidate_pool(self, *args, **kwargs)

    monkeypatch.setattr(KNPredictor, "predict", counted_prediction)
    monkeypatch.setattr(RecommendationService, "_candidate_pool", counted_pool)
    return calls


def test_reranks_shared_features_with_confirmed_preferences(monkeypatch):
    initial = request(limit=3)
    confirmed = request(intent={"darker_brighter": 1.0}, limit=1, preset="adventurous")
    baseline = service().recommend(confirmed)
    calls = count_preparation(monkeypatch)
    lookup = RecommendationLookup()
    with lookup.activate():
        guess = service().recommend(initial)
    with lookup.activate():
        actual = service().recommend(confirmed)
    assert guess.data.recommendations != actual.data.recommendations
    assert without_clock(actual) == without_clock(baseline)
    assert calls == {"predict": 1, "features": 1}

    service().recommend(confirmed)
    assert calls == {"predict": 2, "features": 2}


@pytest.mark.parametrize(
    "changes",
    [
        {"genre": "pop"},
        {"section": "chorus"},
        {"key": "G major"},
        {"progression": ["F", "C"]},
    ],
)
def test_context_disagreement_rebuilds_evidence(monkeypatch, changes):
    changed = request(**changes)
    baseline = service().recommend(changed)
    calls = count_preparation(monkeypatch)
    with RecommendationLookup().activate():
        service().recommend(request())
        actual = service().recommend(changed)
    assert without_clock(actual) == without_clock(baseline)
    assert calls == {"predict": 2, "features": 2}


def test_new_active_corpus_invalidates_all_inputs(monkeypatch):
    first, second = service(), service()
    monkeypatch.setattr(second.predictor.store, "active_version", lambda: "new-snapshot")
    calls = count_preparation(monkeypatch)
    with RecommendationLookup().activate():
        first.recommend(request())
        actual = second.recommend(request())
    assert actual.meta.corpus_version == "new-snapshot"
    assert calls == {"predict": 2, "features": 2}
