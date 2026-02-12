# HN Acquisition Worklog

Last updated: 2026-02-12

## Completed Work (Method 1 Baseline)
- Ranking/data preparation:
  - `scripts/update_hn_popularity.py`
  - `hn_popularity_default_table.csv`
  - `hn_popularity_authors_topics.csv`
  - `data/domains/top100.csv`
- Site crawler foundation:
  - `scripts/crawl_hn_domains.py`
  - URL discovery: feed, sitemap, shallow crawl
  - Extraction fallback: adapter -> generic blocks -> minimal fallback
  - Dedup: URL index + content hash
  - Incremental artifacts: `state/crawl_state.json`, `logs/crawl_runs/*.json`

## Pilot Validation Results
- Dry run:
  - top 2 domains
  - log: `logs/crawl_runs/20260211-110928.json`
- Real run 1:
  - domain: `paulgraham.com`
  - discovered: 20
  - saved: 18
  - log: `logs/crawl_runs/20260211-111011.json`
- Real run 2:
  - domain: `krebsonsecurity.com`
  - discovered: 25
  - saved: 23
  - log: `logs/crawl_runs/20260211-111205.json`

## Current Decision
- `Method 2` (HN domain detail table) becomes primary ingestion route.
- `Method 1` remains active as fallback/backfill and freshness tracking support.
- Why this decision:
  - Method 2 keeps HN-native relevance metadata (`score`, `comments`, item link) with each story URL.
  - Method 1 remains necessary for long-term freshness and for content not yet represented in HN domain listings.

## Completed Work (Method 2)
- Index sync implementation:
  - `scripts/sync_hn_domain_index.py`
  - outputs `hn_story_index.jsonl` with `story_url`, `hn_score`, `hn_comments`, `hn_item_url`
- Article sync implementation:
  - `scripts/sync_hn_index_articles.py`
  - fetches `story_url` pages and stores normalized article JSON records
- Method 2 state/log artifacts:
  - `state/hn_index_state.json`
  - `state/hn_article_state.json`
  - `logs/hn_index_runs/20260211-173119.json`
  - `logs/hn_article_runs/20260211-173436.json`

## Method 2 Pilot Results
- Index pilot:
  - domains: top 3
  - per-domain story limit: 20
  - total indexed stories: 60
  - comments fetched from HN API: 60
- Article pilot:
  - domains: top 2
  - per-domain article limit: 10
  - saved articles: 19
  - extraction failures: 1

## Validation Batch (Top 5 Domains)
- Index sync run:
  - command scope: top 5 domains, 150 stories/domain
  - result: 750 indexed stories, 690 new comment lookups
  - log: `logs/hn_index_runs/20260211-174151.json`
- Article sync run:
  - command scope: top 5 domains, 80 stories/domain
  - result: 364 saved articles
  - log: `logs/hn_article_runs/20260211-174543.json`
- Current per-domain snapshot:
  - `paulgraham.com`: index 150, articles 64
  - `krebsonsecurity.com`: index 150, articles 80
  - `simonwillison.net`: index 150, articles 80
  - `daringfireball.net`: index 150, articles 80
  - `jvns.ca`: index 150, articles 79

## Paul Graham Clean Re-Run (Method 2)
- Before rerun:
  - removed old output under `data/hn_index/paulgraham_com/articles`
  - removed `data/hn_index/paulgraham_com/article_index.json`
- Extractor update:
  - improved fallback handling for short block extraction in `scripts/sync_hn_index_articles.py`
- Rerun result:
  - stories available: 150
  - saved articles: 114
  - fetch failures: 0
  - extract failures: 0
  - log: `logs/hn_article_runs/20260211-183449.json`
- Unstored breakdown:
  - `skipped_existing_url`: 13
  - `duplicate_content_hash`: 23
  - details file: `data/hn_index/paulgraham_com/article_failures.jsonl`

## Cross-Domain Recheck + Incident (2026-02-12)
- Recheck command (top 5, full cap):
  - `python scripts/sync_hn_index_articles.py --max-domains 5 --max-articles-per-domain 200 --sleep-seconds 0`
- Log:
  - `logs/hn_article_runs/20260211-191502.json`
- Observed result:
  - no newly saved articles in this run
  - many `fetch_failed` with `http_status=0` on unresolved URLs
- Additional verification:
  - DNS resolution failed in this runtime during manual checks (`Could not resolve host`)
- Interpretation:
  - this run is treated as an environment/connectivity incident, not direct extractor regression
  - existing saved article files remain usable for offline quality checks

## Quality Audit Added (2026-02-12)
- Added script:
  - `scripts/audit_hn_index_quality.py`
- Audit run:
  - `python scripts/audit_hn_index_quality.py`
  - output: `logs/hn_quality_audits/20260211-191719.json`
- Current snapshot (top 5 already in `data/hn_index`):
  - `paulgraham.com`: stories 150, unique URLs 131, saved 114, coverage 0.870
  - `krebsonsecurity.com`: stories 150, unique URLs 143, saved 80, coverage 0.559
  - `simonwillison.net`: stories 150, unique URLs 149, saved 80, coverage 0.537
  - `daringfireball.net`: stories 150, unique URLs 146, saved 80, coverage 0.548
  - `jvns.ca`: stories 150, unique URLs 140, saved 79, coverage 0.564
- Extractor-quality signal from saved corpus:
  - `krebsonsecurity.com`, `simonwillison.net`, `daringfireball.net`, `jvns.ca`:
    - parser = `generic_blocks` for all saved articles
    - no very-short (<500 chars) saved articles
  - `paulgraham.com`:
    - high minimal-fallback usage due template structure
    - still improved vs earlier 64-article result

## New Documentation Added
- Incidents and lessons:
  - `docs/hn-ingestion-lessons.md`
- Method 2 architecture and data contracts:
  - `docs/hn-method2-architecture.md`

## Reachability Follow-Up (2026-02-12)
- User reported some `fetch_failed` URLs were actually accessible in browser.
- Re-investigation result:
  - sandbox environment had DNS resolution errors (`gaierror` / `Could not resolve host`)
  - outside sandbox, sampled URLs returned normal `301/200`
  - full outside-sandbox recheck of prior `fetch_failed` rows:
    - `simonwillison_net`: 70/70 reachable
    - `krebsonsecurity_com`: 64/64 reachable
- Recovery runs (outside sandbox network):
  - `python scripts/sync_hn_index_articles.py --domain simonwillison.net --max-articles-per-domain 200 --sleep-seconds 0`
    - saved new: 69
    - log: `logs/hn_article_runs/20260211-211826.json`
  - `python scripts/sync_hn_index_articles.py --domain krebsonsecurity.com --max-articles-per-domain 200 --sleep-seconds 0`
    - saved new: 63
    - log: `logs/hn_article_runs/20260211-211920.json`
  - `python scripts/sync_hn_index_articles.py --domain jvns.ca --max-articles-per-domain 200 --sleep-seconds 0`
    - saved new: 61
    - log: `logs/hn_article_runs/20260211-212137.json`
  - `python scripts/sync_hn_index_articles.py --domain daringfireball.net --max-articles-per-domain 200 --sleep-seconds 0`
    - saved new: 66
    - log: `logs/hn_article_runs/20260211-212722.json`
- Current totals after recovery:
  - `data/hn_index/simonwillison_net/article_index.json`: 149 URLs
  - `data/hn_index/krebsonsecurity_com/article_index.json`: 143 URLs
  - `data/hn_index/jvns_ca/article_index.json`: 140 URLs
  - `data/hn_index/daringfireball_net/article_index.json`: 146 URLs
- Script telemetry improvements:
  - `scripts/sync_hn_index_articles.py` now records:
    - `fetch_error_type`
    - `fetch_error_detail`
    - `fetch_error_classification`
    - summary `fetch_error_counts`
  - summary now includes:
    - `saved_articles_new`
    - `saved_articles_total`

## Frontend: Article Browser (2026-02-11)
- New scripts:
  - `scripts/build_frontend_data.py` — aggregates article metadata into `frontend/data/articles_meta.json`
  - `scripts/serve_frontend.py` — dev server (port 8080) with `/api/article/<slug>/<id>` endpoint
  - `scripts/generate_summaries.py` — AI summary generation via gemini CLI (Prompt B: structured Core Thesis / Key Arguments / Takeaways)
- New frontend:
  - `frontend/index.html` — single-page app with author filters, score threshold, top-N, By Author/Global Top tabs, article modal reader
  - Markdown rendering for AI summaries (headers, bold, bullets, code, horizontal rules)
  - Collapsible summary cards with "Show more" / "Show less" toggle
- Summary generation test:
  - domain: `paulgraham_com`, 10 articles processed, 10 updated, 0 failed
  - prompt template comparison: tested 3 variants (A=bullets, B=structured, C=paragraph) on 3 long articles
  - selected Prompt B for best structure/density/reliability tradeoff
  - timeout: default 120s with automatic retry at 2x on timeout (MAX_RETRIES=2)
- Build result:
  - `frontend/data/articles_meta.json`: 5 domains, 692 articles
- New documentation:
  - `docs/hn-frontend-architecture.md` — frontend architecture, data contracts, API, summary pipeline
  - Updated `docs/hn-article-acquisition-plan.md` — added Phase 1D, updated next steps
  - Updated `CLAUDE.md` — added frontend directory layout and commands
