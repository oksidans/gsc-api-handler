# src/gsc_api_handler/fetcher.py

import sqlite3
import logging
from datetime import datetime
from dateutil.relativedelta import relativedelta

from .auth import authorize_creds
from .utils import execute_request

# === Configuration ===
SCOPES = ['https://www.googleapis.com/auth/webmasters.readonly']
DEFAULT_DIMENSIONS = ['country', 'device', 'query', 'page', 'date']
DEFAULT_DB_TABLE = 'gsc_data'

# === AI reporting constants ===
_AI_SUPPORTED_TYPES = frozenset({"web", "webMultimodal", "discover"})
_ALL_TYPES = frozenset({"web", "webMultimodal", "discover", "news", "image", "video", "googleNews"})
_VALID_SCOPES = frozenset({"generativeAi", "overall"})
# position is not returned for these type/scope combinations (per Google API docs)
_NO_POSITION_TYPES = frozenset({"discover", "googleNews"})
_DEFAULT_AI_DIMENSIONS = ["page", "country", "device"]
_MAX_ROW_LIMIT = 25000
_MIN_ROW_LIMIT = 1

def fetch_and_store_gsc_data(
    site_url: str,
    db_path: str,
    creds_path: str,
    token_path: str,
    dimensions: list[str] = None,
    start_date: str = None,
    end_date: str = None,
    table_name: str = DEFAULT_DB_TABLE
) -> int:
    """
    Fetch GSC data and store it into SQLite DB.

    Returns number of rows saved.
    """
    # === Date ===
    today = datetime.today().date()
    if not end_date:
        end_date = (today - relativedelta(days=2)).strftime('%Y-%m-%d')
    if not start_date:
        start_date = (today - relativedelta(months=16)).strftime('%Y-%m-%d')

    if end_date > today.strftime('%Y-%m-%d'):
        logging.warning(f"⚠️ end_date lies in the future ({end_date}). Setting will be for ({today})")
        end_date = today.strftime('%Y-%m-%d')

    dims = dimensions if dimensions else DEFAULT_DIMENSIONS

    # === Auth ===
    service = authorize_creds(creds_path, token_path)

    # === SQLite Setup ===
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()


    cursor.execute(f'''
        CREATE TABLE IF NOT EXISTS {table_name} (
            country TEXT,
            device TEXT,
            query TEXT,
            page TEXT,
            date TEXT,
            clicks INTEGER,
            impressions INTEGER,
            ctr REAL,
            position REAL,
            UNIQUE(country, device, query, page, date) ON CONFLICT IGNORE
        )
    ''')
    conn.commit()

    # === Request setup ===
    request_body = {
        'startDate': start_date,
        'endDate': end_date,
        'dimensions': dims,
        'rowLimit': 15000
    }

    # === Fetching Data ===
    total_rows = 0
    start_row = 0

    while True:
        request_body['startRow'] = start_row
        response = execute_request(service, site_url, request_body)

        if "rows" not in response or not response["rows"]:
            logging.info("ℹ️ No more rows found or empty response. Breaking fetching loop.")
            break

        batch = []
        for row in response["rows"]:
            keys = row.get("keys", [])
            metrics = [row.get(k) for k in ['clicks', 'impressions', 'ctr', 'position']]

            if len(keys) == len(dims):
                batch.append(tuple(keys + metrics))
            else:
                logging.warning(f"❗ Unexpected number of dimensions. Skipping row: {row}")


        cursor.executemany(f'''
            INSERT OR IGNORE INTO {table_name} ({", ".join(dims)}, clicks, impressions, ctr, position)
            VALUES ({','.join(['?'] * (len(dims) + 4))})
        ''', batch)
        conn.commit()

        total_rows += len(batch)
        logging.info(f"📡 Batch fetched: {len(batch)}, total: {total_rows}")

        if len(batch) < request_body['rowLimit']:
            logging.info(f"✅ Last batch of data ({len(batch)} rows) fetched. Completing request.")
            break


        start_row += request_body['rowLimit']

    conn.close()
    return total_rows


def fetch_search_analytics(
    site_url: str,
    creds_path: str,
    token_path: str,
    start_date: str,
    end_date: str,
    search_type: str = "web",
    scope: str = "generativeAi",
    dimensions: list[str] = None,
    row_limit: int = 1000,
) -> list[dict]:
    """
    Fetch Google Search Console search analytics data and return as a list of dicts.

    Unlike fetch_and_store_gsc_data(), this function does not write to SQLite.
    It is intended for direct programmatic access, including Generative AI reporting.

    Args:
        site_url:    GSC property URL (e.g. 'sc-domain:example.com').
        creds_path:  Path to the OAuth client secrets JSON file.
        token_path:  Path to the OAuth token pickle file.
        start_date:  Start date in YYYY-MM-DD format (required, no default).
        end_date:    End date in YYYY-MM-DD format (required, no default).
        search_type: GSC search type. One of: web, webMultimodal, discover,
                     news, image, video, googleNews. Default: "web".
                     Only "web", "webMultimodal", and "discover" support
                     scope="generativeAi".
        scope:       Reporting scope. "generativeAi" (default) returns
                     performance in generative AI features only.
                     "overall" returns standard search analytics.
                     Generative AI data is available from 2026-05-18 onwards.
        dimensions:  List of dimensions to group by. Default for generativeAi
                     scope: ["page", "country", "device"].
                     The "query" dimension is not supported with
                     scope="generativeAi".
        row_limit:   Rows per API request (1–25000). Default: 1000.

    Returns:
        List of dicts. Each dict contains dimension key-value pairs plus
        "clicks", "impressions", "ctr", and "position". For
        scope="generativeAi" or search_type="discover"/"googleNews",
        "position" is always None (the API does not provide it).

    Raises:
        ValueError:   For invalid parameters or unsupported type/scope
                      combinations. Raised before any API call is made.
        RuntimeError: For API transport failures or Google API errors.
                      Raised immediately; partial results are not returned.
    """
    # --- Validate before any I/O ---
    if scope not in _VALID_SCOPES:
        raise ValueError(
            f"scope must be one of {sorted(_VALID_SCOPES)}, got {scope!r}"
        )
    if search_type not in _ALL_TYPES:
        raise ValueError(
            f"search_type must be one of {sorted(_ALL_TYPES)}, got {search_type!r}"
        )
    if scope == "generativeAi" and search_type not in _AI_SUPPORTED_TYPES:
        raise ValueError(
            f"search_type {search_type!r} is not supported with scope='generativeAi'. "
            f"Supported types: {sorted(_AI_SUPPORTED_TYPES)}"
        )
    if not (_MIN_ROW_LIMIT <= row_limit <= _MAX_ROW_LIMIT):
        raise ValueError(
            f"row_limit must be between {_MIN_ROW_LIMIT} and {_MAX_ROW_LIMIT}, got {row_limit}"
        )

    dims = dimensions if dimensions is not None else list(_DEFAULT_AI_DIMENSIONS)

    if len(dims) != len(set(dims)):
        raise ValueError(f"dimensions contains duplicates: {dims}")
    if scope == "generativeAi" and "query" in dims:
        raise ValueError(
            "'query' dimension is not supported with scope='generativeAi'"
        )

    try:
        start = datetime.strptime(start_date, "%Y-%m-%d").date()
        end = datetime.strptime(end_date, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(
            f"Dates must be in YYYY-MM-DD format: {exc}"
        ) from exc
    if start > end:
        raise ValueError(
            f"start_date ({start_date}) must not be after end_date ({end_date})"
        )

    # --- Auth ---
    service = authorize_creds(creds_path, token_path)

    # --- Pagination ---
    position_available = (
        scope != "generativeAi" and search_type not in _NO_POSITION_TYPES
    )
    results: list[dict] = []
    start_row = 0
    max_pages = 10_000  # finite guard against infinite loops

    for _ in range(max_pages):
        request_body = {
            "startDate": start_date,
            "endDate": end_date,
            "type": search_type,
            "scope": scope,
            "dimensions": dims,
            "rowLimit": row_limit,
            "startRow": start_row,
        }

        try:
            response = service.searchanalytics().query(
                siteUrl=site_url,
                body=request_body,
            ).execute()
        except Exception as exc:
            raise RuntimeError(
                f"GSC API request failed at startRow={start_row}: {exc}"
            ) from exc

        rows = response.get("rows") or []
        if not rows:
            break

        for row in rows:
            keys = row.get("keys", [])
            entry: dict = dict(zip(dims, keys))
            entry["clicks"] = row.get("clicks")
            entry["impressions"] = row.get("impressions")
            entry["ctr"] = row.get("ctr")
            entry["position"] = row.get("position") if position_available else None
            results.append(entry)

        if len(rows) < row_limit:
            break

        start_row += row_limit

    return results