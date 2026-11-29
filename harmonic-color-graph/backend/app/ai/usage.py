"""Request-scoped model usage and estimated direct Anthropic API cost."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import ROUND_UP, Decimal
from typing import Any

# Standard, uncached API rates in USD per million tokens verified October 1, 2026.
# https://platform.claude.com/docs/en/models/sonnet-5/overview
# Override when a deployment uses a different model or contract.
# Haiku 5.5 and Sonnet 5.5 rates were taken from the Claude API model table
# cached 2026-11-03. The Haiku 5.5 rate applies to prompts up to 100K tokens;
# prompts here are capped far below that by the byte limits below.
MODEL_RATES = {
    "claude-haiku-4-5-20251001": (Decimal("1"), Decimal("5")),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
    "claude-sonnet-5": (Decimal("2"), Decimal("10")),
    "claude-sonnet-5-5": (Decimal("2"), Decimal("10")),
}

FAST_MAX_PROMPT_BYTES = 12_000
MAIN_MAX_PROMPT_BYTES = 80_000
# Covers fixed structured-output schemas and provider framing beyond the
# bounded prompt strings. It is deliberately much larger than either schema.
PROTOCOL_OVERHEAD_TOKENS = 50_000
FAST_MAX_OUTPUT_TOKENS = 512
MAIN_MAX_OUTPUT_TOKENS = 1024
MAIN_MAX_CALLS = 2
MISSING_USAGE_CHARGE_USD = Decimal("0.25")
# Prompt-cache multipliers on the input rate. Writes cost 1.25x (5-minute TTL)
# or 2x (1-hour TTL). Reads cost 0.1x on most models and less on Sonnet 5.5
# (0.05x); 0.1x keeps the budget meter at or above the real charge.
CACHE_WRITE_5M_MULTIPLIER = Decimal("1.25")
CACHE_WRITE_1H_MULTIPLIER = Decimal("2")
CACHE_READ_MULTIPLIER = Decimal("0.1")


def configured_rates(model: str, prefix: str) -> tuple[Decimal, Decimal]:
    defaults = MODEL_RATES.get(model, (Decimal("10"), Decimal("50")))
    raw_input = os.getenv(f"{prefix}_INPUT_USD_PER_MTOK")
    raw_output = os.getenv(f"{prefix}_OUTPUT_USD_PER_MTOK")
    rates = (
        Decimal(raw_input) if raw_input else defaults[0],
        Decimal(raw_output) if raw_output else defaults[1],
    )
    if any(not rate.is_finite() or rate <= 0 for rate in rates):
        raise ValueError("Model token rates must be positive finite numbers")
    return rates


def fast_explanation_enabled(fast_name: str) -> bool:
    return (
        fast_name == "claude-haiku-5-5"
        and os.getenv("HCG_LLM_FAST_EXPLANATION", "").strip().lower() == "true"
    )


def _call_cost_bound(
    prompt_bytes: int, output_tokens: int, rates: tuple[Decimal, Decimal]
) -> Decimal:
    input_rate, output_rate = rates
    # Use the highest cache-write rate the meter recognizes. Missing usage
    # is billed per call and can occur alongside metered calls in one request.
    input_cost = (prompt_bytes + PROTOCOL_OVERHEAD_TOKENS) * input_rate * CACHE_WRITE_1H_MULTIPLIER
    metered = (input_cost + output_tokens * output_rate) / 1_000_000
    return max(metered, MISSING_USAGE_CHARGE_USD)


def request_cost_bound() -> Decimal:
    """Conservative cost of one intent call, one draft, and at most one repair."""
    if not os.getenv("ANTHROPIC_API_KEY"):
        return Decimal("0")
    fast_name = os.getenv("HCG_LLM_FAST_MODEL", "claude-haiku-4-5-20251001")
    main_name = os.getenv("HCG_LLM_MODEL", "claude-sonnet-5")
    fast_rates = configured_rates(fast_name, "HCG_LLM_FAST")
    main_rates = configured_rates(main_name, "HCG_LLM")
    draft_rates = fast_rates if fast_explanation_enabled(fast_name) else main_rates
    intent_cost = _call_cost_bound(FAST_MAX_PROMPT_BYTES, FAST_MAX_OUTPUT_TOKENS, fast_rates)
    draft_cost = _call_cost_bound(MAIN_MAX_PROMPT_BYTES, MAIN_MAX_OUTPUT_TOKENS, draft_rates)
    repair_cost = _call_cost_bound(MAIN_MAX_PROMPT_BYTES, MAIN_MAX_OUTPUT_TOKENS, main_rates)
    return (intent_cost + draft_cost + (MAIN_MAX_CALLS - 1) * repair_cost).quantize(
        Decimal("0.00000001"), rounding=ROUND_UP
    )


@dataclass
class ModelTotals:
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: Decimal = Decimal("0")
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass
class UsageMeter:
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: Decimal = Decimal("0")
    model: str | None = None
    unknown_usage_calls: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    by_model: dict[str, ModelTotals] = field(default_factory=dict)

    def record(
        self,
        raw: Any,
        model: str,
        *,
        input_rate: Decimal | None = None,
        output_rate: Decimal | None = None,
    ) -> None:
        usage = getattr(raw, "usage_metadata", None) or {}
        if not usage:
            response_metadata = getattr(raw, "response_metadata", None) or {}
            usage = (
                response_metadata.get("usage") or response_metadata.get("token_usage") or {}
                if isinstance(response_metadata, Mapping)
                else {}
            )
        self.model = model
        totals = self.by_model.setdefault(model, ModelTotals())
        totals.calls += 1
        valid_usage = isinstance(usage, Mapping) and all(
            type(usage.get(key)) is int and usage[key] >= 0
            for key in ("input_tokens", "output_tokens")
        )
        if not valid_usage:
            # A model response without usage must never appear free to the
            # daily cap. Keep a conservative charge in the audit record.
            self.unknown_usage_calls += 1
            self.cost_usd += MISSING_USAGE_CHARGE_USD
            totals.cost_usd += MISSING_USAGE_CHARGE_USD
            return
        incoming = usage["input_tokens"]
        outgoing = usage["output_tokens"]
        # LangChain's input_tokens already include cache reads and writes.
        cache_read, write_5m, write_1h = _cache_tokens(usage, incoming)
        cache_write = write_5m + write_1h
        self.tokens_in += incoming
        self.tokens_out += outgoing
        self.cache_read_tokens += cache_read
        self.cache_write_tokens += cache_write
        totals.tokens_in += incoming
        totals.tokens_out += outgoing
        totals.cache_read_tokens += cache_read
        totals.cache_write_tokens += cache_write
        # An operator-selected model without explicit rates is charged at a
        # conservative ceiling until its actual contract rate is configured.
        rates = MODEL_RATES.get(model, (Decimal("10"), Decimal("50")))
        if input_rate is None or output_rate is None:
            input_rate, output_rate = rates
        weighted_in = (
            (incoming - cache_read - cache_write)
            + cache_read * CACHE_READ_MULTIPLIER
            + write_5m * CACHE_WRITE_5M_MULTIPLIER
            + write_1h * CACHE_WRITE_1H_MULTIPLIER
        )
        amount = (weighted_in * input_rate + outgoing * output_rate) / 1_000_000
        self.cost_usd += amount
        totals.cost_usd += amount

    def as_log(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "cost_usd": self.cost_usd,
            "model_usage": {name: _totals_log(totals) for name, totals in self.by_model.items()},
        }


def _totals_log(totals: ModelTotals) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "calls": totals.calls,
        "tokens_in": totals.tokens_in,
        "tokens_out": totals.tokens_out,
        "cost_usd": str(totals.cost_usd),
    }
    # Only present once prompt caching was used, so older audit rows keep their shape.
    if totals.cache_read_tokens or totals.cache_write_tokens:
        entry["cache_read_tokens"] = totals.cache_read_tokens
        entry["cache_write_tokens"] = totals.cache_write_tokens
    return entry


def _cache_tokens(usage: Mapping[str, Any], incoming: int) -> tuple[int, int, int]:
    """Cache reads, 5-minute writes and 1-hour writes from LangChain usage, bounded by input.

    LangChain zeroes `cache_creation` when it reports the per-TTL breakdown, so
    the two forms are never both counted.
    """
    details = usage.get("input_token_details")
    if not isinstance(details, Mapping):
        return 0, 0, 0

    def count(*keys: str) -> int:
        return sum(value for key in keys if type(value := details.get(key)) is int and value > 0)

    read = min(count("cache_read"), incoming)
    write_1h = min(count("ephemeral_1h_input_tokens"), incoming - read)
    write_5m = min(count("cache_creation", "ephemeral_5m_input_tokens"), incoming - read - write_1h)
    return read, write_5m, write_1h
