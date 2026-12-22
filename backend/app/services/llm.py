"""Nemotron LLM client backed by the official OpenAI SDK.

Targets a NVIDIA NIM (OpenAI-compatible) endpoint. All network calls go through
the ``openai`` SDK. A :class:`FakeLLMClient` (in the test suite) provides
scripted, deterministic responses for tests without network access.
"""

from __future__ import annotations

import abc
import logging
import re
import time
from dataclasses import dataclass
from typing import Iterable, Optional, Type, TypeVar, cast

from openai import APIStatusError, APITimeoutError, AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam
from pydantic import BaseModel

from ..core.config import get_settings
from ..core.errors import LLMAuthError, LLMError, LLMOutputError

logger = logging.getLogger("app.services.llm")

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
    reasoning_content: Optional[str] = None


class LLMClient(abc.ABC):
    """Abstract LLM client interface."""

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


class NvidiaLLMClient(LLMClient):
    """Nemotron client via NVIDIA's OpenAI-compatible API."""

    def __init__(self, settings=None) -> None:
        settings = settings or get_settings()
        self._settings = settings
        api_key = settings.NVIDIA_API_KEY.get_secret_value() if settings.NVIDIA_API_KEY else ""
        self._client = AsyncOpenAI(
            api_key=api_key,
            base_url=settings.NVIDIA_BASE_URL,
            timeout=settings.LLM_TIMEOUT_SECONDS,
            max_retries=0,  # we implement our own retry policy
        )

    async def complete(
        self,
        messages: Iterable[dict],
        *,
        thinking: bool,
        temperature: float,
        max_tokens: int,
    ) -> LLMResponse:
        settings = self._settings
        last_error: Optional[Exception] = None
        for attempt in range(1, 4):  # max 3 attempts
            try:
                completion = await self._client.chat.completions.create(
                    model=settings.NVIDIA_MODEL,
                    messages=cast(list[ChatCompletionMessageParam], list(messages)),
                    temperature=temperature,
                    max_tokens=max_tokens,
                    extra_body={
                        "chat_template_kwargs": {"enable_thinking": thinking},
                    },
                )
                choice = completion.choices[0]
                content = choice.message.content or ""
                reasoning = getattr(choice.message, "reasoning_content", None)
                return LLMResponse(content=content, reasoning_content=reasoning)
            except APIStatusError as exc:
                status = exc.status_code or 0
                if status == 401 or (400 <= status < 500 and status != 429):
                    # Auth / client errors: never retry, never log the key.
                    logger.warning("LLM request failed with status %s", status)
                    raise LLMAuthError("LLM authentication or request failed.") from exc
                last_error = exc
                logger.warning("LLM request failed (status %s), attempt %s", status, attempt)
            except APITimeoutError as exc:
                last_error = exc
                logger.warning("LLM request timed out, attempt %s", attempt)
            except Exception as exc:  # pragma: no cover - defensive
                last_error = exc
                logger.warning("LLM request error, attempt %s", attempt)

            if attempt < 3:
                backoff = (2 ** (attempt - 1)) + _jitter()
                time.sleep(backoff)

        raise LLMError(f"LLM request failed after retries: {last_error}") from last_error


def _jitter() -> float:
    import random

    return random.uniform(0, 0.5)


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
