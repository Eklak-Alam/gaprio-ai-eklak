"""One error type with a stable code, so every layer reports failures the same way.

Codes are part of the API: the backend maps them to messages. Never put record text, prompts or
secrets in an error message (it may be logged).
"""

from __future__ import annotations

from typing import ClassVar


class GaprioError(Exception):
    """Base error. `code` is stable; `retryable` says whether trying again later can help."""

    status: ClassVar[int] = 500
    default_code: ClassVar[str] = "internal_error"
    retryable_default: ClassVar[bool] = False

    def __init__(self, code: str | None = None, message: str = "", *, retryable: bool | None = None) -> None:
        self.code = code or self.default_code
        self.message = message or self.code
        self.retryable = self.retryable_default if retryable is None else retryable
        super().__init__(f"{self.code}: {self.message}")


class AuthError(GaprioError):
    """The caller or the requester could not be verified (bad token, expired assertion)."""

    status = 403
    default_code = "denied_or_missing"


class NotReadyError(GaprioError):
    """A dependency is not configured or not reachable (backend, Corsair, model, index)."""

    status = 503
    default_code = "unavailable"
    retryable_default = True


class BudgetError(GaprioError):
    """The request ran out of time, calls or bytes."""

    status = 504
    default_code = "budget_exceeded"
    retryable_default = True


class ModelError(GaprioError):
    """The model failed, timed out or returned something we cannot use."""

    status = 502
    default_code = "invalid_response"
    retryable_default = True


class ModelBudgetError(GaprioError):
    """The tenant used today's model calls (proactive); work waits for tomorrow."""

    status = 429
    default_code = "model_budget_exceeded"
    retryable_default = True


class SourceError(GaprioError):
    """A live read failed. Codes match Corsair's retrieval categories."""

    status = 502
    default_code = "unavailable"
    CODES: ClassVar[frozenset[str]] = frozenset(
        {"denied_or_missing", "unsupported", "rate_limited", "unavailable", "budget_exceeded", "invalid_response"}
    )


class BackendError(GaprioError):
    """The backend's internal API refused or failed. `http_status` is what it answered (0 = unreachable)."""

    default_code = "backend_error"

    def __init__(self, http_status: int, code: str, message: str = "") -> None:
        super().__init__(code, message, retryable=http_status in (0, 429, 502, 503, 504))
        self.http_status = http_status


class ValidationFailed(GaprioError):
    """Input that cannot be used as given (bad request, unknown tool, invalid parameters)."""

    status = 422
    default_code = "invalid_input"
