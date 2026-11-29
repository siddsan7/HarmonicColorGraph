"""Write a cited opening sentence from the top visible suggestion."""

from __future__ import annotations

from app.ai.state import AssistantState, Claim
from app.ai.validators import validate_claims

# Each phrase describes the measured change relative to the previous arrival.
_COLOR_DIRECTIONS = {
    "darker_brighter": ("brightness", "darker", "brighter"),
    "tense_relaxed": ("tension", "higher measured tension", "lower measured tension"),
    "simple_complex": ("complexity", "simpler", "more complex"),
    "resolved_open": ("resolution", "more settled", "more open"),
    "smooth": ("smoothness", "less smooth", "smoother"),
}


def suggestion_claim(state: AssistantState) -> Claim | None:
    if state["route"] not in {"recommend", "generate"}:
        return None
    top = next(
        (item for item in state.get("validated_candidates", []) if 1 <= len(item.fact_ids) <= 64),
        None,
    )
    if top is None:
        return None
    results = state.get("tool_results", {})
    facts = state.get("fact_pool", {})
    if top.source_tool == "recommend_next":
        for row in results.get("recommend_next", {}).get("data", {}).get("recommendations", []):
            if row["chord"] != top.chords[-1] or row["fact_ids"] != top.fact_ids:
                continue
            chord = row["chord"]
            count = row["evidence"]["count"]
            text = (
                f"{chord} has corpus support as a next chord, with {count} observed "
                f"continuation{'s' if count != 1 else ''} in the strongest matching history."
                if count
                else f"The corpus records a move from {top.chords[-2]} to {chord}."
            )
            axes = state["parsed_intent"].intent_axes if len(top.chords) >= 3 else {}
            for axis in sorted(axes, key=lambda name: -abs(axes[name])):
                if axis not in _COLOR_DIRECTIONS or not axes[axis]:
                    continue
                feature, negative, positive = _COLOR_DIRECTIONS[axis]
                delta = row["color"].get(feature, 0)
                if axis in {"tense_relaxed", "resolved_open"}:
                    delta = -delta
                if axes[axis] * delta > 0.01:
                    direction = positive if delta > 0 else negative
                    if axis == "tense_relaxed":
                        text = f"The move to {chord} has {direction} than the previous change."
                        break
                    text = (
                        f"The color analysis rates the move to {chord} as {direction} "
                        "than the previous chord change."
                    )
                    break
            claim = Claim(text=text, fact_ids=top.fact_ids)
            if not validate_claims([claim], facts, results):
                return claim
    elif top.source_tool == "generate_progression":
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
            label = fact["name"]
            article = "an" if label[0].lower() in "aeiou" else "a"
            claim = Claim(
                text=(
                    f"In the {name} progression, the move from {start} to {end} "
                    f"shows {article} {label}. {fact['short_explanation']}"
                ),
                fact_ids=fact["fact_ids"],
                theory_labels=[fact["id"]],
            )
            if not validate_claims([claim], facts, results):
                claims.append(claim)
                break
        else:
            # The model still has the full context if one side lacks a safe claim.
            return []
    return claims
