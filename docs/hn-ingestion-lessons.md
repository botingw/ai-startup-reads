# HN Ingestion Lessons

Last updated: 2026-02-12

## Purpose
- Keep a durable, append-only record of ingestion incidents, root causes, and fixes.
- Reduce repeated debugging cost when onboarding another AI or continuing work after context loss.
- Focus on operationally useful lessons, not only failures.

## How To Use
- Add one incident entry per notable issue or decision.
- Keep entries concise and concrete:
  - symptom
  - impact
  - root cause
  - fix
  - prevention / follow-up
- Link to exact artifacts (logs/scripts/data paths) whenever possible.

## Incident Log

### 2026-02-11: Paul Graham under-extraction (64 saved vs 150 stories)
- Symptom:
  - `data/hn_index/paulgraham_com/article_index.json` had far fewer saved articles than story rows.
- Impact:
  - Significant loss of Method 2 corpus coverage for rank-1 domain.
- Root cause:
  - Some Paul Graham templates store essay body in table-heavy markup.
  - Block extractor found short fragments in `<p>/<h*>`, and previous logic did not force fallback when block result was too short.
- Fix:
  - Updated `scripts/sync_hn_index_articles.py`:
    - if block extraction text is short (`< 400` chars), switch to minimal fallback parser.
  - Added explicit unstored diagnostics:
    - `article_failures.jsonl`
    - `article_failures_summary.json`
    - reason counts (`fetch_failed`, `text_too_short`, `duplicate_content_hash`, `skipped_existing_url`, etc.)
- Verification:
  - Clean rerun (delete old Paul article outputs, rerun domain):
    - saved increased to 114 (from 64).
  - Log:
    - `logs/hn_article_runs/20260211-183449.json`
- Prevention:
  - Keep per-domain parser distribution and short-text thresholds in routine audit.

### 2026-02-12: Cross-domain rerun produced many `fetch_failed` with HTTP status `0`
- Symptom:
  - For unresolved stories in top-5 rerun, failures were mostly `fetch_failed` with `http_status = 0`.
- Impact:
  - New saves were zero in that run; failure counts were inflated by environment-level fetch failure.
- Evidence:
  - Run log: `logs/hn_article_runs/20260211-191502.json`
  - Manual checks failed DNS resolution in this environment:
    - `curl ... daringfireball.net` -> `Could not resolve host`
    - same for `jvns.ca`, `krebsonsecurity.com`
- Root cause:
  - Runtime environment DNS/network availability issue, not necessarily extractor/parser logic.
- Mitigation:
  - Treat this run as connectivity incident.
  - Use offline quality audit over already-saved corpus to continue validation.
- Prevention:
  - Add preflight connectivity checks before large fetch runs.
  - Distinguish infra/network failures from extraction failures in reporting and plan decisions.

### 2026-02-12: User recheck confirmed story URLs are reachable
- Symptom:
  - User could open URLs that our `article_failures.jsonl` marked as `fetch_failed` (`http_status=0`).
- Investigation:
  - In sandbox: DNS resolution failed (`gaierror`, `Could not resolve host`).
  - Outside sandbox: same URLs returned normal `301 -> 200` responses.
  - Full recheck outside sandbox:
    - `simonwillison_net`: 70/70 previously failed URLs reachable
    - `krebsonsecurity_com`: 64/64 previously failed URLs reachable
- Conclusion:
  - Those `fetch_failed` records were environment/sandbox-network artifacts, not dead URLs.
- Fix:
  - Re-synced both domains outside sandbox and recovered missing articles:
    - `simonwillison.net`: total saved URLs = 149
    - `krebsonsecurity.com`: total saved URLs = 143
  - Upgraded failure telemetry in `scripts/sync_hn_index_articles.py`:
    - add `fetch_error_type`
    - add `fetch_error_detail`
    - add `fetch_error_classification`
    - add aggregated `fetch_error_counts` in summary/state
  - Added clearer summary counters:
    - `saved_articles_new`
    - `saved_articles_total`

### 2026-02-12: Count mismatch caused by run parameter (`--max-articles-per-domain 80`)
- Symptom:
  - Story index had 150 rows but article files were around 80 for several domains.
- Impact:
  - Looked like extraction regression but was mostly configuration scope mismatch.
- Root cause:
  - Earlier validation run intentionally capped per-domain article attempts to 80.
- Fix:
  - Document run parameters in worklog with explicit expectations.
  - Add consistency audit metrics:
    - `stories_total`
    - `unique_story_urls`
    - `saved_article_urls`
    - unstored reasons
- Prevention:
  - Always compare counts under same cap or on uncapped rerun.

## Repeatable Diagnostics
- Step 1:
  - compare `hn_story_index.jsonl` rows vs `article_index.json` saved URLs
- Step 2:
  - inspect `article_failures_summary.json` reason counts
- Step 3:
  - inspect parser distribution and short-text counts
- Step 4:
  - if many `http_status = 0`, validate DNS/connectivity before changing parser logic
