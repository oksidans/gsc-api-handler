"""Private non-interactive transport for the structured-result API.

One call sends at most one Search Analytics request: there are no retries, no
redirects and no resend after HTTP 401. Time limits are cooperative: they are
applied to each blocking socket operation and checked between operations.
"""

from __future__ import annotations

import json
import zlib
from collections.abc import Callable
from urllib.parse import quote, urlsplit

import requests
from google.auth.credentials import with_scopes_if_required
from google.oauth2 import credentials as user_credentials
from google.oauth2 import service_account
from urllib3.exceptions import HTTPError as Urllib3Error
from urllib3.exceptions import TimeoutError as Urllib3Timeout

from .__about__ import __version__
from .errors import (
    DeadlineExceededError,
    HttpStatusError,
    InvalidRequestError,
    RequestTimeoutError,
    SearchAnalyticsError,
    classify_exception,
    classify_refresh_exception,
)

SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
# Overridden only by the loopback tests.
API_ROOT = "https://www.googleapis.com/webmasters/v3"
ALLOWED_SCHEMES = frozenset({"https"})

_READ_SIZE = 65536
# Sockets reject larger timeouts; the clock checks still apply larger limits.
_MAX_SOCKET_TIMEOUT = 2_000_000.0


class TimeBudget:
    """Overall deadline and per-request limit measured on one monotonic clock."""

    def __init__(
        self, request_timeout: float, deadline: float, clock: Callable[[], float]
    ) -> None:
        self._clock = clock
        self._request_timeout = request_timeout
        self._end = clock() + deadline
        self._deadline_bound = False

    def now(self) -> float:
        return self._clock()

    def expired(self) -> bool:
        return self._clock() >= self._end

    def operation_end(self) -> float:
        """Return when an operation starting now must stop."""
        end = min(self._clock() + self._request_timeout, self._end)
        self._deadline_bound = end == self._end
        return end

    def resolve(self, error: SearchAnalyticsError) -> SearchAnalyticsError:
        """Report ``error`` as a deadline failure if the deadline has expired.

        HTTP status, reason and cause are kept so no diagnosis is lost.
        """
        # A socket timeout set from the remaining deadline may fire marginally
        # early, so a timeout of a deadline-bound operation counts as expiry.
        cut_short = self._deadline_bound and isinstance(error, RequestTimeoutError)
        if not (cut_short or self.expired()):
            return error
        return DeadlineExceededError(
            "The overall deadline expired",
            http_status=error.http_status,
            reason=error.reason,
            cause_type=error.cause_type,
        )


class _OperationTimeout(TimeoutError):
    """An operation used up its time limit."""


class _AuthResponse:
    """The response shape google-auth expects."""

    def __init__(self, status: int, headers: dict, data: bytes) -> None:
        self.status = status
        self.headers = headers
        self.data = data


def _no_extra_auth(request: requests.PreparedRequest) -> requests.PreparedRequest:
    """Stop requests from replacing the Authorization header from ``.netrc``."""
    return request


def _decode(data: bytes, encoding: str) -> bytes:
    encoding = encoding.strip().lower()
    if encoding in ("", "identity"):
        return data
    if encoding != "gzip":
        raise requests.exceptions.ContentDecodingError("unexpected content encoding")
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        decoded = decoder.decompress(data)
    except zlib.error:
        decoded = b""
    if not decoder.eof:
        raise requests.exceptions.ContentDecodingError("invalid gzip body")
    return decoded


class _NoRedirectSession(requests.Session):
    """Treats redirects as ordinary responses.

    ``allow_redirects=False`` alone still makes requests consume the body of a
    redirect response outside the time limits.
    """

    def get_redirect_target(self, resp):
        return None


class SingleSendSession:
    """HTTP session that sends each request once and bounds body reading."""

    def __init__(self, budget: TimeBudget) -> None:
        self._budget = budget
        # requests' default adapter performs no retries.
        self._session = _NoRedirectSession()

    def close(self) -> None:
        self._session.close()

    def _remaining(self, end: float) -> float:
        remaining = end - self._budget.now()
        if remaining <= 0:
            raise _OperationTimeout
        return min(remaining, _MAX_SOCKET_TIMEOUT)

    def _read_body(self, response: requests.Response, end: float) -> bytes:
        raw = response.raw
        # urllib3 1.x has no read1(); its underlying http.client response does.
        modern = hasattr(raw, "read1")
        chunks = []
        received = 0
        while True:
            remaining = self._remaining(end)
            sock = getattr(getattr(raw, "connection", None), "sock", None)
            if sock is not None:
                sock.settimeout(remaining)
            if modern:
                chunk = raw.read1(_READ_SIZE, decode_content=False)
            else:
                chunk = raw._fp.read1(_READ_SIZE)
            if not chunk:
                break
            chunks.append(chunk)
            received += len(chunk)
        self._remaining(end)
        length = response.headers.get("content-length", "")
        if (
            "transfer-encoding" not in response.headers
            and length.isdigit()
            and received != int(length)
        ):
            raise requests.exceptions.ChunkedEncodingError("truncated body")
        return _decode(b"".join(chunks), response.headers.get("content-encoding", ""))

    def request(
        self, method: str, url: str, body: bytes | None, headers: dict
    ) -> tuple[int, dict, bytes]:
        if urlsplit(url).scheme not in ALLOWED_SCHEMES:
            raise InvalidRequestError("Credentials may only be sent over HTTPS")
        end = self._budget.operation_end()
        headers = {
            **headers,
            "accept-encoding": "gzip",
            "user-agent": f"gsc-api-handler/{__version__}",
        }
        try:
            with self._session.request(
                method, url, data=body, headers=headers,
                timeout=self._remaining(end), stream=True,
                allow_redirects=False, auth=_no_extra_auth,
            ) as response:
                content = self._read_body(response, end)
                return response.status_code, dict(response.headers), content
        except Urllib3Timeout as exc:
            raise requests.ReadTimeout("read timed out") from exc
        except Urllib3Error as exc:
            raise requests.ConnectionError("read failed") from exc


def validate_credentials(credentials: object) -> object:
    """Accept only credentials whose refresh is known to be non-interactive."""
    if type(credentials) not in (
        user_credentials.Credentials, service_account.Credentials
    ):
        raise InvalidRequestError(
            "credentials must be google.oauth2.credentials.Credentials or "
            "google.oauth2.service_account.Credentials; "
            "use service= for any other authentication method"
        )
    if getattr(credentials, "_enable_reauth_refresh", False):
        raise InvalidRequestError(
            "credentials with interactive reauthentication enabled are not supported"
        )
    if getattr(credentials, "refresh_handler", None) is not None:
        raise InvalidRequestError(
            "credentials with a custom refresh_handler are not supported"
        )
    if getattr(credentials, "universe_domain", "googleapis.com") != "googleapis.com":
        raise InvalidRequestError(
            "credentials must belong to the googleapis.com universe"
        )
    return with_scopes_if_required(credentials, [SCOPE])


class CredentialsClient:
    """Runs queries with caller-supplied credentials over SingleSendSession."""

    def __init__(self, credentials, site_url: str, budget: TimeBudget) -> None:
        self._credentials = credentials
        self._budget = budget
        self._session = SingleSendSession(budget)
        self._url = f"{API_ROOT}/sites/{quote(site_url, safe='')}/searchAnalytics/query"
        self._token_status: int | None = None

    def close(self) -> None:
        self._session.close()

    def _auth_request(
        self, url, method="GET", body=None, headers=None, timeout=None, **_kwargs
    ) -> _AuthResponse:
        # google-auth repeats this call (3 or 4 attempts, by version) when the
        # token endpoint is unavailable. An expired deadline ends that loop,
        # because request() then raises before sending.
        self._token_status = None
        response = _AuthResponse(
            *self._session.request(method, url, body, dict(headers or {}))
        )
        self._token_status = response.status
        return response

    def prepare(self) -> SearchAnalyticsError | None:
        """Refresh the credentials if needed. Returns the failure, if any."""
        try:
            # refresh() rather than before_request(): the latter may start
            # background threads in recent google-auth versions.
            if not self._credentials.valid:
                self._credentials.refresh(self._auth_request)
        except SearchAnalyticsError as exc:
            return type(exc)(str(exc))
        except Exception as exc:
            return classify_refresh_exception(exc, self._token_status)
        return None

    def execute(self, body: dict, on_execute: Callable[[], None]) -> object:
        headers = {"content-type": "application/json", "accept": "application/json"}
        self._credentials.apply(headers)
        on_execute()
        status, _, content = self._session.request(
            "POST", self._url, json.dumps(body).encode("utf-8"), headers
        )
        if status != 200:
            raise HttpStatusError(status, content)
        return json.loads(content)


class ServiceClient:
    """Runs queries through a caller-supplied Google API service object."""

    def __init__(self, service, site_url: str) -> None:
        self._service = service
        self._site_url = site_url

    def close(self) -> None:
        """The caller owns the service."""

    def prepare(self) -> None:
        return None

    def execute(self, body: dict, on_execute: Callable[[], None]) -> object:
        query = self._service.searchanalytics().query(siteUrl=self._site_url, body=body)
        execute = query.execute
        on_execute()
        return execute(num_retries=0)


def run(
    client: CredentialsClient | ServiceClient, body: dict,
    on_execute: Callable[[], None],
) -> tuple[object, SearchAnalyticsError | None]:
    """Execute one query, returning ``(response, None)`` or ``(None, failure)``.

    Returning the failure lets the caller raise it outside any ``except``
    block, so the original exception is not retained as its context.
    """
    try:
        return client.execute(body, on_execute), None
    except Exception as exc:
        return None, classify_exception(exc)

