"""Freezes the v1.1.0 public functions: signatures, defaults and semantics.

Several assertions record known defects on purpose. They must change only
together with an explicit decision to change legacy behaviour.
"""

import inspect
import sqlite3
from unittest.mock import MagicMock, patch

import pytest

import gsc_api_handler
from gsc_api_handler import (
    authorize_creds,
    fetch_and_store_gsc_data,
    fetch_search_analytics,
)

REQUIRED = inspect.Parameter.empty


def _signature(function):
    signature = inspect.signature(function)
    assert all(
        p.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        for p in signature.parameters.values()
    )
    return [(p.name, p.default, p.annotation) for p in signature.parameters.values()]


def test_fetch_search_analytics_signature():
    assert _signature(fetch_search_analytics) == [
        ("site_url", REQUIRED, str),
        ("creds_path", REQUIRED, str),
        ("token_path", REQUIRED, str),
        ("start_date", REQUIRED, str),
        ("end_date", REQUIRED, str),
        ("search_type", "web", str),
        ("scope", "generativeAi", str),
        ("dimensions", None, list[str]),
        ("row_limit", 1000, int),
    ]
    assert inspect.signature(fetch_search_analytics).return_annotation == list[dict]


def test_fetch_and_store_signature():
    assert _signature(fetch_and_store_gsc_data) == [
        ("site_url", REQUIRED, str),
        ("db_path", REQUIRED, str),
        ("creds_path", REQUIRED, str),
        ("token_path", REQUIRED, str),
        ("dimensions", None, list[str]),
        ("start_date", None, str),
        ("end_date", None, str),
        ("table_name", "gsc_data", str),
    ]
    assert inspect.signature(fetch_and_store_gsc_data).return_annotation is int


def test_authorize_creds_signature():
    from gsc_api_handler import auth

    assert _signature(authorize_creds) == [
        ("creds_path", auth.DEFAULT_CREDS_PATH, str),
        ("token_path", auth.DEFAULT_TOKEN_PATH, str),
    ]


def test_v110_exports_remain():
    assert {
        "authorize_creds", "fetch_and_store_gsc_data", "fetch_search_analytics"
    } <= set(gsc_api_handler.__all__)
    assert all(hasattr(gsc_api_handler, name) for name in gsc_api_handler.__all__)


def _service(*responses):
    service = MagicMock()
    query = service.searchanalytics.return_value.query
    query.return_value.execute.side_effect = list(responses)
    return service, query


def _legacy_fetch(*responses, **kwargs):
    service, query = _service(*responses)
    with patch("gsc_api_handler.fetcher.authorize_creds", return_value=service):
        result = fetch_search_analytics(
            "sc-domain:example.com", "c", "t", "2026-06-01", "2026-06-02", **kwargs
        )
    return result, query


def test_fetch_search_analytics_exact_body():
    result, query = _legacy_fetch({})
    assert result == []
    query.assert_called_once_with(siteUrl="sc-domain:example.com", body={
        "startDate": "2026-06-01", "endDate": "2026-06-02", "type": "web",
        "scope": "generativeAi", "dimensions": ["page", "country", "device"],
        "rowLimit": 1000, "startRow": 0,
    })


def test_defect_error_body_with_success_status_is_empty():
    assert _legacy_fetch({"error": {"code": 403}})[0] == []


def test_defect_short_keys_are_accepted():
    row = {"keys": ["p"], "clicks": "bad"}
    assert _legacy_fetch({"rows": [row]})[0] == [
        {"page": "p", "clicks": "bad", "impressions": None, "ctr": None, "position": None}
    ]


def _legacy_store(tmp_path, *responses):
    service, query = _service(*responses)
    db = tmp_path / "gsc.sqlite"
    with patch("gsc_api_handler.fetcher.authorize_creds", return_value=service):
        count = fetch_and_store_gsc_data(
            "sc-domain:example.com", str(db), "c", "t",
            start_date="2026-06-01", end_date="2026-06-02",
        )
    with sqlite3.connect(db) as connection:
        stored = connection.execute("SELECT COUNT(*) FROM gsc_data").fetchone()[0]
    return count, stored, query


def _full_page():
    return [
        {"keys": ["usa", "MOBILE", f"q{i}", "p", "2026-06-01"],
         "clicks": 1, "impressions": 2, "ctr": 0.5, "position": 1.0}
        for i in range(15000)
    ]


def test_fetch_and_store_exact_body(tmp_path):
    count, _, query = _legacy_store(tmp_path, {})
    assert count == 0
    query.assert_called_once_with(siteUrl="sc-domain:example.com", body={
        "startDate": "2026-06-01", "endDate": "2026-06-02",
        "dimensions": ["country", "device", "query", "page", "date"],
        "rowLimit": 15000, "startRow": 0,
    })


def test_defect_store_reports_partial_data_after_page_failure(tmp_path):
    count, stored, _ = _legacy_store(
        tmp_path, {"rows": _full_page()}, Exception("network")
    )
    assert count == stored == 15000


def test_defect_store_stops_early_when_a_row_is_skipped(tmp_path):
    page = _full_page()
    page[0] = {"keys": ["usa"]}
    count, _, query = _legacy_store(tmp_path, {"rows": page}, {"rows": _full_page()})
    assert count == 14999
    assert query.call_count == 1


def test_authorize_creds_still_uses_the_interactive_flow(tmp_path):
    credentials = {"token": "synthetic"}  # picklable stand-in
    with patch("gsc_api_handler.auth.InstalledAppFlow") as flow, \
         patch("gsc_api_handler.auth.build") as build:
        flow.from_client_secrets_file.return_value.run_local_server.return_value = credentials
        service = authorize_creds("client.json", str(tmp_path / "token.pickle"))
    assert service is build.return_value
    build.assert_called_once_with(
        "webmasters", "v3", credentials=credentials, cache_discovery=False
    )
    assert (tmp_path / "token.pickle").exists()


@pytest.mark.parametrize("search_type", ["web", "webMultimodal", "discover"])
def test_ai_reporting_types_remain(search_type):
    _, query = _legacy_fetch({}, search_type=search_type)
    assert query.call_args.kwargs["body"]["type"] == search_type
