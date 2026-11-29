"""Write a cited opening sentence from the top visible suggestion."""

from __future__ import annotations

import re
from typing import Any

from app.ai.intent_fallback import literal_recommendation
from app.ai.state import AssistantCandidate, AssistantState, Claim
from app.ai.validators import validate_claims

# Each phrase describes the measured change relative to the previous arrival.
_COLOR_DIRECTIONS = {
    "darker_brighter": ("brightness", "darker", "brighter"),
    "tense_relaxed": ("tension", "higher measured tension", "lower measured tension"),
    "simple_complex": ("complexity", "simpler", "more complex"),
    "resolved_open": ("resolution", "more settled", "more open"),
    "smooth": ("smoothness", "less smooth", "smoother"),
}


_PLAIN_GENERATION = re.compile(
    r"(?i:(?:generate|create|make|write|compose) a (?:four|4)[ -]chord "
    r"(?:progression|sequence) in) (?P<tonic>[A-G][#b]?) (?P<mode>(?i:major|minor))[.!?]?",
    re.ASCII,
)


def recommendation_color_fact(index: int, feature: str) -> str:
    return f"color:recommend_next:{index}:{feature}"


def _visible_suggestion(state: AssistantState) -> AssistantCandidate | None:
    return next(
        (item for item in state.get("validated_candidates", []) if 1 <= len(item.fact_ids) <= 64),
        None,
    )


def _named_relationship(fact: dict[str, Any], move: str) -> Claim:
    label = fact["name"]
    article = "an" if label[0].lower() in "aeiou" else "a"
    return Claim(
        text=f"{move} shows {article} {label}. {fact['short_explanation']}",
        fact_ids=fact["fact_ids"],
        theory_labels=[fact["id"]],
    )


def suggestion_claim(state: AssistantState) -> Claim | None:
    if state["route"] not in {"recommend", "generate"}:
        return None
    top = _visible_suggestion(state)
    if top is None:
        return None
    results = state.get("tool_results", {})
    facts = state.get("fact_pool", {})
    if top.source_tool == "recommend_next":
        return next(iter(_recommendation_claims(state, top)), None)
    if top.source_tool == "generate_progression":
        for path in results.get("generate_progression", {}).get("paths", []):
            if path["chords"] != top.chords:
                continue
            for fact in sorted(path["facts"], key=lambda fact: fact["category"] != "cadence"):
                if not fact["fact_ids"] or not set(fact["fact_ids"]) <= set(top.fact_ids):
                    continue
                start = top.chords[fact["from_index"]]
                end = top.chords[fact["to_index"]]
                claim = Claim(
                    text=(
                        f"The move from {start} to {end} gives the suggested progression "
                        f"its {fact['name']}."
                    ),
                    fact_ids=fact["fact_ids"],
                    theory_labels=[fact["id"]],
                )
                if not validate_claims([claim], facts, results):
                    return claim
    return None


def _recommendation_claims(state: AssistantState, top: AssistantCandidate) -> list[Claim]:
    results = state.get("tool_results", {})
    facts = state.get("fact_pool", {})
    rows = results.get("recommend_next", {}).get("data", {}).get("recommendations", [])
    for index, row in enumerate(rows):
        corpus_facts = row["fact_ids"]
        if not corpus_facts or row["chord"] != top.chords[-1]:
            continue
        if not set(corpus_facts) <= set(top.fact_ids):
            continue
        chord = row["chord"]
        count = row["evidence"]["count"]
        previous = top.chords[-2]
        if count:
            support = (
                f"{chord} has corpus support as a next chord, with {count} observed "
                f"continuation{'s' if count != 1 else ''} in the strongest matching history."
            )
        elif previous == chord:
            support = f"The corpus records {chord} repeating."
        else:
            support = f"The corpus records a move from {previous} to {chord}."
        claims = [Claim(text=support, fact_ids=corpus_facts)]
        axes = state["parsed_intent"].intent_axes if len(top.chords) >= 3 else {}
        for axis in sorted(axes, key=lambda name: -abs(axes[name])):
            if axis not in _COLOR_DIRECTIONS or not axes[axis]:
                continue
            feature, negative, positive = _COLOR_DIRECTIONS[axis]
            delta = row["color"].get(feature, 0)
            if axis in {"tense_relaxed", "resolved_open"}:
                delta = -delta
            if axes[axis] * delta <= 0.01:
                continue
            direction = positive if delta > 0 else negative
            text = (
                f"The move to {chord} has {direction} than the previous change."
                if axis == "tense_relaxed"
                else (
                    f"The color analysis rates the move to {chord} as {direction} "
                    "than the previous chord change."
                )
            )
            fact_id = recommendation_color_fact(index, feature)
            if fact_id in facts:
                claims.insert(0, Claim(text=text, fact_ids=[fact_id]))
                break
        return [claim for claim in claims if not validate_claims([claim], facts, results)]
    return []


def plain_recommendation_claims(state: AssistantState) -> list[Claim]:
    """Finish a literal color request only when both observations have evidence."""
    literal = literal_recommendation(state["raw_user_query"])
    confirmed = state["parsed_intent"]
    if (
        literal is None
        or literal.chords != confirmed.chords
        or literal.key != confirmed.key
        or set(literal.intent_axes) != set(confirmed.intent_axes)
        or any(
            direction * confirmed.intent_axes[axis] <= 0
            for axis, direction in literal.intent_axes.items()
        )
        or confirmed.section is not None
        or confirmed.genre is not None
    ):
        return []
    top = _visible_suggestion(state)
    if top is None or top.source_tool != "recommend_next":
        return []
    claims = _recommendation_claims(state, top)
    return claims if len(claims) == 2 else []


def comparison_claims(state: AssistantState) -> list[Claim]:
    """Describe both progressions from their own registered relationships."""
    results = state.get("tool_results", {})
    facts = state.get("fact_pool", {})
    claims: list[Claim] = []
    for index, name in enumerate(("first", "second")):
        analysis = results.get(f"compare_analysis:{index}")
        if not analysis:
            return []
        chords = analysis["chords"]
        relationships = sorted(
            analysis["relationships"],
            key=lambda fact: (
                fact["to_index"] != len(chords) - 1,
                fact["category"] != "cadence",
            ),
        )
        for fact in relationships:
            start = chords[fact["from_index"]]["raw_symbol"]
            end = chords[fact["to_index"]]["raw_symbol"]
            claim = _named_relationship(
                fact, f"In the {name} progression, the move from {start} to {end}"
            )
            if not validate_claims([claim], facts, results):
                claims.append(claim)
                break
        else:
            # The model still has the full context if one side lacks a safe claim.
            return []
    return claims


def plain_generation_claims(state: AssistantState, opening: Claim | None) -> list[Claim]:
    """Answer a literal four-chord request using two distinct tool relationships."""
    if opening is None or state["route"] != "generate":
        return []
    match = _PLAIN_GENERATION.fullmatch(state["raw_user_query"].strip())
    if match is None:
        return []
    results = state.get("tool_results", {})
    generated = results.get("generate_progression", {})
    if generated.get("key") != f"{match['tonic']} {match['mode'].lower()}":
        return []
    top = _visible_suggestion(state)
    if top is None or len(top.chords) != 4:
        return []
    facts = state.get("fact_pool", {})
    for path in generated.get("paths", []):
        if path["chords"] != top.chords:
            continue
        for fact in path["facts"]:
            if (
                fact["id"] in opening.theory_labels
                or not fact["fact_ids"]
                or not set(fact["fact_ids"]) <= set(top.fact_ids)
            ):
                continue
            start = top.chords[fact["from_index"]]
            end = top.chords[fact["to_index"]]
            claim = _named_relationship(fact, f"The move from {start} to {end}")
            if not validate_claims([claim], facts, results):
                return [opening, claim]
    return []
