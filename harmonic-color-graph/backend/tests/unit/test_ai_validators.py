"""F72 grounding rules: passing and rejecting examples for every rule."""

import pytest

from app.ai.state import Claim, ExplanationDraft
from app.ai.validators import _unsupported_theory_phrase, validate_claims, validate_draft
from app.theory.relationships_v2 import RULES

FACTS = {
    "relationship:deceptive:1:2": {"tool": "analyze_progression"},
    "example:abc": {"tool": "get_examples", "source": "corpus"},
}
TOOLS = {
    "analyze_progression": {
        "chords": [
            {"symbol": "C", "raw_symbol": "C"},
            {"symbol": "G", "raw_symbol": "G"},
            {"symbol": "G7", "raw_symbol": "G7"},
        ],
        "tokens": [
            {"figure": "I", "display_figure": "I", "core": "maj:I"},
            {"figure": "V7", "display_figure": "V7", "core": "maj:V"},
        ],
    }
}


@pytest.mark.parametrize(
    ("text", "facts", "labels", "expected"),
    [
        ("C moves toward G7.", ["relationship:deceptive:1:2"], [], []),
        ("A minor third separates the roots.", ["relationship:deceptive:1:2"], [], []),
        ("A minor plagal cadence follows.", ["relationship:deceptive:1:2"], [], []),
        ("A major tonic closes the phrase.", ["relationship:deceptive:1:2"], [], []),
        ("A minor chord follows C.", ["relationship:deceptive:1:2"], [], ["chord_provenance"]),
        ("F#7 moves toward G7.", ["relationship:deceptive:1:2"], [], ["chord_provenance"]),
        ("Add H before C.", ["relationship:deceptive:1:2"], [], ["chord_provenance"]),
        ("The Q chord comes next.", ["relationship:deceptive:1:2"], [], ["chord_provenance"]),
        ("V7 moves toward I.", ["relationship:deceptive:1:2"], [], []),
        ("Imaj9 moves toward V7.", ["relationship:deceptive:1:2"], [], ["figure_provenance"]),
        (
            "Use V99 instead of I.",
            ["relationship:deceptive:1:2"],
            [],
            ["figure_provenance"],
        ),
        ("I think V7 works.", ["relationship:deceptive:1:2"], [], []),
        ("bVII moves toward I.", ["relationship:deceptive:1:2"], [], ["figure_provenance"]),
        ("The change is supported.", ["relationship:deceptive:1:2"], [], []),
        ("The change is supported.", ["invented"], [], ["fact_coverage"]),
        ("The change feels sad.", ["relationship:deceptive:1:2"], [], ["objective_emotion"]),
        ("It makes everyone feel sad.", ["relationship:deceptive:1:2"], [], ["objective_emotion"]),
        (
            "C objectively evokes sadness.",
            ["relationship:deceptive:1:2"],
            [],
            ["objective_emotion"],
        ),
        (
            "C, without doubt, makes every listener sad.",
            ["relationship:deceptive:1:2"],
            [],
            ["objective_emotion"],
        ),
        ("The change may feel sad.", ["relationship:deceptive:1:2"], [], []),
        (
            "C may feel sad, but G is objectively sad.",
            ["relationship:deceptive:1:2"],
            [],
            ["objective_emotion"],
        ),
        (
            "C may feel sad while G is objectively sad.",
            ["relationship:deceptive:1:2"],
            [],
            ["objective_emotion"],
        ),
        (
            "It may feel tense. The change is sad.",
            ["relationship:deceptive:1:2"],
            [],
            ["objective_emotion"],
        ),
        ("This song uses C.", ["relationship:deceptive:1:2"], [], ["song_provenance"]),
        ("This song uses C.", ["example:abc"], [], []),
        ("The song key is C major.", ["relationship:deceptive:1:2"], [], []),
        ("The Authentic Cadence follows C.", ["relationship:deceptive:1:2"], [], []),
        ("Let It Be uses C.", ["relationship:deceptive:1:2"], [], ["song_provenance"]),
        ("Let It Be uses C.", ["example:abc"], [], ["song_provenance"]),
        ("Yesterday uses C.", ["relationship:deceptive:1:2"], [], ["song_provenance"]),
        ("The song Yesterday is in C.", ["relationship:deceptive:1:2"], [], ["song_provenance"]),
        ("The song Yesterday is in C.", ["example:abc"], [], ["song_provenance"]),
        ("Progression is in C.", ["relationship:deceptive:1:2"], [], []),
        ("Harmony is in C.", ["relationship:deceptive:1:2"], [], []),
        ("Analysis is in C.", ["relationship:deceptive:1:2"], [], []),
        ("Piece is in C.", ["relationship:deceptive:1:2"], [], []),
        ("Section is in C.", ["relationship:deceptive:1:2"], [], []),
        ("Verse is in C.", ["relationship:deceptive:1:2"], [], []),
        ("A deceptive cadence occurs.", ["relationship:deceptive:1:2"], ["deceptive"], []),
        ("A galactic cadence occurs.", ["relationship:deceptive:1:2"], [], ["theory_registry"]),
        ("A stellar cadence occurs.", ["relationship:deceptive:1:2"], [], ["theory_registry"]),
        ("This is a galactic resolution.", ["relationship:deceptive:1:2"], [], ["theory_registry"]),
        ("This is galactic resolution.", ["relationship:deceptive:1:2"], [], ["theory_registry"]),
        ("This is a minor third.", ["relationship:deceptive:1:2"], [], []),
        ("The chords form a smooth progression.", ["relationship:deceptive:1:2"], [], []),
        (
            "The transition is a borrowed dominant.",
            ["relationship:deceptive:1:2"],
            [],
            ["theory_registry"],
        ),
        ("This is a cosmic modulation.", ["relationship:deceptive:1:2"], [], ["theory_registry"]),
        (
            "The transition is supported.",
            ["relationship:deceptive:1:2"],
            ["galactic"],
            ["theory_registry"],
        ),
        (
            "The transition is supported.",
            ["relationship:galactic:1:2"],
            [],
            ["fact_coverage", "theory_registry"],
        ),
    ],
)
def test_each_grounding_rule(text, facts, labels, expected):
    claim = Claim(text=text, fact_ids=facts, theory_labels=labels)
    assert [
        issue.rsplit(":", 1)[-1] for issue in validate_claims([claim], FACTS, TOOLS)
    ] == expected


def test_draft_rejects_one_invalid_claim_among_valid_ones():
    draft = ExplanationDraft(
        claims=[
            Claim(text="C moves toward G7.", fact_ids=["relationship:deceptive:1:2"]),
            Claim(text="Add F#7.", fact_ids=["relationship:deceptive:1:2"]),
        ]
    )
    with pytest.raises(ValueError, match="chord_provenance"):
        validate_draft(draft, FACTS, TOOLS)


def test_tool_symbols_cannot_be_smuggled_through_fact_pool():
    claim = Claim(text="F#7 resolves.", fact_ids=["relationship:deceptive:1:2"])
    facts = {**FACTS, "F#7": {"subject": "F#7"}}
    assert "claim:0:chord_provenance" in validate_claims([claim], facts, TOOLS)


def test_unknown_chord_root_is_rejected():
    claim = Claim(text="Add H7 before C.", fact_ids=["relationship:deceptive:1:2"])
    assert "claim:0:chord_provenance" in validate_claims([claim], FACTS, TOOLS)


def test_registered_relationship_templates_are_not_rejected_as_invented_labels():
    for rule in RULES:
        assert not _unsupported_theory_phrase(rule.fact_template), rule.id
        assert not _unsupported_theory_phrase(rule.technical_template), rule.id
    assert not _unsupported_theory_phrase("The prior dominant resolves.")


def test_named_song_must_match_the_cited_example_row():
    claim = Claim(text="Let It Be uses C.", fact_ids=["example:abc"])
    unrelated = {"example:abc": {"tool": "get_examples", "subject": "unrelated-song-123"}}
    assert "claim:0:song_provenance" in validate_claims([claim], unrelated, TOOLS)
    matching = {"example:abc": {"tool": "get_examples", "subject": "Let It Be"}}
    assert validate_claims([claim], matching, TOOLS) == []
    explicit = Claim(text="The song Let It Be uses C.", fact_ids=["example:abc"])
    assert validate_claims([explicit], matching, TOOLS) == []
    assert "claim:0:song_provenance" in validate_claims([explicit], unrelated, TOOLS)


def _generated(chords, *facts):
    return {
        "generate_progression": {
            "paths": [
                {
                    "chords": chords,
                    "facts": [
                        {
                            "id": rule,
                            "from_index": start,
                            "to_index": end,
                            "fact_ids": [f"relationship:{rule}:{start}:{end}"],
                        }
                        for rule, start, end in facts
                    ],
                }
            ]
        }
    }


def _analysis(chords, *facts):
    return {
        "analyze_progression": {
            "chords": [
                {"raw_symbol": symbol, "root": symbol.rstrip("m7"), "bass": None}
                for symbol in chords
            ],
            "relationships": [
                {
                    "id": rule,
                    "from_index": start,
                    "to_index": end,
                    "fact_ids": [f"relationship:{rule}:{start}:{end}"],
                }
                for rule, start, end in facts
            ],
        }
    }


def _span_codes(text, fact_id, tool_results):
    pool = {fact_id: {"tool": next(iter(tool_results))}}
    return [
        code
        for code in validate_claims([Claim(text=text, fact_ids=[fact_id])], pool, tool_results)
        if code.endswith("relationship_span")
    ]


# Claims from the 2026-11-28 live comparison that cite a real relationship fact
# while describing a different chord move than the fact covers.
@pytest.mark.parametrize(
    ("text", "fact_id", "tool_results"),
    [
        (
            "The IV→I bass motion (F to C) involves stepwise bass movement.",
            "relationship:stepwise_bass:1:2",
            _analysis(["C", "G", "F"], ("stepwise_bass", 1, 2)),
        ),
        (
            "The G and D chords share common tones, giving smooth voice leading.",
            "relationship:common_tone:1:2",
            _generated(["G", "D7", "D", "G"], ("common_tone", 1, 2)),
        ),
        (
            "G and D7 keep at least two common tones between the first two chords.",
            "relationship:common_tone:1:2",
            _generated(["G", "D7", "D", "G"], ("common_tone", 1, 2)),
        ),
        (
            "The step from F to C7 keeps at least two common tones.",
            "relationship:common_tone:1:2",
            _generated(["F", "C7", "C", "F"], ("common_tone", 1, 2)),
        ),
    ],
)
def test_relationship_claim_must_describe_the_cited_chord_move(text, fact_id, tool_results):
    assert _span_codes(text, fact_id, tool_results) == ["claim:0:relationship_span"]


# Supported claims from the same run that name other chords or notes.
@pytest.mark.parametrize(
    ("text", "fact_id", "tool_results"),
    [
        (
            "The bass moves by step from G to A between the V and vi chords.",
            "relationship:stepwise_bass:1:2",
            _analysis(["C", "G", "Am"], ("stepwise_bass", 1, 2)),
        ),
        (
            "The tool ranks Cm, Bb and A as next-chord options after G.",
            "relationship:half:1:2",
            _analysis(["C", "F", "G"], ("half", 1, 2)),
        ),
        (
            "Am to F keeps two common tones; the chords share A and C.",
            "relationship:common_tone:2:3",
            _analysis(["C", "G", "Am", "F"], ("common_tone", 2, 3)),
        ),
        (
            "A short Bb major progression: Bb, F, F7, Bb. The F and F7 dominant harmony closes.",
            "relationship:authentic:2:3",
            _generated(["Bb", "F", "F7", "Bb"], ("authentic", 2, 3)),
        ),
        (
            "The generated progression is F – C7 – C – F, opening and closing on the tonic.",
            "relationship:common_tone:1:2",
            _generated(["F", "C7", "C", "F"], ("common_tone", 1, 2)),
        ),
        (
            "In C major, the G to Am move is a deceptive cadence.",
            "relationship:deceptive:1:2",
            _analysis(["C", "G", "Am"], ("deceptive", 1, 2)),
        ),
        (
            "Here G to A smoother close is not a stated chord move.",
            "relationship:authentic:1:2",
            _analysis(["C", "G", "C"], ("authentic", 1, 2)),
        ),
        (
            "The relationship is not in this tool result, so it cannot be checked: F to C.",
            "relationship:authentic:5:6",
            _analysis(["C", "G", "Am"], ("deceptive", 1, 2)),
        ),
    ],
)
def test_relationship_span_check_allows_supported_claims(text, fact_id, tool_results):
    assert _span_codes(text, fact_id, tool_results) == []
