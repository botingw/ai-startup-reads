#!/usr/bin/env python3
"""Offline quality/consistency audit for Method 2 hn_index artifacts."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import statistics
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

DEFAULT_INDEX_ROOT = "data/hn_index"
DEFAULT_OUTPUT_DIR = "logs/hn_quality_audits"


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


def ptiles(values: List[int]) -> Tuple[int, int, int]:
    if not values:
        return 0, 0, 0
    if len(values) == 1:
        v = int(values[0])
        return v, v, v
    q = statistics.quantiles(values, n=4, method="inclusive")
    return int(q[0]), int(statistics.median(values)), int(q[2])


def collect_domain_metrics(domain_dir: Path) -> Dict[str, object]:
    slug = domain_dir.name
    stories = read_jsonl(domain_dir / "hn_story_index.jsonl")
    story_urls = [str(r.get("story_url") or "").strip() for r in stories if str(r.get("story_url") or "").strip()]
    unique_story_urls = len(set(story_urls))

    article_index = read_json(domain_dir / "article_index.json", {"urls": {}})
    article_urls = {}
    if isinstance(article_index, dict):
        raw_urls = article_index.get("urls", {})
        if isinstance(raw_urls, dict):
            article_urls = raw_urls

    article_records: List[Dict[str, object]] = []
    for p in sorted((domain_dir / "articles").glob("*.json")):
        obj = read_json(p, {})
        if isinstance(obj, dict):
            article_records.append(obj)

    parsers: Dict[str, int] = {}
    char_counts: List[int] = []
    short_200 = 0
    short_500 = 0

    for rec in article_records:
        parser = str(rec.get("parser") or "")
        parsers[parser] = parsers.get(parser, 0) + 1
        text = str(rec.get("text") or "")
        n = len(text)
        char_counts.append(n)
        if n < 200:
            short_200 += 1
        if n < 500:
            short_500 += 1

    p25, p50, p75 = ptiles(char_counts)
    failure_summary = read_json(domain_dir / "article_failures_summary.json", {})
    reason_counts = {}
    if isinstance(failure_summary, dict):
        rc = failure_summary.get("reason_counts", {})
        if isinstance(rc, dict):
            reason_counts = rc

    saved_count = len(article_urls)
    coverage_ratio = round((saved_count / unique_story_urls), 3) if unique_story_urls > 0 else 0.0
    minimal_count = int(parsers.get("minimal_fallback", 0)) + int(
        parsers.get("minimal_fallback_short_blocks", 0)
    )
    minimal_ratio = round((minimal_count / len(article_records)), 3) if article_records else 0.0

    flags: List[str] = []
    if len(stories) > 0 and saved_count == 0:
        flags.append("no_saved_articles")
    if short_200 > 0:
        flags.append("has_very_short_articles")
    if minimal_ratio >= 0.7 and len(article_records) >= 20:
        flags.append("high_minimal_parser_ratio")
    if int(reason_counts.get("fetch_failed", 0) or 0) >= 20:
        flags.append("high_fetch_failed_count")

    return {
        "domain_slug": slug,
        "domain": str(stories[0].get("domain") or slug) if stories else slug,
        "rank": int(stories[0].get("domain_rank") or 0) if stories else 0,
        "stories_total": len(stories),
        "unique_story_urls": unique_story_urls,
        "saved_article_urls": saved_count,
        "saved_article_files": len(article_records),
        "coverage_ratio_vs_unique_story_urls": coverage_ratio,
        "parser_counts": parsers,
        "parser_minimal_ratio": minimal_ratio,
        "text_char_stats": {
            "min": min(char_counts) if char_counts else 0,
            "p25": p25,
            "median": p50,
            "p75": p75,
            "max": max(char_counts) if char_counts else 0,
        },
        "short_text_counts": {"lt_200": short_200, "lt_500": short_500},
        "latest_failure_reason_counts": reason_counts,
        "flags": flags,
    }


def parse_args(argv: Iterable[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Audit Method 2 hn_index artifact quality")
    parser.add_argument("--index-root", default=DEFAULT_INDEX_ROOT)
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    return parser.parse_args(list(argv))


def main(argv: Iterable[str]) -> int:
    args = parse_args(argv)
    index_root = Path(args.index_root)
    if not index_root.exists():
        raise SystemExit(f"index root not found: {index_root}")

    domains = sorted([p for p in index_root.iterdir() if p.is_dir()])
    results = [collect_domain_metrics(d) for d in domains]
    results.sort(key=lambda x: int(x.get("rank") or 0))

    totals = {
        "domains": len(results),
        "stories_total": sum(int(r.get("stories_total", 0) or 0) for r in results),
        "unique_story_urls": sum(int(r.get("unique_story_urls", 0) or 0) for r in results),
        "saved_article_urls": sum(int(r.get("saved_article_urls", 0) or 0) for r in results),
        "saved_article_files": sum(int(r.get("saved_article_files", 0) or 0) for r in results),
        "flagged_domains": sum(1 for r in results if r.get("flags")),
    }

    for r in results:
        print(
            f"[{int(r['rank']):>3}] {str(r['domain']):<35} "
            f"stories={int(r['stories_total']):<4} unique={int(r['unique_story_urls']):<4} "
            f"saved={int(r['saved_article_urls']):<4} coverage={float(r['coverage_ratio_vs_unique_story_urls']):.3f} "
            f"flags={','.join(r['flags']) if r['flags'] else '-'}"
        )

    output = {
        "generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "index_root": str(index_root),
        "totals": totals,
        "domain_results": results,
    }
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    timestamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = out_dir / f"{timestamp}.json"
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Audit written: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv[1:]))

