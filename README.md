# gsc-api-handler — Google Search Console API for Python

**`gsc-api-handler`** is a Python library for the **Google Search Console API**. It supports both classic search analytics (clicks, impressions, CTR, position stored to SQLite) and the **Generative AI reporting scope** introduced in 2026, which surfaces performance data for AI-generated search features such as AI Overviews and AI Mode.

## Features

- OAuth 2.0 authorization with automatic token refresh
- Fetch search analytics with full pagination support
- **Generative AI reporting** (`scope="generativeAi"`) — clicks, impressions, and CTR for AI-driven search features
- Supported search types for AI scope: `web`, `webMultimodal`, `discover`
- Classic search analytics stored directly to a local SQLite database
- Returns data as Python `list[dict]` for direct programmatic use
- Input validation before any API call — invalid parameters raise `ValueError` immediately
- Clear `RuntimeError` on API failures; partial results are never silently returned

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

Duplicate rows (same key combination) are silently ignored. Table name and dimensions are configurable.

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

All versions are specified in `pyproject.toml`.

---

## License

[MIT License](LICENSE.txt)

---

## Author

Developed by [Miki Zivkovic](mailto:zmiroljub.zivkovic@gmail.com)  
© 2025-present
