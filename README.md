# gsc-api-handler — Google Search Console API for Python

**`gsc-api-handler`** is a Python library for the **Google Search Console API**. It supports both classic search analytics (clicks, impressions, CTR, position stored to SQLite) and the **Generative AI reporting scope** introduced in 2026, which surfaces performance data for AI-generated search features such as AI Overviews and AI Mode.

## Features

- OAuth 2.0 authorization with automatic token refresh
- Fetch search analytics with pagination
- **Generative AI reporting** (`scope="generativeAi"`) — clicks, impressions, and CTR for AI-driven search features
- Supported search types for AI scope: `web`, `webMultimodal`, `discover`
- Classic search analytics stored directly to a local SQLite database
- Returns data as Python `list[dict]` for direct programmatic use
- `fetch_search_analytics` and `fetch_search_analytics_result` validate their arguments before any API call and raise `ValueError` for invalid ones
- **Structured results for production ingestion** (`fetch_search_analytics_result`) — typed errors, response metadata, pagination accounting, time limits and non-interactive authentication

---

## Requirements

- Python **3.11 or later** (3.11, 3.12, 3.13, 3.14)

> **Upgrading from v1.0.5?** You must be on Python 3.11+. Users on Python 3.9 or 3.10 should remain on v1.0.5.

---

## Installation

```bash
pip install gsc-api-handler
```

---

## Configuration

This package uses `python-decouple` to manage credentials paths via environment variables.

1. Create a `.env` file in your project root:

```dotenv
GSC_CLIENT_SECRET=gsc_credentials/client_secret.json
GSC_TOKEN_PATH=gsc_credentials/token.pickle
```

2. Place your `client_secret.json` (downloaded from Google Cloud Console) in `gsc_credentials/`.

The OAuth token file is created automatically after the first successful browser-based authorization. **Do not commit `client_secret.json` or `token.pickle` to version control.** The token file is a serialized pickle and should only be loaded from paths you control.

> If `.env` is missing, the defaults `client_secret.json` and `token.pickle` are used from the current working directory.

---

## Usage

### Which function to use

| Function | Use it for |
|---|---|
| `fetch_search_analytics_result` | Production services that must tell empty results from failures (v1.2.0, recommended) |
| `fetch_search_analytics` | Simple scripts that need a `list[dict]` |
| `fetch_and_store_gsc_data` | Simple local SQLite exports |

### Structured results — `fetch_search_analytics_result` (v1.2.0)

```python
from google.oauth2.credentials import Credentials
from gsc_api_handler import (
    DeadlineExceededError, QuotaExceededError, RateLimitError,
    SearchAnalyticsError, fetch_search_analytics_result,
)

credentials = Credentials.from_authorized_user_file("authorized_user.json")

try:
    result = fetch_search_analytics_result(
        "sc-domain:example.com",
        start_date="2026-12-01",
        end_date="2026-12-01",
        scope="overall",
        search_type="web",
        dimensions=["country", "device", "query", "page", "date"],
        credentials=credentials,
        data_state="all",
    )
except (QuotaExceededError, RateLimitError) as error:
    ...  # your retry policy decides; the library never retries a query
except SearchAnalyticsError as error:
    print(error.category, error.http_status, error.reason, error.request_count)
else:
    print(result.row_count, result.completion_reason)   # 0 rows is a success
    print(result.metadata.first_incomplete_date)
```

**Signature:**

```python
fetch_search_analytics_result(
    site_url: str,
    *,
    start_date: str,            # required, YYYY-MM-DD, Pacific Time
    end_date: str,              # required, YYYY-MM-DD, inclusive
    scope: str,                 # "overall" or "generativeAi"
    search_type: str,
    dimensions: Sequence[str],
    credentials: Credentials | None = None,
    service: Resource | None = None,
    data_state: str = "final",
    aggregation_type: str | None = None,
    dimension_filter_groups: Sequence[Mapping] | None = None,
    row_limit: int = 25_000,
    max_pages: int = 100,
    request_timeout: float = 60.0,
    deadline: float = 600.0,
) -> SearchAnalyticsResult
```

`scope`, `search_type` and `dimensions` are required and are sent exactly as given. `dimensions=[]` requests ungrouped totals.

| Parameter | Default | Meaning |
|---|---|---|
| `credentials` / `service` | — | Exactly one is required |
| `data_state` | `"final"` | `"final"`, `"all"` or `"hourly_all"` |
| `aggregation_type` | `None` | Sent only when given; `byNewsShowcasePanel` requires a `NEWS_SHOWCASE` equality filter on `searchAppearance` |
| `dimension_filter_groups` | `None` | Filters in Google's request format |
| `row_limit` | `25000` | Rows per page (1–25000) |
| `max_pages` | `100` | Maximum query executions |
| `request_timeout` | `60.0` | Seconds for one HTTP operation |
| `deadline` | `600.0` | Seconds for the whole call |

#### Result

`SearchAnalyticsResult` has these fields. `to_dict()` returns an independent JSON-compatible copy, with tuples as lists.

| Field | Meaning |
|---|---|
| `rows` | Flat dictionaries: dimensions plus `clicks`, `impressions`, `ctr`, `position` |
| `context` | The effective request |
| `row_count` | Validated rows |
| `page_count` | Validated response pages, including an empty last page |
| `request_count` | Logical query executions started, after the query and its execution method are ready. This is not a count of physical HTTP requests and excludes token refreshes |
| `completion_reason` | `"short_page"` or `"empty_page"` |
| `metadata` | `status`, `first_incomplete_date`, `first_incomplete_hour`, `conflicting_fields` and raw `pages` |
| `response_aggregation_type`, `response_aggregation_type_status`, `response_aggregation_types` | Value returned by Google, its status, and the value per page |
| `unavailable_metrics` | `("position",)` where Google does not supply it; the row value is then `None` |
| `limitations` | Codes explained in `SOURCE_LIMITATIONS` |
| `library_version` | Version that produced the result |

The dataclasses are frozen, but `rows` and nested dictionaries remain mutable.

Metadata and aggregation status is `"absent"`, `"consistent"`, `"partial"` (some pages had no value) or `"conflicting"` (the consolidated value is `None`; the evidence stays in the per-page fields). Google supplies `first_incomplete_date` only for `data_state="all"`, grouped by `date`, when the range contains incomplete days. **Absent metadata does not prove that data is final.**

#### Errors

Every error derives from `SearchAnalyticsError` (a `RuntimeError`) and carries `category`, `http_status`, `reason`, `request_count`, `page_count`, `rows_retrieved`, `start_row` and `cause_type`. Messages never include credentials or response bodies. If any page fails, no rows are returned.

`reason` contains only a reviewed, non-sensitive Google or OAuth error code. Unknown, malformed and arbitrary response reasons become `None`, including identifier-shaped values. Use `category` and `http_status` for primary diagnostics.

| Error | `category` | Raised for |
|---|---|---|
| `InvalidRequestError` (also `ValueError`) | `invalid_request` | Invalid arguments, HTTP 400 |
| `AuthenticationError` | `authentication` | HTTP 401, rejected refresh |
| `AuthorizationError` | `authorization` | HTTP 403 with a documented permission reason |
| `PropertyAccessError` | `property_access` | HTTP 404 |
| `QuotaExceededError` | `quota` | Documented quota reasons |
| `RateLimitError` | `rate_limit` | Documented rate-limit reasons, other HTTP 429 |
| `TransportError` | `transport` | Connection failures |
| `RequestTimeoutError` | `timeout` | `request_timeout` exceeded |
| `DeadlineExceededError` | `deadline` | `deadline` exceeded |
| `GoogleServerError` | `server` | HTTP 5xx, including the token endpoint |
| `MalformedResponseError` | `malformed_response` | Unexpected structure, or an error body with HTTP 200 |
| `IncompletePaginationError` | `incomplete_pagination` | `max_pages` reached before completion |
| `UnknownApiError` | `unknown` | Anything ambiguous |

#### Authentication

The function never opens a browser, prompts, or reads or writes credential files.

- **`credentials`** accepts exactly `google.oauth2.credentials.Credentials` and `google.oauth2.service_account.Credentials`. Credentials with interactive reauthentication or a custom `refresh_handler` are rejected. Refreshed tokens stay in memory; saving them is up to you. Requests are sent once, with no redirects and no resend after HTTP 401.
- **`service`** accepts any Google API service object, such as the one returned by `authorize_creds`. Its own HTTP settings control timeouts, redirects and resends, and this library cannot limit them.

The library never retries a query itself. Whether, when and how often to retry is the caller's decision.

#### Limitations

- **The deadline is cooperative, not a hard guarantee.** DNS lookups, slowly arriving HTTP headers, credential refresh and an injected `service` can exceed it. Use a process-level timeout if you need a strict limit.
- `google-auth` makes 3 or 4 attempts when the token endpoint is unavailable. This cannot be disabled.
- Completed pagination does not mean complete data. Google returns top rows, at most 50,000 per day per search type, and pages are not a consistent snapshot, so rows may repeat or be missed.
- All rows are held in memory. Prefer one day per call for large properties.

---

### Generative AI reporting — `fetch_search_analytics` (v1.1.0)

`fetch_search_analytics` fetches Google Search Console data and returns it as a list of dicts. It does not write to SQLite. Use it for Generative AI performance metrics, AI Overviews reporting, or any use case where you need the raw data in Python.

```python
from gsc_api_handler import fetch_search_analytics
from decouple import config
from pathlib import Path

CLIENT_SECRETS_FILE = Path(config("GSC_CLIENT_SECRET", default="client_secret.json"))
TOKEN_FILE = Path(config("GSC_TOKEN_PATH", default="token.pickle"))

results = fetch_search_analytics(
    site_url="sc-domain:yourdomain.com",
    creds_path=CLIENT_SECRETS_FILE,
    token_path=TOKEN_FILE,
    start_date="2026-06-01",
    end_date="2026-06-30",
    search_type="web",          # "web", "webMultimodal", or "discover"
    scope="generativeAi",       # "generativeAi" (default) or "overall"
    dimensions=["page", "country", "device"],
)

for row in results:
    print(row)
# Example output:
# {"page": "https://example.com/", "country": "USA", "device": "DESKTOP",
#  "clicks": 42.0, "impressions": 500.0, "ctr": 0.084, "position": None}
```

**Signature:**

```python
fetch_search_analytics(
    site_url: str,
    creds_path: str,
    token_path: str,
    start_date: str,            # required, YYYY-MM-DD, no default
    end_date: str,              # required, YYYY-MM-DD, no default
    search_type: str = "web",
    scope: str = "generativeAi",
    dimensions: list[str] = None,   # default: ["page", "country", "device"]
    row_limit: int = 1000,          # 1–25000
) -> list[dict]
```

#### Supported search types for `scope="generativeAi"`

| `search_type`     | Supported with `generativeAi` |
|-------------------|-------------------------------|
| `"web"`           | Yes                           |
| `"webMultimodal"` | Yes                           |
| `"discover"`      | Yes                           |
| `"news"`, `"image"`, `"video"`, `"googleNews"` | No — raises `ValueError` |

#### Known limitations of `fetch_search_analytics`

Kept for compatibility; `fetch_search_analytics_result` handles all of these explicitly.

- Exceptions raise `RuntimeError`, but an error body returned with HTTP 200 yields an empty list.
- Pagination stops silently after 10,000 requests.
- Rows are not validated.
- With `scope="overall"`, omitted `dimensions` still default to `["page", "country", "device"]`.

#### Generative AI data limitations

- **`position` is always `None`** for `scope="generativeAi"`. The Google Search Console API does not provide average position for AI features.
- **`"query"` dimension is not supported** with `scope="generativeAi"` and raises `ValueError`.
- **Data is available from 2026-05-18 only.** Requests for earlier date ranges will return an empty list, not an error.
- `generativeAi` and `overall` measure separate user interactions. Do not add their row counts together.

---

### Fetch and store to SQLite — `fetch_and_store_gsc_data` (legacy API, unchanged)

`fetch_and_store_gsc_data` fetches Google Search Console search analytics and writes the results to a local SQLite database. It returns the number of rows saved.

```python
from gsc_api_handler import fetch_and_store_gsc_data
from decouple import config
from pathlib import Path

CLIENT_SECRETS_FILE = Path(config("GSC_CLIENT_SECRET", default="client_secret.json"))
TOKEN_FILE = Path(config("GSC_TOKEN_PATH", default="token.pickle"))

rows_saved = fetch_and_store_gsc_data(
    site_url="sc-domain:yourdomain.com",
    db_path="gsc_yourdomain.sqlite",
    creds_path=CLIENT_SECRETS_FILE,
    token_path=TOKEN_FILE,
    dimensions=["query", "page", "date"],
    start_date="2024-06-01",
    end_date="2024-06-15",
)

print(f"{rows_saved} rows fetched and saved.")
```

**Signature:**

```python
fetch_and_store_gsc_data(
    site_url: str,
    db_path: str,
    creds_path: str,
    token_path: str,
    dimensions: list[str] = None,   # default: ["country", "device", "query", "page", "date"]
    start_date: str = None,         # default: 16 months ago
    end_date: str = None,           # default: 2 days ago
    table_name: str = "gsc_data",
) -> int
```

#### Output table schema (`fetch_and_store_gsc_data`)

The `gsc_data` table (default name) contains:

| Column        | Type    | Description               |
|---------------|---------|---------------------------|
| `country`     | TEXT    | User country              |
| `device`      | TEXT    | Device used               |
| `query`       | TEXT    | Search query              |
| `page`        | TEXT    | Landing page URL          |
| `date`        | TEXT    | Date (YYYY-MM-DD)         |
| `clicks`      | INTEGER | Number of clicks          |
| `impressions` | INTEGER | Number of impressions     |
| `ctr`         | REAL    | Click-through rate        |
| `position`    | REAL    | Average position in search results |

Table name and dimensions are configurable. Duplicate rows are ignored only when all five dimensions are requested, because SQLite treats missing (`NULL`) keys as distinct.

**Known limitations**, kept for compatibility:

- API failures are logged, not raised. The function can return `0` or a partial count after a failure.
- The returned count is the number of rows fetched, including ignored duplicates.
- Pagination can stop early if Google returns a row with an unexpected number of keys.

---

## Authorization

```python
from gsc_api_handler import authorize_creds

service = authorize_creds("client_secret.json", "token.pickle")
# Returns a Google API Resource object for 'webmasters' v3.
```

On first run, `authorize_creds` opens a browser for OAuth consent. The resulting token is persisted to `token_path` for reuse.

---

## Dependencies

- `google-api-python-client`
- `google-auth`
- `google-auth-oauthlib`
- `google-auth-httplib2`
- `python-dateutil`
- `python-decouple`
- `oauthlib`
- `requests`
- `urllib3`

Version constraints are specified in `pyproject.toml`. They are unchanged from v1.1.0, except that `urllib3`, which `requests` already installs, is now declared directly without a version restriction.

The declared minimums do not mean that every combination works on every Python version:

- **Tested on Python 3.12:** current releases, `requests==2.28.2` with `urllib3==1.26.18`, and `requests==2.25.0` with `urllib3==1.26.5`.
- **Known not to work on Python 3.12:** `requests==2.18.0` with `urllib3==1.21.1`, and `requests==2.24.0` with `urllib3==1.25.11`. They fail on import in v1.1.0 as well.
- Other old combinations are untested. A normal installation selects current releases.

---

## License

[MIT License](LICENSE.txt)

---

## Author

Developed by [Miki Zivkovic](mailto:zmiroljub.zivkovic@gmail.com)  
© 2025-present
