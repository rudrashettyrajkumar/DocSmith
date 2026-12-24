import subprocess
import sys
from datetime import date

import pytest

from app import providers


def test_no_offered_model_is_on_the_retired_list():
    """Regression: 3 of 4 Groq models, including the default, had been shut down."""
    for provider, models in providers.STATIC_CATALOGS.items():
        offered = {m["id"] for m in models}
        assert offered.isdisjoint(providers.RETIRED_MODELS.get(provider, {}))
        for _, replacement in providers.RETIRED_MODELS.get(provider, {}).values():
            assert replacement in offered


def test_groq_default_model():
    assert providers.get_catalog()["groq"][0]["id"] == "openai/gpt-oss-120b"


@pytest.mark.parametrize(("today", "retired"), [(date(2027, 1, 13), False), (date(2027, 1, 14), True)])
def test_a_model_is_retired_from_its_shutdown_date(monkeypatch, today, retired):
    class FakeDate(date):
        @classmethod
        def today(cls):
            return today

    monkeypatch.setattr(providers, "date", FakeDate)
    message = providers.retired_model_message("openai", "gpt-4o")
    assert bool(message) is retired
    if retired:
        assert "14 January 2027" in message and "gpt-6-luna" in message


class _Response:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        pass

    def json(self):
        return {"data": self._data}


def test_openrouter_lists_only_models_that_can_call_tools(monkeypatch):
    calls = []
    free, paid = {"prompt": "0", "completion": "0"}, {"prompt": "0.1", "completion": "0.2"}
    data = [
        {"id": "a/paid", "name": "Paid", "pricing": paid, "supported_parameters": ["tools"]},
        {"id": "b/free", "name": "Free", "pricing": free, "supported_parameters": ["tools"]},
        {"id": "c/music", "name": "Music", "pricing": free, "supported_parameters": []},
    ]
    monkeypatch.setattr(providers.requests, "get", lambda *a, **k: calls.append(a) or _Response(data))
    assert [m["id"] for m in providers.get_openrouter_models()] == ["b/free", "a/paid"]
    assert [m["id"] for m in providers.get_openrouter_models(free_only=True)] == ["b/free"]
    assert len(calls) == 1  # cached


def test_openrouter_outage_uses_the_fallback_without_hammering(monkeypatch):
    calls = []

    def down(*args, **_kwargs):
        calls.append(args)
        raise providers.requests.ConnectionError

    monkeypatch.setattr(providers.requests, "get", down)
    assert providers.get_openrouter_models() == providers.get_openrouter_models() == providers._OPENROUTER_FALLBACK
    assert len(calls) == 1


@pytest.mark.parametrize("provider", ["openai", "anthropic", "groq", "openrouter"])
def test_chat_models_can_be_built(provider):
    model = providers.get_catalog()[provider][0]["id"]
    chat_model = providers.build_chat_model(provider, model, "sk-test-secret-key")
    if provider in ("openai", "anthropic"):  # their current models reject a temperature
        assert chat_model.temperature is None


def test_provider_packages_load_only_when_needed():
    """They took most of the start-up time, which visitors feel on a cold start."""
    code = "import sys, app.main; print([m for m in ('openai', 'anthropic', 'groq') if m in sys.modules])"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "[]"
