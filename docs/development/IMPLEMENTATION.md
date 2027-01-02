# gsc-api-handler 1.2.0 — implementation record

Internal document. Excluded from the wheel and source distribution.
Public API semantics are documented once, in the README.

## Checkpoint

| Item | State |
|---|---|
| Baseline | `v1.1.0`, `13a90b7d7e11dc62b0f03486598216499a27eea0`, 74 tests passing |
| Branch | `feat/structured-result-api`; one local implementation commit authorized |
| Acceptance | Implementation and backward compatibility accepted by the owner within the tested contract; 1.2.0 accepted as a minor release |
| Audit remediation | A01–A03 fixed and verified; A04 resolved by owner decision Option A; A05 accepted with evidence limitation |
| Push, tag, PyPI | Require separate owner authorization |
| External consumer acceptance | Not performed here |

## Specification

One new public function, `fetch_search_analytics_result()`, in three new modules:

- `search_analytics.py`: result types, validation, pagination, consolidation
- `errors.py`: public errors and deterministic classification
- `_transport.py`: private single-send transport and credential checks

`auth.py`, `fetcher.py` and `utils.py` are unchanged.

## Decisions

| ID | Decision | Implementation |
|---|---|---|
| D01 | Soft deadline | `TimeBudget`, monotonic; checked before and after each blocking step and before returning |
| D02 | Short or empty page completes | `IncompletePaginationError` at `max_pages`; oversized pages rejected; no deduplication |
| D03 | Legacy behaviour frozen | `tests/test_legacy_contract.py`, which also passes on the v1.1.0 source |
| D04 | Tests gate publishing | `publish.yml`: `test` matrix, `needs: test`, `id-token` only on the publish job |
| D05 | Approved signature and defaults | Locked by `test_signature` |
| D06 | Counters | `request_count` increments immediately before query execution, after construction and method lookup; `page_count` includes the empty last page |
| D07 | Metadata and aggregation states | Both key spellings accepted; raw values kept per page |
| D08 | Strict validation | Whole page validated before it is counted |
| D09 | Two authentication modes | Exact credential types only; injected service documented as uncontrolled |
| D10 | Result model | Frozen dataclasses, input snapshots, `to_dict()` |

Implementation choices within those decisions:

- Credentials mode posts directly to the documented endpoint instead of building a `googleapiclient` service. This removes discovery and environment-driven endpoint changes. A test checks that the URL equals the one the Google client builds.
- `credentials.refresh()` is called directly because `before_request()` can start background threads in recent `google-auth` versions.
- When the deadline has expired, `DeadlineExceededError` wins over the underlying failure but keeps its `http_status`, `reason` and `cause_type`.
- HTTP 403 without a documented reason is `UnknownApiError`.
- Google's free-text error message is never exposed; only reviewed non-sensitive error codes are retained in `reason`. Unknown values become `None`.
- News Showcase aggregation requires an AND-group `NEWS_SHOWCASE` equality filter; additional search appearance conditions must also match `NEWS_SHOWCASE`.
- `aggregation_type_consistent` is a property derived from `response_aggregation_type_status`.

## Compliance matrix

| § of the original task | State | Evidence |
|---|---|---|
| 3 Backward compatibility | Met | `test_legacy*.py`, `test_ai_reporting.py` |
| 4 Structured result | Met | `test_consumer_configuration`, `test_to_dict_*` |
| 5 Empty versus failure | Met | `test_successful_empty_result`, `test_malformed_envelope` |
| 6 Scope and dimensions | Met | `test_date_only_*`, `test_valid_combinations`, `test_invalid_arguments` |
| 7 Metadata | Met | `test_metadata_consolidation` |
| 8 Errors | Met | `test_http_classification`, `test_exception_classification` |
| 9 Pagination | Met | pagination section of `test_structured_result.py` |
| 10 Bounded execution | Met with documented limits | `test_time_limits`, `test_slow_headers_*` |
| 11 Retry ownership | Met; token attempts unavoidable | `test_each_failure_is_sent_once` |
| 12 Non-interactive | Met | `no_interaction` fixture |
| 13 Row validation | Met | `test_malformed_row` |
| 14 Independence | Met | `test_no_storage_*`, `test_import_pulls_in_*` |
| 15 Source limits | Met | `SOURCE_LIMITATIONS`, README |
| 16 Tests | Met locally; CI not run | below |
| 18–20 Docs, release, handoff | Met | this directory, `CHANGELOG.md`, `dist/` |

## Independent audit remediation

| Finding | State | Evidence |
|---|---|---|
| A01 | **FIXED AND VERIFIED** | Before: `SECRETACCESSKEY123` in HTTP 403 `reason` and message. After: `reason=None`, absent from message, serialization, traceback and captured logs; nested, malformed, Unicode, long and refresh errors covered by regression tests. |
| A02 | **FIXED AND VERIFIED** | Before: a `byNewsShowcasePanel` request without a News Showcase filter returned a synthetic empty success. After: `InvalidRequestError`, `request_count=0`, before authentication. Valid AND-filter requests remain unchanged. |
| A03 | **FIXED AND VERIFIED** | Before: a `searchanalytics()` construction failure reported `request_count=1`. After: `0`; an execution that starts and fails reports `1`. |
| A04 | **RESOLVED BY OWNER DECISION — OPTION A** | Preserve `requests>=2.18.0` and bare direct `urllib3`. On Python 3.12, `requests==2.18.0`/`urllib3==1.21.1` and `2.24.0`/`1.25.11` fail to import on both v1.1.0 and v1.2.0. `2.25.0`/`1.26.5` passes 88 baseline tests and 403 corrected source and wheel tests. No newly raised minimum is justified. |
| A05 | **ACCEPTED WITH DOCUMENTED EVIDENCE LIMITATION** | Mutation log found at `/tmp/claude-1000/s/878674977639/scratchpad/mut.log`: 25 attempts, 23 applied, 21 killed, 2 survived. `allow_redirects=False` survives because `_NoRedirectSession.get_redirect_target()` still blocks redirects. The content-length check survives under the original urllib3 2.x environment, but removing it fails the truncated-body test under urllib3 1.26.18. The check is retained; the full mutation campaign was not independently rerun. |

The urllib3 1.x fallback uses private `raw._fp.read1`; urllib3 2.x offers `raw.read1`. Replacing the fallback with public `stream()` without preserving per-read deadline behavior was not justified by the available tests. The oldest *verified* Python 3.12 urllib3 patch is 1.26.5 (1.26.4 fails to import); this does not establish a floor for every Python version or requests pairing. The owner accepts the pre-existing invalid dependency combinations and the current metadata. Untested historical combinations are not certified.

## Original implementation-agent test report

Run locally on 2027-01-02. No Google or OAuth endpoint was contacted.

| Environment | Result |
|---|---|
| Python 3.11.18, 3.12.16, 3.13.5, 3.14.11, current dependencies | 373 passed each |
| Python 3.11.18, lowest direct dependencies | 373 passed |
| Python 3.12.16, `urllib3` 1.26.18, `requests` 2.28.2, `google-auth` 2.27.0 | 373 passed |

## Independently executed remediation tests

| Environment | Result |
|---|---|
| Python 3.13.5, `requests==2.34.2`, `urllib3==2.8.1`, `google-auth==2.63.7`, current source | 403 passed |
| Python 3.12.14, `requests==2.28.2`, `urllib3==1.26.18`, `google-auth==2.27.0`, `google-api-python-client==2.100.0`, `google-auth-httplib2==0.1.0`, `google-auth-oauthlib==1.0.0`, `python-dateutil==2.8.2`, `python-decouple==3.8`, `oauthlib==3.0.0`, current source | 403 passed |
| Python 3.12.14, same low-version environment with urllib3 1.26.5 overlaid, structured and transport tests | 315 passed |
| v1.1.0 baseline source plus legacy contract tests; corrected source legacy, contract and AI tests | 88 passed each |
| Python 3.12.14, corrected wheel installed at `/tmp/gsc-remediation-release-wheel-py312`, tests copied outside repository | 403 passed; imports resolve to the installed wheel target |
| Python 3.12.14, `requests==2.25.0` and `urllib3==1.26.5` with low-version Google dependencies | 88 baseline tests, 403 corrected source tests, 403 corrected installed-wheel tests passed |
| Python 3.13.5, `requests==2.25.0` and `urllib3==1.26.5` | 403 corrected source tests passed |

The superseded wheel (`28186` bytes, SHA-256 `dcdbf66300fb51caac23328fb7da88d8b10e49d7bbf0ad3dcf7d2a93d08313aa`) and source archive (`42605` bytes, SHA-256 `08bd1bcf8e55181a687e41c0a5456fb72323c5c8b6ab7bc5da2d93e21fcc0dc3`) were copied to `/tmp/gsc-remediation-superseded/` before replacement. Corrected release candidates: wheel `29004` bytes, SHA-256 `ad8e85b6ca9348396fa71fea391880171f3363c3f6993e852ad027acda28a85f`; source archive `44773` bytes, SHA-256 `66d32dd0db083616437b86ae5c0fcafff621013473dcf94f244b881bb4c50e14`.

The GitHub workflows have not run on GitHub. These independent runs used synthetic services and loopback only; the earlier agent's Python 3.11 and 3.14 runs were not repeated.

## Final acceptance and external gates

The owner accepts the existing public signatures, defaults, return structures, SQLite and authentication behavior, and overall, Generative AI and Web Multimodal reporting within the tested contract. `auth.py`, `fetcher.py` and `utils.py` are byte-identical to v1.1.0. Existing dependency minimums are preserved, so no migration is identified for a previously working configuration. This does not certify every historical dependency combination.

After the local implementation commit, a pull request and GitHub CI execution remain pending, including verification of the corrected source across the complete supported Python matrix. External ingestion consumer acceptance, final release approval and date, final artifact preparation if needed, a release tag, and PyPI publication each require separate work and authorization. The local commit is not a published release.

## Runtime limitations

- DNS, slow response headers, credential refresh and injected services can exceed the deadline.
- `google-auth` makes 3 or 4 token attempts (by version) when the token endpoint is unavailable.
- An injected service may resend requests after HTTP 401 or a dropped connection. This was measured with the default Google stack.
- All rows are held in memory; a failure discards them.

## Legacy technical debt (unchanged by decision D03)

- `execute_request` turns every exception into an empty response.
- `fetch_and_store_gsc_data` can report partial data as success, and stops early when a row is skipped.
- `fetch_search_analytics` accepts error bodies with HTTP 200 and malformed rows, and stops silently after 10,000 pages.
- `fetch_search_analytics(scope="overall")` uses the AI default dimensions.
