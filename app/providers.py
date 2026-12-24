"""LLM provider registry — bring-your-own-key, multi-provider.

Supported providers:
  openai      -> ChatOpenAI          (paid)
  anthropic   -> ChatAnthropic       (paid)
  groq        -> ChatGroq            (free tier; open-weight models)
  openrouter  -> ChatOpenAI w/ base_url (paid OR free models)

This file is the only place that lists models. The UI gets them from
GET /api/models and preselects the first one of each provider.

The OpenRouter catalog is fetched live from its public /models endpoint and
cached, so the "free models" list is always current — no hard-coded guesses.
"""

import logging
import threading
import time
from datetime import date

import requests
from langchain_core.language_models.chat_models import BaseChatModel

logger = logging.getLogger("agent.providers")

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_MODELS_URL = f"{OPENROUTER_BASE_URL}/models"
CATALOG_CACHE_TTL = 600  # seconds

CATALOG_RETRY_DELAY = 60  # seconds to wait after a failed fetch

# Static catalogs for providers without a public unauthenticated models API.
# The first model of each provider is the default. Checked 24 December 2026:
#   https://console.groq.com/docs/models
#   https://developers.openai.com/api/docs/models
#   https://platform.claude.com/docs/en/about-claude/models/overview
STATIC_CATALOGS: dict[str, list[dict]] = {
    "openai": [
        {"id": "gpt-6-luna", "name": "GPT-6 Luna", "free": False},
        {"id": "gpt-6.2-sol", "name": "GPT-6.2 Sol", "free": False},
        {"id": "gpt-6.3-astra", "name": "GPT-6.3 Astra", "free": False},
    ],
    "anthropic": [
        {"id": "claude-sonnet-5-6", "name": "Claude Sonnet 5.6", "free": False},
        {"id": "claude-haiku-5-5", "name": "Claude Haiku 5.5", "free": False},
        {"id": "claude-opus-5-6", "name": "Claude Opus 5.6", "free": False},
    ],
    "groq": [
        {"id": "openai/gpt-oss-120b", "name": "GPT-OSS 120B", "free": True},
        {"id": "openai/gpt-oss-20b", "name": "GPT-OSS 20B", "free": True},
        {"id": "qwen/qwen3.8-27b", "name": "Qwen3.8 27B (preview)", "free": True},
    ],
}

# Models this app used to offer: id -> (shutdown date, replacement).
#   https://console.groq.com/docs/deprecations
#   https://developers.openai.com/api/docs/deprecations
RETIRED_MODELS: dict[str, dict[str, tuple[date, str]]] = {
    "openai": {
        "o4-mini": (date(2026, 10, 23), "gpt-6-luna"),
        "gpt-4o-mini": (date(2027, 1, 14), "gpt-6-luna"),
        "gpt-4o": (date(2027, 1, 14), "gpt-6-luna"),
        "gpt-4.1-mini": (date(2027, 1, 14), "gpt-6-luna"),
        "gpt-4.1": (date(2027, 1, 14), "gpt-6-luna"),
    },
    "groq": {
        "llama-3.3-70b-versatile": (date(2026, 8, 16), "openai/gpt-oss-120b"),
        "llama-3.1-8b-instant": (date(2026, 8, 16), "openai/gpt-oss-20b"),
        "qwen/qwen3-32b": (date(2026, 7, 17), "openai/gpt-oss-120b"),
    },
}

PROVIDER_LABELS = {"openai": "OpenAI", "anthropic": "Anthropic", "groq": "Groq", "openrouter": "OpenRouter"}


def retired_model_message(provider: str, model: str) -> str | None:
    """What to tell the user if the provider has shut this model down, else None."""
    shutdown, replacement = RETIRED_MODELS.get(provider, {}).get(model, (None, None))
    if shutdown is None or date.today() < shutdown:
        return None
    return (
        f"{PROVIDER_LABELS[provider]} retired the model {model} on {shutdown.day} {shutdown:%B %Y}. "
        f"Choose another model, for example {replacement}."
    )


def unavailable_model_message(provider: str, model: str) -> str:
    """For models the provider rejects during a run, including ones retired later."""
    return retired_model_message(provider, model) or (
        f"{PROVIDER_LABELS[provider]} does not offer the model {model} to your key. "
        "It may have been retired. Choose another model and run again."
    )


_openrouter_cache: dict = {"refresh_at": 0.0, "models": []}
_openrouter_lock = threading.Lock()  # one fetch at a time, however many visitors ask

_OPENROUTER_FALLBACK = [
    {"id": "openrouter/free", "name": "Free Models Router", "free": True},
    {"id": "nvidia/nemotron-3-ultra-550b-a55b:free", "name": "Nemotron 3 Ultra 550B", "free": True},
]


def _fetch_openrouter_models() -> list[dict]:
    """Text models that support tool calling — the agent cannot work without tools."""
    response = requests.get(OPENROUTER_MODELS_URL, timeout=15)
    response.raise_for_status()
    models = []
    for m in response.json()["data"]:
        if "tools" not in (m.get("supported_parameters") or []):
            continue
        pricing = m.get("pricing") or {}
        models.append({
            "id": m["id"],
            "name": m.get("name", m["id"]),
            "free": pricing.get("prompt") == "0" and pricing.get("completion") == "0",
        })
    return sorted(models, key=lambda m: (not m["free"], m["id"]))


def get_openrouter_models(free_only: bool = False) -> list[dict]:
    """Fetch (and cache) the live OpenRouter catalog; optionally only $0 models."""
    with _openrouter_lock:
        if time.time() >= _openrouter_cache["refresh_at"]:
            try:
                _openrouter_cache["models"] = _fetch_openrouter_models()
                _openrouter_cache["refresh_at"] = time.time() + CATALOG_CACHE_TTL
            except (requests.RequestException, KeyError, TypeError, ValueError) as exc:
                logger.warning("OpenRouter catalog fetch failed (%s), using stale/fallback", exc)
                _openrouter_cache["refresh_at"] = time.time() + CATALOG_RETRY_DELAY
        models = _openrouter_cache["models"] or _OPENROUTER_FALLBACK
    return [m for m in models if m["free"]] if free_only else models


def get_catalog(free_only_openrouter: bool = False) -> dict[str, list[dict]]:
    return {**STATIC_CATALOGS, "openrouter": get_openrouter_models(free_only_openrouter)}


def build_chat_model(provider: str, model: str, api_key: str) -> BaseChatModel:
    """Construct the LangChain chat model for the user's provider + key.

    max_retries gives every provider automatic retry-with-backoff on transient
    failures (429/5xx) via the underlying SDKs. Groq gets more retries because
    its free tier allows few tokens per minute and says how long to wait.
    OpenAI and Anthropic get no temperature: their current models reject it.

    The provider packages are imported here, not at the top: together they are
    most of the app's start-up time, and a run needs only one of them.
    """
    common = {"max_retries": 2, "timeout": 120}
    if provider == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model=model, api_key=api_key, **common)
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        # max_tokens also covers the model's thinking
        return ChatAnthropic(model=model, api_key=api_key, max_tokens=16000, **common)
    if provider == "groq":
        from langchain_groq import ChatGroq

        return ChatGroq(model=model, api_key=api_key, temperature=0.3, **{**common, "max_retries": 5})
    if provider == "openrouter":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=model,
            api_key=api_key,
            base_url=OPENROUTER_BASE_URL,
            default_headers={"X-Title": "Autonomous Document Agent"},
            temperature=0.3,
            **common,
        )
    raise ValueError(f"Unknown provider: {provider}")
