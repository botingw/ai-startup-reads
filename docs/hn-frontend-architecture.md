# HN Article Browser — Frontend Architecture

Last updated: 2026-02-11

## Overview

A browser-based single-page application for reading and filtering the crawled HN article corpus. No build step, no external dependencies — a single HTML file with embedded CSS/JS, served by a Python stdlib HTTP server.

## Components

### 1. `scripts/build_frontend_data.py` — Metadata Aggregator

Reads all article JSONs from `data/hn_index/*/articles/*.json` and produces `frontend/data/articles_meta.json` with metadata only (no full article text).

**Output schema (`articles_meta.json`):**
```json
{
  "generated_at": "ISO-8601 UTC timestamp",
  "domains": [
    {
      "slug": "paulgraham_com",
      "domain": "paulgraham.com",
      "rank": 1,
      "author": "Paul Graham",
      "topics": "startups, technology, entrepreneurship",
      "article_count": 114
    }
  ],
  "articles": [
    {
      "id": "025db33cd3740967",
      "domain_slug": "paulgraham_com",
      "domain_rank": 1,
      "author": "Paul Graham",
      "title": "Beyond Smart",
      "story_date": "2021-10-21",
      "hn_score": 695,
      "hn_comments": 432,
      "hn_item_url": "https://news.ycombinator.com/item?id=28947558",
      "final_url": "https://paulgraham.com/smart.html",
      "quality_score": 0.7,
      "char_count": 8243,
      "summary": ""
    }
  ]
}
```

### 2. `frontend/index.html` — Single-Page App

Two-column layout:
- **Left sidebar:** Author checkboxes (sorted by domain rank), min HN score input, top-N-per-author input, reset button.
- **Top tabs:** "By Author" (default, grouped by author, each group sorted by score desc) and "Global Top" (flat list by score desc).
- **Main area:** Article cards with title, HN score badge, comment count, date, summary, links to original + HN discussion + in-app reader.
- **Modal overlay:** Fetches full article text from API, rendered with `white-space: pre-wrap`.

### 3. `scripts/serve_frontend.py` — Dev Server

Python `http.server`-based. Serves `frontend/` as static root.

**API endpoint:**
- `GET /api/article/<domain_slug>/<article_id>` — reads `data/hn_index/<domain_slug>/articles/<article_id>.json` and returns the full article JSON.

Path traversal protection: validates slug contains only `[a-zA-Z0-9_]`, article ID contains only `[a-zA-Z0-9]`.

Default port: 8080.

### 4. `scripts/generate_summaries.py` — AI Summary Pipeline

Uses `gemini` CLI via `subprocess.run()` (stdin pipe).

- Truncates article text to ~8000 chars before sending.
- Writes `summary` field back into the article JSON file.
- Flags: `--domain`, `--max-articles`, `--skip-existing`, `--dry-run`.
- After generating summaries, re-run `build_frontend_data.py` to update `articles_meta.json`.

**Prompt template:**
> Summarize the following article in 2-3 concise sentences. Focus on the main argument or key takeaway. Do not include any preamble like 'This article...' — just state the ideas directly.

## Data Flow

```
data/hn_index/*/articles/*.json
        |
        v
build_frontend_data.py  -->  frontend/data/articles_meta.json
        |                            |
        v                            v
generate_summaries.py        frontend/index.html (reads meta JSON)
  (writes summary back               |
   to article JSONs)                  v
                             serve_frontend.py
                               /api/article/<slug>/<id>
                               (reads full article JSON on demand)
```

## Design Decisions

- **Metadata-only JSON for listings:** Keeps the initial page load fast (metadata JSON is ~200KB for 700 articles vs. ~30MB for full text).
- **On-demand article fetch:** Full article text loaded only when the user clicks "Read Here", via the API endpoint.
- **No build step:** Single HTML file with embedded CSS/JS. No npm, no bundler, no framework.
- **gemini CLI for summaries:** Avoids adding API key management or HTTP client dependencies. Simple stdin/stdout interface.
