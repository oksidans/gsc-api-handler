# gsc-api-handler

**`gsc-api-handler`** is a lightweight Python package designed to authorize and fetch data from the **Google Search Console API**, storing it directly into a local **SQLite database** or returning it as Python data for direct programmatic use.

## Features

- OAuth 2.0 user authorization with automatic token refresh
- Data fetching with pagination support
- Stores GSC metrics (clicks, impressions, CTR, position) into SQLite
- Native support for **Generative AI performance reporting** (AI Overviews data)
- Easily integrable with Django or other Python-based projects
- Minimal dependencies and clean, modular structure

---

## Requirements

- Python **3.11 or later** (Python 3.9 and 3.10 are no longer supported)
- Supported: Python 3.11, 3.12, 3.13, 3.14

> **Upgrading from v1.0.5?** You must be on Python 3.11+. Users on Python 3.9 or 3.10 should remain on v1.0.5.

---

## Installation

```bash
pip install gsc-api-handler
```

Using a virtual environment (recommended):

```bash
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install gsc-api-handler
```

---

## Configuration

This package uses `python-decouple` to manage environment variables.

1. Create a `.env` file in your project root.
2. Add the following variables:

```dotenv
GSC_CLIENT_SECRET=gsc_credentials/client_secret.json
GSC_TOKEN_PATH=gsc_credentials/token.pickle
```

3. Place your `client_secret.json` in `gsc_credentials/`.

The token is created automatically after the first successful authentication.

> If `.env` is missing, default values `client_secret.json` and `token.pickle` are used from the current working directory.

---

## Usage

### Fetch and store to SQLite (legacy API — unchanged)

```python
from gsc_api_handler import fetch_and_store_gsc_data
from decouple import config
from pathlib import Path

CLIENT_SECRETS_FILE = Path(config("GSC_CLIENT_SECRET", default="client_secret.json"))
TOKEN_FILE = Path(config("GSC_TOKEN_PATH", default="token.pickle"))

rows = fetch_and_store_gsc_data(
    site_url='sc-domain:yourdomain.com',
    db_path='gsc_yourdomain.sqlite',
    creds_path=CLIENT_SECRETS_FILE,
    token_path=TOKEN_FILE,
    dimensions=['query', 'page', 'date'],
    start_date='2024-06-01',
    end_date='2024-06-15',
)

print(f"{rows} rows fetched and saved.")
```

### Fetch Generative AI performance data (v1.1.0)

```python
from gsc_api_handler import fetch_search_analytics
from decouple import config
from pathlib import Path

CLIENT_SECRETS_FILE = Path(config("GSC_CLIENT_SECRET", default="client_secret.json"))
TOKEN_FILE = Path(config("GSC_TOKEN_PATH", default="token.pickle"))

results = fetch_search_analytics(
    site_url='sc-domain:yourdomain.com',
    creds_path=CLIENT_SECRETS_FILE,
    token_path=TOKEN_FILE,
    start_date='2026-06-01',
    end_date='2026-06-30',
    search_type='web',       # 'web', 'webMultimodal', or 'discover'
    scope='generativeAi',    # 'generativeAi' (default) or 'overall'
    dimensions=['page', 'country', 'device'],
)

for row in results:
    print(row)
# Example: {'page': 'https://example.com/', 'country': 'USA', 'device': 'DESKTOP',
#            'clicks': 42.0, 'impressions': 500.0, 'ctr': 0.084, 'position': None}
```

Returns a list of dicts. Each dict contains the requested dimension values plus `clicks`, `impressions`, `ctr`, and `position`.

#### Supported search types for `scope="generativeAi"`

| `search_type` | Supported |
|---|---|
| `"web"` | Yes |
| `"webMultimodal"` | Yes |
| `"discover"` | Yes |
| `"news"`, `"image"`, `"video"`, `"googleNews"` | No — raises `ValueError` |

#### Generative AI data limitations

- **`position` is always `None`** for `scope="generativeAi"`. Average position is not provided by the Google Search Console API for AI features.
- **`"query"` dimension is not supported** with `scope="generativeAi"` and will raise `ValueError`.
- **Historical data is available from 2026-05-18 only.** Requests for earlier date ranges will return an empty list, not an error.
- AI and overall results measure different things. Do not add `generativeAi` and `overall` row counts together.

---

## Output Table Format (`fetch_and_store_gsc_data`)

The `gsc_data` table (default name) contains:

| Column | Type | Description |
|---|---|---|
| `country` | TEXT | User country |
| `device` | TEXT | Device used |
| `query` | TEXT | Search query |
| `page` | TEXT | Landing page |
| `date` | TEXT | Date of the visit |
| `clicks` | INTEGER | Number of clicks |
| `impressions` | INTEGER | Number of impressions |
| `ctr` | REAL | Click-through rate |
| `position` | REAL | Average position in search |

> Table name and dimensions are fully configurable.

---

## Dependencies

- `google-api-python-client`
- `google-auth`
- `google-auth-oauthlib`
- `python-dateutil`
- `python-decouple`

All dependencies are listed in `pyproject.toml`.

---

## License

This project is licensed under the [MIT License](LICENSE.txt)

---

## Author

Developed by [Miki Zivkovic](mailto:zmiroljub.zivkovic@gmail.com)
© 2025-present
