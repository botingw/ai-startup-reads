# HN Acquisition Worklog

Last updated: 2026-02-11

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
