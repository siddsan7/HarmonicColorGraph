"""Parse direct recommendations and recover explicit axes after model failure.

Direct parsing requires the whole request to match a supported form. Recovery
finds explicit directions in prose and skips negated or alternative clauses.
Strengths are product defaults.
"""

from __future__ import annotations

import re

from app.ai.state import ParsedIntent
from app.ai.text import extract_chords

_DIRECTIONS = {
    "darker_brighter": ((r"dark(?:er)?", -1), (r"bright(?:er)?", 1)),
    "tense_relaxed": ((r"tense|tenser|tension", -1), (r"relaxed|relaxation", 1)),
    "common_surprising": ((r"common|familiar", -1), (r"surprising|surprise", 1)),
    "simple_complex": ((r"simple|simpler", -1), (r"complex|complexity", 1)),
    "resolved_open": ((r"resolved|resolution", -1), (r"open", 1)),
    "smooth": ((r"smooth|smoother", 1),),
    "dreamy": ((r"dreamy|dreamier|dreamlike", 1),),
}
_DIRECT_DIRECTIONS = {
    pattern: (axis, float(sign))
    for axis, directions in _DIRECTIONS.items()
    for pattern, sign in directions
}
_DIRECTION = rf"(?P<direction>{'|'.join(_DIRECT_DIRECTIONS)})"
_PROGRESSION = r"(?P<progression>[^.!?\r\n]+?) (?i:in) (?P<tonic>[A-G][#b]?) (?i:major)"
_DIRECT_RECOMMENDATIONS = tuple(
    re.compile(pattern + r"[.!?]?", re.ASCII)
    for pattern in (
        rf"(?i:(?:recommend|suggest) a (?:more )?{_DIRECTION} next chord (?:after|for)) "
        rf"{_PROGRESSION}",
        rf"(?i:what comes next after) {_PROGRESSION} (?i:if I want more {_DIRECTION})",
        rf"(?i:what next chord after) {_PROGRESSION} (?i:would feel more {_DIRECTION})",
    )
)
_CLAUSES = re.compile(r"[.!?;,\n]|\b(?:but|however)\b")
_UNCERTAIN = re.compile(
    r"\b(?:not|no|never|neither|nor|without|avoid|or|unless|whether)\b|\b\w+n['’]t\b"
)
_GENERATE_VERB = r"\b(?:generate|create|make|write|compose)\s+(?:me\s+)?(?:a\s+|the\s+)?"
# "less X" or a reducing verb directly before X ("release the tension")
# asks for the opposite pole of X.
_OPPOSITE_PREFIX = re.compile(
    r"\b(?:less|(?:reduc|releas|eas|resolv|lessen|lower|reliev|soften|decreas|diminish)"
    r"(?:e|es|ed|ing)?)\s+(?:(?:the|some|that|this|all|any)\s+)?$"
)


def explicit_next_chord_command(query: str) -> bool:
    """Recover a direct next-chord object, without resolving mixed requests.

    Generation verbs can request one recommendation. Quoted examples, negation,
    alternatives and explicit requests for a whole progression retain the old
    route. This recovery never changes a valid model-selected route.
    """
    lower = query.lower()
    if _UNCERTAIN.search(lower):
        return False
    unquoted = re.sub(r"'[^'\n]*'|\"[^\"\n]*\"|“[^”\n]*”", "", lower)
    if re.search(_GENERATE_VERB + r"(?:\w+\s+){0,3}(?:progression|sequence|song)\b", unquoted):
        return False
    return bool(re.search(_GENERATE_VERB + r"next\s+chord\b", unquoted))


def explicit_axes(query: str) -> dict[str, float]:
    values: dict[str, list[float]] = {}
    for clause in _CLAUSES.split(query.lower()):
        # Scope abstention to a clause. In particular, 'not dark' does not
        # entail 'bright', and 'dark or bright' is not a combined objective.
        if _UNCERTAIN.search(clause):
            continue
        if re.search(r"\bif\b(?!\s+i\s+(?:want|prefer|request)\b)", clause):
            continue
        for axis, directions in _DIRECTIONS.items():
            for pattern, sign in directions:
                for match in re.finditer(rf"\b(?:{pattern})\b", clause):
                    prefix = clause[: match.start()]
                    direction = -sign if _OPPOSITE_PREFIX.search(prefix) else sign
                    strength = 0.7
                    if re.search(
                        r"\b(?:slightly|a little(?: bit)?|a bit)\s+(?:(?:more|less)\s+)?$", prefix
                    ):
                        strength = 0.3
                    elif re.search(r"\b(?:much|very|far)\s+(?:(?:more|less)\s+)?$", prefix):
                        strength = 1.0
                    values.setdefault(axis, []).append(direction * strength)
    return {
        axis: max(choices, key=abs)
        for axis, choices in values.items()
        if all(value > 0 for value in choices) or all(value < 0 for value in choices)
    }


def literal_recommendation(query: str) -> ParsedIntent | None:
    """Recognize a complete major-key request and its color direction."""
    query = query.strip()
    match = next(
        (match for rule in _DIRECT_RECOMMENDATIONS if (match := rule.fullmatch(query))), None
    )
    if match is None:
        return None
    # Match the entire literal sequence. Extra text, unsupported symbols and
    # truncated lists require model interpretation.
    progression = match["progression"]
    chords = extract_chords(progression)
    if chords != progression.split() or not 2 <= len(chords) <= 16:
        return None
    descriptor = match["direction"].lower()
    axis, strength = next(
        value for pattern, value in _DIRECT_DIRECTIONS.items() if re.fullmatch(pattern, descriptor)
    )
    return ParsedIntent(
        task_type="recommend",
        chords=chords,
        key=f"{match['tonic']} major",
        intent_axes={axis: strength},
    )


def direct_recommendation(query: str) -> ParsedIntent | None:
    intent = literal_recommendation(query)
    # The model assigns different strengths to these directions.
    if intent and (
        intent.intent_axes.get("darker_brighter") == 1
        or intent.intent_axes.get("common_surprising") == 1
    ):
        return None
    return intent


_DIRECT_COMPARE = re.compile(
    r"(?i:compare) (?P<first>[^.!?\r\n]+?) (?i:vs\.?|versus) "
    r"(?P<second>[^.!?\r\n]+?) (?i:in) (?P<tonic>[A-G][#b]?) "
    r"(?P<mode>(?i:major|minor))[.!?]?",
    re.ASCII,
)


def direct_comparison(query: str) -> ParsedIntent | None:
    """Recognize a plain comparison with two literal sequences and an explicit key."""
    match = _DIRECT_COMPARE.fullmatch(query.strip())
    if match is None:
        return None
    variants = [extract_chords(match[name]) for name in ("first", "second")]
    if any(
        chords != match[name].split() or not 2 <= len(chords) <= 16
        for name, chords in zip(("first", "second"), variants, strict=True)
    ):
        return None
    return ParsedIntent(
        task_type="compare",
        key=f"{match['tonic']} {match['mode'].lower()}",
        variants=variants,
    )
