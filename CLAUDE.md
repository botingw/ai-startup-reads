# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

A data pipeline for acquiring and processing technical articles from the top 100 personal blogs on Hacker News. Articles are stored with HN popularity metadata (score, comments) in a structured, queryable format.

**Tech stack**: Pure Python 3.7+ (stdlib only, no external dependencies).

## Architecture

Two-method pipeline for article acquisition:

**Method 2 (Primary)** — HN Index Ingestion, three stages:
1. **`sync_hn_domain_index.py`** — Fetches per-domain story CSVs from HN popularity CDN → writes `hn_story_index.jsonl` per domain. Optionally enriches with HN API comment counts.
2. **`sync_hn_index_articles.py`** — Reads story index, fetches article URLs, extracts text via 3-tier fallback (generic_blocks → minimal_fallback_short_blocks → minimal_fallback), deduplicates by normalized URL and content hash (SHA1).
3. **`audit_hn_index_quality.py`** — Offline quality analysis across domains (coverage, parser distribution, text metrics).

**Method 1 (Fallback)** — `crawl_hn_domains.py` discovers articles via RSS/sitemaps/crawl with domain-specific extraction adapters. Retained for freshness tracking and backfill.

**Supporting**: `update_hn_popularity.py` rebuilds the domain ranking table.

## Key Directory Layout

- `scripts/` — All pipeline scripts (standalone, no build step)
- `data/domains/top100.csv` — Working domain list
- `data/hn_index/<domain_slug>/` — Method 2 output: `hn_story_index.jsonl`, `articles/*.json`, `article_index.json`, `article_failures.jsonl`
- `frontend/` — Browser-based article reader (single-page app)
- `frontend/data/articles_meta.json` — Aggregated article metadata (built by `build_frontend_data.py`)
- `state/` — Incremental state files (`hn_index_state.json`, `hn_article_state.json`, `crawl_state.json`)
- `logs/` — Run logs and audit reports per pipeline stage
- `docs/` — Architecture docs, worklog, lessons learned

## Common Commands

```bash
# Rebuild HN ranking table
python scripts/update_hn_popularity.py

# Sync story indexes (Method 2, Stage 1)
python scripts/sync_hn_domain_index.py --max-domains 5 --max-stories-per-domain 100 --max-comment-lookups 1000

# Single domain
python scripts/sync_hn_domain_index.py --domain paulgraham.com

# Extract articles (Method 2, Stage 2)
python scripts/sync_hn_index_articles.py --max-domains 5 --max-articles-per-domain 100

# Fast iteration (no rate-limit sleep)
python scripts/sync_hn_index_articles.py --domain paulgraham.com --max-articles-per-domain 150 --sleep-seconds 0

# Re-extract already-stored URLs
python scripts/sync_hn_index_articles.py --max-domains 5 --refresh-existing

# Offline quality audit
python scripts/audit_hn_index_quality.py

# Method 1 site crawl (fallback)
python scripts/crawl_hn_domains.py --max-domains 10 --max-urls-per-domain 200

# Build frontend metadata
python scripts/build_frontend_data.py

# Serve frontend (http://localhost:8080)
python scripts/serve_frontend.py

# Generate AI summaries (test with 3 articles)
python scripts/generate_summaries.py --domain paulgraham_com --max-articles 3

# Dry run summaries
python scripts/generate_summaries.py --domain paulgraham_com --max-articles 3 --dry-run
```

Key CLI flags: `--max-domains`, `--domain`, `--max-articles-per-domain`, `--request-timeout`, `--sleep-seconds`, `--refresh-existing`, `--skip-comments`, `--save-raw-html`.

## Design Principles

- **Incremental & resumable**: All runs use state files and URL/hash indexes to avoid reprocessing. Comment cache prevents redundant HN API calls.
- **Detailed failure tracking**: Every unstored article gets a categorized failure record with fetch error classification, extraction diagnostics, and dedup reasons.
- **No external dependencies**: Stdlib only for maximum portability.
- **Immutable story index**: `hn_story_index.jsonl` is append-only; articles are keyed by deterministic ID.

## Documentation Structure

Five files in `docs/`, each with a distinct responsibility:
1. `hn-article-acquisition-plan.md` — Strategy, roadmap, method trade-offs
2. `hn-method2-architecture.md` — Data contracts, system design, failure taxonomy
3. `hn-worklog.md` — Chronological execution progress
4. `hn-ingestion-lessons.md` — Incident log, root causes, prevention steps
5. `hn-frontend-architecture.md` — Frontend design, data contracts, API, summary pipeline
