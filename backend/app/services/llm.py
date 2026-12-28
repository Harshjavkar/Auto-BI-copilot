"""Nemotron LLM client backed by the official OpenAI SDK.

Targets NVIDIA's hosted OpenAI-compatible API (``AsyncOpenAI``), with an optional,
explicitly configured chain of OpenAI-compatible fallbacks (G31, G32):

* HTTP retries are the SDK's own (``LLM_SDK_MAX_RETRIES``, async backoff).
* Quota/credit exhaustion (402), 429 or 5xx after SDK retries, timeouts, connection
  errors and malformed responses (no choices) move the request to the next configured provider and put
  the failed one in a process-wide cooldown (``LLM_COOLDOWN_SECONDS``).
* 401/403 raise :class:`LLMAuthError` and are never failed over.
* Only the primary and ``LLM_FALLBACKS`` are contacted; every provider gets the same
  messages. The thinking switch is only sent to providers that support it.
* Logs carry the answering model name and token usage, never prompt or answer text.
"""

from __future__ import annotations

import abc
import logging
import os
import re
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Type, TypeVar, cast

import httpx2
import openai
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam
from pydantic import BaseModel

from ..core.config import get_settings
from ..core.errors import (
    LLMAuthError,
    LLMContentFiltered,
    LLMOutputError,
    LLMProviderFailure,
    LLMQuotaExceeded,
    LLMRateLimited,
    LLMServerError,
    LLMTimeout,
    LLMTruncated,
    LLMUnusableResponse,
    ModelUnavailable,
)

logger = logging.getLogger("app.services.llm")

# The SDK logs full request options (including prompts) at DEBUG. Keep it above that
# whatever the app's log level is (G27).
logging.getLogger("openai").setLevel(logging.INFO)

# Reasoning trace delimiters emitted by Nemotron.
_THINK_RE = re.compile(r"<think\b[^>]*>.*?</think>", re.DOTALL | re.IGNORECASE)
_UNCLOSED_THINK_RE = re.compile(r"<think\b[^>]*>.*$", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_REASONING_CONTENT_RE = re.compile(
    r'"reasoning_content"\s*:\s*"(?:[^"\\]|\\.)*"\s*,?\s*', re.IGNORECASE
)

T = TypeVar("T", bound=BaseModel)


@dataclass
class LLMResponse:
    content: str
    reasoning_content: Optional[str] = None  # kept apart; never treated as the answer
    model: str = ""  # the model that answered (changes on failover)
    finish_reason: Optional[str] = None
    usage: dict[str, int] = field(default_factory=dict)


OnModel = Callable[[str], Awaitable[None]]


class LLMClient(abc.ABC):
    """Abstract LLM client interface."""

    model_name: str = "unknown"  # model a call is expected to use; for status events

    @abc.abstractmethod
    async def complete(
        self,
        messages: Iterable[dict],
        *,
        thinking: bool,
        temperature: float,
        max_tokens: int,
    ) -> LLMResponse:
        raise NotImplementedError

    async def complete_observed(
        self,
        messages: Iterable[dict],
        *,
        thinking: bool,
        temperature: float,
        max_tokens: int,
        on_model: OnModel,
    ) -> LLMResponse:
        """Like :meth:`complete`, but awaits ``on_model(model)`` before each provider call.

        The chat service uses it to emit ``generating`` status events and to count model
        calls (G25). An exception raised by ``on_model`` aborts the call.
        """
        await on_model(self.model_name)
        return await self.complete(
            messages, thinking=thinking, temperature=temperature, max_tokens=max_tokens
        )

    async def complete_json(
        self,
        messages: Iterable[dict],
        schema: Type[T],
        *,
        max_attempts: int = 3,
        thinking: bool = False,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> T:
        """Ask for JSON only, validate against ``schema``, retry on failure.

        On validation failure the error is fed back to the model. After
        ``max_attempts`` raises :class:`LLMOutputError` with a safe message.
        """
        json_messages = list(messages) + [
            {
                "role": "user",
                "content": (
                    "Return ONLY a single valid JSON object. No markdown code fences, "
                    "no reasoning, no prose, no explanation. Valid JSON only."
                ),
            }
        ]

        last_error: Optional[str] = None
        for attempt in range(1, max_attempts + 1):
            response = await self.complete(
                json_messages,
                thinking=thinking,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            text = strip_reasoning(response.content)
            candidate = _extract_first_json_object(text)
            if candidate is None:
                last_error = "No JSON object found in model output."
            else:
                try:
                    return schema.model_validate_json(candidate)
                except Exception as exc:  # pragma: no cover - validation feedback
                    last_error = str(exc)
                    json_messages.append(
                        {
                            "role": "assistant",
                            "content": text,
                        }
                    )
                    json_messages.append(
                        {
                            "role": "user",
                            "content": (
                                "The previous output was invalid JSON or failed schema "
                                f"validation: {last_error}. Return ONLY corrected JSON."
                            ),
                        }
                    )
                    continue
            # If we reach here with no candidate, still feed back for retry.
            if attempt < max_attempts:
                json_messages.append(
                    {
                        "role": "user",
                        "content": (
                            "The previous output was not valid JSON. "
                            f"{last_error} Return ONLY a single valid JSON object."
                        ),
                    }
                )

        raise LLMOutputError(f"LLM failed to produce valid JSON after {max_attempts} attempts.")


class CooldownRegistry:
    """Process-wide "skip this provider until" times (G32).

    Guarded by a plain lock that is never held across an ``await``, so it is safe from
    any event loop or thread.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._until: dict[str, float] = {}
        self._lock = threading.Lock()

    def is_cooling(self, key: str) -> bool:
        with self._lock:
            until = self._until.get(key)
            if until is None:
                return False
            if self._clock() >= until:
                del self._until[key]
                return False
            return True

    def cool(self, key: str, seconds: float) -> None:
        with self._lock:
            self._until[key] = self._clock() + max(0.0, float(seconds))

    def clear(self) -> None:
        with self._lock:
            self._until.clear()


COOLDOWNS = CooldownRegistry()


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    model: str
    supports_thinking: bool
    api_key: str = field(repr=False, default="")

    @property
    def key(self) -> str:
        return f"{self.base_url}|{self.model}"


# Placeholder sent to a fallback configured without a key (e.g. local Ollama); the SDK
# refuses an empty key. Never sent to the primary: a primary without a key is skipped.
_NO_KEY = "not-needed"


def build_providers(settings, environ: Optional[Mapping[str, str]] = None) -> list[Provider]:
    """Primary first, then ``LLM_FALLBACKS`` in order. Nothing else is ever contacted."""
    environ = os.environ if environ is None else environ
    providers: list[Provider] = []
    primary_key = settings.NVIDIA_API_KEY.get_secret_value() if settings.NVIDIA_API_KEY else ""
    if primary_key:
        providers.append(
            Provider(
                name="nvidia",
                base_url=settings.NVIDIA_BASE_URL,
                model=settings.NVIDIA_MODEL,
                supports_thinking=True,
                api_key=primary_key,
            )
        )
    else:
        logger.warning("primary model has no API key configured; skipping it")
    for fb in settings.LLM_FALLBACKS:
        key = environ.get(fb.api_key_env, "") if fb.api_key_env else ""
        providers.append(
            Provider(
                name=fb.name,
                base_url=fb.base_url,
                model=fb.model,
                supports_thinking=fb.supports_thinking,
                api_key=key or _NO_KEY,
            )
        )
    return providers


class NvidiaLLMClient(LLMClient):
    """Nemotron via NVIDIA's OpenAI-compatible API, with configured fallbacks."""

    def __init__(
        self,
        settings=None,
        *,
        http_client: Optional[httpx2.AsyncClient] = None,
        cooldowns: Optional[CooldownRegistry] = None,
        environ: Optional[Mapping[str, str]] = None,
    ) -> None:
        settings = settings or get_settings()
        self._settings = settings
        self._http_client = http_client
        self._cooldowns = cooldowns or COOLDOWNS
        self.providers = build_providers(settings, environ)
        self._clients: dict[str, AsyncOpenAI] = {}

    @property
    def model_name(self) -> str:  # type: ignore[override]
        for p in self.providers:
            if not self._cooldowns.is_cooling(p.key):
                return p.model
        return self._settings.NVIDIA_MODEL

    def _client_for(self, provider: Provider) -> AsyncOpenAI:
        client = self._clients.get(provider.key)
        if client is None:
            kwargs: dict[str, Any] = {}
            if self._http_client is not None:
                kwargs["http_client"] = self._http_client
            client = AsyncOpenAI(
                api_key=provider.api_key,
                base_url=provider.base_url,
                timeout=float(self._settings.LLM_TIMEOUT_SECONDS),
                max_retries=int(self._settings.LLM_SDK_MAX_RETRIES),
                **kwargs,
            )
            self._clients[provider.key] = client
        return client

    async def aclose(self) -> None:
        """Close SDK clients this instance created (not an injected ``http_client``)."""
        clients, self._clients = list(self._clients.values()), {}
        if self._http_client is None:
            for client in clients:
                await client.close()

    async def complete(
        self,
        messages: Iterable[dict],
        *,
        thinking: bool,
        temperature: float,
        max_tokens: int,
    ) -> LLMResponse:
        async def _noop(_model: str) -> None:
            return None

        return await self.complete_observed(
            messages,
            thinking=thinking,
            temperature=temperature,
            max_tokens=max_tokens,
            on_model=_noop,
        )

    async def complete_observed(
        self,
        messages: Iterable[dict],
        *,
        thinking: bool,
        temperature: float,
        max_tokens: int,
        on_model: OnModel,
    ) -> LLMResponse:
        message_list = list(messages)  # identical for every provider (G31)
        for provider in self.providers:
            if self._cooldowns.is_cooling(provider.key):
                continue
            await on_model(provider.model)
            try:
                return await self._call(provider, message_list, thinking, temperature, max_tokens)
            except LLMProviderFailure as exc:
                cooldown = float(self._settings.LLM_COOLDOWN_SECONDS)
                self._cooldowns.cool(provider.key, cooldown)
                logger.warning(
                    "llm provider %s failed (%s); cooling down for %ss",
                    provider.name,
                    exc.code,
                    cooldown,
                )
        raise ModelUnavailable()

    async def _call(
        self,
        provider: Provider,
        messages: list[dict],
        thinking: bool,
        temperature: float,
        max_tokens: int,
    ) -> LLMResponse:
        extra_body: dict[str, Any] = {}
        if provider.supports_thinking:
            # Nemotron reasons by default, so "off" is sent explicitly too.
            extra_body["chat_template_kwargs"] = {"enable_thinking": bool(thinking)}
        try:
            completion = await self._client_for(provider).chat.completions.create(
                model=provider.model,
                messages=cast(list[ChatCompletionMessageParam], messages),
                temperature=temperature,
                max_tokens=max_tokens,
                stream=False,
                extra_body=extra_body or None,
            )
        # Most specific first. Status codes only; SDK messages may echo the request.
        except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
            logger.warning("llm provider %s rejected its key (%s)", provider.name, exc.status_code)
            raise LLMAuthError() from None
        except openai.RateLimitError:
            raise LLMRateLimited() from None
        except openai.InternalServerError:
            raise LLMServerError() from None
        except openai.APIStatusError as exc:
            if exc.status_code == 402:
                raise LLMQuotaExceeded() from None
            if exc.status_code >= 500:
                raise LLMServerError() from None
            # Other 4xx (unknown model, unsupported parameter): this provider cannot
            # serve the request.
            logger.warning("llm provider %s returned status %s", provider.name, exc.status_code)
            raise LLMUnusableResponse() from None
        except openai.APITimeoutError:
            raise LLMTimeout() from None
        except openai.APIConnectionError:
            raise LLMTimeout() from None
        except (openai.APIResponseValidationError, ValueError, TypeError):
            raise LLMUnusableResponse() from None

        choices = getattr(completion, "choices", None) or []
        if not choices or getattr(choices[0], "message", None) is None:
            raise LLMUnusableResponse()
        choice = choices[0]
        finish_reason = getattr(choice, "finish_reason", None)
        if finish_reason == "length":
            raise LLMTruncated()
        if finish_reason == "content_filter":
            raise LLMContentFiltered()
        # Empty text is a bad answer, not a provider outage: the caller counts it as one
        # validation attempt (G24) and the provider is not put in cooldown.
        content = choice.message.content
        if not isinstance(content, str):
            content = ""
        reasoning = getattr(choice.message, "reasoning_content", None)
        usage = _usage(completion)
        logger.info(
            "llm answered model=%s prompt_tokens=%s completion_tokens=%s",
            provider.model,
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
        )
        return LLMResponse(
            content=content,
            reasoning_content=reasoning if isinstance(reasoning, str) else None,
            model=provider.model,
            finish_reason=finish_reason,
            usage=usage,
        )


def _usage(completion) -> dict[str, int]:
    usage = getattr(completion, "usage", None)
    out: dict[str, int] = {}
    for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = getattr(usage, name, None)
        if isinstance(value, int):
            out[name] = value
    return out


def strip_reasoning(text: str) -> str:
    """Remove reasoning traces so they are never returned as the answer.

    Handles ``<think>...</think>`` blocks (closed or unclosed). A separate
    ``reasoning_content`` field is stripped at the client level and never
    passed through this function as answer text.
    """
    if not text:
        return text
    text = _THINK_RE.sub("", text)
    text = _UNCLOSED_THINK_RE.sub("", text)
    text = _REASONING_CONTENT_RE.sub("", text)
    # Clean up double spaces / stray commas left by removals.
    text = re.sub(r",\s*,", ",", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip()


def strip_think_blocks(text: str) -> str:
    """Remove ``<think>`` blocks (closed or not) without touching anything else.

    Unlike :func:`strip_reasoning` it does not collapse whitespace, so SQL string
    literals inside the JSON answer survive unchanged.
    """
    if not text:
        return ""
    return _UNCLOSED_THINK_RE.sub("", _THINK_RE.sub("", text)).strip()


def extract_first_json_object(text: str) -> Optional[str]:
    """Public name for the first-balanced-JSON-object extractor."""
    return _extract_first_json_object(text)


def _extract_first_json_object(text: str) -> Optional[str]:
    """Extract the first balanced JSON object from ``text``.

    Strips markdown code fences first. Respects braces inside strings so
    nested objects and strings containing braces are handled correctly.
    """
    if not text:
        return None
    # Remove code fences.
    cleaned = text
    fence_match = _CODE_FENCE_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1)

    start = cleaned.find("{")
    if start == -1:
        return None

    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(cleaned)):
        ch = cleaned[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return cleaned[start : i + 1]
    return None
