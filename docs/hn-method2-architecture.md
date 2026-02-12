# HN Method 2 Architecture

Last updated: 2026-02-12

## Why This File Exists
- The plan file explains goals and sequencing.
- This file explains stable system structure and data contracts.
- Keeping this separate lowers handoff friction for another AI while avoiding overloading the plan with implementation details.

## Scope
- Source of truth for Method 2 pipeline internals:
  - index ingestion
  - article fetching/extraction
  - state/log/diagnostic artifacts

## Pipeline Overview
1. `scripts/sync_hn_domain_index.py`
- Input: `data/domains/top100.csv`
- For each domain, fetch HN popularity domain CSV from CDN.
- Output:
  - `data/hn_index/<domain_slug>/hn_story_index.jsonl`
  - `data/hn_index/<domain_slug>/summary.json`
  - `state/hn_index_state.json`
  - `logs/hn_index_runs/<timestamp>.json`

2. `scripts/sync_hn_index_articles.py`
- Input: `data/hn_index/<domain_slug>/hn_story_index.jsonl`
- Fetch story URLs, extract article text, dedup by URL/content hash.
- Output:
  - `data/hn_index/<domain_slug>/articles/<article_id>.json`
  - `data/hn_index/<domain_slug>/article_index.json`
  - `data/hn_index/<domain_slug>/article_failures.jsonl`
  - `data/hn_index/<domain_slug>/article_failures_summary.json`
  - `state/hn_article_state.json`
  - `logs/hn_article_runs/<timestamp>.json`

3. `scripts/audit_hn_index_quality.py`
- Input: existing `data/hn_index/*` artifacts (offline).
- Computes cross-domain consistency/quality metrics.
- Output:
  - `logs/hn_quality_audits/<timestamp>.json`

## Data Contracts

### Story Index Record (`hn_story_index.jsonl`)
- `story_id` (HN item id)
- `story_title`
- `story_url`
- `story_date` / `story_timestamp`
- `hn_score`
- `hn_comments`
- `hn_item_url`
- domain metadata (`domain`, `domain_slug`, `domain_rank`, `author`, `topics`)

### Article Record (`articles/<id>.json`)
- Story provenance:
  - `story_id`, `story_title`, `story_url`, `hn_score`, `hn_comments`, `hn_item_url`
- Extraction result:
  - `title`, `text`, `parser`, `quality`, `content_hash`
- Fetch metadata:
  - `final_url`, `http_status`, `content_type`, `fetched_at`

### Unstored Diagnostics
- `article_failures.jsonl`: per-row unstored reasons.
- `article_failures_summary.json`: aggregated reason counts.
- Important:
  - This includes skips (`skipped_existing_url`, `duplicate_content_hash`) and true failures (`fetch_failed`, `text_too_short`).
  - Fetch failures include richer telemetry:
    - `fetch_error_type`
    - `fetch_error_detail`
    - `fetch_error_classification`
  - Summary includes:
    - `fetch_error_counts`
    - `saved_articles_new`
    - `saved_articles_total`

## Current Known Tradeoffs
- Method 2 gives strong HN relevance signals but can include repeated submissions of same article URL.
- Some domains require minimal fallback extraction more often (example: `paulgraham.com` templates).
- Environment-level network issues can dominate `fetch_failed`; avoid misdiagnosing parser logic when `http_status=0` spikes.

## Doc Maintenance Policy (Lightweight)
- Update this file only when one of the following changes:
  - pipeline stage added/removed
  - file layout/data contract changes
  - failure taxonomy changes
- Keep incident chronology in `docs/hn-ingestion-lessons.md`.
- Keep execution progress in `docs/hn-worklog.md`.
- Keep strategic roadmap in `docs/hn-article-acquisition-plan.md`.
