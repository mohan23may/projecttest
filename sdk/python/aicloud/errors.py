"""Errors raised by the SDK (programme work package C.10).

The API answers every error as {"error": {"code": ..., "message": ...}}. The inference data plane (OpenAI format) adds
"type" next to them, and request-validation failures come as FastAPI's {"detail": [...]}; all three become an
`ApiError` subclass chosen by HTTP status, carrying the status, the machine-readable `code` and the `message`.
"""
from __future__ import annotations

from typing import Any


class AICloudError(Exception):
    """Base class for everything the SDK raises."""


class ApiError(AICloudError):
    def __init__(self, status: int, code: str, message: str, body: Any = None) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message, self.body = status, code, message, body


class AuthenticationError(ApiError):
    """401: no token, an unknown token, or an invalid or revoked API key."""


class PermissionDenied(ApiError):
    """403: the caller's role, entitlements or project services do not allow the action."""


class NotFound(ApiError):
    """404."""


class Conflict(ApiError):
    """409: already exists, busy, or a state that does not allow the action."""


class ValidationError(ApiError):
    """422 (and 400): the request body or parameters are not valid."""


class RateLimited(ApiError):
    """429: a rate limit or token budget was reached."""


class ServerError(ApiError):
    """5xx."""


_BY_STATUS = {400: ValidationError, 401: AuthenticationError, 403: PermissionDenied, 404: NotFound, 409: Conflict,
              422: ValidationError, 429: RateLimited}


def from_response(status: int, body: Any) -> ApiError:
    """Builds the exception for an error response body (already parsed JSON, or text)."""
    code, message = "error", str(body)[:500] if body else f"HTTP {status}"
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            code = str(err.get("code") or err.get("type") or code)
            message = str(err.get("message") or message)
        elif isinstance(body.get("detail"), list):          # FastAPI request validation
            code = "validation_error"
            message = "; ".join(f"{'.'.join(str(p) for p in d.get('loc', []))}: {d.get('msg')}" for d in body["detail"])
        elif "detail" in body:
            message = str(body["detail"])
    cls = _BY_STATUS.get(status, ServerError if status >= 500 else ApiError)
    return cls(status, code, message, body)
