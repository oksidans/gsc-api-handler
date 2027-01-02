# Changelog

## 1.2.0 — unreleased

### Fixed during release-candidate audit
- Expose only reviewed safe Google and OAuth reason codes in structured errors.
- Validate News Showcase aggregation filters before authentication.
- Count Search Analytics requests when execution starts, excluding service setup failures.

### Added
- `fetch_search_analytics_result()`: structured results, strict response validation, typed errors, response metadata, pagination accounting, time limits and non-interactive authentication.
- `SearchAnalyticsResult`, `RequestContext`, `ResponseMetadata`, `SOURCE_LIMITATIONS`, the `SearchAnalyticsError` hierarchy and `__version__`.

### Changed
- `urllib3` is declared as a dependency. It was already installed through `requests`; no version is imposed.
- The publish workflow runs the test suite on all supported Python versions before publishing.
- The README documents known limitations of the older functions.

### Compatibility
- `authorize_creds()`, `fetch_and_store_gsc_data()` and `fetch_search_analytics()` are unchanged.
- Python 3.11, 3.12, 3.13 and 3.14 remain supported.

## 1.1.0

- Added `fetch_search_analytics()` with Generative AI and Web Multimodal reporting.
- Made `authorize_creds` importable from the package.
- Python 3.11 is the minimum version.
