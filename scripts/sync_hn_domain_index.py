#!/usr/bin/env python3
"""Sync Method 2 HN domain story indexes from official CDN data.

This script mirrors the data flow used by:
https://refactoringenglish.com/tools/hn-popularity/domain/?d=<domain>

It fetches per-domain story CSV files and optionally enriches rows with
comment counts from the Hacker News item API.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional

HN_POPULARITY_CDN_BASE_URL = "https://hn-popularity.cdn.refactoringenglish.com"
HN_ITEM_API_TEMPLATE = "https://hacker-news.firebaseio.com/v0/item/{story_id}.json"

DEFAULT_DOMAINS_FILE = "data/domains/top100.csv"
DEFAULT_OUTPUT_ROOT = "data/hn_index"
DEFAULT_STATE_FILE = "state/hn_index_state.json"
DEFAULT_LOGS_DIR = "logs/hn_index_runs"

TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "source",
}
TRACKING_QUERY_PREFIXES = ("utm_",)

USER_AGENT = (
    "Mozilla/5.0 (compatible; HNMethod2Indexer/1.0; "
    "+https://refactoringenglish.com/tools/hn-popularity/)"
)


@dataclass
class TargetSite:
    rank: int
    domain: str
    author: str
    topics: str
    slug: str


@dataclass
class DomainStats:
    domain: str
    rank: int
    stories_total: int = 0
    stories_written: int = 0
    comments_cached: int = 0
    comments_fetched: int = 0
    comment_fetch_errors: int = 0
    fetch_error: str = ""


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def strip_www(host: str) -> str:
    value = host.lower().strip()
    return value[4:] if value.startswith("www.") else value


def slugify_domain(domain: str) -> str:
    # Domain strings may include path suffixes (e.g. tbray.org/ongoing)
    url = domain if domain.startswith(("http://", "https://")) else f"https://{domain}"
    parsed = urllib.parse.urlsplit(url)
    host = strip_www(parsed.netloc)
    path = (parsed.path or "").strip("/")
    raw = f"{host}/{path}" if path else host
    slug = "".join(ch if ch.isalnum() else "_" for ch in raw).strip("_").lower()
    return slug or "site"


def normalize_story_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url.strip())
    scheme = parsed.scheme.lower() or "https"
    netloc = parsed.netloc.lower()
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/")

    pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
    kept: List[tuple[str, str]] = []
    for key, value in pairs:
        lower = key.lower()
        if lower in TRACKING_QUERY_KEYS:
            continue
        if any(lower.startswith(prefix) for prefix in TRACKING_QUERY_PREFIXES):
            continue
        kept.append((key, value))

    query = urllib.parse.urlencode(sorted(kept))
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def build_domain_csv_url(domain: str) -> str:
    encoded = urllib.parse.quote(urllib.parse.quote(domain, safe=""), safe="")
    return f"{HN_POPULARITY_CDN_BASE_URL}/domains/{encoded}.csv"


def fetch_text(url: str, timeout: int, user_agent: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "text/csv,application/json,text/plain,*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        raw = resp.read()
    return raw.decode(charset, errors="replace")


def parse_domain_story_csv(csv_text: str) -> List[Dict[str, str]]:
    reader = csv.DictReader(io.StringIO(csv_text))
    return list(reader)


def load_domains(path: Path, max_domains: int, only_domain: str) -> List[TargetSite]:
    if not path.exists():
        raise FileNotFoundError(f"domains file not found: {path}")

    rows: List[TargetSite] = []
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            domain = (row.get("Domain") or "").strip()
            if not domain:
                continue
            rank_text = (row.get("Rank") or "0").strip() or "0"
            rank = int(rank_text)
            rows.append(
                TargetSite(
                    rank=rank,
                    domain=domain,
                    author=(row.get("Author") or "").strip(),
                    topics=(row.get("Topics") or "").strip(),
                    slug=slugify_domain(domain),
                )
            )

    if only_domain:
        needle = only_domain.lower().strip()
        rows = [r for r in rows if needle in {r.domain.lower(), r.slug.lower()}]

    rows.sort(key=lambda r: r.rank)
    if max_domains > 0:
        rows = rows[:max_domains]
    return rows


def timestamp_to_date_utc(ts: int) -> str:
    d = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc)
    return d.strftime("%Y-%m-%d")


def read_json(path: Path, default: object) -> object:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def write_jsonl(path: Path, rows: Iterable[Dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def fetch_story_comment_count(story_id: int, timeout: int, user_agent: str) -> Optional[int]:
    url = HN_ITEM_API_TEMPLATE.format(story_id=story_id)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "application/json,*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        return None
    descendants = payload.get("descendants")
    if descendants is None:
        return 0
    try:
        return int(descendants)
    except (TypeError, ValueError):
        return None


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sync Method 2 HN domain story indexes")
    parser.add_argument("--domains-file", default=DEFAULT_DOMAINS_FILE)
    parser.add_argument("--output-root", default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--state-file", default=DEFAULT_STATE_FILE)
    parser.add_argument("--logs-dir", default=DEFAULT_LOGS_DIR)
    parser.add_argument("--max-domains", type=int, default=100)
    parser.add_argument("--domain", default="", help="Sync only one domain from the domains file")
    parser.add_argument(
        "--max-stories-per-domain",
        type=int,
        default=0,
        help="Limit number of stories written per domain (0 means all)",
    )
    parser.add_argument(
        "--max-comment-lookups",
        type=int,
        default=1000,
        help="Maximum number of HN comment API lookups in this run",
    )
    parser.add_argument("--skip-comments", action="store_true", help="Do not call HN item API for comments")
    parser.add_argument("--request-timeout", type=int, default=20)
    parser.add_argument("--sleep-seconds", type=float, default=0.05)
    parser.add_argument("--user-agent", default=USER_AGENT)
    return parser.parse_args(argv)


def main(argv: List[str]) -> int:
    args = parse_args(argv)

    targets = load_domains(Path(args.domains_file), args.max_domains, args.domain)
    if not targets:
        print("No domains selected", file=sys.stderr)
        return 1

    output_root = Path(args.output_root)
    state_path = Path(args.state_file)
    logs_dir = Path(args.logs_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)

    state = read_json(state_path, {"domains": {}, "comment_cache": {}})
    if not isinstance(state, dict):
        state = {"domains": {}, "comment_cache": {}}

    domain_state: Dict[str, object] = state.setdefault("domains", {})  # type: ignore[assignment]
    comment_cache_obj = state.setdefault("comment_cache", {})
    if not isinstance(comment_cache_obj, dict):
        comment_cache_obj = {}
        state["comment_cache"] = comment_cache_obj
    comment_cache: Dict[str, int] = {}
    for k, v in comment_cache_obj.items():
        try:
            comment_cache[str(int(k))] = int(v)
        except (TypeError, ValueError):
            continue

    comment_lookups_remaining = max(0, int(args.max_comment_lookups))
    started_at = utc_now_iso()
    results: List[Dict[str, object]] = []

    for target in targets:
        stats = DomainStats(domain=target.domain, rank=target.rank)
        domain_dir = output_root / target.slug
        index_path = domain_dir / "hn_story_index.jsonl"
        summary_path = domain_dir / "summary.json"

        csv_url = build_domain_csv_url(target.domain)

        try:
            csv_text = fetch_text(csv_url, timeout=args.request_timeout, user_agent=args.user_agent)
        except Exception as exc:
            stats.fetch_error = str(exc)
            print(f"[{target.rank:>3}] {target.domain:<35} ERROR csv fetch: {exc}")
            results.append(
                {
                    "domain": target.domain,
                    "rank": target.rank,
                    "stories_total": 0,
                    "stories_written": 0,
                    "comments_cached": 0,
                    "comments_fetched": 0,
                    "comment_fetch_errors": 0,
                    "fetch_error": stats.fetch_error,
                }
            )
            continue

        rows = parse_domain_story_csv(csv_text)
        parsed_rows: List[Dict[str, object]] = []
        for row in rows:
            try:
                story_id = int((row.get("story_id") or "").strip())
                ts = int((row.get("story_timestamp") or "").strip())
                score = int((row.get("story_score") or "").strip())
            except (TypeError, ValueError):
                continue

            title = (row.get("story_title") or "").strip()
            raw_url = (row.get("url") or "").strip()
            if not raw_url:
                continue

            parsed_rows.append(
                {
                    "story_id": story_id,
                    "story_timestamp": ts,
                    "story_date": timestamp_to_date_utc(ts),
                    "story_title": title,
                    "story_url": normalize_story_url(raw_url),
                    "hn_score": score,
                    "hn_comments": None,
                    "hn_item_url": f"https://news.ycombinator.com/item?id={story_id}",
                }
            )

        # Stable order: newest first, then higher score
        parsed_rows.sort(
            key=lambda r: (
                -int(r["story_timestamp"]),
                -int(r["hn_score"]),
                int(r["story_id"]),
            )
        )

        if args.max_stories_per_domain > 0:
            parsed_rows = parsed_rows[: args.max_stories_per_domain]

        stats.stories_total = len(parsed_rows)

        for item in parsed_rows:
            story_id = int(item["story_id"])
            cache_key = str(story_id)
            if cache_key in comment_cache:
                item["hn_comments"] = int(comment_cache[cache_key])
                stats.comments_cached += 1
                continue

            if args.skip_comments or comment_lookups_remaining <= 0:
                continue

            try:
                comment_count = fetch_story_comment_count(
                    story_id,
                    timeout=args.request_timeout,
                    user_agent=args.user_agent,
                )
                if comment_count is not None:
                    item["hn_comments"] = int(comment_count)
                    comment_cache[cache_key] = int(comment_count)
                    stats.comments_fetched += 1
                else:
                    stats.comment_fetch_errors += 1
            except Exception:
                stats.comment_fetch_errors += 1

            comment_lookups_remaining -= 1
            if args.sleep_seconds > 0:
                time.sleep(args.sleep_seconds)

        fetched_at = utc_now_iso()
        output_rows: List[Dict[str, object]] = []
        for item in parsed_rows:
            output_rows.append(
                {
                    "domain": target.domain,
                    "domain_slug": target.slug,
                    "domain_rank": target.rank,
                    "author": target.author,
                    "topics": target.topics,
                    "source_channel": "method2_hn",
                    "story_id": item["story_id"],
                    "story_date": item["story_date"],
                    "story_timestamp": item["story_timestamp"],
                    "story_title": item["story_title"],
                    "story_url": item["story_url"],
                    "hn_score": item["hn_score"],
                    "hn_comments": item["hn_comments"],
                    "hn_item_url": item["hn_item_url"],
                    "fetched_at": fetched_at,
                }
            )

        write_jsonl(index_path, output_rows)
        write_json(
            summary_path,
            {
                "domain": target.domain,
                "domain_slug": target.slug,
                "rank": target.rank,
                "stories_total": stats.stories_total,
                "stories_written": len(output_rows),
                "comments_cached": stats.comments_cached,
                "comments_fetched": stats.comments_fetched,
                "comment_fetch_errors": stats.comment_fetch_errors,
                "updated_at": fetched_at,
                "csv_url": csv_url,
            },
        )

        stats.stories_written = len(output_rows)

        domain_state[target.slug] = {
            "domain": target.domain,
            "rank": target.rank,
            "last_run": fetched_at,
            "stories_total": stats.stories_total,
            "stories_written": stats.stories_written,
            "comments_cached": stats.comments_cached,
            "comments_fetched": stats.comments_fetched,
            "comment_fetch_errors": stats.comment_fetch_errors,
            "csv_url": csv_url,
        }

        print(
            f"[{target.rank:>3}] {target.domain:<35} "
            f"stories={stats.stories_written:<5} "
            f"comments(new/cached/errors)={stats.comments_fetched}/{stats.comments_cached}/{stats.comment_fetch_errors}"
        )

        results.append(
            {
                "domain": target.domain,
                "rank": target.rank,
                "stories_total": stats.stories_total,
                "stories_written": stats.stories_written,
                "comments_cached": stats.comments_cached,
                "comments_fetched": stats.comments_fetched,
                "comment_fetch_errors": stats.comment_fetch_errors,
                "fetch_error": stats.fetch_error,
            }
        )

    state["comment_cache"] = comment_cache
    write_json(state_path, state)

    ended_at = utc_now_iso()
    totals = {
        "domains": len(results),
        "stories_written": sum(int(r.get("stories_written", 0) or 0) for r in results),
        "comments_cached": sum(int(r.get("comments_cached", 0) or 0) for r in results),
        "comments_fetched": sum(int(r.get("comments_fetched", 0) or 0) for r in results),
        "comment_fetch_errors": sum(int(r.get("comment_fetch_errors", 0) or 0) for r in results),
    }

    run_log = {
        "started_at": started_at,
        "ended_at": ended_at,
        "args": {
            "domains_file": args.domains_file,
            "output_root": args.output_root,
            "max_domains": args.max_domains,
            "domain": args.domain,
            "max_stories_per_domain": args.max_stories_per_domain,
            "max_comment_lookups": args.max_comment_lookups,
            "skip_comments": args.skip_comments,
        },
        "domain_results": results,
        "totals": totals,
    }

    timestamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = logs_dir / f"{timestamp}.json"
    write_json(log_path, run_log)

    print(
        "Run complete:",
        f"domains={totals['domains']}",
        f"stories={totals['stories_written']}",
        f"comments_fetched={totals['comments_fetched']}",
        f"log={log_path}",
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
