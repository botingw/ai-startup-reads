#!/usr/bin/env python3
"""Aggregate article metadata from hn_index into a single JSON for the frontend."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
from pathlib import Path
from typing import Dict, Iterable, List

DEFAULT_INDEX_ROOT = "data/hn_index"
DEFAULT_DOMAINS_FILE = "data/domains/top100.csv"
DEFAULT_OUTPUT_DIR = "frontend/data"


def read_json(path: Path, default: object) -> object:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def read_jsonl(path: Path) -> List[Dict[str, object]]:
    rows: List[Dict[str, object]] = []
    if not path.exists():
        return rows
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                rows.append(obj)
    return rows


def load_domain_meta(domains_file: Path) -> Dict[str, Dict[str, str]]:
    """Load domain metadata from top100.csv keyed by domain."""
    meta: Dict[str, Dict[str, str]] = {}
    if not domains_file.exists():
        return meta
    with domains_file.open(encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            domain = row.get("Domain", "").strip()
            if domain:
                meta[domain] = {
                    "rank": row.get("Rank", "0"),
                    "author": row.get("Author", ""),
                    "topics": row.get("Topics", ""),
                }
    return meta


def build_metadata(index_root: Path, domains_file: Path) -> dict:
    domain_meta = load_domain_meta(domains_file)
    domains_list: List[dict] = []
    articles_list: List[dict] = []

    for domain_dir in sorted(index_root.iterdir()):
        if not domain_dir.is_dir():
            continue
        slug = domain_dir.name
        articles_dir = domain_dir / "articles"
        if not articles_dir.exists():
            continue

        article_files = sorted(articles_dir.glob("*.json"))
        if not article_files:
            continue

        # Read first article to get domain info
        sample = read_json(article_files[0], {})
        if not isinstance(sample, dict):
            continue
        domain = str(sample.get("domain") or slug)
        rank = int(sample.get("domain_rank") or 0)
        author = str(sample.get("author") or "")
        topics = str(sample.get("topics") or "")

        # Fall back to CSV metadata if article doesn't have it
        if domain in domain_meta:
            csv_meta = domain_meta[domain]
            if not rank:
                rank = int(csv_meta.get("rank", 0))
            if not author:
                author = csv_meta.get("author", "")
            if not topics:
                topics = csv_meta.get("topics", "")

        domain_info = {
            "slug": slug,
            "domain": domain,
            "rank": rank,
            "author": author,
            "topics": topics,
            "article_count": len(article_files),
        }
        domains_list.append(domain_info)

        for af in article_files:
            rec = read_json(af, {})
            if not isinstance(rec, dict):
                continue
            quality = rec.get("quality") or {}
            if not isinstance(quality, dict):
                quality = {}
            articles_list.append({
                "id": str(rec.get("id") or af.stem),
                "domain_slug": slug,
                "domain_rank": rank,
                "author": author,
                "title": str(rec.get("title") or ""),
                "story_date": str(rec.get("story_date") or ""),
                "hn_score": int(rec.get("hn_score") or 0),
                "hn_comments": int(rec.get("hn_comments") or 0),
                "hn_item_url": str(rec.get("hn_item_url") or ""),
                "final_url": str(rec.get("final_url") or rec.get("story_url") or ""),
                "quality_score": float(quality.get("score") or 0),
                "char_count": int(quality.get("char_count") or 0),
                "summary": str(rec.get("summary") or ""),
            })

    domains_list.sort(key=lambda d: d["rank"])

    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "domains": domains_list,
        "articles": articles_list,
    }


def parse_args(argv: Iterable[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build frontend metadata JSON from hn_index articles")
    parser.add_argument("--index-root", default=DEFAULT_INDEX_ROOT)
    parser.add_argument("--domains-file", default=DEFAULT_DOMAINS_FILE)
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    return parser.parse_args(list(argv))


def main(argv: Iterable[str]) -> int:
    args = parse_args(argv)
    index_root = Path(args.index_root)
    if not index_root.exists():
        raise SystemExit(f"index root not found: {index_root}")

    data = build_metadata(index_root, Path(args.domains_file))
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "articles_meta.json"
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    n_domains = len(data["domains"])
    n_articles = len(data["articles"])
    print(f"Built {out_path}: {n_domains} domains, {n_articles} articles")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv[1:]))
