"""Fixed instructions go to the provider cache; cache tokens are priced conservatively."""

from decimal import Decimal
from types import SimpleNamespace

from langchain_core.messages import HumanMessage, SystemMessage

from app.ai.usage import UsageMeter
from app.ai.workflow import (
    _EXPANDED_EXPLANATION_INSTRUCTIONS,
    EXPLANATION_INSTRUCTIONS,
    INTENT_INSTRUCTIONS,
    AssistantWorkflow,
    _cached_prompt,
)
from tests.unit.test_mcp_server import _tools


def test_prompt_with_fixed_instructions_becomes_cached_system_block():
    messages = _cached_prompt(INTENT_INSTRUCTIONS + "User query: C G", INTENT_INSTRUCTIONS)
    system, human = messages
    assert isinstance(system, SystemMessage) and isinstance(human, HumanMessage)
    assert system.content == [
        {"type": "text", "text": INTENT_INSTRUCTIONS, "cache_control": {"type": "ephemeral"}}
    ]
    assert human.content == "User query: C G"
    # The model reads the same text as the single-string prompt.
    assert system.content[0]["text"] + human.content == INTENT_INSTRUCTIONS + "User query: C G"


def test_other_prompts_are_sent_unchanged():
    assert _cached_prompt("Something else", INTENT_INSTRUCTIONS) == "Something else"
    assert _cached_prompt(INTENT_INSTRUCTIONS, INTENT_INSTRUCTIONS) == INTENT_INSTRUCTIONS


def test_workflow_prompts_start_with_the_cacheable_instructions():
    prompts = []

    def intent(prompt):
        prompts.append(prompt)
        raise TimeoutError("unused")

    def explain(prompt):
        prompts.append(prompt)
        return {"claims": [{"text": "Supported.", "fact_ids": ["relationship:deceptive:1:2"]}]}

    AssistantWorkflow(_tools(), intent_model=intent, explanation_model=explain).run(
        "Recommend the next chord after C G Am in C major"
    )
    assert prompts[0].startswith(INTENT_INSTRUCTIONS)
    assert prompts[1].startswith(_EXPANDED_EXPLANATION_INSTRUCTIONS)
    system, human = _cached_prompt(prompts[1], EXPLANATION_INSTRUCTIONS)
    assert system.content[0]["text"] == _EXPANDED_EXPLANATION_INSTRUCTIONS
    assert system.content[0]["text"] + human.content == prompts[1]
    assert "Context: " in prompts[1]


def _raw(details):
    return SimpleNamespace(
        usage_metadata={
            "input_tokens": 1000,
            "output_tokens": 0,
            "total_tokens": 1000,
            "input_token_details": details,
        }
    )


def test_cache_reads_and_writes_are_priced_and_logged():
    rate = Decimal("2")
    meter = UsageMeter()
    meter.record(
        _raw({"cache_read": 0, "cache_creation": 0, "ephemeral_5m_input_tokens": 800}),
        "m",
        input_rate=rate,
        output_rate=rate,
    )
    # 200 uncached + 800 written at 1.25x.
    assert meter.cost_usd == Decimal("0.0024")
    meter.record(_raw({"cache_read": 800}), "m", input_rate=rate, output_rate=rate)
    # 200 uncached + 800 read at 0.1x.
    assert meter.cost_usd == Decimal("0.0024") + Decimal("0.00056")
    assert meter.tokens_in == 2000
    assert meter.cache_read_tokens == 800 and meter.cache_write_tokens == 800
    usage = meter.as_log()["model_usage"]["m"]
    assert usage["cache_read_tokens"] == 800 and usage["cache_write_tokens"] == 800


def test_one_hour_writes_cost_double_and_bad_details_are_ignored():
    meter = UsageMeter()
    meter.record(
        _raw({"ephemeral_1h_input_tokens": 1000}),
        "m",
        input_rate=Decimal("1"),
        output_rate=Decimal("1"),
    )
    assert meter.cost_usd == Decimal("0.002")
    meter.record(
        _raw({"cache_read": "many", "cache_creation": -5}),
        "m",
        input_rate=Decimal("1"),
        output_rate=Decimal("1"),
    )
    assert meter.cost_usd == Decimal("0.003")
    assert meter.cache_read_tokens == 0


def test_usage_without_cache_keeps_the_old_log_shape():
    meter = UsageMeter()
    meter.record(_raw(None), "m", input_rate=Decimal("1"), output_rate=Decimal("1"))
    assert set(meter.as_log()["model_usage"]["m"]) == {
        "calls",
        "tokens_in",
        "tokens_out",
        "cost_usd",
    }
