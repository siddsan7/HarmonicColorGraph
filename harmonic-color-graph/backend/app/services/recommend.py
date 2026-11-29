"""Statistical next-chord recommendations shared by HTTP and future tools."""

from __future__ import annotations

import re
import time
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from math import exp
from threading import Lock
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.core import telemetry
from app.core.metrics import emit_metric
from app.db.stores.graph import FactStore, NgramStore, PatternStore
from app.db.stores.recommendation_candidates import CandidateReader
from app.predict.ngram import KNPredictor, NgramHistory, PredictionResult, TokenPrediction
from app.predict.realize import realize
from app.recommend.candidates import generate_candidates
from app.recommend.features import CandidateFeatures, extract_features_many
from app.recommend.scorer import score_candidates
from app.recommend.selection import (
    select_bounded_intent,
    single_strong_surprise,
    strong_balanced_request,
)
from app.schemas.recommend_v2 import (
    ContextUsed,
    Evidence,
    ExampleRef,
    Recommendation,
    RecommendData,
    RecommendMeta,
    RecommendRequest,
    RecommendResponse,
    RecommendWarning,
    ScoreBreakdown,
)
from app.theory.roman import analyze_v2, parse_key

_TOKEN = re.compile(r"^[Mm]:\S+$")
_COUNT_CACHE: OrderedDict[tuple[str, int, int], tuple[int, int]] = OrderedDict()
_COUNT_LOCK = Lock()
_COUNT_CACHE_SIZE = 128


@dataclass(frozen=True)
class _CandidatePool:
    features: list[CandidateFeatures]
    sources: dict[str, frozenset[str]]
    has_vector_evidence: bool


@dataclass(frozen=True)
class _LookupKey:
    version: str
    tokens: tuple[str, ...]
    key: str
    genre: str | None
    section: str | None
    context_lift: bool
    mixing_k: float
    max_order: int | None
    reader_type: type


@dataclass
class RecommendationLookup:
    """One request's reusable unranked evidence, detached from DB sessions."""

    key: _LookupKey | None = None
    prediction: PredictionResult | None = None
    candidates: _CandidatePool | None = None

    @contextmanager
    def activate(self) -> Iterator[None]:
        token = _ACTIVE_LOOKUP.set(self)
        try:
            yield
        finally:
            _ACTIVE_LOOKUP.reset(token)


_ACTIVE_LOOKUP: ContextVar[RecommendationLookup | None] = ContextVar(
    "recommendation_lookup", default=None
)


class ExampleReader(Protocol):
    def transition_examples_many(
        self, pairs: list[tuple[str, str]], *, limit: int
    ) -> dict[tuple[str, str], list[dict[str, Any]]]: ...


class FactReader(Protocol):
    def existing_ids(self, fact_ids: list[str]) -> set[str]: ...


class SessionNgramReader:
    """Translate SQL rows into the predictor's store protocol."""

    def __init__(self, session: Session):
        self.store = NgramStore(session)

    def active_version(self) -> str | None:
        return self.store.active_version()

    def context_by_key(self, context: str) -> dict[str, Any] | None:
        return self.store.context_by_key(context)

    def histories(
        self, requests: list[tuple[int, int, str]]
    ) -> dict[tuple[int, int, str], NgramHistory]:
        return {
            (row["context_id"], row["ord"], row["history"]): NgramHistory(
                total=row["total"],
                distinct_next=row["distinct_next"],
                next=row["next"],
                cont=row["cont"],
            )
            for row in self.store.histories(requests)
        }

    def count_of_counts(
        self, requests: list[tuple[int, int]]
    ) -> dict[tuple[int, int], tuple[int, int]]:
        version = self.active_version() or ""
        result: dict[tuple[int, int], tuple[int, int]] = {}
        missing: list[tuple[int, int]] = []
        with _COUNT_LOCK:
            for pair in requests:
                key = (version, *pair)
                if key in _COUNT_CACHE:
                    result[pair] = _COUNT_CACHE[key]
                    _COUNT_CACHE.move_to_end(key)
                else:
                    missing.append(pair)
        if missing:
            rows = self.store.count_of_counts(missing)
            fresh = {(row["context_id"], row["ord"]): (row["n1"], row["n2"]) for row in rows}
            with _COUNT_LOCK:
                for pair in missing:
                    result[pair] = fresh.get(pair, (0, 0))
                    _COUNT_CACHE[(version, *pair)] = result[pair]
                    _COUNT_CACHE.move_to_end((version, *pair))
                while len(_COUNT_CACHE) > _COUNT_CACHE_SIZE:
                    _COUNT_CACHE.popitem(last=False)
        return result


class RecommendationService:
    def __init__(
        self,
        predictor: KNPredictor,
        examples: ExampleReader,
        facts: FactReader,
        candidate_reader: CandidateReader | None = None,
    ):
        self.predictor = predictor
        self.examples = examples
        self.facts = facts
        self.candidate_reader = candidate_reader

    @classmethod
    def from_session(cls, session: Session) -> RecommendationService:
        return cls(
            KNPredictor(SessionNgramReader(session)),
            PatternStore(session),
            FactStore(session),
            CandidateReader(session),
        )

    def recommend(self, request: RecommendRequest) -> RecommendResponse:
        started = time.perf_counter()
        version = self.predictor.store.active_version()
        if version is None:
            raise LookupError("No corpus version is active")
        tokens, key, warnings = _input_tokens(request.progression, request.key)
        genre = _context_value(request.genre)
        section = _context_value(request.section)
        lookup = _ACTIVE_LOOKUP.get()
        if lookup is not None:
            lookup_key = _LookupKey(
                version,
                tuple(tokens),
                key,
                genre,
                section,
                self.predictor.context_lift,
                self.predictor.mixing_k,
                self.predictor.max_order_cap,
                type(self.candidate_reader),
            )
            if lookup.key != lookup_key:
                lookup.key = lookup_key
                lookup.prediction = None
                lookup.candidates = None
        prediction = lookup.prediction if lookup is not None else None
        if prediction is None:
            retrieval_started = time.perf_counter()
            with telemetry.safe_span("recommend.retrieval"):
                prediction = self.predictor.predict(tokens, genre=genre, section=section, top_n=100)
            emit_metric(
                "recommend_retrieval_latency_ms", (time.perf_counter() - retrieval_started) * 1000
            )
            if lookup is not None:
                lookup.prediction = prediction
        intent_mode = request.intent is not None or request.preset is not None
        recommendations = (
            self._intent_items(prediction, tokens, key, request, lookup)
            if intent_mode
            else self._items(prediction, tokens, key, request.limit, request.include_explanations)
        )
        if not recommendations:
            warnings.append(
                RecommendWarning(
                    code="no_recommendations", message="No supported next chords were found."
                )
            )
        if genre and not any(
            context.startswith("genre:") or context.startswith("genre_section:")
            for context in prediction.context_chain
        ):
            warnings.append(
                RecommendWarning(
                    code="context_backoff",
                    message=(
                        "The requested genre has no retained corpus context; "
                        "global statistics were used."
                    ),
                )
            )
        if section and not any(
            context.startswith("section:") or context.startswith("genre_section:")
            for context in prediction.context_chain
        ):
            warnings.append(
                RecommendWarning(
                    code="context_backoff",
                    message=(
                        "The requested section has no retained corpus context; "
                        "broader statistics were used."
                    ),
                )
            )
        return RecommendResponse(
            data=RecommendData(input_tokens=tokens, key=key, recommendations=recommendations),
            meta=RecommendMeta(
                corpus_version=version,
                model_versions={
                    "predictor": "context-lift-kn-v2"
                    if self.predictor.context_lift
                    else "interpolated-kn-v2"
                },
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                context_used=ContextUsed(
                    genre=genre, section=section, backoff=list(prediction.context_chain)
                ),
                ranking_mode="intent" if intent_mode else "statistical",
            ),
            warnings=warnings,
        )

    def _candidate_pool(
        self, prediction: PredictionResult, history: list[str], key: str
    ) -> _CandidatePool:
        with telemetry.safe_span("recommend.candidate_generation"):
            graph, embeddings = ([], [])
            if self.candidate_reader is not None:
                graph, embeddings = self.candidate_reader.read(
                    history, [item.token for item in prediction.predictions[:5]]
                )
            pool = generate_candidates(
                history, key, prediction, graph_neighbors=graph, embedding_neighbors=embeddings
            )[:64]
            if self.candidate_reader is not None:
                similarities = self.candidate_reader.similarities(
                    history[-1], [item.token for item in pool]
                )
                pool = [
                    replace(item, embedding_similarity=similarities.get(item.token))
                    for item in pool
                ]
            sources = {item.token: item.generators for item in pool}
        emit_metric("recommend_candidate_count", len(pool))
        return _CandidatePool(
            features=extract_features_many(pool, history, key),
            sources=sources,
            has_vector_evidence=bool(embeddings)
            or any(item.embedding_similarity is not None for item in pool),
        )

    def _intent_items(
        self,
        prediction: PredictionResult,
        history: list[str],
        key: str,
        request: RecommendRequest,
        lookup: RecommendationLookup | None,
    ) -> list[Recommendation]:
        pool = lookup.candidates if lookup is not None else None
        if pool is None:
            pool = self._candidate_pool(prediction, history, key)
            if lookup is not None:
                lookup.candidates = pool
        rerank_started = time.perf_counter()
        # Vector-source composition has not passed this policy's held-out gates.
        selection_allowed = not pool.has_vector_evidence and strong_balanced_request(
            request.intent, request.preset or "balanced"
        )
        with telemetry.safe_span("recommend.rerank"):
            scored = score_candidates(
                pool.features,
                intent=request.intent,
                preset=request.preset or "balanced",
                # Short result lists still evaluate the required incumbents.
                limit=max(3 if single_strong_surprise(request.intent) else 2, request.limit)
                if selection_allowed
                else request.limit,
            )
            if selection_allowed:
                scored = select_bounded_intent(
                    scored, request.intent, preset=request.preset or "balanced"
                )[: request.limit]
        emit_metric("recommend_rerank_latency_ms", (time.perf_counter() - rerank_started) * 1000)
        if not scored:
            return []
        original = {item.token: item for item in prediction.predictions}
        ranked_prediction = PredictionResult(
            history=prediction.history,
            context_chain=prediction.context_chain,
            predictions=tuple(
                original.get(item.token, TokenPrediction(item.token, 0.0, 0, ())) for item in scored
            ),
            backoff_path=prediction.backoff_path,
        )
        base = self._items(
            ranked_prediction, history, key, request.limit, request.include_explanations
        )
        # Rank scores are arbitrary signed utility values. Normalize only
        # the displayed top set, retaining the original n-gram probability
        # in score_breakdown and evidence.
        maximum = max(item.score for item in scored)
        weights = {item.token: exp(item.score - maximum) for item in scored}
        total = sum(weights.values())
        by_token = {item.token: item for item in scored}
        result = []
        for item in base:
            row = by_token[item.token]
            supported = item.evidence.count > 0
            provenance = pool.sources[item.token]
            origin_labels = (
                ["Corpus supported"]
                if supported
                else [
                    label
                    for source, label in (
                        ("graph", "Graph option"),
                        ("embedding", "Embedding option"),
                        ("theory", "Theory option"),
                        ("ngram", "Statistical option"),
                    )
                    if source in provenance
                ]
            )
            # A weighted preference does not guarantee an attainable color
            # change (for example, a triad cannot always become simpler).
            labels = (["Intent ranked"] if request.intent else ["Preset ranked"]) + origin_labels
            explanation = None
            if request.include_explanations:
                origin = (
                    f"{item.evidence.count} observed continuations support this option."
                    if supported
                    else (
                        "This option comes from "
                        + ", ".join(
                            description
                            for source, description in (
                                ("graph", "corpus graph relationships"),
                                ("embedding", "similar corpus functions"),
                                ("theory", "theory rules"),
                                ("ngram", "statistical predictions"),
                            )
                            if source in provenance
                        )
                        + "; "
                        "no exact corpus continuation is claimed."
                    )
                )
                explanation = (
                    f"{item.chord} is ranked for the selected color direction and "
                    f"{request.preset or 'balanced'} preset. "
                    + (
                        "Dreaminess is estimated from modal mixture, major-seventh color, "
                        "and smooth motion. "
                        if request.intent and "dreamy" in request.intent
                        else ""
                    )
                    + origin
                )
            result.append(
                item.model_copy(
                    update={
                        "score": weights[item.token] / total,
                        "labels": labels,
                        "generators": sorted(provenance),
                        "color": row.features.color_delta,
                        "explanation": explanation,
                    }
                )
            )
        return result

    def _items(
        self, prediction: PredictionResult, history: list[str], key: str, limit: int, explain: bool
    ) -> list[Recommendation]:
        available = []
        for item in prediction.predictions:
            if len(available) >= limit:
                break
            if item.token[0] != history[-1][0]:
                continue
            try:
                available.append((item, realize(item.token, key)))
            except ValueError:
                continue
        examples_by_pair = self.examples.transition_examples_many(
            [(history[-1], item.token) for item, _ in available], limit=2
        )
        candidate_fact_ids = [
            f"transition:{history[-1]}->{item.token}:global" for item, _ in available
        ]
        existing_fact_ids = self.facts.existing_ids(candidate_fact_ids)
        items: list[Recommendation] = []
        for item, realized in available:
            specific = sum(part.contribution for part in item.breakdown if part.context != "global")
            global_mass = sum(
                part.contribution for part in item.breakdown if part.context == "global"
            )
            contexts = list(dict.fromkeys(part.context for part in item.breakdown))
            examples = examples_by_pair.get((history[-1], item.token), [])
            refs = [
                ExampleRef(
                    song_id=row["song_id"],
                    spotify_id=row.get("spotify_id"),
                    genre=row.get("genre"),
                    section=row.get("section"),
                    position=row.get("position"),
                )
                for row in examples
            ]
            fact_id = f"transition:{history[-1]}->{item.token}:global"
            fact_ids = [fact_id] if fact_id in existing_fact_ids else []
            explanation = None
            if explain:
                source = "the selected context" if specific > global_mass else "the broader corpus"
                evidence_text = (
                    f"The strongest matching history has {item.support} observed continuations."
                    if item.support
                    else (
                        "This candidate comes from smoothing rather than an "
                        "exact observed continuation."
                    )
                )
                explanation = (
                    f"{realized.chord.raw_symbol} may follow here: the model assigns "
                    f"{item.probability:.1%} probability. Most support comes from {source}. "
                    f"{evidence_text}"
                )
            items.append(
                Recommendation(
                    token=item.token,
                    figure=item.token.partition(":")[2],
                    chord=realized.chord.raw_symbol,
                    pitch_classes=list(realized.chord.pitch_classes),
                    score=item.probability,
                    score_breakdown=ScoreBreakdown(
                        ngram=item.probability,
                        context=specific,
                        backoff=global_mass,
                    ),
                    labels=[
                        ("Context supported" if specific > global_mass else "Corpus supported")
                        if item.support
                        else "Smoothed estimate"
                    ],
                    fact_ids=fact_ids,
                    evidence=Evidence(count=item.support, contexts=contexts, example_refs=refs),
                    explanation=explanation,
                )
            )
        return items


def _context_value(value: str | None) -> str | None:
    if value is None or value.strip().lower() in {"", "unknown"}:
        return None
    return value.strip().lower()


def _input_tokens(
    progression: str | list[str], key: str | None
) -> tuple[list[str], str, list[RecommendWarning]]:
    tokens, resolved_key, warnings, _ = _input_region(progression, key)
    return tokens, resolved_key, warnings


def _input_region(
    progression: str | list[str], key: str | None, position: int | None = None
) -> tuple[list[str], str, list[RecommendWarning], int]:
    """Return the selected chord's region, or the final region for continuation."""
    if isinstance(progression, str):
        parts = [
            part for part in re.split(r"\s*(?:,|\s+-\s+|\n)\s*|\s+", progression.strip()) if part
        ]
    else:
        parts = progression
    if not 1 <= len(parts) <= 128 or any(not part or len(part) > 80 for part in parts):
        raise ValueError(
            "Provide 1–128 nonempty chords or core tokens (each at most 80 characters)."
        )
    if all(_TOKEN.fullmatch(part) for part in parts):
        if not key:
            raise ValueError("A key is required when progression contains core tokens.")
        _, mode, normalized_key = parse_key(key)
        if any(part[0] != ("M" if mode == "major" else "m") for part in parts):
            raise ValueError("All core tokens must match the key's mode.")
        for part in parts:
            realize(part, normalized_key)
        return list(parts), normalized_key, [], 0
    if any(_TOKEN.fullmatch(part) for part in parts):
        raise ValueError("Use either all chords or all core tokens in one progression.")
    analysis = analyze_v2(parts, key)
    if len(analysis.tokens) != len(parts):
        raise ValueError("Every chord must parse before recommendations can be calculated.")
    warnings = (
        [
            RecommendWarning(
                code="key_ambiguous",
                message="The detected key is ambiguous; recommendations use its leading key.",
            )
        ]
        if analysis.ambiguous
        else []
    )
    if position is not None and not 0 <= position < len(parts):
        raise ValueError("index must refer to a chord in the progression")
    region = (
        next(r for r in analysis.key_regions if r.start_index <= position < r.end_index)
        if position is not None
        else analysis.key_regions[-1]
    )
    return (
        [token.core for token in analysis.tokens[region.start_index : region.end_index]],
        region.key,
        warnings,
        region.start_index,
    )
