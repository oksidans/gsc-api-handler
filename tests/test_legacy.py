"""
Characterization tests for gsc_api_handler v1.0.5 legacy behavior.

These tests freeze the observable contract of the v1.0.5 public API
before any v1.1.0 changes are made. Assertions must NOT be altered
to accommodate unintended regressions.

Known baseline defect (DO NOT MASK):
  authorize_creds is listed in __all__ but not imported in __init__.py,
  so `from gsc_api_handler import authorize_creds` raises ImportError.
  This is documented here and fixed in v1.1.0.
"""

import inspect
import sqlite3
import tempfile
import os
from unittest.mock import MagicMock, patch, call
import pytest


# ---------------------------------------------------------------------------
# Public imports
# ---------------------------------------------------------------------------

class TestPublicImports:
    def test_fetch_and_store_gsc_data_importable(self):
        from gsc_api_handler import fetch_and_store_gsc_data
        assert callable(fetch_and_store_gsc_data)

    def test_all_declares_fetch_and_store(self):
        import gsc_api_handler
        assert "fetch_and_store_gsc_data" in gsc_api_handler.__all__

    def test_all_declares_authorize_creds(self):
        """__all__ lists authorize_creds but it is not importable — known v1.0.5 defect."""
        import gsc_api_handler
        assert "authorize_creds" in gsc_api_handler.__all__

    def test_authorize_creds_importable(self):
        """v1.0.5 defect fixed in v1.1.0: authorize_creds is now importable from the package."""
        from gsc_api_handler import authorize_creds  # noqa: F401
        assert callable(authorize_creds)


# ---------------------------------------------------------------------------
# fetch_and_store_gsc_data — signature and defaults
# ---------------------------------------------------------------------------

class TestLegacySignature:
    def _sig(self):
        from gsc_api_handler import fetch_and_store_gsc_data
        return inspect.signature(fetch_and_store_gsc_data)

    def test_positional_args_order(self):
        params = list(self._sig().parameters.keys())
        assert params[:4] == ["site_url", "db_path", "creds_path", "token_path"]

    def test_dimensions_default_none(self):
        assert self._sig().parameters["dimensions"].default is None

    def test_start_date_default_none(self):
        assert self._sig().parameters["start_date"].default is None

    def test_end_date_default_none(self):
        assert self._sig().parameters["end_date"].default is None

    def test_table_name_default(self):
        assert self._sig().parameters["table_name"].default == "gsc_data"

    def test_returns_int(self):
        from gsc_api_handler.fetcher import fetch_and_store_gsc_data
        hint = inspect.get_annotations(fetch_and_store_gsc_data)
        assert hint.get("return") is int


# ---------------------------------------------------------------------------
# Legacy API request construction
# ---------------------------------------------------------------------------

DEFAULT_DIMS = ["country", "device", "query", "page", "date"]


def _make_service(rows=None, row_limit=15000):
    """Return a mock GSC service that yields one page of rows then stops."""
    response = {}
    if rows is not None:
        response["rows"] = rows
    service = MagicMock()
    service.searchanalytics().query().execute.return_value = response
    return service


class TestLegacyRequestConstruction:
    def _run(self, site_url="sc-domain:example.com", db_path=None, **kwargs):
        from gsc_api_handler.fetcher import fetch_and_store_gsc_data
        from gsc_api_handler.auth import authorize_creds

        with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as f:
            db = db_path or f.name

        service = _make_service(rows=[])

        with patch("gsc_api_handler.fetcher.authorize_creds", return_value=service), \
             patch("gsc_api_handler.fetcher.execute_request", return_value={}) as mock_exec:
            fetch_and_store_gsc_data(
                site_url=site_url,
                db_path=db,
                creds_path="fake.json",
                token_path="fake.pickle",
                **kwargs,
            )
        os.unlink(db)
        return mock_exec

    def test_default_dimensions_in_request(self):
        mock_exec = self._run()
        body = mock_exec.call_args[0][2]
        assert body["dimensions"] == DEFAULT_DIMS

    def test_custom_dimensions_respected(self):
        mock_exec = self._run(dimensions=["query", "page"])
        body = mock_exec.call_args[0][2]
        assert body["dimensions"] == ["query", "page"]

    def test_explicit_dates_passed_through(self):
        mock_exec = self._run(start_date="2024-01-01", end_date="2024-01-31")
        body = mock_exec.call_args[0][2]
        assert body["startDate"] == "2024-01-01"
        assert body["endDate"] == "2024-01-31"

    def test_row_limit_is_15000(self):
        mock_exec = self._run()
        body = mock_exec.call_args[0][2]
        assert body["rowLimit"] == 15000

    def test_site_url_passed_to_execute(self):
        mock_exec = self._run(site_url="sc-domain:mysite.com")
        assert mock_exec.call_args[0][1] == "sc-domain:mysite.com"


# ---------------------------------------------------------------------------
# Legacy SQLite schema and writes
# ---------------------------------------------------------------------------

class TestLegacySQLite:
    def _fetch(self, rows, table_name="gsc_data", dimensions=None):
        from gsc_api_handler.fetcher import fetch_and_store_gsc_data

        dims = dimensions or DEFAULT_DIMS
        with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as f:
            db = f.name

        response = {"rows": rows} if rows else {}

        with patch("gsc_api_handler.fetcher.authorize_creds", return_value=MagicMock()), \
             patch("gsc_api_handler.fetcher.execute_request", return_value=response):
            count = fetch_and_store_gsc_data(
                site_url="sc-domain:example.com",
                db_path=db,
                creds_path="fake.json",
                token_path="fake.pickle",
                dimensions=dims,
                start_date="2024-01-01",
                end_date="2024-01-31",
                table_name=table_name,
            )

        conn = sqlite3.connect(db)
        cursor = conn.cursor()
        cursor.execute(f"SELECT * FROM {table_name}")
        saved = cursor.fetchall()
        columns = [d[0] for d in cursor.description]
        conn.close()
        os.unlink(db)
        return count, saved, columns

    def test_schema_columns_default(self):
        _, _, columns = self._fetch([])
        assert columns == ["country", "device", "query", "page", "date",
                           "clicks", "impressions", "ctr", "position"]

    def test_row_stored_correctly(self):
        rows = [{"keys": ["US", "desktop", "python seo", "https://x.com/", "2024-01-01"],
                 "clicks": 10, "impressions": 200, "ctr": 0.05, "position": 3.2}]
        count, saved, _ = self._fetch(rows)
        assert count == 1
        assert len(saved) == 1
        assert saved[0] == ("US", "desktop", "python seo", "https://x.com/", "2024-01-01",
                            10, 200, 0.05, 3.2)

    def test_empty_response_stores_nothing(self):
        count, saved, _ = self._fetch([])
        assert count == 0
        assert saved == []

    def test_duplicate_ignored(self):
        """UNIQUE constraint: duplicate key combination is silently ignored."""
        row = {"keys": ["US", "desktop", "seo", "https://x.com/", "2024-01-01"],
               "clicks": 1, "impressions": 10, "ctr": 0.1, "position": 1.0}
        from gsc_api_handler.fetcher import fetch_and_store_gsc_data

        with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as f:
            db = f.name

        resp = {"rows": [row]}
        with patch("gsc_api_handler.fetcher.authorize_creds", return_value=MagicMock()), \
             patch("gsc_api_handler.fetcher.execute_request", return_value=resp):
            fetch_and_store_gsc_data(
                "sc-domain:example.com", db, "fake.json", "fake.pickle",
                start_date="2024-01-01", end_date="2024-01-31",
            )

        # Second call — same data, should not duplicate
        with patch("gsc_api_handler.fetcher.authorize_creds", return_value=MagicMock()), \
             patch("gsc_api_handler.fetcher.execute_request", return_value=resp):
            fetch_and_store_gsc_data(
                "sc-domain:example.com", db, "fake.json", "fake.pickle",
                start_date="2024-01-01", end_date="2024-01-31",
            )

        conn = sqlite3.connect(db)
        rows_in_db = conn.execute("SELECT COUNT(*) FROM gsc_data").fetchone()[0]
        conn.close()
        os.unlink(db)
        assert rows_in_db == 1

    def test_custom_table_name(self):
        rows = [{"keys": ["US", "desktop", "q", "https://x.com/", "2024-01-01"],
                 "clicks": 1, "impressions": 1, "ctr": 1.0, "position": 1.0}]
        count, saved, _ = self._fetch(rows, table_name="custom_table")
        assert count == 1


# ---------------------------------------------------------------------------
# Legacy pagination
# ---------------------------------------------------------------------------

class TestLegacyPagination:
    def _run_paginated(self, pages):
        """pages: list of row-lists. Each becomes one API response page."""
        from gsc_api_handler.fetcher import fetch_and_store_gsc_data

        call_count = 0
        row_limit = 15000

        def fake_execute(service, site_url, body):
            nonlocal call_count
            if call_count < len(pages):
                result = {"rows": pages[call_count]}
            else:
                result = {}
            call_count += 1
            return result

        with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as f:
            db = f.name

        with patch("gsc_api_handler.fetcher.authorize_creds", return_value=MagicMock()), \
             patch("gsc_api_handler.fetcher.execute_request", side_effect=fake_execute):
            count = fetch_and_store_gsc_data(
                "sc-domain:example.com", db, "fake.json", "fake.pickle",
                start_date="2024-01-01", end_date="2024-01-31",
            )

        os.unlink(db)
        return count, call_count

    def _make_rows(self, n):
        return [
            {"keys": ["US", "desktop", f"q{i}", "https://x.com/", "2024-01-01"],
             "clicks": i, "impressions": i * 10, "ctr": 0.1, "position": float(i)}
            for i in range(n)
        ]

    def test_single_partial_page_stops(self):
        """A page with fewer rows than rowLimit ends pagination."""
        count, calls = self._run_paginated([self._make_rows(5)])
        assert count == 5
        assert calls == 1

    def test_full_page_fetches_next(self):
        """A full page (15000 rows) triggers a second request."""
        full_page = self._make_rows(15000)
        partial_page = self._make_rows(3)
        count, calls = self._run_paginated([full_page, partial_page])
        assert count == 15003
        assert calls == 2

    def test_empty_response_terminates(self):
        count, calls = self._run_paginated([[]])
        assert count == 0
        assert calls == 1


# ---------------------------------------------------------------------------
# Legacy error handling (documents the swallowing behavior)
# ---------------------------------------------------------------------------

class TestLegacyErrorHandling:
    def test_api_exception_returns_empty_dict_treated_as_no_rows(self):
        """
        execute_request catches all exceptions and returns {}.
        fetch_and_store_gsc_data treats {} as no rows and returns 0.
        This is the known legacy behavior — it makes failures silent.
        """
        from gsc_api_handler.utils import execute_request

        service = MagicMock()
        service.searchanalytics().query().execute.side_effect = Exception("API error")
        result = execute_request(service, "sc-domain:example.com", {})
        assert result == {}

    def test_fetch_returns_zero_on_api_failure(self):
        from gsc_api_handler.fetcher import fetch_and_store_gsc_data

        with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as f:
            db = f.name

        service = MagicMock()
        service.searchanalytics().query().execute.side_effect = Exception("network error")

        with patch("gsc_api_handler.fetcher.authorize_creds", return_value=service):
            count = fetch_and_store_gsc_data(
                "sc-domain:example.com", db, "fake.json", "fake.pickle",
                start_date="2024-01-01", end_date="2024-01-31",
            )

        os.unlink(db)
        # Legacy behavior: silently treats exception as empty result
        assert count == 0
