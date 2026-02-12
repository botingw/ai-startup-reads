# HN Top 100 Article Acquisition Plan

Last updated: 2026-02-12

## Project Background
- This project builds a reusable data pipeline for high-quality technical writing from the highest-ranking personal-blog domains on Hacker News popularity rankings.
- Data source context:
  - ranking and domain metadata come from the HN popularity dataset/tools page
  - domain detail pages expose HN-linked story rows with `Date`, `Story`, `Score`, `Comments`
- Long-term project goal:
  - maintain a continuously updated article corpus
  - preserve quality and provenance
  - support downstream analysis/search/summarization workloads

## Problem Framing (What + Why)
- We need both:
  - `what`: reliable and repeatable extraction/storage workflow
  - `why`: explicit rationale for data-source priority and architecture choices
- Main tradeoff:
  - direct site crawling gives freshness but weak HN popularity context
  - HN domain table gives high-signal popularity context but may miss newest non-HN-indexed posts
- Decision:
  - prioritize HN table ingestion first for quality and signal density
  - keep site crawling for backfill and freshness tracking

## Documentation Strategy (What to Maintain)
- Keep a minimal but role-separated doc set:
  - strategy/roadmap: `docs/hn-article-acquisition-plan.md`
  - implementation architecture + data contracts: `docs/hn-method2-architecture.md`
  - chronological execution progress: `docs/hn-worklog.md`
  - incidents + lessons learned: `docs/hn-ingestion-lessons.md`
- Why:
  - lowers AI-to-AI handoff cost
  - avoids overloading one giant document
  - reduces stale-doc risk by giving each file one clear responsibility

## Method Overview
- `Method 1` (Direct Site Crawling):
  - crawl each target domain directly (feed/sitemap/archive links)
  - extract full article text from article pages
  - strengths:
    - better for discovering newest posts and chronological site updates
    - can find content not surfaced in HN domain table
  - weaknesses:
    - heterogeneous site structures increase engineering complexity
    - no native HN score/comments context
- `Method 2` (HN Domain Detail Ingestion):
  - ingest rows from `https://refactoringenglish.com/tools/hn-popularity/domain/?d=<domain>`
  - each row maps to article URL plus HN popularity signals (`score/comments/item`)
  - strengths:
    - immediate high-quality seed set with relevance signal
    - simple and consistent source structure across domains
  - weaknesses:
    - newest site content may not appear immediately
    - chronology reflects HN submissions, not always canonical publish order

## Strategy Update (2026-02-11)
- Priority changed:
  - `Method 2` is now the primary ingestion path.
  - `Method 1` remains implemented and will be used as fallback and for incremental freshness later.
- Why:
  - `Method 2` preserves HN context (`Date`, `Story`, `Score`, `Comments`) and directly links each story to both article URL and HN discussion URL.
  - This gives immediate high-quality, high-signal corpus construction.

## Strategy Update (2026-02-12)
- Keep Method 2 as primary path, but add explicit quality and incident controls:
  - run offline quality audit after article sync (`scripts/audit_hn_index_quality.py`)
  - classify environment/network failures separately from extractor logic issues
  - use incident log to preserve root-cause knowledge for future runs and handoffs

## Method 2 Implementation Status (2026-02-11)
- Implemented scripts:
  - `scripts/sync_hn_domain_index.py`
  - `scripts/sync_hn_index_articles.py`
- Method 2 index data layout:
  - `data/hn_index/<domain_slug>/hn_story_index.jsonl`
  - `data/hn_index/<domain_slug>/summary.json`
  - `state/hn_index_state.json`
  - `logs/hn_index_runs/<timestamp>.json`
- Method 2 article data layout:
  - `data/hn_index/<domain_slug>/articles/<article_id>.json`
  - `data/hn_index/<domain_slug>/article_index.json`
  - `state/hn_article_state.json`
  - `logs/hn_article_runs/<timestamp>.json`
- Pilot results:
  - Index sync (top 3, each 20 stories): 60 stories indexed, 60 comment counts fetched
  - Article sync (top 2, each 10 stories): 19 articles saved, 1 extraction failure

## Phase 1 Status
- Implemented:
  - `scripts/crawl_hn_domains.py`
  - `data/domains/top100.csv`
- Verified with pilot runs:
  - dry run: top 2 domains (discovery only)
  - real run: top 1 domain (`paulgraham.com`) with 20 discovered URLs, 18 saved articles
  - real run: `krebsonsecurity.com` with 25 discovered URLs, 23 saved articles
- Produced state/log artifacts:
  - `state/crawl_state.json`
  - `logs/crawl_runs/20260211-110928.json`
  - `logs/crawl_runs/20260211-111011.json`
  - `logs/crawl_runs/20260211-111205.json`
- Method 1 status:
  - complete for baseline pipeline
  - retained as reusable module for later freshness tracking and coverage backfill

## Phase 1 Run Commands
- Rebuild top ranking table (if needed):
  - `python scripts/update_hn_popularity.py`
- Crawl top 10 domains (initial pilot):
  - `python scripts/crawl_hn_domains.py --max-domains 10 --max-urls-per-domain 200 --crawl-pages-per-domain 20`
- Crawl a single domain for debugging:
  - `python scripts/crawl_hn_domains.py --domain paulgraham.com --max-urls-per-domain 100`
- Discovery-only test run:
  - `python scripts/crawl_hn_domains.py --max-domains 5 --dry-run`

## Task Goal
- Build an automated pipeline that downloads as many high-quality articles as possible from the top 100 domains in `hn_popularity_default_table.csv`.
- Store content in a consistent project structure so historical data is preserved and future updates are incremental.
- Track newly published articles continuously.

## Scope
- Input domain list: top 100 domains ranked by HN popularity defaults (`2006-10-09` to latest date, limit 100).
- Target output: clean article text + metadata (URL, title, publish date, author if available, extraction quality indicators).
- Primary objective: maximize high-quality successfully extracted articles, not necessarily 100% site coverage.

## Constraints And Risks
- Different website structures (static HTML, WordPress, custom CMS, Substack, blogspot, etc.).
- Missing or broken feeds/sitemaps on some domains.
- Anti-bot protections, rate limits, dynamic rendering, or paywalls.
- Ambiguous non-article pages (tag pages, archives, home pages).
- Possible legal/usage constraints (`robots.txt`, terms of service).

## Repository Data Layout
- `data/domains/top100.csv`
  - canonical working copy of top domains (from `hn_popularity_default_table.csv`)
- `data/domains/<domain_slug>/domain_config.json`
  - crawl strategy, adapter type, known selectors, include/exclude URL rules
- `data/domains/<domain_slug>/urls_discovered.jsonl`
  - discovered candidate article URLs with source (`rss`, `sitemap`, `crawl`)
- `data/domains/<domain_slug>/articles/<article_id>.json`
  - metadata + cleaned text + extraction diagnostics
- `data/domains/<domain_slug>/raw/<hash>.html`
  - optional raw HTML cache for debugging/reprocessing
- `state/crawl_state.json`
  - incremental checkpoints (`last_checked`, etag/last-modified, retry counters)
- `logs/crawl_runs/<timestamp>.json`
  - run summary metrics and failures

## Execution Plan

### Phase 1A: Method 1 Baseline (Completed)
- Unified crawler pipeline with adapter hooks.
- Discovery channels implemented:
  1. RSS/Atom feeds
  2. sitemap.xml (including sitemap index)
  3. archive/category pages crawl (depth-limited)
- Extraction fallback chain implemented:
  1. domain-specific adapter (if exists)
  2. generic text-block extraction
  3. minimal fallback
- Dedup implemented by URL index + content hash.

### Phase 1B: Method 2 Core (Now In Progress)
- Build HN-domain collector that reads each domain detail view from:
  - `https://refactoringenglish.com/tools/hn-popularity/domain/?d=<domain>`
- Extract table rows with:
  - `date`
  - `story_title`
  - `story_url`
  - `score`
  - `comments`
  - `hn_item_url`
- Persist per-domain story index:
  - `data/hn_index/<domain_slug>/hn_story_index.jsonl`
- Then fetch `story_url` and store article content into:
  - `data/hn_index/<domain_slug>/articles/<article_id>.json`
- Merge strategy:
  - use `story_url` canonical URL as primary key
  - preserve highest observed score and latest crawl timestamp

### Phase 1C: Quality Controls (Now In Progress)
- Add repeatable per-domain consistency checks:
  - `stories_total`
  - `unique_story_urls`
  - `saved_article_urls`
  - parser mix and short-text rates
  - latest unstored reason counts
- Persist audit artifacts:
  - `logs/hn_quality_audits/<timestamp>.json`
- Capture notable incidents and mitigations in:
  - `docs/hn-ingestion-lessons.md`

### Phase 1D: Article Browser Frontend
- Browser-based article reader for browsing and filtering crawled articles.
- Components:
  - `scripts/build_frontend_data.py` — aggregates article metadata into `frontend/data/articles_meta.json`
  - `frontend/index.html` — single-page app with author filters, score threshold, top-N, view tabs
  - `scripts/serve_frontend.py` — dev server with `/api/article/<slug>/<id>` endpoint for full text
  - `scripts/generate_summaries.py` — AI summary generation via gemini CLI
- Workflow:
  1. `python scripts/build_frontend_data.py` — rebuild metadata
  2. `python scripts/serve_frontend.py` — serve at http://localhost:8080
  3. `python scripts/generate_summaries.py --domain X --max-articles N` — add summaries
  4. Re-run build script to include summaries in frontend data
- Architecture details: `docs/hn-frontend-architecture.md`

### Phase 2: Hybrid Merge + Freshness
- Use Method 2 index as the high-quality seed set.
- Use Method 1 crawler for:
  - discovering newer non-HN-indexed posts
  - filling missing pages when Method 2 story URL fetch fails
- Attach provenance fields to each article:
  - `source_channel`: `method2_hn` or `method1_sitecrawl`
  - `hn_score`, `hn_comments`, `hn_item_url`, `hn_story_date`
  - `first_seen_at`, `last_seen_at`

### Phase 3: Incremental Updates
- Schedule periodic runs (daily or weekly).
- For each domain:
  - refresh Method 2 index first
  - then run Method 1 backfill for missing/new site pages
- Maintain per-domain health status:
  - success rate
  - average extraction quality
  - last successful update time

## Domain Strategy (Handling Different Site Designs)
- `generic` adapter:
  - works for most blogs and static sites
- `wordpress` adapter:
  - leverage common feed and permalink patterns
- `substack` adapter:
  - use feed + archive pages, normalize tracking params
- `blogspot` adapter:
  - handle date-based archives and mobile/desktop variants
- `custom` adapters for major domains with unique structure (example: `paulgraham.com`, `krebsonsecurity.com`) when generic quality is insufficient.

## Success Criteria
- Coverage:
  - at least 80/100 domains yield non-empty article sets
- Quality:
  - at least 70% of stored articles pass quality threshold
- Freshness:
  - incremental job identifies new content with no full recrawl required
- Traceability:
  - each article file includes source URL, fetch time, parser used, and quality score

## Failure Handling
- If a domain blocks crawling or has no discoverable article URLs:
  - record status as `blocked` or `no_discovery_path`
  - keep domain in retry queue with lower frequency
- If extraction fails for a URL:
  - save raw HTML + error reason
  - retry with alternate parser
- If only partial coverage is possible:
  - keep high-quality subset and track missed segments explicitly

## Immediate Next Steps
1. Run Method 2 index sync for all top 100 domains.
2. Run Method 2 article sync in batches (`top 20 -> top 50 -> top 100`) with extraction QA checks.
3. If audit shows high minimal-parser ratio, improve extraction for those domain templates (example: `paulgraham.com`).
4. Add preflight connectivity checks before large runs to prevent false parser regression diagnosis.
5. Add scheduled incremental runs:
   - index refresh first
   - article sync second
6. Keep Method 1 as backfill/freshness stage for stories not represented in Method 2.
7. Generate AI summaries for top articles and rebuild frontend data.
8. Extend frontend with search and full-text filtering.

## Method 2 Run Commands
- Sync HN domain indexes (top 100):
  - `python scripts/sync_hn_domain_index.py --max-domains 100 --max-comment-lookups 5000`
- Sync a single domain index:
  - `python scripts/sync_hn_domain_index.py --domain paulgraham.com --max-stories-per-domain 200`
- Sync articles from Method 2 indexes:
  - `python scripts/sync_hn_index_articles.py --max-domains 20 --max-articles-per-domain 200`
- Sync articles for a single domain:
  - `python scripts/sync_hn_index_articles.py --domain krebsonsecurity.com --max-articles-per-domain 300`
- Run offline quality audit:
  - `python scripts/audit_hn_index_quality.py`
