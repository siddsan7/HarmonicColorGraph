"""Explanation hint bounds and unchanged fail-closed repair behavior."""

import json

import pytest

from app.ai.explanation_constraints import MAX_HINT_BYTES, explanation_hints, repair_advice
from app.ai.workflow import AssistantWorkflow

FACTS = {"relationship:deceptive:1:2": {}, "example:1": {"subject": "Verified Song"}}
TOOLS = {"chords": ["C", "G", "Am"], "figure": "V"}
VALID = {
    "claims": [{"text": "The transition is supported.", "fact_ids": ["relationship:deceptive:1:2"]}]
}


def state():
    return {
        "raw_user_query": "Explain this progression",
        "route": "explain",
        "fact_pool": FACTS,
        "tool_results": TOOLS,
    }


def test_hints_come_from_validation_symbols_and_evidenced_registry():
    hint = explanation_hints({**FACTS, "relationship:invented:1:2": {}}, TOOLS)
    payload = json.loads(hint.split(": ", 1)[1].split(" Symbol availability", 1)[0])
    assert payload == {
        "chord_symbols": ["Am", "C", "G"],
        "figure_symbols": ["V"],
        "evidenced_theory_ids": ["deceptive"],
    }
    assert len(hint.encode()) <= MAX_HINT_BYTES
    assert "invented" not in hint


def test_oversized_hint_is_omitted_without_truncating_allowed_symbols():
    assert explanation_hints(FACTS, {"chords": ["x" * MAX_HINT_BYTES]}) == ""


def test_hint_does_not_turn_fitting_prompt_into_fallback(monkeypatch):
    import app.ai.workflow as module

    prompts = []

    def model(prompt):
        prompts.append(prompt)
        return VALID

    workflow = AssistantWorkflow(None, explanation_model=model)
    assert not workflow._explain(state())["fallback"]
    full = prompts.pop()
    base = full.split("Treat user_query", 1)[1]
    base_bytes = len(("Treat user_query" + base).encode())
    monkeypatch.setattr(module, "MAIN_MAX_PROMPT_BYTES", base_bytes)
    assert not workflow._explain(state())["fallback"]
    assert len(prompts[0].encode()) == base_bytes
    assert "Validation hints" not in prompts[0]


@pytest.mark.parametrize(
    ("text", "ids", "labels", "rule", "advice"),
    [
        ("The transition is supported.", ["invented"], [], "fact_coverage", "exact IDs"),
        ("Add F#7.", ["relationship:deceptive:1:2"], [], "chord_provenance", "Omit chord symbols"),
        ("Use vi.", ["relationship:deceptive:1:2"], [], "figure_provenance", "Omit figure names"),
        (
            "This chord is objectively sad.",
            ["relationship:deceptive:1:2"],
            [],
            "objective_emotion",
            "measured features",
        ),
        (
            "This song is useful.",
            ["relationship:deceptive:1:2"],
            [],
            "song_provenance",
            "Omit song",
        ),
        (
            "A galactic cadence occurs.",
            ["relationship:deceptive:1:2"],
            ["invented"],
            "theory_registry",
            "omit theory",
        ),
    ],
)
def test_targeted_repair_keeps_validator_and_two_call_cap(text, ids, labels, rule, advice):
    prompts = []
    invalid = {"claims": [{"text": text, "fact_ids": ids, "theory_labels": labels}]}

    def model(prompt):
        prompts.append(prompt)
        return invalid if len(prompts) == 1 else VALID

    result = AssistantWorkflow(None, explanation_model=model)._explain(state())
    assert not result["fallback"]
    assert len(prompts) == 2
    assert rule in prompts[1]
    assert advice in prompts[1]
    assert text not in prompts[1]

    failed = AssistantWorkflow(None, explanation_model=lambda _: invalid)._explain(state())
    assert failed["fallback"]
    assert any(rule in error for error in failed["errors"])


def test_unknown_repair_codes_cannot_insert_rejected_prose():
    assert "secret" not in repair_advice(("secret",))
    assert "claims array" in repair_advice(("secret",))


def test_hints_leave_repair_headroom(monkeypatch):
    import app.ai.workflow as module
    from app.ai.explanation_constraints import REPAIR_HEADROOM_BYTES

    prompts = []

    def model(prompt):
        prompts.append(prompt)
        return VALID

    workflow = AssistantWorkflow(None, explanation_model=model)
    workflow._explain(state())
    hinted_bytes = len(prompts.pop().encode())
    monkeypatch.setattr(module, "MAIN_MAX_PROMPT_BYTES", hinted_bytes + REPAIR_HEADROOM_BYTES - 1)
    assert not workflow._explain(state())["fallback"]
    assert "Validation hints" not in prompts.pop()
    monkeypatch.setattr(module, "MAIN_MAX_PROMPT_BYTES", hinted_bytes + REPAIR_HEADROOM_BYTES)
    assert not workflow._explain(state())["fallback"]
    assert "Validation hints" in prompts.pop()


def test_relationship_span_code_has_specific_repair_advice():
    advice = repair_advice(("claim:1:relationship_span",))
    assert "chord indices" in advice and "claims array" not in advice


def test_hints_list_citable_facts_and_song_identities_within_extra_budget():
    from app.ai.explanation_constraints import MAX_EXTRA_HINT_BYTES

    hint = explanation_hints({**FACTS, "relationship:invented:1:2": {}}, TOOLS)
    assert "Citable fact_ids (copy exactly): " in hint
    assert "relationship:deceptive" in hint.split("Citable fact_ids", 1)[1]
    assert "Verified song identities" in hint
    assert len(hint.encode()) <= MAX_HINT_BYTES + MAX_EXTRA_HINT_BYTES
    no_songs = {key: value for key, value in FACTS.items() if not key.startswith("example:")}
    assert "do not name songs" in explanation_hints(no_songs, TOOLS)
    # A huge fact pool drops only the optional list, never the symbol hint.
    many = {**FACTS, **{f"transition:{index}": {} for index in range(2000)}}
    big = explanation_hints(many, TOOLS)
    assert big.startswith("Validation hints") and "Citable fact_ids" not in big


@pytest.mark.parametrize(
    ("query", "fact_id", "label", "name", "bad_text", "good_text", "rule", "instruction"),
    [
        (
            "Make a four-chord sequence in E minor.",
            "relationship:stepwise_bass:0:1",
            "stepwise_bass",
            "stepwise bass motion",
            "The first option in E minor has stepwise bass motion.",
            "The bass moves by step between the first two chords of the first option.",
            "chord_provenance",
            "Omit chord symbols, note names and key names",
        ),
        (
            "Why does Dm G C in C major resolve?",
            "relationship:authentic:1:2",
            "authentic",
            "authentic cadence",
            "The last move is a perfect authentic cadence.",
            "The last move is an authentic cadence.",
            "theory_registry",
            "Copy the exact registered relationship name and ID",
        ),
    ],
)
def test_seeded_workflow_repairs_chord_and_theory_wording(
    query, fact_id, label, name, bad_text, good_text, rule, instruction
):
    from tests.eval.fixtures import seeded_tools

    prompts = []

    def model(prompt):
        prompts.append(prompt)
        return {
            "claims": [
                {
                    "text": bad_text if len(prompts) == 1 else good_text,
                    "fact_ids": [fact_id],
                    "theory_labels": [label],
                }
            ]
        }

    answer = AssistantWorkflow(seeded_tools(), explanation_model=model).run(query)
    assert not answer.fallback
    assert len(prompts) == 2
    assert "Copy chord and figure symbols exactly" in prompts[0]
    assert "Use chord positions or harmonic roles" in prompts[0]
    mapping = next(
        json.loads(line.split(": ", 1)[1])
        for line in prompts[0].splitlines()
        if line.startswith("Evidenced relationship names by registry ID: ")
    )
    assert mapping[label] == name
    assert rule in prompts[1]
    assert instruction in prompts[1]
    assert bad_text not in prompts[1]
    assert [(claim.text, claim.theory_labels) for claim in answer.claims] == [(good_text, [label])]
