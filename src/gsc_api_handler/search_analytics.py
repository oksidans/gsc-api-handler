"""Structured, storage-independent Search Analytics retrieval."""

from __future__ import annotations

import math
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from .__about__ import __version__
from ._transport import (
    CredentialsClient,
    ServiceClient,
    TimeBudget,
    run,
    validate_credentials,
)
from .errors import (
    DeadlineExceededError,
    IncompletePaginationError,
    InvalidRequestError,
    MalformedResponseError,
    SearchAnalyticsError,
    extract_reason,
)
from .fetcher import (
    _AI_SUPPORTED_TYPES,
    _ALL_TYPES,
    _MAX_ROW_LIMIT,
    _MIN_ROW_LIMIT,
    _NO_POSITION_TYPES,
    _VALID_SCOPES,
)

if TYPE_CHECKING:
    from google.oauth2.credentials import Credentials as UserCredentials
    from google.oauth2.service_account import Credentials as ServiceAccountCredentials
    from googleapiclient.discovery import Resource

# Replaced by tests that need a controlled clock.
_clock = time.monotonic

_DIMENSIONS = frozenset({
    "date", "hour", "query", "page", "country", "device",
    "searchAppearance", "brandedClassification",
})
_FILTER_DIMENSIONS = _DIMENSIONS - {"date", "hour"}
_FILTER_LIST_DIMENSIONS = frozenset({"country", "device"})
_FILTER_OPERATORS = frozenset({
    "equals", "notEquals", "contains", "notContains",
    "includingRegex", "excludingRegex",
})
_DATA_STATES = frozenset({"final", "all", "hourly_all"})
_AGGREGATION_TYPES = frozenset({
    "auto", "byPage", "byProperty", "byNewsShowcasePanel",
})
_MAX_EXPRESSION_LENGTH = 4096
_MAX_LIST_EXPRESSIONS = 1000
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_HOUR_RE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(Z|[+-][0-9]{2}:[0-9]{2})\Z"
)

#: Meaning of each code that can appear in ``SearchAnalyticsResult.limitations``.
SOURCE_LIMITATIONS: Mapping[str, str] = {
    "top_rows_only": (
        "Google returns top rows and does not guarantee to return all data rows."
    ),
    "daily_row_cap": (
        "Google exposes at most 50,000 rows per day per search type."
    ),
    "no_snapshot_consistency": (
        "Pages are separate queries and tied rows have arbitrary order, so rows "
        "may repeat or be missed between pages."
    ),
    "detail_rows_dropped": (
        "Google may drop rows when grouping or filtering by page or query."
    ),
    "incomplete_recent_data": (
        "The requested data state includes data that may still change."
    ),
    "generative_ai_start_date": (
        "Generative AI data is available from 2026-05-18 onwards."
    ),
}


@dataclass(frozen=True)
class RequestContext:
    """The request exactly as it was executed.

    ``aggregation_type`` and ``dimension_filter_groups`` are None when they were
    not sent, in which case Google applies its own default.
    """

    site_url: str
    start_date: str
    end_date: str
    scope: str
    search_type: str
    dimensions: tuple[str, ...]
    data_state: str
    aggregation_type: str | None
    dimension_filter_groups: list[dict[str, Any]] | None
    row_limit: int
    max_pages: int
    request_timeout: float
    deadline: float


@dataclass(frozen=True)
class ResponseMetadata:
    """Google response metadata consolidated over all pages.

    ``status`` is ``"absent"``, ``"consistent"``, ``"partial"`` or
    ``"conflicting"``. A conflicting field is None and is named in
    ``conflicting_fields``. ``pages`` holds the metadata object of each page as
    received, or None for a page without one.
    """

    status: str
    first_incomplete_date: str | None
    first_incomplete_hour: str | None
    conflicting_fields: tuple[str, ...]
    pages: tuple[dict[str, Any] | None, ...]


@dataclass(frozen=True)
class SearchAnalyticsResult:
    """A completed retrieval.

    Completion means pagination finished by the documented rules. It does not
    mean that Google returned every row that exists; see ``limitations``.

    The dataclass is frozen, but ``rows`` and nested dictionaries are mutable.
    """

    rows: list[dict[str, Any]]
    context: RequestContext
    metadata: ResponseMetadata
    response_aggregation_type: str | None
    response_aggregation_type_status: str
    response_aggregation_types: tuple[str | None, ...]
    row_count: int
    page_count: int
    request_count: int
    completion_reason: str
    unavailable_metrics: tuple[str, ...]
    limitations: tuple[str, ...]
    library_version: str

    @property
    def aggregation_type_consistent(self) -> bool:
        """True when every page returned the same aggregation type."""
        return self.response_aggregation_type_status == "consistent"

    def to_dict(self) -> dict[str, Any]:
        """Return an independent copy made of JSON-compatible types.

        Field names are kept, tuples become lists and nested dataclasses become
        dictionaries.
        """
        data = _to_plain(self)
        data["aggregation_type_consistent"] = self.aggregation_type_consistent
        return data


def _to_plain(value: Any) -> Any:
    if isinstance(value, (RequestContext, ResponseMetadata, SearchAnalyticsResult)):
        return {f.name: _to_plain(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, dict):
        return {key: _to_plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_plain(item) for item in value]
    return value


# --- Request validation -----------------------------------------------------
# Messages name the parameter but never echo its value.

def _require(condition: bool, message: str) -> None:
    if not condition:
        raise InvalidRequestError(message)


def _is_list(value: object) -> bool:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))


def _choice(name: str, value: object, allowed: frozenset[str]) -> None:
    _require(
        isinstance(value, str) and value in allowed,
        f"{name} must be one of {sorted(allowed)}",
    )


def _parse_date(value: object) -> date | None:
    if isinstance(value, str) and _DATE_RE.match(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return None


def _validate_dates(start_date: object, end_date: object) -> None:
    start, end = _parse_date(start_date), _parse_date(end_date)
    if start is None or end is None:
        raise InvalidRequestError(
            "start_date and end_date must be valid dates in YYYY-MM-DD format"
        )
    _require(start <= end, "start_date must not be after end_date")


def _validate_int(name: str, value: object, maximum: int | None = None) -> None:
    valid = (
        isinstance(value, int) and not isinstance(value, bool) and value >= 1
        and (maximum is None or value <= maximum)
    )
    upper = f" and {maximum}" if maximum else ""
    _require(
        valid, f"{name} must be an integer {'between 1' if maximum else '>= 1'}{upper}"
    )


def _finite(value: object) -> bool:
    """True for a finite int or float; False for bool and everything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _validate_seconds(name: str, value: Any) -> None:
    _require(
        _finite(value) and value > 0,
        f"{name} must be a positive finite number of seconds",
    )


def _filter_entry(entry: object, keys: set[str]) -> Mapping:
    if not isinstance(entry, Mapping) or not set(entry) <= keys:
        raise InvalidRequestError(
            f"each filter entry must be a mapping with only the keys {sorted(keys)}"
        )
    return entry


def _snapshot_filters(groups: object) -> tuple[list[dict[str, Any]] | None, set[str]]:
    """Validate filter groups; return a copy and the dimensions they filter."""
    if groups is None:
        return None, set()
    _require(_is_list(groups), "dimension_filter_groups must be a sequence of mappings")
    copy: list[dict[str, Any]] = []
    dimensions: set[str] = set()
    for raw_group in groups:  # type: ignore[attr-defined]
        group = _filter_entry(raw_group, {"groupType", "filters", "filterLists"})
        new_group: dict[str, Any] = {}
        if "groupType" in group:
            _choice("groupType", group["groupType"], frozenset({"and"}))
            new_group["groupType"] = group["groupType"]
        single: set[str] = set()
        multiple: set[str] = set()
        if "filters" in group:
            _require(_is_list(group["filters"]), "filters must be a sequence")
            new_group["filters"] = []
            for raw in group["filters"]:
                item = _filter_entry(raw, {"dimension", "operator", "expression"})
                _choice("filter dimension", item.get("dimension"), _FILTER_DIMENSIONS)
                if "operator" in item:
                    _choice("filter operator", item["operator"], _FILTER_OPERATORS)
                expression = item.get("expression")
                _require(
                    isinstance(expression, str)
                    and len(expression) <= _MAX_EXPRESSION_LENGTH,
                    "filter expression must be a string of at most "
                    f"{_MAX_EXPRESSION_LENGTH} characters",
                )
                _require(
                    item["dimension"] != "brandedClassification"
                    or item.get("operator", "equals") == "equals",
                    "brandedClassification supports only the 'equals' operator",
                )
                single.add(item["dimension"])
                new_group["filters"].append(dict(item))
        if "filterLists" in group:
            _require(_is_list(group["filterLists"]), "filterLists must be a sequence")
            new_group["filterLists"] = []
            for raw in group["filterLists"]:
                item = _filter_entry(raw, {"dimension", "expressions"})
                _choice(
                    "filterLists dimension", item.get("dimension"),
                    _FILTER_LIST_DIMENSIONS,
                )
                values = item.get("expressions")
                _require(
                    _is_list(values)
                    and 1 <= len(values) <= _MAX_LIST_EXPRESSIONS  # type: ignore[arg-type]
                    and all(isinstance(v, str) for v in values),  # type: ignore[union-attr]
                    "filterLists expressions must be a sequence of 1 to "
                    f"{_MAX_LIST_EXPRESSIONS} strings",
                )
                multiple.add(item["dimension"])
                new_group["filterLists"].append({
                    "dimension": item["dimension"],
                    "expressions": list(values),  # type: ignore[arg-type]
                })
        _require(bool(single or multiple), "each filter group must contain a filter")
        copy.append(new_group)
        dimensions |= {f"filters:{d}" for d in single}
        dimensions |= {f"filterLists:{d}" for d in multiple}
    for name in _FILTER_LIST_DIMENSIONS:
        _require(
            not {f"filters:{name}", f"filterLists:{name}"} <= dimensions,
            "a dimension cannot be used in both filters and filterLists",
        )
    return copy, {name.partition(":")[2] for name in dimensions}


def _validate_showcase_filters(groups: list[dict[str, Any]] | None) -> None:
    """Require an AND filter that restricts appearance to NEWS_SHOWCASE."""
    appearances = [
        item
        for group in groups or []
        for item in group.get("filters", [])
        if item["dimension"] == "searchAppearance"
    ]
    target = "NEWS_SHOWCASE"
    has_required_filter = any(
        item.get("operator", "equals") == "equals"
        and item["expression"] == target for item in appearances
    )

    def accepts_showcase(item: dict[str, Any]) -> bool:
        operator = item.get("operator", "equals")
        expression = item["expression"]
        if operator == "equals":
            return target == expression
        if operator == "notEquals":
            return target != expression
        if operator == "contains":
            return expression.casefold() in target.casefold()
        if operator == "notContains":
            return expression.casefold() not in target.casefold()
        try:
            matches = re.search(expression, target) is not None
        except (re.error, RecursionError):
            return False
        return matches if operator == "includingRegex" else not matches

    _require(
        has_required_filter and all(accepts_showcase(item) for item in appearances),
        "aggregation_type 'byNewsShowcasePanel' requires a NEWS_SHOWCASE "
        "searchAppearance equals filter without conflicting appearance filters",
    )


def _build_context(
    *,
    site_url: Any, start_date: Any, end_date: Any, scope: Any, search_type: Any,
    dimensions: Any, data_state: Any, aggregation_type: Any,
    dimension_filter_groups: Any, row_limit: Any, max_pages: Any,
    request_timeout: Any, deadline: Any,
) -> tuple[RequestContext, set[str]]:
    """Validate all arguments; return the context and grouped/filtered dimensions."""
    _require(
        isinstance(site_url, str) and bool(site_url) and not re.search(r"\s", site_url),
        "site_url must be a non-empty string without whitespace",
    )
    _validate_dates(start_date, end_date)
    _choice("scope", scope, _VALID_SCOPES)
    _choice("search_type", search_type, _ALL_TYPES)
    _require(
        scope != "generativeAi" or search_type in _AI_SUPPORTED_TYPES,
        f"scope 'generativeAi' supports only the search types {sorted(_AI_SUPPORTED_TYPES)}",
    )
    _choice("data_state", data_state, _DATA_STATES)
    if aggregation_type is not None:
        _choice("aggregation_type", aggregation_type, _AGGREGATION_TYPES)

    _require(_is_list(dimensions), "dimensions must be a sequence of dimension names")
    dims = tuple(dimensions)
    for name in dims:
        _choice("each dimension", name, _DIMENSIONS)
    _require(len(dims) == len(set(dims)), "dimensions must not contain duplicates")
    filters, filtered = _snapshot_filters(dimension_filter_groups)
    used = set(dims) | filtered

    _require(
        scope != "generativeAi" or "query" not in dims,
        "dimension 'query' is not supported with scope 'generativeAi'",
    )
    _require(
        "hour" not in dims or data_state == "hourly_all",
        "dimension 'hour' requires data_state 'hourly_all'",
    )
    _require(
        "searchAppearance" not in dims or len(dims) == 1,
        "dimension 'searchAppearance' cannot be combined with other dimensions",
    )
    _require(
        "brandedClassification" not in used or "query" not in filtered,
        "'brandedClassification' cannot be combined with a 'query' filter",
    )
    _require(
        aggregation_type != "byProperty"
        or ("page" not in used and search_type not in _NO_POSITION_TYPES),
        "aggregation_type 'byProperty' cannot be used with page grouping or "
        "filtering, or with search types 'discover' and 'googleNews'",
    )
    _require(
        aggregation_type != "byNewsShowcasePanel"
        or ("page" not in used and search_type in _NO_POSITION_TYPES),
        "aggregation_type 'byNewsShowcasePanel' requires search type 'discover' or "
        "'googleNews' and no page grouping or filtering",
    )
    if aggregation_type == "byNewsShowcasePanel":
        _validate_showcase_filters(filters)

    _validate_int("row_limit", row_limit, _MAX_ROW_LIMIT)
    _validate_int("max_pages", max_pages)
    _validate_seconds("request_timeout", request_timeout)
    _validate_seconds("deadline", deadline)
    return RequestContext(
        site_url=site_url, start_date=start_date, end_date=end_date, scope=scope,
        search_type=search_type, dimensions=dims, data_state=data_state,
        aggregation_type=aggregation_type, dimension_filter_groups=filters,
        row_limit=row_limit, max_pages=max_pages,
        request_timeout=request_timeout, deadline=deadline,
    ), used


def _request_body(context: RequestContext) -> dict[str, Any]:
    body: dict[str, Any] = {
        "startDate": context.start_date,
        "endDate": context.end_date,
        "type": context.search_type,
        "scope": context.scope,
        "dimensions": list(context.dimensions),
        "dataState": context.data_state,
        "rowLimit": context.row_limit,
    }
    if context.aggregation_type is not None:
        body["aggregationType"] = context.aggregation_type
    if context.dimension_filter_groups is not None:
        body["dimensionFilterGroups"] = _to_plain(context.dimension_filter_groups)
    return body


# --- Response validation ----------------------------------------------------

@dataclass(frozen=True)
class _Page:
    rows: list[dict[str, Any]]
    metadata: dict[str, Any] | None
    aggregation_type: str | None


_METADATA_FIELDS = {
    "first_incomplete_date": ("first_incomplete_date", "firstIncompleteDate"),
    "first_incomplete_hour": ("first_incomplete_hour", "firstIncompleteHour"),
}


def _expect(condition: bool, message: str) -> None:
    if not condition:
        raise MalformedResponseError(message)


def _json_copy(value: object) -> Any:
    """Copy JSON data, rejecting anything JSON cannot represent."""
    if value is None or isinstance(value, (str, bool)) or _finite(value):
        return value
    if isinstance(value, list):
        return [_json_copy(item) for item in value]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return {key: _json_copy(item) for key, item in value.items()}
    raise MalformedResponseError("Response metadata contains an unsupported value")


def _valid_hour(value: object) -> bool:
    if not (isinstance(value, str) and _HOUR_RE.match(value)):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _parse_metadata(response: dict) -> dict[str, Any] | None:
    if "metadata" not in response:
        return None
    metadata = response["metadata"]
    _expect(isinstance(metadata, dict), "Response metadata is not an object")
    for alias in _METADATA_FIELDS["first_incomplete_date"]:
        _expect(
            alias not in metadata or _parse_date(metadata[alias]) is not None,
            "Response metadata contains an invalid first incomplete date",
        )
    for alias in _METADATA_FIELDS["first_incomplete_hour"]:
        _expect(
            alias not in metadata or _valid_hour(metadata[alias]),
            "Response metadata contains an invalid first incomplete hour",
        )
    return _json_copy(metadata)


def _parse_row(
    index: int, row: object, dimensions: tuple[str, ...], position_available: bool
) -> dict[str, Any]:
    if not isinstance(row, dict):
        raise MalformedResponseError(f"Row {index} is not an object")
    keys = row.get("keys", None if dimensions else [])
    if not isinstance(keys, list) or len(keys) != len(dimensions):
        raise MalformedResponseError(
            f"Row {index} does not have exactly {len(dimensions)} dimension keys"
        )
    if not all(isinstance(key, str) for key in keys):
        raise MalformedResponseError(f"Row {index} has a dimension key that is not a string")
    parsed: dict[str, Any] = dict(zip(dimensions, keys))
    for metric in ("clicks", "impressions", "ctr", "position"):
        if metric == "position" and not position_available:
            parsed[metric] = None
            continue
        if metric not in row:
            raise MalformedResponseError(f"Row {index} is missing the metric {metric}")
        value = row[metric]
        if not _finite(value) or value < 0 or (metric == "ctr" and value > 1):
            raise MalformedResponseError(f"Row {index} has an invalid value for {metric}")
        parsed[metric] = value
    return parsed


def _parse_page(
    response: object, context: RequestContext, position_available: bool
) -> _Page:
    """Validate one complete response page."""
    if not isinstance(response, dict):
        raise MalformedResponseError("The response is not a JSON object")
    if "error" in response:
        raise MalformedResponseError(
            "The response reports an error despite a successful status",
            reason=extract_reason(response),
        )
    rows = response.get("rows", [])
    if not isinstance(rows, list):
        raise MalformedResponseError("Response rows is not a list")
    _expect(
        len(rows) <= context.row_limit, "The response has more rows than requested"
    )
    aggregation_type = None
    if "responseAggregationType" in response:
        aggregation_type = response["responseAggregationType"]
        _expect(
            isinstance(aggregation_type, str) and bool(aggregation_type),
            "The response aggregation type is not a non-empty string",
        )
    return _Page(
        rows=[
            _parse_row(index, row, context.dimensions, position_available)
            for index, row in enumerate(rows)
        ],
        metadata=_parse_metadata(response),
        aggregation_type=aggregation_type,
    )


# --- Consolidation ----------------------------------------------------------

def _consolidate(observations: list[set[str]]) -> tuple[str, str | None]:
    """Combine the values seen on each page into ``(status, value)``."""
    distinct = set().union(*observations)
    if not distinct:
        return "absent", None
    if len(distinct) > 1:
        return "conflicting", None
    status = "consistent" if all(observations) else "partial"
    return status, next(iter(distinct))


def _consolidate_metadata(pages: list[dict[str, Any] | None]) -> ResponseMetadata:
    values: dict[str, str | None] = {}
    statuses: dict[str, str] = {}
    for field, aliases in _METADATA_FIELDS.items():
        statuses[field], values[field] = _consolidate([
            {page[alias] for alias in aliases if alias in page} if page else set()
            for page in pages
        ])
    overall = next(
        (s for s in ("conflicting", "partial", "consistent") if s in statuses.values()),
        "absent",
    )
    return ResponseMetadata(
        status=overall,
        first_incomplete_date=values["first_incomplete_date"],
        first_incomplete_hour=values["first_incomplete_hour"],
        conflicting_fields=tuple(f for f, s in statuses.items() if s == "conflicting"),
        pages=tuple(pages),
    )


def _limitations(context: RequestContext, used_dimensions: set[str]) -> tuple[str, ...]:
    codes = ["top_rows_only", "daily_row_cap", "no_snapshot_consistency"]
    if used_dimensions & {"page", "query"}:
        codes.append("detail_rows_dropped")
    if context.data_state != "final":
        codes.append("incomplete_recent_data")
    if context.scope == "generativeAi":
        codes.append("generative_ai_start_date")
    return tuple(codes)


# --- Public function --------------------------------------------------------

def fetch_search_analytics_result(
    site_url: str,
    *,
    start_date: str,
    end_date: str,
    scope: str,
    search_type: str,
    dimensions: Sequence[str],
    credentials: UserCredentials | ServiceAccountCredentials | None = None,
    service: Resource | None = None,
    data_state: str = "final",
    aggregation_type: str | None = None,
    dimension_filter_groups: Sequence[Mapping[str, Any]] | None = None,
    row_limit: int = 25_000,
    max_pages: int = 100,
    request_timeout: float = 60.0,
    deadline: float = 600.0,
) -> SearchAnalyticsResult:
    """Retrieve Search Analytics rows with explicit completion and failure.

    Never interactive: it opens no browser, reads no terminal input and reads
    or writes no credential files. It performs no query retries.

    Args:
        site_url:     Search Console property, e.g. ``"sc-domain:example.com"``.
        start_date:   First date (inclusive, Pacific Time), ``YYYY-MM-DD``.
        end_date:     Last date (inclusive, Pacific Time), ``YYYY-MM-DD``.
        scope:        ``"overall"`` or ``"generativeAi"``.
        search_type:  ``web``, ``webMultimodal``, ``discover``, ``news``,
                      ``image``, ``video`` or ``googleNews``.
        dimensions:   Dimensions to group by. ``[]`` requests no grouping.
        credentials:  User or service-account credentials from google-auth,
                      refreshed in memory when needed.
        service:      A Google API service to use instead of ``credentials``.
                      Its own HTTP settings then govern timeouts and resends.
        data_state:   ``"final"``, ``"all"`` or ``"hourly_all"``.
        aggregation_type: Google aggregation type; None leaves it unset.
        dimension_filter_groups: Filters in Google's request format.
        row_limit:    Rows per page, 1 to 25000.
        max_pages:    Maximum number of query executions.
        request_timeout: Seconds allowed for one HTTP operation.
        deadline:     Seconds allowed for the whole call. This is a cooperative
                      limit, not a hard wall-clock guarantee.

    Returns:
        A SearchAnalyticsResult. An empty result is a successful result.

    Raises:
        SearchAnalyticsError: One of its subclasses. Partial rows are never
            returned.
    """
    context, used_dimensions = _build_context(
        site_url=site_url, start_date=start_date, end_date=end_date, scope=scope,
        search_type=search_type, dimensions=dimensions, data_state=data_state,
        aggregation_type=aggregation_type,
        dimension_filter_groups=dimension_filter_groups, row_limit=row_limit,
        max_pages=max_pages, request_timeout=request_timeout, deadline=deadline,
    )
    _require(
        (credentials is None) != (service is None),
        "provide exactly one of credentials and service",
    )
    budget = TimeBudget(request_timeout, deadline, _clock)
    client: CredentialsClient | ServiceClient
    if service is not None:
        client = ServiceClient(service, site_url)
    else:
        client = CredentialsClient(validate_credentials(credentials), site_url, budget)
    try:
        return _retrieve(client, context, budget, used_dimensions)
    finally:
        client.close()


def _retrieve(
    client: CredentialsClient | ServiceClient,
    context: RequestContext,
    budget: TimeBudget,
    used_dimensions: set[str],
) -> SearchAnalyticsResult:
    position_available = (
        context.scope != "generativeAi"
        and context.search_type not in _NO_POSITION_TYPES
    )
    base_body = _request_body(context)
    rows: list[dict[str, Any]] = []
    metadata: list[dict[str, Any] | None] = []
    aggregation_types: list[str | None] = []
    request_count = 0
    start_row = 0

    def failure(error: SearchAnalyticsError) -> SearchAnalyticsError:
        error.request_count = request_count
        error.page_count = len(metadata)
        error.rows_retrieved = len(rows)
        error.start_row = start_row
        return error

    def mark_execution_started() -> None:
        nonlocal request_count
        request_count += 1

    def check_deadline() -> None:
        if budget.expired():
            raise failure(DeadlineExceededError("The overall deadline expired"))

    completion_reason = None
    while completion_reason is None:
        if request_count >= context.max_pages:
            raise failure(IncompletePaginationError(
                "max_pages was reached before pagination completed"
            ))
        check_deadline()
        error = client.prepare()
        if error is not None:
            raise failure(budget.resolve(error))
        check_deadline()

        response, error = run(
            client, {**base_body, "startRow": start_row}, mark_execution_started
        )
        if error is not None:
            raise failure(budget.resolve(error))
        check_deadline()

        try:
            page = _parse_page(response, context, position_available)
        except MalformedResponseError as exc:
            # Our own exception: safe to re-raise with the counters filled in.
            raise failure(exc)
        rows.extend(page.rows)
        metadata.append(page.metadata)
        aggregation_types.append(page.aggregation_type)
        if not page.rows:
            completion_reason = "empty_page"
        elif len(page.rows) < context.row_limit:
            completion_reason = "short_page"
        else:
            start_row += context.row_limit

    aggregation_status, aggregation_type = _consolidate(
        [{value} if value is not None else set() for value in aggregation_types]
    )
    result = SearchAnalyticsResult(
        rows=rows,
        context=context,
        metadata=_consolidate_metadata(metadata),
        response_aggregation_type=aggregation_type,
        response_aggregation_type_status=aggregation_status,
        response_aggregation_types=tuple(aggregation_types),
        row_count=len(rows),
        page_count=len(metadata),
        request_count=request_count,
        completion_reason=completion_reason,
        unavailable_metrics=() if position_available else ("position",),
        limitations=_limitations(context, used_dimensions),
        library_version=__version__,
    )
    check_deadline()
    return result
