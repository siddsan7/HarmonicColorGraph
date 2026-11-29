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
# Tools returned no citable facts, so there was nothing to explain.
NO_EVIDENCE = "no_evidence"
CAUSES = (CLARIFY, OUTAGE, REJECTED, NO_EVIDENCE)

_OUTAGE_PREFIXES = ("explanation_model_failed", "explanation_model_unavailable")
_REJECTED_PREFIXES = ("explanation_validation_failed", "explanation_prompt_too_large")


def fallback_cause(route: str | None, fallback: bool, errors: Iterable[str]) -> str | None:
    """Return the cause of a template answer, or None for an AI answer."""
    if route == "clarify":
        return CLARIFY
    if not fallback:
        return None
    codes = list(errors)
    if any(code.startswith(_OUTAGE_PREFIXES) for code in codes):
        return OUTAGE
    if any(code.startswith(_REJECTED_PREFIXES) for code in codes):
        return REJECTED
    return NO_EVIDENCE
