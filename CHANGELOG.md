# Changelog

## 1.2.0

Planned release date: 2027-01-02. The actual publication date is shown on PyPI.

### Added
- `fetch_search_analytics_result()`: Search Analytics retrieval that distinguishes successful, empty and failed requests.
- Public result models: `SearchAnalyticsResult`, `RequestContext` and `ResponseMetadata`, with a JSON-compatible `to_dict()`, and `SOURCE_LIMITATIONS`.
- Typed exceptions: `SearchAnalyticsError` and 13 subclasses with diagnostic fields.
- Google response metadata, including `first_incomplete_date`, and the returned aggregation type, consolidated across pages with explicit partial and conflicting states.
- Strict validation of arguments before authentication, and of every response page. Includes the filter requirements of `byNewsShowcasePanel`.
- Pagination accounting (`row_count`, `page_count`, `request_count`) and an explicit error when `max_pages` is reached before completion.
- Execution time controls: `request_timeout`, and `deadline` as a cooperative limit.
- Non-interactive authentication with supplied user or service-account credentials, or an injected service.
- `__version__` is importable from the package.

### Security
- With supplied credentials, queries use a controlled HTTPS transport: one send per query, no redirects and no resend after HTTP 401.
- Structured errors expose only reviewed Google and OAuth reason codes, never credentials, response bodies or the original exception.

### Changed
- `urllib3` is declared as a dependency. It was already installed through `requests`; no version is imposed.
- The publish workflow runs the test suite on all supported Python versions, then builds and validates the distributions, and publishes those exact files from a separate job after verifying their checksums.
- The README documents known limitations of the older functions and the tested dependency combinations.

### Compatibility
- `authorize_creds()`, `fetch_and_store_gsc_data()` and `fetch_search_analytics()` are unchanged.
- Existing minimum dependency versions are unchanged.
- Python 3.11, 3.12, 3.13 and 3.14 remain supported.

## 1.1.0

- Added `fetch_search_analytics()` with Generative AI and Web Multimodal reporting.
- Made `authorize_creds` importable from the package.
- Python 3.11 is the minimum version.
