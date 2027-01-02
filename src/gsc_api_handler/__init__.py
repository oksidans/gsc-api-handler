from .__about__ import __version__
from .auth import authorize_creds
from .errors import (
    AuthenticationError,
    AuthorizationError,
    DeadlineExceededError,
    GoogleServerError,
    IncompletePaginationError,
    InvalidRequestError,
    MalformedResponseError,
    PropertyAccessError,
    QuotaExceededError,
    RateLimitError,
    RequestTimeoutError,
    SearchAnalyticsError,
    TransportError,
    UnknownApiError,
)
from .fetcher import fetch_and_store_gsc_data, fetch_search_analytics
from .search_analytics import (
    SOURCE_LIMITATIONS,
    RequestContext,
    ResponseMetadata,
    SearchAnalyticsResult,
    fetch_search_analytics_result,
)

__all__ = [
    "authorize_creds",
    "fetch_and_store_gsc_data",
    "fetch_search_analytics",
    "fetch_search_analytics_result",
    "SearchAnalyticsResult",
    "RequestContext",
    "ResponseMetadata",
    "SOURCE_LIMITATIONS",
    "SearchAnalyticsError",
    "InvalidRequestError",
    "AuthenticationError",
    "AuthorizationError",
    "PropertyAccessError",
    "QuotaExceededError",
    "RateLimitError",
    "TransportError",
    "RequestTimeoutError",
    "DeadlineExceededError",
    "GoogleServerError",
    "MalformedResponseError",
    "IncompletePaginationError",
    "UnknownApiError",
    "__version__",
]
