"""Typed errors raised by ``fetch_search_analytics_result()``.

Messages and attributes never contain credentials, HTTP headers, response
bodies or the text of an underlying exception. The underlying exception is
identified only by its type name (``cause_type``) and is never chained.
"""

from __future__ import annotations

import http.client
import json

import requests
from google.auth import exceptions as google_auth_exceptions
from googleapiclient.errors import HttpError
from httplib2 import HttpLib2Error


class SearchAnalyticsError(RuntimeError):
    """Base class of every error raised by the structured-result API.

    Attributes:
        category:       Stable machine-readable failure class.
        http_status:    HTTP status, when a response was received.
        reason:         Error reason reported by Google, when available.
        request_count:  Logical Search Analytics query executions started.
        page_count:     Response pages received and fully validated.
        rows_retrieved: Validated rows that were discarded by this failure.
        start_row:      ``startRow`` of the page being retrieved, or None when
                        the failure happened before pagination began.
        cause_type:     Type name of the underlying exception, if any.
    """

    category = "unknown"

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        reason: str | None = None,
        request_count: int = 0,
        page_count: int = 0,
        rows_retrieved: int = 0,
        start_row: int | None = None,
        cause_type: str | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.reason = reason
        self.request_count = request_count
        self.page_count = page_count
        self.rows_retrieved = rows_retrieved
        self.start_row = start_row
        self.cause_type = cause_type

    def to_dict(self) -> dict:
        """Return the message and every diagnostic field as JSON-compatible data."""
        return {
            "category": self.category,
            "message": str(self),
            "http_status": self.http_status,
            "reason": self.reason,
            "request_count": self.request_count,
            "page_count": self.page_count,
            "rows_retrieved": self.rows_retrieved,
            "start_row": self.start_row,
            "cause_type": self.cause_type,
        }


class InvalidRequestError(SearchAnalyticsError, ValueError):
    """Invalid arguments (raised before any I/O), or HTTP 400 from Google."""

    category = "invalid_request"


class AuthenticationError(SearchAnalyticsError):
    """Credentials were rejected (HTTP 401) or could not be refreshed."""

    category = "authentication"


class AuthorizationError(SearchAnalyticsError):
    """Google refused access (HTTP 403 with a documented permission reason)."""

    category = "authorization"


class PropertyAccessError(SearchAnalyticsError):
    """Google reported the requested resource as not found (HTTP 404)."""

    category = "property_access"


class QuotaExceededError(SearchAnalyticsError):
    """Google reported an exhausted quota."""

    category = "quota"


class RateLimitError(SearchAnalyticsError):
    """Google reported a rate limit."""

    category = "rate_limit"


class TransportError(SearchAnalyticsError):
    """The connection failed before a complete response was received."""

    category = "transport"


class RequestTimeoutError(SearchAnalyticsError):
    """A single operation exceeded ``request_timeout``."""

    category = "timeout"


class DeadlineExceededError(SearchAnalyticsError):
    """The overall ``deadline`` expired."""

    category = "deadline"


class GoogleServerError(SearchAnalyticsError):
    """Google returned HTTP 5xx."""

    category = "server"


class MalformedResponseError(SearchAnalyticsError):
    """A response did not have the documented structure."""

    category = "malformed_response"


class IncompletePaginationError(SearchAnalyticsError):
    """``max_pages`` was reached before pagination completed."""

    category = "incomplete_pagination"


class UnknownApiError(SearchAnalyticsError):
    """The failure could not be classified unambiguously."""

    category = "unknown"


class HttpStatusError(Exception):
    """Internal: non-200 response. Never escapes the package."""

    def __init__(self, status: int, content: bytes) -> None:
        super().__init__(status)
        self.status = status
        self.content = content


# Reasons documented at
# https://developers.google.com/webmaster-tools/v1/errors
_QUOTA_REASONS = frozenset({
    "quotaExceeded", "quotaExceeded402",
    "dailyLimitExceeded", "dailyLimitExceeded402", "dailyLimitExceededUnreg",
    "variableTermExpiredDailyExceeded", "variableTermLimitExceeded",
})
_RATE_REASONS = frozenset({
    "rateLimitExceeded", "rateLimitExceededUnreg",
    "userRateLimitExceeded", "userRateLimitExceededUnreg",
    "concurrentLimitExceeded", "servingLimitExceeded",
})
_PERMISSION_REASONS = frozenset({
    "forbidden", "accessNotConfigured", "accountDeleted", "accountDisabled",
    "accountUnverified", "insufficientAudience", "insufficientAuthorizedParty",
    "insufficientPermissions",
    # google.rpc forms of the same conditions
    "PERMISSION_DENIED", "SERVICE_DISABLED", "ACCESS_TOKEN_SCOPE_INSUFFICIENT",
})
_OTHER_SAFE_REASONS = frozenset({
    "authError", "invalidParameter", "notFound", "internalError",
    "backendError", "limitExceeded",
    "invalid_grant", "invalid_rapt", "rapt_required",
    "UNAUTHENTICATED", "INVALID_ARGUMENT", "NOT_FOUND", "INTERNAL",
    "UNAVAILABLE", "RESOURCE_EXHAUSTED",
})
_SAFE_REASONS = (
    _QUOTA_REASONS | _RATE_REASONS | _PERMISSION_REASONS | _OTHER_SAFE_REASONS
)


def _safe_reason(value: object) -> str | None:
    """Expose only reviewed diagnostic codes, never arbitrary response text."""
    return value if isinstance(value, str) and value in _SAFE_REASONS else None


def extract_reason(body: object) -> str | None:
    """Return the most specific reason in a parsed Google error body."""
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return None
    for key in ("errors", "details"):
        items = error.get(key)
        for item in items if isinstance(items, list) else ():
            reason = _safe_reason(item.get("reason")) if isinstance(item, dict) else None
            if reason:
                return reason
    return _safe_reason(error.get("status"))


def _reason_from_content(content: object) -> str | None:
    try:
        return extract_reason(json.loads(content))  # type: ignore[arg-type]
    except (TypeError, ValueError, RecursionError):
        return None


def classify_http(status: int, content: object) -> SearchAnalyticsError:
    """Map an HTTP error response to a typed error."""
    reason = _reason_from_content(content)
    cls: type[SearchAnalyticsError]
    if status >= 500:
        cls, text = GoogleServerError, "Google reported a server error"
    elif status in (402, 403, 429) and reason in _QUOTA_REASONS:
        cls, text = QuotaExceededError, "Google reported an exhausted quota"
    elif status == 429 or (status == 403 and reason in _RATE_REASONS):
        cls, text = RateLimitError, "Google reported a rate limit"
    elif status == 400:
        cls, text = InvalidRequestError, "Google rejected the request as invalid"
    elif status == 401:
        cls, text = AuthenticationError, "Google rejected the credentials"
    elif status == 403 and reason in _PERMISSION_REASONS:
        cls, text = AuthorizationError, "Google refused access"
    elif status == 404:
        cls, text = PropertyAccessError, "Google did not find the requested property"
    else:
        cls, text = UnknownApiError, "Unclassified HTTP response"
    suffix = f", reason {reason}" if reason else ""
    return cls(f"{text} (HTTP {status}{suffix})", http_status=status, reason=reason)


def _is_timeout(exc: BaseException) -> bool:
    return isinstance(exc, (TimeoutError, requests.Timeout))


def classify_exception(exc: Exception) -> SearchAnalyticsError:
    """Map an exception raised while executing a query to a typed error.

    Only the type name of ``exc`` is retained.
    """
    name = type(exc).__name__
    if isinstance(exc, HttpStatusError):
        return classify_http(exc.status, exc.content)
    if isinstance(exc, HttpError):
        error = classify_http(int(exc.resp.status), exc.content)
        error.cause_type = name
        return error
    # google-auth wraps the transport exception as its first argument.
    wrapped = exc.args[0] if exc.args else None
    if _is_timeout(exc) or (
        isinstance(exc, google_auth_exceptions.TransportError)
        and isinstance(wrapped, Exception)
        and _is_timeout(wrapped)
    ):
        return RequestTimeoutError("The request timed out", cause_type=name)
    if isinstance(exc, (
        google_auth_exceptions.TransportError, requests.ConnectionError,
        requests.exceptions.ChunkedEncodingError, requests.exceptions.ContentDecodingError,
        http.client.HTTPException, HttpLib2Error, OSError,
    )) and not isinstance(exc, requests.exceptions.InvalidHeader):
        return TransportError("The connection failed", cause_type=name)
    if isinstance(exc, google_auth_exceptions.GoogleAuthError):
        return AuthenticationError("The credentials could not be used", cause_type=name)
    if isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError, RecursionError)):
        return MalformedResponseError("The response is not valid JSON", cause_type=name)
    return UnknownApiError("The query failed for an unrecognized cause", cause_type=name)


def classify_refresh_exception(
    exc: Exception, token_status: int | None
) -> SearchAnalyticsError:
    """Map an exception raised while refreshing credentials to a typed error.

    ``token_status`` is the last HTTP status of the token endpoint. It separates
    an unavailable token service from rejected credentials.
    """
    name = type(exc).__name__
    if not isinstance(exc, google_auth_exceptions.RefreshError):
        return classify_exception(exc)
    details = exc.args[1] if len(exc.args) > 1 else None
    reason = _safe_reason(details.get("error")) if isinstance(details, dict) else None
    cls: type[SearchAnalyticsError]
    if token_status is not None and token_status >= 500:
        cls, text = GoogleServerError, "The token endpoint reported a server error"
    elif token_status == 429:
        cls, text = RateLimitError, "The token endpoint reported a rate limit"
    else:
        cls, text = AuthenticationError, "The credentials could not be refreshed"
    return cls(text, http_status=token_status, reason=reason, cause_type=name)
