"""The Anthropic client import runs at start-up, not inside the first request."""

import sys

from app.ai.workflow import preload_model_client


def test_preload_is_skipped_without_a_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert preload_model_client() is False


def test_preload_imports_the_client_when_a_key_is_configured(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unit-test-placeholder")
    assert preload_model_client() is True
    assert "langchain_anthropic" in sys.modules
