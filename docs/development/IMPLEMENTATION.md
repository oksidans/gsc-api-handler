# gsc-api-handler 1.2.0 — implementation record

Internal document. Excluded from the wheel and source distribution.
Public API semantics are documented once, in the README.

## Checkpoint

| Item | State |
|---|---|
| Baseline | `v1.1.0`, `13a90b7d7e11dc62b0f03486598216499a27eea0`, 74 tests passing |
| Implementation | `12a0c9a4fd1750002066296488fcbbc7f56ea7a8`, accepted by the owner |
| Backward compatibility | Accepted by the owner within the tested contract; 1.2.0 is a minor release |
| Independent audit | Complete; A01–A05 closed (below) |
| Merge | [PR #3](https://github.com/oksidans/gsc-api-handler/pull/3), merge commit `515f369a03bde2ab0a88217f0626d0a4cb54cc57`; local and remote `main` synchronized |
| CI | [Pull request](https://github.com/oksidans/gsc-api-handler/actions/runs/53222959839) and [post-merge](https://github.com/oksidans/gsc-api-handler/actions/runs/53224672909) runs succeeded on Python 3.11, 3.12, 3.13 and 3.14 (403 tests each) |
| Release preparation | Accepted by the owner, including the release workflow and the CI package check; on branch `release/1.2.0` |
| PyPI | 1.2.0 is **not published**; the latest published version is 1.1.0. No `v1.2.0` tag exists |

**Release lifecycle decision (owner):** the library is released on its own
criteria. External consumer acceptance is optional integration verification and
not a release gate unless the owner requires it for a particular release.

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
| D04 | Tests gate publishing | `publish.yml`: `test` matrix, then `build`, then `publish`; `id-token` only on the publish job |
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
| 16 Tests | Met locally and in CI | below |
| 18–20 Docs, release, handoff | Met | this directory, `CHANGELOG.md`, `dist/` |

## Independent audit remediation

| Finding | State | Evidence |
|---|---|---|
| A01 | **FIXED AND VERIFIED** | Before: `SECRETACCESSKEY123` in HTTP 403 `reason` and message. After: `reason=None`, absent from message, serialization, traceback and captured logs; nested, malformed, Unicode, long and refresh errors covered by regression tests. |
| A02 | **FIXED AND VERIFIED** | Before: a `byNewsShowcasePanel` request without a News Showcase filter returned a synthetic empty success. After: `InvalidRequestError`, `request_count=0`, before authentication. Valid AND-filter requests remain unchanged. |
| A03 | **FIXED AND VERIFIED** | Before: a `searchanalytics()` construction failure reported `request_count=1`. After: `0`; an execution that starts and fails reports `1`. |
| A04 | **RESOLVED BY OWNER DECISION — OPTION A** | Preserve `requests>=2.18.0` and bare direct `urllib3`. On Python 3.12, `requests==2.18.0`/`urllib3==1.21.1` and `2.24.0`/`1.25.11` fail to import on both v1.1.0 and v1.2.0. `2.25.0`/`1.26.5` passes 88 baseline tests and 403 corrected source and wheel tests. No newly raised minimum is justified. |
| A05 | **ACCEPTED WITH DOCUMENTED EVIDENCE LIMITATION** | Mutation campaign of the original implementation agent: 25 mutations attempted, 23 applied, 21 killed, 2 survived; 2 did not match the source and were not tested. Survivors: `allow_redirects=False` (redirects are still blocked by `_NoRedirectSession.get_redirect_target()`) and the content-length check (survives with urllib3 2.x, but its removal fails the truncated-body test with urllib3 1.26.18, so it is retained). The raw log was kept only in temporary storage and is summarized here. The campaign predates the audit remediation and was not independently rerun. |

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
| Python 3.12.14, corrected wheel installed outside the repository, tests copied outside the repository | 403 passed; imports resolve to the installed wheel target |
| Python 3.12.14, `requests==2.25.0` and `urllib3==1.26.5` with low-version Google dependencies | 88 baseline tests, 403 corrected source tests, 403 corrected installed-wheel tests passed |
| Python 3.13.5, `requests==2.25.0` and `urllib3==1.26.5` | 403 corrected source tests passed |

The earlier agent's Python 3.11 and 3.14 runs were not repeated during remediation; CI and the release preparation below covered them afterwards. All local runs used synthetic services and loopback only.

## Release preparation, 2027-01-02

Source: clean clone of `515f369` plus the documentation changes of this phase. No Python source, test or dependency file changed. After each of the two later workflow revisions, the four current-dependency runs, the installed-wheel run and both legacy runs were repeated with the same results.

| Environment | Result |
|---|---|
| Python 3.11.18, 3.12.16, 3.13.5, 3.14.11, current dependencies, source | 403 passed each |
| Python 3.12.16, `requests==2.28.2`, `urllib3==1.26.18`, `google-auth==2.27.0`, source | 403 passed |
| Python 3.12.16, `requests==2.25.0`, `urllib3==1.26.5`, lowest Google dependencies, source | 403 passed |
| Python 3.12.16, new wheel in a clean environment, tests outside the repository | 403 passed; imports resolve to the installed package |
| Legacy, contract and AI tests on v1.1.0 source and on the new wheel | 88 passed each |
| `requests==2.18.0`/`urllib3==1.21.1` and `2.24.0`/`1.25.11` on Python 3.12 | Import fails on both v1.1.0 and v1.2.0, confirming A04 |

Build: `build` 1.6.1, `hatchling` 1.33.0. Builds on Python 3.11.18 and 3.12.16 were byte-identical. `twine check --strict` passed. Neither archive contains credentials, databases, internal documents or local instruction files.

### Artifact history

| Set | File | Bytes | SHA-256 |
|---|---|---|---|
| **Recommended**, `dist/final-1.2.0-audit/` | wheel | 29359 | `f74ab0688285078af211f1cfe6ca3a1bdab5f83f934c4319653adaac622871d0` |
| | sdist | 47039 | `da8f4bc36f80e8ca81cc9ed96e35efb20be4128a1fde9e8824c2b1d9b75018d5` |
| Before the final audit, `dist/final-1.2.0-ci/` (preserved) | wheel | 29359 | `f74ab0688285078af211f1cfe6ca3a1bdab5f83f934c4319653adaac622871d0` |
| | sdist | 47042 | `552bbbff54b8c5faccb2a33b7d00d79af64ecb9e92868fcbe8b7281476e094de` |
| Before the CI package check, `dist/final-1.2.0-pipeline/` (preserved) | wheel | 29359 | `f74ab0688285078af211f1cfe6ca3a1bdab5f83f934c4319653adaac622871d0` |
| | sdist | 46421 | `53b9db272f88289337d0979e376017a7f533798b92a928181d2c8c87b37b5675` |
| Accepted before the workflow revision, `dist/final-1.2.0/` (preserved) | wheel | 29359 | `f74ab0688285078af211f1cfe6ca3a1bdab5f83f934c4319653adaac622871d0` |
| | sdist | 45402 | `204198b96b581e587f7dc3229bbabd4e0b99fad39c80f5c5bc39a4bbefed2394` |
| Audited, `dist/` (preserved) | wheel | 29004 | `ad8e85b6ca9348396fa71fea391880171f3363c3f6993e852ad027acda28a85f` |
| | sdist | 44773 | `66d32dd0db083616437b86ae5c0fcafff621013473dcf94f244b881bb4c50e14` |
| Superseded before audit remediation (temporary copies only) | wheel | 28186 | `dcdbf66300fb51caac23328fb7da88d8b10e49d7bbf0ad3dcf7d2a93d08313aa` |
| | sdist | 42605 | `08bd1bcf8e55181a687e41c0a5456fb72323c5c8b6ab7bc5da2d93e21fcc0dc3` |

The wheels of the four newest sets are byte-identical. Their sdists differ only in files they contain: `ci.yml` in the two newest sets, and before that `publish.yml` and `CHANGELOG.md`. `CONSUMER_HANDOFF.md` lists the set from before the final audit; its wheel is the same file. Compared with the audited set, the README, the package description generated from it, and the wheel's `RECORD` also differ. All Python files are identical. No artifact is approved for publication until the owner says so.

## Remaining publication activities

Each step needs owner authorization: commit, push, pull request with CI, merge, release tag (which starts publication), then verification of the published package.

The owner accepted the release preparation and selected separate build and publish jobs with manual approval. `publish.yml` now has three stages:

1. **test**: the existing matrix, Python 3.11 to 3.14.
2. **build**: checks that the tag equals `v` plus the package version, builds with pinned tools, checks the file names, runs `twine check --strict`, and shows checksums and contents in the run summary.
3. **publish**: runs only for a `v*` tag push in the `pypi` environment, verifies the files against the build job's checksums, and uploads them without rebuilding. Only this job has `id-token: write`.

`ci.yml` also builds and validates the package for every pull request and push to `main`, with the same pinned tools. It checks file names and metadata, runs `twine check --strict`, and uploads the files with their checksums for inspection. It has no `pypi` environment, no OIDC permission and no publishing step.

Verified locally: `actionlint` with `shellcheck` on both workflows; each workflow's own commands on a clean clone; and rejection of a wrong tag, a branch, missing or extra files, invalid metadata, and changed files or manifests.

Not verified until a real GitHub run: the new CI package job and its checksums, artifact transfer between jobs, the approval pause, and Trusted Publishing from the new job.

**`pypi` environment.** The first check on 2027-01-02 found no protection rules. The owner then configured the environment the same day:

| Setting | Value | Evidence |
|---|---|---|
| Required reviewer | `oksidans` | GitHub API and owner screenshots |
| Prevent self-review | Disabled | GitHub API and owner screenshots |
| Administrator bypass | Disabled | GitHub API and owner screenshots |
| Wait timer | Disabled | GitHub API and owner screenshots |
| Deployment rule | Tags matching `v*` only; no branches | GitHub API and owner screenshots |
| Existing tags matching the rule | 4 | Owner screenshots and the remote tag list |
| Environment secrets and variables | None | Owner screenshots only |

The API evidence comes from unauthenticated read-only requests to the public repository. The settings are verified, but no release run has yet demonstrated the approval pause.

### Final release commit audit

| Finding | State |
|---|---|
| R01 Outdated `pypi` environment status in this document | Corrected above |
| R02 No workflow-level permissions in `ci.yml` | `contents: read` declared for the whole workflow |
| R03 Environment settings not independently verified | Verified through the GitHub API, except secrets and variables |

Integration status, not a release gate: no external consumer acceptance result has been recorded.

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
