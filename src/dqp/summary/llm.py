"""Minimal LLM clients: Anthropic, Gemini, and any OpenAI-compatible API.

Standard library only (urllib), so the pipeline has no extra dependency and the
provider is swappable by config. API keys come from environment variables
(GitHub Actions secrets in CI), never from the config file or the repo.

What is sent: the fact pack (aggregated numbers, check names, cleaning
reasons). Raw data rows are never sent.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import ClassVar

DEFAULT_KEY_ENV = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}
# Gemini: the newest Flash-Lite. On the free tier it allows 500 requests a day, the full
# Flash model 20 (per project, shared by every key in it); the run records which exact
# model answered (served_model).
DEFAULT_MODEL = {"anthropic": "claude-sonnet-5-5", "gemini": "gemini-flash-lite-latest"}
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
AUTO_ORDER = ["anthropic", "openai", "gemini"]


class LLMError(RuntimeError):
    pass


class LLMClient:
    provider = "base"

    def __init__(self, model: str):
        self.model = model
        self.served_model: str | None = None      # the exact model that answered, when the API says

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> str:  # pragma: no cover
        raise NotImplementedError


TEMPORARY = {429, 500, 502, 503, 504}     # busy or overloaded: worth asking again
WAITS = (10, 30)                          # seconds before each new try: few, refused calls can count too
QUOTA_GONE = ("exceeded your current quota", "PerDay", "per day")   # a daily limit: no point trying soon


def _post(url: str, headers: dict, body: dict, timeout: int = 120, waits: tuple | None = None) -> dict:
    """POST and return the JSON answer. A temporary refusal (overloaded, rate limit) is
    tried again after a growing wait, or after the server's own Retry-After when it is
    short; a lasting one (wrong key, bad request) is not."""
    data = json.dumps(body).encode()
    waits = WAITS if waits is None else waits            # looked up at call time
    for attempt in range(len(waits) + 1):
        req = urllib.request.Request(url, data=data, method="POST",
                                     headers={"content-type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:1200]
            if exc.code not in TEMPORARY or attempt == len(waits) or any(q in detail for q in QUOTA_GONE):
                tries = f" (after {attempt + 1} tries)" if attempt else ""
                raise LLMError(f"HTTP {exc.code} from {url}{tries}: {detail}") from None
            after = exc.headers.get("retry-after") if exc.headers else None
            wait = float(after) if after and after.isdigit() and int(after) <= 60 else waits[attempt]
        except (urllib.error.URLError, TimeoutError) as exc:
            raise LLMError(f"could not reach {url}: {exc}") from None
        time.sleep(wait)
    raise AssertionError("unreachable")


class AnthropicClient(LLMClient):
    provider = "anthropic"

    def __init__(self, api_key: str, model: str, base_url: str | None = None):
        super().__init__(model)
        self.api_key, self.url = api_key, (base_url or "https://api.anthropic.com").rstrip("/") + "/v1/messages"

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> str:
        data = _post(self.url, {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
                     {"model": self.model, "max_tokens": max_tokens, "temperature": 0,
                      "system": system, "messages": [{"role": "user", "content": user}]})
        try:
            return "".join(b["text"] for b in data["content"] if b.get("type") == "text")
        except (KeyError, TypeError):
            raise LLMError(f"unexpected response: {str(data)[:300]}") from None


class OpenAICompatibleClient(LLMClient):
    provider = "openai"

    def __init__(self, api_key: str, model: str, base_url: str | None = None):
        super().__init__(model)
        self.api_key, self.url = api_key, (base_url or "https://api.openai.com/v1").rstrip("/") + "/chat/completions"

    extra: ClassVar[dict] = {}           # provider-specific request fields (read only)

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> str:
        data = _post(self.url, {"authorization": f"Bearer {self.api_key}"},
                     {"model": self.model, "max_tokens": max_tokens, "temperature": 0, **self.extra,
                      "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        self.served_model = data.get("model") or self.served_model
        try:
            choice = data["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"unexpected response: {str(data)[:300]}") from None
        if choice.get("finish_reason") == "length":
            raise LLMError("the answer was cut off at the token limit")
        if not (text or "").strip():
            raise LLMError(f"empty answer (finish_reason {choice.get('finish_reason')!r})")
        return text


class GeminiClient(OpenAICompatibleClient):
    """Gemini through Google's OpenAI-compatible endpoint. Its token limit covers the
    model's thinking as well as the answer, and an unset effort means medium; a summary
    from a fact pack needs little of it. So: low effort, and more room in total."""
    provider = "gemini"
    extra: ClassVar[dict] = {"reasoning_effort": "low"}

    def __init__(self, api_key: str, model: str, base_url: str | None = None):
        super().__init__(api_key, model, base_url or GEMINI_URL)

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> str:
        return super().complete(system, user, max(max_tokens * 4, 8000))


def make_client(cfg) -> tuple[LLMClient | None, str]:
    """Return (client, why). client is None when the template should be used."""
    if cfg.provider == "none":
        return None, "summary.provider is 'none'"
    candidates = [cfg.provider] if cfg.provider != "auto" else AUTO_ORDER
    for provider in candidates:
        env = cfg.api_key_env or DEFAULT_KEY_ENV[provider]
        key = os.environ.get(env)
        if not key:
            continue
        model = cfg.model or DEFAULT_MODEL.get(provider)
        if not model:
            return None, f"summary.model must be set for provider {provider!r}"
        cls = {"anthropic": AnthropicClient, "gemini": GeminiClient}.get(provider, OpenAICompatibleClient)
        return cls(key, model, cfg.base_url), f"{provider} ({model}), key from ${env}"
    envs = ", ".join("$" + (cfg.api_key_env or DEFAULT_KEY_ENV[p]) for p in candidates)
    return None, f"no API key found ({envs} not set)"
