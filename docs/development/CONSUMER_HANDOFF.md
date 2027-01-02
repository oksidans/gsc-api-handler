# Consumer handoff — gsc-api-handler 1.2.0

The full parameter, result and error tables are in the README section
"Structured results". This document covers installation and integration.

## Install

```bash
sha256sum dist/gsc_api_handler-1.2.0-py3-none-any.whl
python -m pip install dist/gsc_api_handler-1.2.0-py3-none-any.whl
```

| Artifact | Bytes | SHA-256 |
|---|---|---|
| `dist/gsc_api_handler-1.2.0-py3-none-any.whl` | 29004 | `ad8e85b6ca9348396fa71fea391880171f3363c3f6993e852ad027acda28a85f` |
| `dist/gsc_api_handler-1.2.0.tar.gz` | 44773 | `66d32dd0db083616437b86ae5c0fcafff621013473dcf94f244b881bb4c50e14` |

## Imports

```python
from gsc_api_handler import (
    fetch_search_analytics_result,
    SearchAnalyticsResult, RequestContext, ResponseMetadata, SOURCE_LIMITATIONS,
    SearchAnalyticsError, InvalidRequestError, AuthenticationError,
    AuthorizationError, PropertyAccessError, QuotaExceededError, RateLimitError,
    TransportError, RequestTimeoutError, DeadlineExceededError, GoogleServerError,
    MalformedResponseError, IncompletePaginationError, UnknownApiError, __version__,
)
```

## Signature

```python
fetch_search_analytics_result(
    site_url: str, *, start_date: str, end_date: str, scope: str, search_type: str,
    dimensions: Sequence[str], credentials=None, service=None,
    data_state: str = "final", aggregation_type: str | None = None,
    dimension_filter_groups: Sequence[Mapping] | None = None,
    row_limit: int = 25_000, max_pages: int = 100,
    request_timeout: float = 60.0, deadline: float = 600.0,
) -> SearchAnalyticsResult
```

## Non-interactive authentication

```python
from google.oauth2 import service_account
credentials = service_account.Credentials.from_service_account_file("service_account.json")

# or an existing user token
from google.oauth2.credentials import Credentials
credentials = Credentials.from_authorized_user_file("authorized_user.json")
```

Tokens are refreshed in memory. Save `credentials` yourself if you want to keep the refreshed token.

## Handling outcomes

```python
try:
    result = fetch_search_analytics_result(..., credentials=credentials)
except SearchAnalyticsError as error:
    record_failure(error.to_dict())     # category, http_status, reason, counters
else:
    store(result.rows, result.to_dict()["context"])   # row_count == 0 is a success
```

- No exception means pagination completed. Any exception means no rows are returned.
- `reason` may be `None`. Base retry decisions on `category` first.
- Only reviewed Google and OAuth reason codes are exposed. Arbitrary response reasons, including identifier-shaped values, become `None`; use `http_status` as a secondary diagnostic.
- `request_count` increments when query execution starts, after an injected service has constructed the query and resolved its `execute` method. Authentication refreshes and pre-execution service failures do not increment it.
- `authentication` means rejected credentials. An unavailable token endpoint is reported as `server`, `rate_limit`, `transport` or `timeout`, with `request_count == 0` if it happens before the first query.
- An HTTP 403 for a property you cannot access is normally expected as `authorization`. Google does not document a separate reason for it.

## Metadata rules

- To receive `first_incomplete_date`, request `data_state="all"` and group by `date`. With the default `"final"` Google does not supply it.
- `status == "absent"` means only that Google sent no value. It is not proof that the data is final.
- `"partial"` means some pages had no value, for example an empty last page.
- `"conflicting"` means the value is `None`; inspect `metadata.pages`.
- Dates are Pacific Time calendar dates.

## News Showcase aggregation

`aggregation_type="byNewsShowcasePanel"` requires `search_type="discover"` or `"googleNews"` and an AND-group `searchAppearance` equality filter with `expression="NEWS_SHOWCASE"`. Page grouping, page filtering, and search appearance conditions that exclude `NEWS_SHOWCASE` are rejected before authentication. Other compatible filters are preserved.

## Consumer responsibilities

- Retry, backoff, quota and circuit-breaking policy.
- A process-level timeout if a strict wall-clock limit is required; `deadline` is cooperative.
- Duplicate handling across pages, since pages are not a consistent snapshot.
- Memory: prefer one day per call for large properties.

Acceptance testing by the consuming application has not been performed here.
