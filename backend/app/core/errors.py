"""Typed application exceptions and consistent JSON error handlers.

All HTTP errors raised by the app inherit from :class:`AppError` and are
rendered as::

    {"error": {"code": "<code>", "message": "<message>"}}

No stack traces or server filesystem paths ever leak into responses.
"""

from __future__ import annotations

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


class AppError(Exception):
    """Base typed application error.

    Args:
        code: Stable machine-readable error code (used in the response body).
        message: Human-safe message safe to return to the client.
        status_code: HTTP status code to return.
    """

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class LLMError(AppError):
    """Base error for LLM client failures."""

    def __init__(self, message: str = "LLM request failed") -> None:
        super().__init__("llm_error", message, status_code=502)


class LLMAuthError(LLMError):
    """Raised on 401/403 authentication failures (never retried)."""

    def __init__(self, message: str = "The language model provider rejected its API key.") -> None:
        AppError.__init__(self, "llm_auth_error", message, status_code=401)


class LLMOutputError(LLMError):
    """Raised when the LLM cannot produce valid output after retries."""

    def __init__(self, message: str = "LLM returned invalid output") -> None:
        AppError.__init__(self, "llm_output_error", message, status_code=502)


class LLMTruncated(LLMError):
    """The model stopped because it hit the token limit (finish_reason=length)."""

    def __init__(self, message: str = "The model's answer was cut off before it finished.") -> None:
        AppError.__init__(self, "llm_truncated", message, status_code=502)


class LLMContentFiltered(LLMError):
    """The provider filtered the model output (finish_reason=content_filter)."""

    def __init__(self, message: str = "The model provider filtered the answer.") -> None:
        AppError.__init__(self, "llm_content_filtered", message, status_code=502)


class LLMProviderFailure(LLMError):
    """One provider failed in a way that allows failover (G32). Never shown to users:
    the client moves on to the next provider, or raises :class:`ModelUnavailable`."""

    def __init__(self, code: str, message: str, status_code: int = 502) -> None:
        AppError.__init__(self, code, message, status_code=status_code)


class LLMQuotaExceeded(LLMProviderFailure):
    def __init__(self) -> None:
        super().__init__("llm_quota_exceeded", "The provider's quota or credits are used up.", 503)


class LLMRateLimited(LLMProviderFailure):
    def __init__(self) -> None:
        super().__init__("llm_rate_limited", "The provider is rate limiting requests.", 503)


class LLMServerError(LLMProviderFailure):
    def __init__(self) -> None:
        super().__init__("llm_server_error", "The provider returned a server error.", 502)


class LLMTimeout(LLMProviderFailure):
    def __init__(self) -> None:
        super().__init__("llm_timeout", "The provider did not answer in time.", 504)


class LLMUnusableResponse(LLMProviderFailure):
    def __init__(self) -> None:
        super().__init__("llm_unusable_response", "The provider returned an unusable answer.", 502)


class ModelUnavailable(LLMError):
    """Every configured model failed or is cooling down (G32)."""

    def __init__(self) -> None:
        AppError.__init__(
            self,
            "model_unavailable",
            "No language model is available right now. Try again later.",
            status_code=503,
        )


class RateLimited(AppError):
    """Per-session chat rate limit hit; raised before any model call."""

    def __init__(self) -> None:
        super().__init__(
            "rate_limited", "Too many questions in this session. Wait a minute.", status_code=429
        )


class QuestionTimeout(AppError):
    """The whole question took longer than CHAT_TOTAL_TIMEOUT_SECONDS (G25)."""

    def __init__(self) -> None:
        super().__init__(
            "question_timeout", "Answering the question took too long.", status_code=504
        )


class UploadError(AppError):
    """Base error for dataset upload failures."""


class NotFoundError(AppError):
    """Raised when a requested resource does not exist."""

    def __init__(self, message: str = "Resource not found") -> None:
        super().__init__("not_found", message, status_code=404)


class ValidationError(AppError):
    """Raised for request / upload validation failures (422)."""

    def __init__(self, message: str = "Validation failed") -> None:
        super().__init__("validation_error", message, status_code=422)


def _error_payload(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    """Render any :class:`AppError` as a consistent JSON error body."""
    return JSONResponse(
        status_code=exc.status_code,
        content=_error_payload(exc.code, exc.message),
    )


async def request_validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Render framework validation errors in the app's shape, without the input."""
    problems = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()]
    return JSONResponse(
        status_code=422, content=_error_payload("validation_error", "; ".join(problems))
    )


async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Render framework errors (unknown route, wrong method) in the app's shape."""
    code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
    return JSONResponse(
        status_code=exc.status_code,
        content=_error_payload(code, str(exc.detail)),
        headers=exc.headers,
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Render unexpected errors without leaking stack traces or paths."""
    return JSONResponse(
        status_code=500,
        content=_error_payload("internal_error", "An unexpected error occurred"),
    )


def install_error_handlers(app) -> None:
    """Register error handlers on a FastAPI application."""
    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(RequestValidationError, request_validation_handler)
    app.add_exception_handler(HTTPException, http_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
