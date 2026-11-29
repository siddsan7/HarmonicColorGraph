"""Classify why an assistant answer used the deterministic template.

One classifier serves production logs, admin metrics and evaluation reports,
so a fallback rate means the same thing everywhere.
"""

from __future__ import annotations

from collections.abc import Iterable

# Clarifying questions fall back by design and are excluded from rate targets.
CLARIFY = "clarify"
# The model could not be reached: missing key, timeout, rate limit, 5xx.
OUTAGE = "outage"
# The model answered, but the validator rejected every claim.
REJECTED = "rejected"
# The explanation or its repair exceeded the model prompt budget.
PROMPT_LIMIT = "prompt_limit"
# Tools returned no citable facts, so there was nothing to explain.
NO_EVIDENCE = "no_evidence"
CAUSES = (CLARIFY, OUTAGE, REJECTED, NO_EVIDENCE, PROMPT_LIMIT)

_OUTAGE_PREFIXES = ("explanation_model_failed", "explanation_model_unavailable")


def fallback_cause(route: str | None, fallback: bool, errors: Iterable[str]) -> str | None:
    """Return the cause of a template answer, or None for an AI answer."""
    if not fallback:
        return None
    codes = list(errors)
    if route == "clarify":
        return OUTAGE if "analyze:database_unavailable" in codes else CLARIFY
    if any(code.startswith(_OUTAGE_PREFIXES) for code in codes):
        return OUTAGE
    if "explanation_prompt_too_large" in codes:
        return PROMPT_LIMIT
    if any(code.startswith("explanation_validation_failed") for code in codes):
        return REJECTED
    if any(
        code.endswith(":database_unavailable") and not code.startswith("format_playback:")
        for code in codes
    ):
        return OUTAGE
    return NO_EVIDENCE
