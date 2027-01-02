"""fetch_search_analytics_result() with injected fake services."""

import copy
import http.client
import inspect
import json
import logging
import pickle
import socket
import subprocess
import sys
import traceback
from unittest.mock import patch

import google.auth.exceptions
import httplib2
import pytest
import requests
from googleapiclient.errors import HttpError

import gsc_api_handler as gsc
from gsc_api_handler import fetch_search_analytics_result, search_analytics

DIMS = ["country", "device", "query", "page", "date"]


class FakeService:
    """Google-service shape; each script item is a response, exception or callable."""

    def __init__(self, *script):
        self.script = list(script)
        self.calls = []
        self.retries = []

    def searchanalytics(self):
        return self

    def query(self, siteUrl, body):
        self.calls.append((siteUrl, body))
        return self

    def execute(self, num_retries=None):
        self.retries.append(num_retries)
        item = self.script.pop(0)
        if callable(item) and not isinstance(item, type):
            item = item()
        if isinstance(item, Exception):
            raise item
        return item


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(search_analytics, "_clock", fake)
    return fake


def row(*keys, **metrics):
    return {"keys": list(keys),
            **{"clicks": 1.0, "impressions": 4.0, "ctr": 0.25, "position": 2.5, **metrics}}


def rows(n, start=0):
    return [row(f"p{start + i}") for i in range(n)]


def without(mapping, key):
    return {k: v for k, v in mapping.items() if k != key}


def fetch(*script, service=None, **kwargs):
    service = service or FakeService(*script)
    args = {"start_date": "2026-06-01", "end_date": "2026-06-02", "scope": "overall",
            "search_type": "web", "dimensions": ["page"], "service": service, **kwargs}
    return fetch_search_analytics_result("sc-domain:example.com", **args)


def fails(error, *script, **kwargs):
    with pytest.raises(error) as info:
        fetch(*script, **kwargs)
    assert type(info.value) is error
    assert info.value.__cause__ is None and info.value.__context__ is None
    return info.value


def http_error(status, body=b""):
    if not isinstance(body, bytes):
        body = json.dumps(body).encode()
    return HttpError(httplib2.Response({"status": status}), body)


def google_error(status, reason):
    return http_error(status, {"error": {
        "code": status, "message": "m", "errors": [{"reason": reason, "message": "m"}]}})


# --- contract ---------------------------------------------------------------

def test_signature():
    parameters = inspect.signature(fetch_search_analytics_result).parameters
    empty = inspect.Parameter.empty
    assert {n: p.default for n, p in parameters.items()} == {
        "site_url": empty, "start_date": empty, "end_date": empty, "scope": empty,
        "search_type": empty, "dimensions": empty, "credentials": None, "service": None,
        "data_state": "final", "aggregation_type": None, "dimension_filter_groups": None,
        "row_limit": 25_000, "max_pages": 100, "request_timeout": 60.0, "deadline": 600.0,
    }
    kinds = [p.kind for p in parameters.values()]
    assert kinds[0] is inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert set(kinds[1:]) == {inspect.Parameter.KEYWORD_ONLY}


def test_exports_and_hierarchy():
    assert gsc.__version__ == "1.2.0"
    errors = [getattr(gsc, n) for n in gsc.__all__ if n.endswith("Error")]
    assert len(errors) == 14
    assert all(issubclass(e, gsc.SearchAnalyticsError) for e in errors)
    assert issubclass(gsc.SearchAnalyticsError, RuntimeError)
    assert issubclass(gsc.InvalidRequestError, ValueError)
    categories = [e.category for e in errors if e is not gsc.SearchAnalyticsError]
    assert len(set(categories)) == 13


# --- success ----------------------------------------------------------------

def test_consumer_configuration():
    service = FakeService({
        "rows": [row("usa", "MOBILE", "q", "https://e.com/", "2026-06-01")],
        "responseAggregationType": "byPage"})
    result = fetch(service=service, dimensions=DIMS)
    assert service.calls == [("sc-domain:example.com", {
        "startDate": "2026-06-01", "endDate": "2026-06-02", "type": "web",
        "scope": "overall", "dimensions": DIMS, "dataState": "final",
        "rowLimit": 25000, "startRow": 0})]
    assert service.retries == [0]
    assert result.rows == [{
        "country": "usa", "device": "MOBILE", "query": "q", "page": "https://e.com/",
        "date": "2026-06-01", "clicks": 1.0, "impressions": 4.0, "ctr": 0.25,
        "position": 2.5}]
    assert (result.row_count, result.page_count, result.request_count) == (1, 1, 1)
    assert result.completion_reason == "short_page"
    assert result.response_aggregation_type == "byPage"
    assert result.aggregation_type_consistent
    assert result.unavailable_metrics == ()
    assert result.library_version == "1.2.0"
    assert result.context.dimensions == tuple(DIMS)
    assert result.context.aggregation_type is None


@pytest.mark.parametrize("response", [{}, {"rows": []}])
def test_successful_empty_result(response):
    result = fetch(response)
    assert result.rows == []
    assert (result.row_count, result.page_count, result.request_count) == (0, 1, 1)
    assert result.completion_reason == "empty_page"


def test_date_only_request_is_not_extended():
    service = FakeService({"rows": [row("2026-06-01")]})
    result = fetch(service=service, dimensions=["date"])
    body = service.calls[0][1]
    assert body["dimensions"] == ["date"]
    assert "dimensionFilterGroups" not in body and "aggregationType" not in body
    assert result.rows[0]["date"] == "2026-06-01"


@pytest.mark.parametrize("extra", [{}, {"keys": []}])
def test_ungrouped_request(extra):
    service = FakeService({"rows": [{**without(row(), "keys"), **extra}]})
    result = fetch(service=service, dimensions=[])
    assert service.calls[0][1]["dimensions"] == []
    assert result.rows == [
        {"clicks": 1.0, "impressions": 4.0, "ctr": 0.25, "position": 2.5}]


@pytest.mark.parametrize("scope,search_type", [
    ("generativeAi", "web"), ("generativeAi", "webMultimodal"),
    ("generativeAi", "discover"), ("overall", "discover"), ("overall", "googleNews")])
def test_position_is_never_manufactured(scope, search_type):
    service = FakeService({"rows": [without(row("p"), "position")]})
    result = fetch(service=service, scope=scope, search_type=search_type)
    assert service.calls[0][1]["scope"] == scope
    assert service.calls[0][1]["type"] == search_type
    assert result.rows[0]["position"] is None
    assert result.unavailable_metrics == ("position",)


def test_web_multimodal_overall_has_position():
    assert fetch({"rows": [row("p")]}, search_type="webMultimodal").rows[0]["position"] == 2.5


def test_optional_parameters_are_sent_unchanged():
    filters = [{"groupType": "and",
                "filters": [{"dimension": "page", "operator": "contains", "expression": "x"}],
                "filterLists": [{"dimension": "country", "expressions": ["usa", "fra"]}]}]
    service = FakeService({})
    result = fetch(service=service, data_state="all", aggregation_type="byPage",
                   dimension_filter_groups=filters, row_limit=7)
    body = service.calls[0][1]
    assert (body["dataState"], body["aggregationType"], body["rowLimit"]) == ("all", "byPage", 7)
    assert body["dimensionFilterGroups"] == filters
    assert result.context.data_state == "all"
    # Requested type is never copied into the returned one.
    assert result.context.aggregation_type == "byPage"
    assert result.response_aggregation_type is None
    assert result.response_aggregation_type_status == "absent"


def test_context_is_a_snapshot():
    dims = ["page"]
    filters = [{"filters": [{"dimension": "country", "expression": "usa"}]}]
    metadata = {"first_incomplete_date": "2026-06-02", "x": {"y": [1]}}
    original = copy.deepcopy((filters, metadata))
    result = fetch({"metadata": metadata}, dimensions=dims, dimension_filter_groups=filters)
    dims.append("date")
    filters[0]["filters"][0]["expression"] = "changed"
    metadata["x"]["y"].append(2)
    assert result.context.dimensions == ("page",)
    assert (result.context.dimension_filter_groups, result.metadata.pages[0]) == original


def test_service_cannot_change_the_context():
    filters = [{"filters": [{"dimension": "country", "expression": "usa"}]}]
    service = FakeService({"rows": rows(1)}, {})
    result = fetch(service=service, dimension_filter_groups=filters, row_limit=1)
    service.calls[0][1]["dimensionFilterGroups"][0]["filters"].clear()
    assert result.context.dimension_filter_groups == filters


def test_to_dict_is_json_compatible_and_independent():
    result = fetch({"rows": [row("p")], "metadata": {"first_incomplete_date": "2026-06-02"}},
                   data_state="all")
    data = result.to_dict()
    assert json.loads(json.dumps(data, allow_nan=False)) == data
    assert data["context"]["dimensions"] == ["page"]
    assert data["metadata"]["first_incomplete_date"] == "2026-06-02"
    assert data["aggregation_type_consistent"] is False
    data["rows"][0]["page"] = "changed"
    data["metadata"]["pages"][0].clear()
    assert result.rows[0]["page"] == "p" and result.metadata.pages[0]


def test_limitations():
    def codes(**kwargs):
        return set(fetch({}, **kwargs).limitations)
    base = {"top_rows_only", "daily_row_cap", "no_snapshot_consistency"}
    assert codes(dimensions=["date"]) == base
    assert codes(dimensions=["page"]) == base | {"detail_rows_dropped"}
    assert codes(dimensions=["date"], data_state="all", scope="generativeAi") == base | {
        "incomplete_recent_data", "generative_ai_start_date"}
    assert base | codes(scope="generativeAi", data_state="all") == set(gsc.SOURCE_LIMITATIONS)


# --- pagination and counters ------------------------------------------------

def test_full_page_then_empty_page():
    service = FakeService({"rows": rows(3)}, {"rows": []})
    result = fetch(service=service, row_limit=3)
    assert [c[1]["startRow"] for c in service.calls] == [0, 3]
    assert (result.row_count, result.page_count, result.request_count) == (3, 2, 2)
    assert result.completion_reason == "empty_page"


def test_full_pages_then_short_page():
    result = fetch({"rows": rows(2)}, {"rows": rows(2, 2)}, {"rows": rows(1, 4)}, row_limit=2)
    assert [r["page"] for r in result.rows] == ["p0", "p1", "p2", "p3", "p4"]
    assert (result.page_count, result.request_count) == (3, 3)
    assert result.completion_reason == "short_page"


def test_repeated_rows_are_not_deduplicated():
    assert fetch({"rows": rows(2)}, {"rows": rows(1)}, row_limit=2).row_count == 3


def test_max_pages_exhaustion():
    error = fails(gsc.IncompletePaginationError, {"rows": rows(2)}, {"rows": rows(2)},
                  row_limit=2, max_pages=2)
    assert (error.request_count, error.page_count, error.rows_retrieved) == (2, 2, 4)
    assert error.start_row == 4


def test_short_page_at_max_pages_is_complete():
    assert fetch({"rows": rows(2)}, {"rows": rows(1)}, row_limit=2, max_pages=2).row_count == 3


def test_failed_second_page():
    service = FakeService({"rows": rows(2)}, google_error(503, "backendError"))
    error = fails(gsc.GoogleServerError, service=service, row_limit=2)
    assert (error.request_count, error.page_count, error.rows_retrieved,
            error.start_row) == (2, 1, 2, 2)
    assert len(service.calls) == 2  # no retry


@pytest.mark.parametrize("stage", ["resource", "query", "execute_lookup", "execute"])
def test_request_count_starts_at_execution_boundary(stage):
    class Service:
        def searchanalytics(self):
            if stage == "resource":
                raise RuntimeError("resource failed")
            return self

        def query(self, **kwargs):
            if stage == "query":
                raise RuntimeError("query failed")
            return self

        @property
        def execute(self):
            if stage == "execute_lookup":
                raise RuntimeError("execute unavailable")
            def start(**kwargs):
                raise RuntimeError("execution failed")
            return start

    error = fails(gsc.UnknownApiError, service=Service())
    assert (error.request_count, error.page_count, error.rows_retrieved) == (
        1 if stage == "execute" else 0, 0, 0
    )


def test_request_count_after_success_and_intermediate_failure():
    service = FakeService({"rows": rows(1)}, RuntimeError("execution failed"))
    error = fails(gsc.UnknownApiError, service=service, row_limit=1)
    assert (error.request_count, error.page_count, error.rows_retrieved,
            error.start_row) == (2, 1, 1, 1)
    assert fetch({}).request_count == 1


def test_malformed_second_page_is_not_counted():
    error = fails(gsc.MalformedResponseError, {"rows": rows(2)},
                  {"rows": [row("p"), {"keys": ["p"]}]}, row_limit=2)
    assert (error.request_count, error.page_count, error.rows_retrieved) == (2, 1, 2)


def test_more_rows_than_requested_rejected():
    assert fails(gsc.MalformedResponseError, {"rows": rows(3)}, row_limit=2).page_count == 0


# --- deadline ---------------------------------------------------------------

def _advance(clock, seconds, item):
    def step():
        clock.now += seconds
        return item
    return step


def test_deadline_between_pages(clock):
    service = FakeService(_advance(clock, 6, {"rows": rows(1)}),
                          _advance(clock, 6, {"rows": rows(1)}), {})
    error = fails(gsc.DeadlineExceededError, service=service, row_limit=1, deadline=10)
    assert len(service.calls) == 2
    assert (error.request_count, error.page_count, error.rows_retrieved) == (2, 1, 1)


def test_late_complete_response_is_not_returned(clock):
    fails(gsc.DeadlineExceededError, _advance(clock, 10, {}), deadline=10)


def test_deadline_checked_before_returning(clock, monkeypatch):
    original = search_analytics._consolidate_metadata

    def slow(pages):
        clock.now += 10
        return original(pages)

    monkeypatch.setattr(search_analytics, "_consolidate_metadata", slow)
    assert fails(gsc.DeadlineExceededError, {}, deadline=10).page_count == 1


def test_timeout_is_distinct_from_deadline(clock):
    fails(gsc.RequestTimeoutError, _advance(clock, 1, socket.timeout()), deadline=10)
    fails(gsc.DeadlineExceededError, _advance(clock, 10, socket.timeout()), deadline=10)


def test_deadline_keeps_the_google_diagnosis(clock):
    error = fails(gsc.DeadlineExceededError,
                  _advance(clock, 10, google_error(403, "quotaExceeded")), deadline=10)
    assert (error.http_status, error.reason) == (403, "quotaExceeded")


# --- request validation -----------------------------------------------------

def _filter(**kwargs):
    return {"dimension_filter_groups": [{"filters": [kwargs]}]}


@pytest.mark.parametrize("kwargs", [
    {"start_date": "2026-6-1"}, {"start_date": "2026-02-30"}, {"start_date": 20260601},
    {"start_date": "2026-06-03"}, {"end_date": None}, {"end_date": "2026-06-02\n"},
    {"scope": "other"}, {"scope": None}, {"scope": ["overall"]},
    {"search_type": "WEB"}, {"search_type": "news", "scope": "generativeAi"},
    {"dimensions": None}, {"dimensions": "page"}, {"dimensions": ["page", "page"]},
    {"dimensions": ["nope"]}, {"dimensions": [1]}, {"dimensions": {"page"}},
    {"dimensions": ["query"], "scope": "generativeAi"},
    {"dimensions": ["hour"]}, {"dimensions": ["hour"], "data_state": "all"},
    {"dimensions": ["searchAppearance", "page"]},
    {"dimensions": ["brandedClassification"], **_filter(dimension="query", expression="x")},
    {"data_state": "FINAL"}, {"data_state": None},
    {"aggregation_type": "byproperty"},
    {"aggregation_type": "byProperty"},  # grouped by page
    {"aggregation_type": "byProperty", "dimensions": [],
     **_filter(dimension="page", expression="x")},
    {"aggregation_type": "byProperty", "dimensions": [], "search_type": "discover"},
    {"aggregation_type": "byNewsShowcasePanel", "dimensions": []},
    {"row_limit": 0}, {"row_limit": 25001}, {"row_limit": True}, {"row_limit": 10.0},
    {"max_pages": 0}, {"max_pages": False}, {"max_pages": "1"},
    {"request_timeout": 0}, {"request_timeout": -1}, {"request_timeout": float("nan")},
    {"request_timeout": float("inf")}, {"request_timeout": None}, {"request_timeout": True},
    {"deadline": 0}, {"deadline": float("inf")}, {"deadline": "5"}, {"deadline": 10 ** 400},
    {"dimension_filter_groups": {}}, {"dimension_filter_groups": [{}]},
    {"dimension_filter_groups": [{"filters": []}]},
    {"dimension_filter_groups": [{"groupType": "or", "filters": [
        {"dimension": "page", "expression": "x"}]}]},
    {"dimension_filter_groups": [{"filter": []}]},
    _filter(dimension="date", expression="x"), _filter(dimension="page"),
    _filter(dimension="page", expression="x", operator="like"),
    _filter(dimension="page", expression="x" * 4097),
    _filter(dimension="page", expression="x", extra=1),
    _filter(dimension="brandedClassification", expression="BRANDED", operator="contains"),
    {"dimension_filter_groups": [{"filterLists": [
        {"dimension": "page", "expressions": ["x"]}]}]},
    {"dimension_filter_groups": [{"filterLists": [
        {"dimension": "country", "expressions": []}]}]},
    {"dimension_filter_groups": [{"filterLists": [
        {"dimension": "country", "expressions": "usa"}]}]},
    {"dimension_filter_groups": [
        {"filters": [{"dimension": "country", "expression": "usa"}]},
        {"filterLists": [{"dimension": "country", "expressions": ["usa"]}]}]},
])
def test_invalid_arguments(kwargs):
    service = FakeService()
    error = fails(gsc.InvalidRequestError, service=service, **kwargs)
    assert service.calls == []
    assert error.request_count == 0 and error.start_row is None
    assert isinstance(error, ValueError)


@pytest.mark.parametrize("site_url", ["", " ", None, "a b", 5])
def test_invalid_site_url(site_url):
    with pytest.raises(gsc.InvalidRequestError):
        fetch_search_analytics_result(
            site_url, start_date="2026-06-01", end_date="2026-06-01", scope="overall",
            search_type="web", dimensions=[], service=FakeService({}))


@pytest.mark.parametrize("kwargs", [{"service": None}, {"credentials": object()}])
def test_exactly_one_of_credentials_and_service(kwargs):
    args = {"start_date": "2026-06-01", "end_date": "2026-06-01", "scope": "overall",
            "search_type": "web", "dimensions": [], "service": FakeService({}), **kwargs}
    with pytest.raises(gsc.InvalidRequestError, match="exactly one"):
        fetch_search_analytics_result("sc-domain:example.com", **args)


@pytest.mark.parametrize("kwargs", [
    {"dimensions": ("page", "date")},
    {"dimensions": ["hour"], "data_state": "hourly_all"},
    {"dimensions": ["searchAppearance"]},
    {"dimensions": ["brandedClassification", "date"]},
    {"dimensions": ["date"], "aggregation_type": "byProperty"},
    {"dimensions": [], "aggregation_type": "byNewsShowcasePanel", "search_type": "discover",
     **_filter(dimension="searchAppearance", expression="NEWS_SHOWCASE")},
    {"request_timeout": 5, "deadline": 1}, {"dimension_filter_groups": []},
])
def test_valid_combinations(kwargs):
    assert fetch({}, **kwargs).row_count == 0


@pytest.mark.parametrize("groups", [
    None,
    [{"filters": [{"dimension": "country", "expression": "USA"}]}],
    [{"filters": [{"dimension": "searchAppearance", "expression": "OTHER"}]}],
    [{"filters": [{"dimension": "searchAppearance", "operator": "contains",
                   "expression": "NEWS_SHOWCASE"}]}],
    [{"filters": [{"dimension": "searchAppearance", "expression": "NEWS_SHOWCASE"},
                  {"dimension": "searchAppearance", "operator": "notEquals",
                   "expression": "NEWS_SHOWCASE"}]}],
    [{"filters": [{"dimension": "searchAppearance", "expression": "NEWS_SHOWCASE"},
                  {"dimension": "searchAppearance", "operator": "excludingRegex",
                   "expression": "SHOWCASE"}]}],
    [{"filters": [{"dimension": "searchAppearance", "expression": "NEWS_SHOWCASE"},
                  {"dimension": "searchAppearance", "operator": "includingRegex",
                   "expression": "("}]}],
])
def test_showcase_rejects_invalid_filter_semantics_before_auth(groups):
    args = dict(start_date="2026-06-01", end_date="2026-06-01", scope="overall",
                search_type="discover", dimensions=[],
                aggregation_type="byNewsShowcasePanel", dimension_filter_groups=groups)
    with pytest.raises(gsc.InvalidRequestError, match="NEWS_SHOWCASE"):
        fetch_search_analytics_result("sc-domain:example.com", credentials=object(), **args)


def test_showcase_preserves_valid_and_filters():
    filters = [{"filters": [
        {"dimension": "searchAppearance", "expression": "NEWS_SHOWCASE"},
        {"dimension": "searchAppearance", "operator": "notEquals",
         "expression": "OTHER"},
        {"dimension": "searchAppearance", "operator": "contains",
         "expression": "showcase"},
        {"dimension": "searchAppearance", "operator": "includingRegex",
         "expression": "^NEWS_.*$"},
        {"dimension": "country", "expression": "USA"},
    ]}, {"filters": [{"dimension": "device", "expression": "MOBILE"}]}]
    service = FakeService({})
    result = fetch({}, service=service, dimensions=[], search_type="googleNews",
                   aggregation_type="byNewsShowcasePanel", dimension_filter_groups=filters)
    assert result.row_count == 0
    assert service.calls[0][1]["dimensionFilterGroups"] == filters


# --- response validation ----------------------------------------------------

@pytest.mark.parametrize("response", [
    None, [], "", "<html>", b"{}", 0, False,
    {"error": {"code": 403}}, {"error": None}, {"error": "x", "rows": []},
    {"rows": None}, {"rows": {}}, {"rows": ""}, {"rows": 0}, {"rows": False}, {"rows": ()},
    {"metadata": None}, {"metadata": []}, {"metadata": {"first_incomplete_date": None}},
    {"metadata": {"first_incomplete_date": "2026-13-01"}},
    {"metadata": {"firstIncompleteDate": 5}},
    {"metadata": {"first_incomplete_hour": "2026-06-01"}},
    {"metadata": {"first_incomplete_hour": "2026-06-01T10:00:00"}},
    {"metadata": {"first_incomplete_hour": "2026-06-01T99:00:00-07:00"}},
    {"metadata": {"other": float("nan")}}, {"metadata": {"other": object()}},
    {"responseAggregationType": None}, {"responseAggregationType": ""},
    {"responseAggregationType": 1},
])
def test_malformed_envelope(response):
    error = fails(gsc.MalformedResponseError, response)
    assert (error.request_count, error.page_count, error.rows_retrieved) == (1, 0, 0)


def test_error_body_reason_is_kept():
    body = {"error": {"errors": [{"reason": "quotaExceeded"}]}}
    assert fails(gsc.MalformedResponseError, body).reason == "quotaExceeded"


@pytest.mark.parametrize("bad", [
    None, [], "x", {}, without(row("p"), "keys"), row(), row("a", "b"), row(1), row(None),
    {**row("p"), "keys": "p"}, {**row("p"), "keys": None}, {**row("p"), "keys": ("p",)},
    *[without(row("p"), m) for m in ("clicks", "impressions", "ctr", "position")],
    *[row("p", **{m: v}) for m in ("clicks", "impressions", "ctr", "position")
      for v in (None, "1", True, -1, float("nan"), float("inf"), 10 ** 400)],
    row("p", ctr=1.01),
])
def test_malformed_row(bad):
    fails(gsc.MalformedResponseError, {"rows": [row("p"), bad]})


def test_ungrouped_row_with_keys_rejected():
    fails(gsc.MalformedResponseError, {"rows": [row("p")]}, dimensions=[])


def test_zero_and_integer_metrics_are_valid():
    values = {"clicks": 0, "impressions": 0, "ctr": 0, "position": 0}
    assert fetch({"rows": [row("p", **values)]}).rows == [{"page": "p", **values}]


# --- metadata and aggregation -----------------------------------------------

D1 = {"first_incomplete_date": "2026-06-01"}
D2 = {"first_incomplete_date": "2026-06-02"}
C1 = {"firstIncompleteDate": "2026-06-01"}


@pytest.mark.parametrize("pages,status,value", [
    ([None], "absent", None),
    ([{}], "absent", None),
    ([{}, None], "absent", None),
    ([D1], "consistent", "2026-06-01"),
    ([C1], "consistent", "2026-06-01"),
    ([D1, C1], "consistent", "2026-06-01"),
    ([{**D1, **C1}], "consistent", "2026-06-01"),
    ([D1, None], "partial", "2026-06-01"),
    ([{}, D1], "partial", "2026-06-01"),
    ([D1, D2], "conflicting", None),
    ([D1, None, D2], "conflicting", None),
    ([{**D2, **C1}], "conflicting", None),
])
def test_metadata_consolidation(pages, status, value):
    script = []
    for index, metadata in enumerate(pages):
        last = index == len(pages) - 1
        page = {"rows": [] if last else rows(1)}
        if metadata is not None:
            page["metadata"] = metadata
        script.append(page)
    result = fetch(*script, row_limit=1, data_state="all").metadata
    assert (result.status, result.first_incomplete_date) == (status, value)
    assert result.pages == tuple(pages)  # raw evidence, including empty pages
    assert result.conflicting_fields == (
        ("first_incomplete_date",) if status == "conflicting" else ())


def test_hour_metadata_keeps_its_offset():
    value = "2026-06-01T10:00:00-07:00"
    result = fetch({"metadata": {"first_incomplete_hour": value}},
                   dimensions=["hour"], data_state="hourly_all")
    assert result.metadata.first_incomplete_hour == value
    assert result.metadata.first_incomplete_date is None


@pytest.mark.parametrize("types,status,value", [
    ([None], "absent", None), (["byPage", "byPage"], "consistent", "byPage"),
    (["byPage", None], "partial", "byPage"), (["byPage", "byProperty"], "conflicting", None)])
def test_aggregation_consolidation(types, status, value):
    script = []
    for index, name in enumerate(types):
        page = {"rows": [] if index == len(types) - 1 else rows(1)}
        if name is not None:
            page["responseAggregationType"] = name
        script.append(page)
    result = fetch(*script, row_limit=1)
    assert result.response_aggregation_type_status == status
    assert result.response_aggregation_type == value
    assert result.response_aggregation_types == tuple(types)
    assert result.aggregation_type_consistent is (status == "consistent")


# --- error classification ---------------------------------------------------

@pytest.mark.parametrize("status,reason,expected", [
    (400, "invalidParameter", gsc.InvalidRequestError),
    (401, "authError", gsc.AuthenticationError),
    (402, "quotaExceeded402", gsc.QuotaExceededError),
    (403, "forbidden", gsc.AuthorizationError),
    (403, "insufficientPermissions", gsc.AuthorizationError),
    (403, "accessNotConfigured", gsc.AuthorizationError),
    (403, "quotaExceeded", gsc.QuotaExceededError),
    (403, "dailyLimitExceeded", gsc.QuotaExceededError),
    (403, "rateLimitExceeded", gsc.RateLimitError),
    (403, "userRateLimitExceeded", gsc.RateLimitError),
    (403, "limitExceeded", gsc.UnknownApiError),  # documented as ambiguous
    (403, "somethingNew", gsc.UnknownApiError),
    (404, "notFound", gsc.PropertyAccessError),
    (409, "conflict", gsc.UnknownApiError),
    (429, "quotaExceeded", gsc.QuotaExceededError),
    (429, "rateLimitExceeded", gsc.RateLimitError),
    (500, "internalError", gsc.GoogleServerError),
    (503, "backendError", gsc.GoogleServerError),
])
def test_http_classification(status, reason, expected):
    service = FakeService(google_error(status, reason))
    error = fails(expected, service=service)
    assert (error.http_status, error.reason) == (
        status, None if reason in {"somethingNew", "conflict"} else reason
    )
    assert error.request_count == len(service.calls) == 1


@pytest.mark.parametrize("secret", [
    "SECRETACCESSKEY123", "accessToken_123", "synthetic-client-secret",
    "sëcret值", "X" * 200, "token.with.punctuation", "invalid_grant_EXTRA",
])
def test_unknown_reason_never_escapes_public_error(secret, caplog):
    caplog.set_level(logging.DEBUG)
    bodies = [
        {"error": {"errors": [{"reason": secret}]}},
        {"error": {"details": [{"reason": secret}], "status": secret}},
        {"error": {"errors": [{"reason": {"nested": secret}}], "status": secret}},
    ]
    for body in bodies:
        error = fails(gsc.UnknownApiError, http_error(403, body))
        exposed = " ".join((str(error), repr(error), repr(vars(error)),
                            json.dumps(error.to_dict()),
                            "".join(traceback.format_exception(error)), caplog.text))
        assert error.reason is None
        assert error.__cause__ is None and error.__context__ is None
        assert secret not in exposed


@pytest.mark.parametrize("bad", [None, 123, True, [], {}, {"nested": "secret"}])
def test_unexpected_reason_types_are_suppressed(bad):
    error = fails(gsc.UnknownApiError, http_error(403, {"error": {
        "errors": [{"reason": bad}], "status": bad}}))
    assert error.reason is None


@pytest.mark.parametrize("body,reason", [
    (b"", None), (b"<html>", None), (b"[]", None), ({"error": "x"}, None),
    ({"error": {"status": "PERMISSION_DENIED"}}, "PERMISSION_DENIED"),
    ({"error": {"status": "PERMISSION_DENIED", "details": [{"reason": "SERVICE_DISABLED"}]}},
     "SERVICE_DISABLED"),
])
def test_403_without_a_documented_reason_is_unknown(body, reason):
    expected = gsc.AuthorizationError if reason else gsc.UnknownApiError
    assert fails(expected, http_error(403, body)).reason == reason


@pytest.mark.parametrize("exception,expected", [
    (TimeoutError(), gsc.RequestTimeoutError),
    (requests.ConnectTimeout(), gsc.RequestTimeoutError),
    (google.auth.exceptions.TransportError(requests.ReadTimeout()), gsc.RequestTimeoutError),
    (ConnectionResetError(), gsc.TransportError),
    (http.client.RemoteDisconnected(), gsc.TransportError),
    (httplib2.ServerNotFoundError(), gsc.TransportError),
    (requests.ConnectionError(), gsc.TransportError),
    (google.auth.exceptions.TransportError("x"), gsc.TransportError),
    (google.auth.exceptions.RefreshError("x"), gsc.AuthenticationError),
    (json.JSONDecodeError("x", "y", 0), gsc.MalformedResponseError),
    (KeyError("x"), gsc.UnknownApiError),
])
def test_exception_classification(exception, expected):
    assert fails(expected, exception).cause_type == type(exception).__name__


def test_error_survives_pickling_and_serialization():
    error = fails(gsc.QuotaExceededError, {"rows": rows(1)},
                  google_error(403, "quotaExceeded"), row_limit=1)
    clone = pickle.loads(pickle.dumps(error))
    assert type(clone) is type(error) and clone.to_dict() == error.to_dict()
    assert json.loads(json.dumps(error.to_dict()))["category"] == "quota"


# --- independence -----------------------------------------------------------

def test_no_storage_or_legacy_auth_is_used():
    with patch("sqlite3.connect", side_effect=AssertionError), \
         patch("gsc_api_handler.fetcher.authorize_creds", side_effect=AssertionError):
        assert fetch({"rows": rows(1)}).row_count == 1


def test_import_pulls_in_no_external_storage():
    code = ("import sys, gsc_api_handler;"
            "print([m for m in ('django','MySQLdb','pymysql','duckdb','pyarrow','pandas')"
            " if m in sys.modules])")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]"
