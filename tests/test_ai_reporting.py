"""
Tests for fetch_search_analytics() — v1.1.0 Generative AI reporting.

API contract (verified against official Google documentation):
  - scope="generativeAi" supported types: web, webMultimodal, discover
  - position is NOT returned for scope="generativeAi"
  - query dimension is NOT supported for scope="generativeAi"
  - Data available from 2026-05-18 only
  - Pagination via startRow / rowLimit (1–25000)
  - API failures must raise, not return empty results
"""

import inspect
import pytest
from unittest.mock import MagicMock, patch, call


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _make_service(pages):
    """
    Return a mock GSC service that serves multiple pages.
    pages: list of row-lists. page[i] is served at call i.
    After all pages are exhausted, returns {}.
    """
    call_count = 0

    def execute():
        nonlocal call_count
        if call_count < len(pages):
            rows = pages[call_count]
            call_count += 1
            if rows:
                return {"rows": rows}
            return {}
        call_count += 1
        return {}

    service = MagicMock()
    service.searchanalytics().query().execute.side_effect = execute
    return service


def _make_rows(n, dims=("page", "country", "device"), base="https://example.com/"):
    return [
        {
            "keys": [f"{base}page{i}", "USA", "DESKTOP"],
            "clicks": float(i),
            "impressions": float(i * 10),
            "ctr": 0.1,
            # position intentionally absent (AI scope omits it)
        }
        for i in range(n)
    ]


def _run(pages=None, **kwargs):
    from gsc_api_handler.fetcher import fetch_search_analytics

    service = _make_service(pages or [[]])

    with patch("gsc_api_handler.fetcher.authorize_creds", return_value=service):
        return fetch_search_analytics(
            site_url="sc-domain:example.com",
            creds_path="fake.json",
            token_path="fake.pickle",
            start_date="2026-06-01",
            end_date="2026-06-30",
            **kwargs,
        )


# ---------------------------------------------------------------------------
# Public import
# ---------------------------------------------------------------------------

class TestPublicExport:
    def test_importable_from_package(self):
        from gsc_api_handler import fetch_search_analytics
        assert callable(fetch_search_analytics)

    def test_in_all(self):
        import gsc_api_handler
        assert "fetch_search_analytics" in gsc_api_handler.__all__


# ---------------------------------------------------------------------------
# Signature
# ---------------------------------------------------------------------------

class TestSignature:
    def _sig(self):
        from gsc_api_handler.fetcher import fetch_search_analytics
        return inspect.signature(fetch_search_analytics)

    def test_required_positional_args(self):
        params = list(self._sig().parameters.keys())
        assert params[:5] == ["site_url", "creds_path", "token_path", "start_date", "end_date"]

    def test_search_type_default_web(self):
        assert self._sig().parameters["search_type"].default == "web"

    def test_scope_default_generativeAi(self):
        assert self._sig().parameters["scope"].default == "generativeAi"

    def test_dimensions_default_none(self):
        assert self._sig().parameters["dimensions"].default is None

    def test_row_limit_default(self):
        assert self._sig().parameters["row_limit"].default == 1000

    def test_returns_list(self):
        from gsc_api_handler.fetcher import fetch_search_analytics
        hint = inspect.get_annotations(fetch_search_analytics)
        assert hint.get("return") == list[dict]


# ---------------------------------------------------------------------------
# Request construction
# ---------------------------------------------------------------------------

class TestRequestConstruction:
    def _capture(self, **kwargs):
        """Run and capture the request body passed to the API."""
        from gsc_api_handler.fetcher import fetch_search_analytics

        captured = []

        service = MagicMock()

        def capture_query(siteUrl, body):
            captured.append((siteUrl, body))
            mock = MagicMock()
            mock.execute.return_value = {}
            return mock

        service.searchanalytics().query.side_effect = capture_query

        with patch("gsc_api_handler.fetcher.authorize_creds", return_value=service):
            fetch_search_analytics(
                site_url="sc-domain:example.com",
                creds_path="fake.json",
                token_path="fake.pickle",
                start_date="2026-06-01",
                end_date="2026-06-30",
                **kwargs,
            )

        return captured

    def test_scope_in_request(self):
        calls = self._capture()
        assert calls[0][1]["scope"] == "generativeAi"

    def test_type_in_request(self):
        calls = self._capture(search_type="web")
        assert calls[0][1]["type"] == "web"

    def test_webMultimodal_type_sent(self):
        calls = self._capture(search_type="webMultimodal")
        assert calls[0][1]["type"] == "webMultimodal"

    def test_discover_type_sent(self):
        calls = self._capture(search_type="discover")
        assert calls[0][1]["type"] == "discover"

    def test_dates_in_request(self):
        calls = self._capture()
        assert calls[0][1]["startDate"] == "2026-06-01"
        assert calls[0][1]["endDate"] == "2026-06-30"

    def test_site_url_in_request(self):
        calls = self._capture()
        assert calls[0][0] == "sc-domain:example.com"

    def test_default_dimensions_exclude_query(self):
        calls = self._capture()
        assert "query" not in calls[0][1]["dimensions"]

    def test_explicit_dimensions_sent(self):
        calls = self._capture(dimensions=["page", "date"])
        assert calls[0][1]["dimensions"] == ["page", "date"]

    def test_row_limit_sent(self):
        calls = self._capture(row_limit=500)
        assert calls[0][1]["rowLimit"] == 500

    def test_start_row_zero_on_first_call(self):
        calls = self._capture()
        assert calls[0][1]["startRow"] == 0

    def test_overall_scope_sent(self):
        calls = self._capture(scope="overall")
        assert calls[0][1]["scope"] == "overall"


# ---------------------------------------------------------------------------
# Validation — unsupported combinations and invalid inputs
# ---------------------------------------------------------------------------

class TestValidation:
    def _raises(self, exc=ValueError, **kwargs):
        with pytest.raises(exc):
            _run(**kwargs)

    def test_news_type_rejected_for_generativeAi(self):
        self._raises(search_type="news", scope="generativeAi")

    def test_image_type_rejected_for_generativeAi(self):
        self._raises(search_type="image", scope="generativeAi")

    def test_video_type_rejected_for_generativeAi(self):
        self._raises(search_type="video", scope="generativeAi")

    def test_googleNews_type_rejected_for_generativeAi(self):
        self._raises(search_type="googleNews", scope="generativeAi")

    def test_invalid_scope_rejected(self):
        self._raises(scope="unknown")

    def test_invalid_type_rejected(self):
        self._raises(search_type="invalid_type")

    def test_query_dimension_rejected_for_generativeAi(self):
        self._raises(dimensions=["query", "page"], scope="generativeAi")

    def test_duplicate_dimensions_rejected(self):
        self._raises(dimensions=["page", "page"])

    def test_row_limit_zero_rejected(self):
        self._raises(row_limit=0)

    def test_row_limit_too_large_rejected(self):
        self._raises(row_limit=25001)

    def test_start_after_end_rejected(self):
        from gsc_api_handler.fetcher import fetch_search_analytics
        with pytest.raises(ValueError):
            with patch("gsc_api_handler.fetcher.authorize_creds", return_value=MagicMock()):
                fetch_search_analytics(
                    "sc-domain:example.com", "fake.json", "fake.pickle",
                    start_date="2026-06-30", end_date="2026-06-01",
                )

    def test_invalid_date_format_rejected(self):
        from gsc_api_handler.fetcher import fetch_search_analytics
        with pytest.raises(ValueError):
            with patch("gsc_api_handler.fetcher.authorize_creds", return_value=MagicMock()):
                fetch_search_analytics(
                    "sc-domain:example.com", "fake.json", "fake.pickle",
                    start_date="01-06-2026", end_date="2026-06-30",
                )

    def test_validation_runs_before_auth(self):
        """Invalid inputs must be rejected before authorize_creds is called."""
        from gsc_api_handler.fetcher import fetch_search_analytics
        auth_called = []

        def fake_auth(*args, **kwargs):
            auth_called.append(True)
            return MagicMock()

        with patch("gsc_api_handler.fetcher.authorize_creds", side_effect=fake_auth):
            with pytest.raises(ValueError):
                fetch_search_analytics(
                    "sc-domain:example.com", "fake.json", "fake.pickle",
                    start_date="2026-06-01", end_date="2026-06-30",
                    scope="invalid_scope",
                )

        assert not auth_called, "authorize_creds should not be called for invalid inputs"


# ---------------------------------------------------------------------------
# Metric normalization and position
# ---------------------------------------------------------------------------

class TestMetricNormalization:
    def test_position_is_none_for_generativeAi_scope(self):
        rows = _make_rows(1)
        result = _run(pages=[rows], scope="generativeAi")
        assert result[0]["position"] is None

    def test_position_is_none_for_discover_regardless_of_scope(self):
        rows = [{"keys": ["https://x.com/"], "clicks": 1.0, "impressions": 10.0, "ctr": 0.1}]
        result = _run(pages=[rows], search_type="discover", scope="generativeAi",
                      dimensions=["page"])
        assert result[0]["position"] is None

    def test_position_returned_for_overall_web(self):
        rows = [{"keys": ["https://x.com/"], "clicks": 1.0, "impressions": 10.0,
                 "ctr": 0.1, "position": 2.5}]
        result = _run(pages=[rows], search_type="web", scope="overall", dimensions=["page"])
        assert result[0]["position"] == 2.5

    def test_clicks_preserved(self):
        rows = [{"keys": ["https://x.com/"], "clicks": 42.0, "impressions": 100.0, "ctr": 0.42}]
        result = _run(pages=[rows], dimensions=["page"])
        assert result[0]["clicks"] == 42.0

    def test_impressions_preserved(self):
        rows = [{"keys": ["https://x.com/"], "clicks": 0.0, "impressions": 999.0, "ctr": 0.0}]
        result = _run(pages=[rows], dimensions=["page"])
        assert result[0]["impressions"] == 999.0

    def test_ctr_preserved(self):
        rows = [{"keys": ["https://x.com/"], "clicks": 1.0, "impressions": 4.0, "ctr": 0.25}]
        result = _run(pages=[rows], dimensions=["page"])
        assert result[0]["ctr"] == 0.25

    def test_missing_optional_metric_is_none(self):
        """API may omit a metric entirely; map to None, not zero."""
        rows = [{"keys": ["https://x.com/"], "impressions": 50.0}]
        result = _run(pages=[rows], dimensions=["page"])
        assert result[0]["clicks"] is None
        assert result[0]["ctr"] is None

    def test_dimension_keys_mapped_by_name(self):
        dims = ["page", "country"]
        rows = [{"keys": ["https://x.com/", "USA"], "clicks": 1.0, "impressions": 1.0, "ctr": 1.0}]
        result = _run(pages=[rows], dimensions=dims)
        assert result[0]["page"] == "https://x.com/"
        assert result[0]["country"] == "USA"


# ---------------------------------------------------------------------------
# Empty and successful responses
# ---------------------------------------------------------------------------

class TestEmptyResponse:
    def test_no_rows_key_returns_empty_list(self):
        result = _run(pages=[[]])
        assert result == []

    def test_empty_rows_list_returns_empty_list(self):
        from gsc_api_handler.fetcher import fetch_search_analytics
        service = MagicMock()
        service.searchanalytics().query().execute.return_value = {"rows": []}
        with patch("gsc_api_handler.fetcher.authorize_creds", return_value=service):
            result = fetch_search_analytics(
                "sc-domain:example.com", "fake.json", "fake.pickle",
                start_date="2026-06-01", end_date="2026-06-30",
            )
        assert result == []


# ---------------------------------------------------------------------------
# Error handling — failures must raise
# ---------------------------------------------------------------------------

class TestErrorHandling:
    def test_api_exception_raises_runtime_error(self):
        from gsc_api_handler.fetcher import fetch_search_analytics
        service = MagicMock()
        service.searchanalytics().query().execute.side_effect = Exception("network failure")

        with patch("gsc_api_handler.fetcher.authorize_creds", return_value=service):
            with pytest.raises(RuntimeError, match="GSC API request failed"):
                fetch_search_analytics(
                    "sc-domain:example.com", "fake.json", "fake.pickle",
                    start_date="2026-06-01", end_date="2026-06-30",
                )

    def test_original_exception_chained(self):
        from gsc_api_handler.fetcher import fetch_search_analytics
        service = MagicMock()
        service.searchanalytics().query().execute.side_effect = Exception("original cause")

        with patch("gsc_api_handler.fetcher.authorize_creds", return_value=service):
            with pytest.raises(RuntimeError) as exc_info:
                fetch_search_analytics(
                    "sc-domain:example.com", "fake.json", "fake.pickle",
                    start_date="2026-06-01", end_date="2026-06-30",
                )
        assert exc_info.value.__cause__ is not None


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------

class TestPagination:
    def test_single_partial_page_returns_all_rows(self):
        rows = _make_rows(5)
        result = _run(pages=[rows], dimensions=["page", "country", "device"])
        assert len(result) == 5

    def test_full_page_triggers_next_request(self):
        from gsc_api_handler.fetcher import fetch_search_analytics

        call_bodies = []

        def capture_query(siteUrl, body):
            call_bodies.append(body.copy())
            mock = MagicMock()
            if len(call_bodies) == 1:
                mock.execute.return_value = {"rows": _make_rows(100)}
            else:
                mock.execute.return_value = {}
            return mock

        service = MagicMock()
        service.searchanalytics().query.side_effect = capture_query

        with patch("gsc_api_handler.fetcher.authorize_creds", return_value=service):
            result = fetch_search_analytics(
                "sc-domain:example.com", "fake.json", "fake.pickle",
                start_date="2026-06-01", end_date="2026-06-30",
                dimensions=["page", "country", "device"],
                row_limit=100,
            )

        assert len(result) == 100
        assert len(call_bodies) == 2
        assert call_bodies[0]["startRow"] == 0
        assert call_bodies[1]["startRow"] == 100

    def test_multi_page_accumulates_all_rows(self):
        page1 = _make_rows(100)
        page2 = _make_rows(50)
        result = _run(pages=[page1, page2], dimensions=["page", "country", "device"],
                      row_limit=100)
        assert len(result) == 150

    def test_empty_subsequent_page_terminates(self):
        page1 = _make_rows(100)
        result = _run(pages=[page1, []], dimensions=["page", "country", "device"],
                      row_limit=100)
        assert len(result) == 100

    def test_no_partial_success_on_mid_pagination_error(self):
        """If the API fails mid-pagination, raise — do not return partial results."""
        from gsc_api_handler.fetcher import fetch_search_analytics

        call_count = [0]
        page1 = _make_rows(100)

        def execute():
            call_count[0] += 1
            if call_count[0] == 1:
                return {"rows": page1}
            raise Exception("network dropped")

        service = MagicMock()
        service.searchanalytics().query().execute.side_effect = execute

        with patch("gsc_api_handler.fetcher.authorize_creds", return_value=service):
            with pytest.raises(RuntimeError):
                fetch_search_analytics(
                    "sc-domain:example.com", "fake.json", "fake.pickle",
                    start_date="2026-06-01", end_date="2026-06-30",
                    dimensions=["page", "country", "device"],
                    row_limit=100,
                )
