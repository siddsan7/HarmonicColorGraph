"""Ground assistant claims in tool output and the relationship registry."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from app.ai.state import Claim, ExplanationDraft
from app.ai.text import CHORD_PATTERN, chord_mentions, figure_mentions
from app.theory.language import lint_objective_emotion
from app.theory.relationships_v2 import RULES

_REGISTRY = {rule.id for rule in RULES}
_REGISTRY_NAMES = {rule.name.lower() for rule in RULES}
_SONG = re.compile(
    r"\b(?:song(?!\s+(?:key|tonic|mode|analysis)\b)|track|artist|album|recording|spotify|beatles)\b|"
    r"\b(?:performed|recorded|released)\s+by\b|\b(?:in|from)\s+[\"“][^\"”]+[\"”]",
    re.IGNORECASE,
)
_TITLE = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,}\b")
_NAMED_SUBJECT = re.compile(
    r"\b(?P<name>(?!The\b|This\b|That\b|These\b|Those\b)[A-Z][a-z]{3,})\s+"
    r"(?:uses|contains|features)\b"
)
_EXPLICIT_TITLE = re.compile(
    r"\b(?i:song|track|recording|album)\s+(?:(?i:named|called)\s+)?"
    r"(?P<name>[A-Z][a-z]+)\b",
)
_ANALYTIC_SUBJECTS = {
    "analysis",
    "bass",
    "cadence",
    "candidate",
    "chord",
    "chords",
    "example",
    "figure",
    "harmony",
    "key",
    "melody",
    "mode",
    "note",
    "notes",
    "pattern",
    "progression",
    "progressions",
    "recommendation",
    "result",
    "sequence",
    "song",
    "tonic",
    "transition",
}
_THEORY_SUFFIX = (
    r"cadence|dominant|resolution|substitution|mediant|relation|motion|"
    r"progression|third|modulation|function"
)
_LABEL_ASSERTION = re.compile(
    rf"\b(?:is|called|named|known as)\s+(?:(?:a|an|the)\s+)?"
    rf"((?:[a-z][a-z-]*\s+){{1,2}}(?:{_THEORY_SUFFIX}))\b",
    re.IGNORECASE,
)
_SUSPICIOUS_LABEL = re.compile(
    rf"\b(?:galactic|cosmic|borrowed|imaginary|fictional|invented|fake)\s+"
    rf"(?:{_THEORY_SUFFIX})\b",
    re.IGNORECASE,
)
_CADENCE_LABEL = re.compile(r"\b([a-z][a-z-]*)\s+cadence\b", re.IGNORECASE)
_DESCRIPTION = {"minor", "major", "smooth", "strong", "weak", "gentle", "clear", "final", "tonic"}
_RELATIONSHIP = re.compile(r"\brelationship:([a-z][a-z0-9_]*)\b", re.IGNORECASE)


def _symbols(tool_results: Mapping[str, Any]) -> tuple[set[str], set[str]]:
    chords: set[str] = set()
    figures: set[str] = set()

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"symbol", "raw_symbol", "chord"} and isinstance(item, str):
                    chords.add(item)
                elif key == "chords" and isinstance(item, list):
                    chords.update(symbol for symbol in item if isinstance(symbol, str))
                elif key in {"figure", "display_figure"} and isinstance(item, str):
                    figures.add(item)
                elif key == "core" and isinstance(item, str) and ":" in item:
                    figures.add(item.split(":", 1)[1])
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(dict(tool_results))
    return chords, figures


# Text between two chord names that makes them one stated move: "F to C",
# "G → Am", "C – G", "C G". "X and Y" counts only when followed by a
# shared-tone verb ("G and D7 keep..."), so lists and shared notes do not.
_MOVE_GAP = re.compile(
    r"\s*(?:(?:moves?|moving|goes|going|resolves?|resolving|leads?|leading)\s+)?"
    r"(?:to|into|→|->)\s*|\s*[-–—]\s*|\s+|\s+and\s+",
    re.IGNORECASE,
)
_AND_MOVE_TAIL = re.compile(
    r"\s+(?:chords?\s+)?(?:share|shares|keep|keeps|retain|retains|have|has)\b",
    re.IGNORECASE,
)
_NOTE = re.compile(r"[A-G](?:#|b)?")


def _span_names(chord: Any) -> set[str]:
    """Names a claim may use for one chord: its symbol, root or bass note."""
    if isinstance(chord, str):
        note = _NOTE.match(chord)
        return {chord, *([note.group(0)] if note else [])}
    if isinstance(chord, dict):
        return {
            chord[key] for key in ("raw_symbol", "root", "bass") if isinstance(chord.get(key), str)
        }
    return set()


def _relationship_spans(tool_results: Mapping[str, Any]) -> dict[str, list[list[set[str]]]]:
    """Map each relationship fact ID to the chord sequences its indices cover.

    A fact can appear in several results (compare variants, generated paths),
    so each occurrence is kept; a claim needs to match only one of them. Known
    limit: when two variants share a fact ID, a move from either one passes.
    """
    spans: dict[str, list[list[set[str]]]] = {}

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            chords = value.get("chords")
            if isinstance(chords, list):
                for key in ("facts", "relationships"):
                    for fact in value.get(key) or []:
                        start = fact.get("from_index") if isinstance(fact, dict) else None
                        end = fact.get("to_index") if isinstance(fact, dict) else None
                        if not (isinstance(start, int) and isinstance(end, int)):
                            continue
                        if not 0 <= start < end < len(chords):
                            continue
                        sequence = [_span_names(chord) for chord in chords[start : end + 1]]
                        for fact_id in fact.get("fact_ids", []):
                            spans.setdefault(fact_id, []).append(sequence)
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(dict(tool_results))
    return spans


def _stated_moves(text: str) -> list[tuple[str, str, bool]]:
    """Adjacent chord pairs the text presents as a move; True marks "X and Y"."""
    found = list(CHORD_PATTERN.finditer(text))
    # Like chord_mentions, read a bare "A" as a chord only before a chord word
    # or another chord; otherwise it is the article ("G to A smoother close").
    matches = [
        match
        for index, match in enumerate(found)
        if match.group(0) != "A"
        or re.match(r"\s+(?:chord|major|minor|triad|note)\b", text[match.end() :], re.I)
        or any(other.start() - match.end() <= 3 for other in found[index + 1 : index + 2])
    ]
    moves = []
    for first, second in zip(matches, matches[1:], strict=False):
        gap = text[first.end() : second.start()]
        if not _MOVE_GAP.fullmatch(gap):
            continue
        unordered = bool(re.fullmatch(r"\s+and\s+", gap, re.IGNORECASE))
        if unordered and not _AND_MOVE_TAIL.match(text, second.end()):
            continue
        moves.append((first.group(0), second.group(0), unordered))
    return moves


def _misattributed_relationship(claim: Claim, spans: Mapping[str, Any]) -> bool:
    """True when a claim names chord moves but none is a move its relationship facts cover."""
    sequences = [
        sequence
        for fact_id in claim.fact_ids
        if fact_id.startswith("relationship:")
        for sequence in spans.get(fact_id, [])
    ]
    moves = _stated_moves(claim.text)
    if not sequences or not moves:
        return False
    for first, second, unordered in moves:
        for sequence in sequences:
            for left, right in zip(sequence, sequence[1:], strict=False):
                if (first in left and second in right) or (
                    unordered and second in left and first in right
                ):
                    return False
    return True


def _unsupported_theory_phrase(text: str) -> bool:
    if _SUSPICIOUS_LABEL.search(text):
        return True
    for match in _CADENCE_LABEL.finditer(text):
        descriptor = match.group(1).lower()
        if descriptor not in {"a", "an", "the", "this", "that", "each"} and (
            match.group(0).lower() not in _REGISTRY_NAMES and descriptor not in _DESCRIPTION
        ):
            return True
    for match in _LABEL_ASSERTION.finditer(text):
        phrase = match.group(1).lower()
        descriptors = phrase.split()[:-1]
        if phrase not in _REGISTRY_NAMES and not (
            len(descriptors) == 1 and descriptors[0] in _DESCRIPTION
        ):
            return True
    return False


def _example_identities(
    cited: set[str], fact_pool: Mapping[str, Any], tool_results: Mapping[str, Any]
) -> set[str]:
    identities = {
        metadata.get("subject", "").lower()
        for fact_id in cited
        if fact_id.startswith("example:")
        for metadata in [fact_pool.get(fact_id, {})]
        if isinstance(metadata, dict) and isinstance(metadata.get("subject"), str)
    }

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            if isinstance(value.get("fact_id"), str) and value["fact_id"] in cited:
                for key in ("song_id", "spotify_id"):
                    if isinstance(value.get(key), str):
                        identities.add(value[key].lower())
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(dict(tool_results))
    return identities


def validate_claims(
    claims: list[Claim],
    fact_pool: Mapping[str, Any],
    tool_results: Mapping[str, Any],
) -> list[str]:
    """Return stable rule codes for any unsupported claim, without leaking prose."""
    allowed_chords, allowed_figures = _symbols(tool_results)
    relationship_spans = _relationship_spans(tool_results)
    violations: list[str] = []
    for index, claim in enumerate(claims):
        prefix = f"claim:{index}:"
        cited = set(claim.fact_ids)
        if not cited or not cited <= set(fact_pool):
            violations.append(prefix + "fact_coverage")
        if chord_mentions(claim.text) - allowed_chords:
            violations.append(prefix + "chord_provenance")
        if figure_mentions(claim.text) - allowed_figures:
            violations.append(prefix + "figure_provenance")
        if _misattributed_relationship(claim, relationship_spans):
            violations.append(prefix + "relationship_span")
        if lint_objective_emotion(claim.text):
            violations.append(prefix + "objective_emotion")
        title_matches = [
            match
            for match in _TITLE.finditer(claim.text)
            if match.group(0).lower().removeprefix("the ").removeprefix("a ") not in _REGISTRY_NAMES
        ]
        named_titles = [match.group(0).lower() for match in title_matches]
        named_titles.extend(
            match.group("name").lower()
            for match in _NAMED_SUBJECT.finditer(claim.text)
            if match.group("name").lower() not in _ANALYTIC_SUBJECTS
            and not any(
                title.start() <= match.start("name") < title.end() for title in title_matches
            )
        )
        named_titles.extend(
            match.group("name").lower()
            for match in _EXPLICIT_TITLE.finditer(claim.text)
            if not any(title.start() == match.start("name") for title in title_matches)
        )
        if (_SONG.search(claim.text) or named_titles) and not any(
            fact_id.startswith("example:") and fact_id in fact_pool for fact_id in cited
        ):
            violations.append(prefix + "song_provenance")
        if named_titles and set(named_titles) - _example_identities(cited, fact_pool, tool_results):
            violations.append(prefix + "song_provenance")
        if any(label not in _REGISTRY for label in claim.theory_labels):
            violations.append(prefix + "theory_registry")
        if any(match.group(1) not in _REGISTRY for match in _RELATIONSHIP.finditer(claim.text)):
            violations.append(prefix + "theory_registry")
        if _unsupported_theory_phrase(claim.text):
            violations.append(prefix + "theory_registry")
        if any(
            fact_id.startswith("relationship:") and fact_id.split(":", 2)[1] not in _REGISTRY
            for fact_id in cited
        ):
            violations.append(prefix + "theory_registry")
    return list(dict.fromkeys(violations))


class ClaimValidationError(ValueError):
    """Stable, prose-free diagnostics safe for model repair and telemetry."""

    def __init__(self, codes: list[str]) -> None:
        self.codes = tuple(codes)
        super().__init__(",".join(codes))


def validate_draft(
    draft: ExplanationDraft,
    fact_pool: Mapping[str, Any],
    tool_results: Mapping[str, Any],
) -> None:
    """Reject a draft before any model-written text reaches the response."""
    violations = validate_claims(draft.claims, fact_pool, tool_results)
    if violations:
        raise ClaimValidationError(violations)
