#!/usr/bin/env python3
"""Fetch and store article content from Method 2 HN story indexes."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set

DEFAULT_DOMAINS_FILE = "data/domains/top100.csv"
DEFAULT_INDEX_ROOT = "data/hn_index"
DEFAULT_STATE_FILE = "state/hn_article_state.json"
DEFAULT_LOGS_DIR = "logs/hn_article_runs"

USER_AGENT = (
    "Mozilla/5.0 (compatible; HNMethod2ArticleFetcher/1.0; "
    "+https://refactoringenglish.com/tools/hn-popularity/)"
)

TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "source",
}
TRACKING_QUERY_PREFIXES = ("utm_",)

NOISE_TAGS = ("script", "style", "noscript", "svg", "iframe")
NOISE_CONTAINER_KEYWORDS = (
    "comment",
    "comments",
    "footer",
    "header",
    "sidebar",
    "menu",
    "nav",
    "share",
    "related",
    "newsletter",
    "promo",
    "advert",
)

BLOCK_PATTERN = re.compile(r"<(p|li|h1|h2|h3|h4|blockquote|pre)\b[^>]*>(.*?)</\1>", re.I | re.S)
TITLE_PATTERN = re.compile(r"<title\b[^>]*>(.*?)</title>", re.I | re.S)
H1_PATTERN = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.I | re.S)
OG_TITLE_PATTERN = re.compile(
    r"<meta\b[^>]*(?:property|name)=[\"'](?:og:title|twitter:title)[\"'][^>]*content=[\"']([^\"']+)[\"'][^>]*>",
    re.I,
)
ARTICLE_OR_MAIN_PATTERN = re.compile(r"<(article|main)\b[^>]*>(.*?)</\1>", re.I | re.S)


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def slugify_domain(domain: str) -> str:
    base = domain if domain.startswith(("http://", "https://")) else f"https://{domain}"
    parsed = urllib.parse.urlsplit(base)
    host = parsed.netloc.lower().strip()
    if host.startswith("www."):
        host = host[4:]
    path = (parsed.path or "").strip("/")
    raw = f"{host}/{path}" if path else host
    slug = "".join(ch if ch.isalnum() else "_" for ch in raw).strip("_").lower()
    return slug or "site"


def normalize_url(url: str) -> str:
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


def fetch_html(
    url: str, timeout: int, user_agent: str
) -> tuple[bool, str, int, str, str, str, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", None) or resp.getcode() or 0)
            ctype = resp.headers.get("Content-Type", "")
            charset = resp.headers.get_content_charset() or "utf-8"
            text = resp.read().decode(charset, errors="replace")
            final_url = resp.geturl()
        return True, final_url, status, ctype, text, "", ""
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            body = ""
        return False, url, int(exc.code), "", body, "HTTPError", repr(exc)
    except urllib.error.URLError as exc:
        return False, url, 0, "", "", "URLError", repr(exc)
    except Exception:
        return False, url, 0, "", "", "Exception", "unknown_error"


def classify_fetch_error(error_type: str, error_detail: str, status: int) -> str:
    if status >= 400:
        return "http_error"
    detail = (error_detail or "").lower()
    etype = (error_type or "").lower()
    if "gaierror" in detail or "nodename nor servname" in detail or "name or service not known" in detail:
        return "dns_error"
    if "timed out" in detail or "timeout" in detail:
        return "timeout"
    if "ssl" in detail or "certificate" in detail or "tls" in detail:
        return "tls_error"
    if etype == "urlerror":
        return "url_error_other"
    if etype:
        return etype
    return "unknown"


def clean_fragment(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def extract_title(html_text: str) -> str:
    m = OG_TITLE_PATTERN.search(html_text)
    if m:
        return clean_fragment(m.group(1))
    m = TITLE_PATTERN.search(html_text)
    if m:
        return clean_fragment(m.group(1))
    m = H1_PATTERN.search(html_text)
    if m:
        return clean_fragment(m.group(1))
    return ""


def remove_noise(html_text: str) -> str:
    cleaned = html_text
    for tag in NOISE_TAGS:
        cleaned = re.sub(rf"<{tag}\b[^>]*>.*?</{tag}>", " ", cleaned, flags=re.I | re.S)

    keyword_re = "|".join(NOISE_CONTAINER_KEYWORDS)
    for tag in ("div", "section", "aside", "nav", "footer", "header"):
        cleaned = re.sub(
            rf"<{tag}\b[^>]*(?:id|class)=[\"'][^\"']*(?:{keyword_re})[^\"']*[\"'][^>]*>.*?</{tag}>",
            " ",
            cleaned,
            flags=re.I | re.S,
        )
    return cleaned


def extract_text_blocks(html_text: str) -> List[str]:
    blocks: List[str] = []
    for _, inner in BLOCK_PATTERN.findall(html_text):
        text = clean_fragment(inner)
        if len(text) >= 20:
            blocks.append(text)
    seen: Set[str] = set()
    deduped: List[str] = []
    for b in blocks:
        if b in seen:
            continue
        seen.add(b)
        deduped.append(b)
    return deduped


def extract_scoped_blocks(html_text: str) -> List[str]:
    scoped: List[str] = []
    for _, inner in ARTICLE_OR_MAIN_PATTERN.findall(html_text):
        scoped.extend(extract_text_blocks(inner))
    seen: Set[str] = set()
    deduped: List[str] = []
    for b in scoped:
        if b in seen:
            continue
        seen.add(b)
        deduped.append(b)
    return deduped


def minimal_extract(html_text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html_text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:60000]


def extract_content(html_text: str) -> Dict[str, object]:
    cleaned = remove_noise(html_text)
    title = extract_title(cleaned)
    scoped = extract_scoped_blocks(cleaned)
    blocks = scoped if sum(len(b) for b in scoped) >= 700 else extract_text_blocks(cleaned)

    if blocks:
        block_text = "\n\n".join(blocks).strip()
        # Some legacy templates produce a few short header fragments in <p>/<h*> tags
        # while the real article text is mostly in table cells. Fall back when too short.
        if len(block_text) >= 400:
            text = block_text
            parser = "generic_blocks"
        else:
            text = minimal_extract(cleaned)
            parser = "minimal_fallback_short_blocks"
    else:
        text = minimal_extract(cleaned)
        parser = "minimal_fallback"

    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return {"title": title, "text": text, "parser": parser}


def compute_quality(title: str, text: str) -> Dict[str, object]:
    chars = len(text)
    paragraphs = text.count("\n\n") + 1 if text else 0
    score = 0.0
    if title:
        score += 0.2
    if chars >= 2000:
        score += 0.5
    elif chars >= 1200:
        score += 0.4
    elif chars >= 700:
        score += 0.3
    elif chars >= 300:
        score += 0.2
    if paragraphs >= 8:
        score += 0.2
    elif paragraphs >= 4:
        score += 0.1
    score = max(0.0, min(1.0, round(score, 3)))
    return {"score": score, "char_count": chars, "paragraph_count": paragraphs}


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch Method 2 article content from story indexes")
    parser.add_argument("--domains-file", default=DEFAULT_DOMAINS_FILE)
    parser.add_argument("--index-root", default=DEFAULT_INDEX_ROOT)
    parser.add_argument("--state-file", default=DEFAULT_STATE_FILE)
    parser.add_argument("--logs-dir", default=DEFAULT_LOGS_DIR)
    parser.add_argument("--max-domains", type=int, default=100)
    parser.add_argument("--domain", default="", help="Fetch only one domain")
    parser.add_argument("--max-articles-per-domain", type=int, default=100)
    parser.add_argument("--min-article-chars", type=int, default=200)
    parser.add_argument("--request-timeout", type=int, default=20)
    parser.add_argument("--sleep-seconds", type=float, default=0.05)
    parser.add_argument("--user-agent", default=USER_AGENT)
    parser.add_argument("--save-raw-html", action="store_true")
    parser.add_argument("--refresh-existing", action="store_true")
    return parser.parse_args(argv)


def load_targets(domains_file: Path, max_domains: int, only_domain: str) -> List[Dict[str, object]]:
    if not domains_file.exists():
        raise FileNotFoundError(f"domains file not found: {domains_file}")

    rows: List[Dict[str, object]] = []
    with domains_file.open(newline="", encoding="utf-8") as f:
        import csv

        reader = csv.DictReader(f)
        for row in reader:
            domain = (row.get("Domain") or "").strip()
            if not domain:
                continue
            rank = int((row.get("Rank") or "0").strip() or "0")
            rows.append(
                {
                    "rank": rank,
                    "domain": domain,
                    "slug": slugify_domain(domain),
                    "author": (row.get("Author") or "").strip(),
                    "topics": (row.get("Topics") or "").strip(),
                }
            )

    if only_domain:
        needle = only_domain.lower().strip()
        rows = [r for r in rows if needle in {str(r["domain"]).lower(), str(r["slug"]).lower()}]

    rows.sort(key=lambda r: int(r["rank"]))
    if max_domains > 0:
        rows = rows[:max_domains]
    return rows


def main(argv: List[str]) -> int:
    args = parse_args(argv)

    targets = load_targets(Path(args.domains_file), args.max_domains, args.domain)
    if not targets:
        print("No domains selected", file=sys.stderr)
        return 1

    state_path = Path(args.state_file)
    logs_dir = Path(args.logs_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)

    state = read_json(state_path, {"domains": {}})
    if not isinstance(state, dict):
        state = {"domains": {}}
    state_domains = state.setdefault("domains", {})

    started_at = utc_now_iso()
    run_results: List[Dict[str, object]] = []

    for target in targets:
        rank = int(target["rank"])
        domain = str(target["domain"])
        slug = str(target["slug"])
        domain_dir = Path(args.index_root) / slug
        index_path = domain_dir / "hn_story_index.jsonl"
        articles_dir = domain_dir / "articles"
        raw_dir = domain_dir / "raw"
        mapping_path = domain_dir / "article_index.json"
        failures_path = domain_dir / "article_failures.jsonl"
        failures_summary_path = domain_dir / "article_failures_summary.json"

        stories = read_jsonl(index_path)
        if not stories:
            print(f"[{rank:>3}] {domain:<35} no hn_story_index.jsonl")
            run_results.append(
                {
                    "domain": domain,
                    "rank": rank,
                    "stories_available": 0,
                    "saved_articles": 0,
                    "fetch_failures": 0,
                    "extract_failures": 0,
                    "skipped_existing": 0,
                }
            )
            continue

        stories.sort(
            key=lambda r: (
                -int(r.get("hn_score") or 0),
                -int(r.get("story_timestamp") or 0),
                int(r.get("story_id") or 0),
            )
        )
        if args.max_articles_per_domain > 0:
            stories = stories[: args.max_articles_per_domain]

        mapping = read_json(mapping_path, {"urls": {}, "content_hashes": []})
        if not isinstance(mapping, dict):
            mapping = {"urls": {}, "content_hashes": []}
        known_urls = dict(mapping.get("urls", {}))
        known_hashes = set(mapping.get("content_hashes", []))

        if args.save_raw_html:
            raw_dir.mkdir(parents=True, exist_ok=True)
        articles_dir.mkdir(parents=True, exist_ok=True)

        saved = 0
        fetch_fail = 0
        extract_fail = 0
        skipped_existing = 0
        skipped_duplicate = 0
        failure_records: List[Dict[str, object]] = []
        failure_reason_counts: Dict[str, int] = {}
        fetch_error_counts: Dict[str, int] = {}

        for story in stories:
            story_url = normalize_url(str(story.get("story_url") or "").strip())
            if not story_url:
                reason = "missing_story_url"
                failure_records.append(
                    {
                        "domain": domain,
                        "story_id": story.get("story_id"),
                        "story_title": story.get("story_title"),
                        "story_url": story.get("story_url"),
                        "hn_score": story.get("hn_score"),
                        "hn_comments": story.get("hn_comments"),
                        "hn_item_url": story.get("hn_item_url"),
                        "reason": reason,
                    }
                )
                failure_reason_counts[reason] = failure_reason_counts.get(reason, 0) + 1
                continue

            if (not args.refresh_existing) and story_url in known_urls:
                skipped_existing += 1
                reason = "skipped_existing_url"
                failure_records.append(
                    {
                        "domain": domain,
                        "story_id": story.get("story_id"),
                        "story_title": story.get("story_title"),
                        "story_url": story_url,
                        "hn_score": story.get("hn_score"),
                        "hn_comments": story.get("hn_comments"),
                        "hn_item_url": story.get("hn_item_url"),
                        "reason": reason,
                    }
                )
                failure_reason_counts[reason] = failure_reason_counts.get(reason, 0) + 1
                continue

            ok, final_url, status, ctype, html_text, error_type, error_detail = fetch_html(
                story_url,
                timeout=args.request_timeout,
                user_agent=args.user_agent,
            )
            if not ok:
                fetch_fail += 1
                reason = "fetch_failed"
                err_class = classify_fetch_error(error_type, error_detail, status)
                failure_records.append(
                    {
                        "domain": domain,
                        "story_id": story.get("story_id"),
                        "story_title": story.get("story_title"),
                        "story_url": story_url,
                        "hn_score": story.get("hn_score"),
                        "hn_comments": story.get("hn_comments"),
                        "hn_item_url": story.get("hn_item_url"),
                        "http_status": status,
                        "content_type": ctype,
                        "fetch_error_type": error_type,
                        "fetch_error_detail": error_detail,
                        "fetch_error_classification": err_class,
                        "reason": reason,
                    }
                )
                failure_reason_counts[reason] = failure_reason_counts.get(reason, 0) + 1
                fetch_error_counts[err_class] = fetch_error_counts.get(err_class, 0) + 1
                continue
            if "html" not in ctype.lower():
                fetch_fail += 1
                reason = "non_html_content_type"
                failure_records.append(
                    {
                        "domain": domain,
                        "story_id": story.get("story_id"),
                        "story_title": story.get("story_title"),
                        "story_url": story_url,
                        "final_url": final_url,
                        "hn_score": story.get("hn_score"),
                        "hn_comments": story.get("hn_comments"),
                        "hn_item_url": story.get("hn_item_url"),
                        "http_status": status,
                        "content_type": ctype,
                        "reason": reason,
                    }
                )
                failure_reason_counts[reason] = failure_reason_counts.get(reason, 0) + 1
                continue

            extracted = extract_content(html_text)
            text = str(extracted["text"])
            if len(text) < args.min_article_chars:
                extract_fail += 1
                reason = "text_too_short"
                failure_records.append(
                    {
                        "domain": domain,
                        "story_id": story.get("story_id"),
                        "story_title": story.get("story_title"),
                        "story_url": story_url,
                        "final_url": final_url,
                        "hn_score": story.get("hn_score"),
                        "hn_comments": story.get("hn_comments"),
                        "hn_item_url": story.get("hn_item_url"),
                        "http_status": status,
                        "content_type": ctype,
                        "parser": extracted.get("parser"),
                        "extracted_char_count": len(text),
                        "reason": reason,
                    }
                )
                failure_reason_counts[reason] = failure_reason_counts.get(reason, 0) + 1
                continue

            content_hash = hashlib.sha1(text.encode("utf-8")).hexdigest()
            if content_hash in known_hashes:
                skipped_duplicate += 1
                reason = "duplicate_content_hash"
                failure_records.append(
                    {
                        "domain": domain,
                        "story_id": story.get("story_id"),
                        "story_title": story.get("story_title"),
                        "story_url": story_url,
                        "final_url": final_url,
                        "hn_score": story.get("hn_score"),
                        "hn_comments": story.get("hn_comments"),
                        "hn_item_url": story.get("hn_item_url"),
                        "http_status": status,
                        "content_type": ctype,
                        "parser": extracted.get("parser"),
                        "extracted_char_count": len(text),
                        "reason": reason,
                    }
                )
                failure_reason_counts[reason] = failure_reason_counts.get(reason, 0) + 1
                continue

            article_id = hashlib.sha1(story_url.encode("utf-8")).hexdigest()[:16]
            article_path = articles_dir / f"{article_id}.json"
            quality = compute_quality(str(extracted["title"]), text)

            record = {
                "id": article_id,
                "source_channel": "method2_hn",
                "domain": domain,
                "domain_slug": slug,
                "domain_rank": rank,
                "author": target.get("author", ""),
                "topics": target.get("topics", ""),
                "story_id": story.get("story_id"),
                "story_title": story.get("story_title"),
                "story_date": story.get("story_date"),
                "story_timestamp": story.get("story_timestamp"),
                "story_url": story_url,
                "final_url": final_url,
                "hn_score": story.get("hn_score"),
                "hn_comments": story.get("hn_comments"),
                "hn_item_url": story.get("hn_item_url"),
                "title": extracted.get("title"),
                "text": text,
                "parser": extracted.get("parser"),
                "quality": quality,
                "content_hash": content_hash,
                "fetched_at": utc_now_iso(),
                "http_status": status,
                "content_type": ctype,
            }
            write_json(article_path, record)

            if args.save_raw_html:
                raw_name = hashlib.sha1(story_url.encode("utf-8")).hexdigest()[:16] + ".html"
                (raw_dir / raw_name).write_text(html_text, encoding="utf-8")

            known_urls[story_url] = article_id
            known_hashes.add(content_hash)
            saved += 1

            if args.sleep_seconds > 0:
                time.sleep(args.sleep_seconds)

        saved_total = len(known_urls)

        write_json(
            mapping_path,
            {
                "domain": domain,
                "updated_at": utc_now_iso(),
                "urls": known_urls,
                "content_hashes": sorted(known_hashes),
            },
        )
        write_jsonl(failures_path, failure_records)
        write_json(
            failures_summary_path,
            {
                "domain": domain,
                "rank": rank,
                "stories_available": len(stories),
                "saved_articles_new": saved,
                "saved_articles_total": saved_total,
                "saved_articles": saved,
                "fetch_failures": fetch_fail,
                "extract_failures": extract_fail,
                "skipped_existing": skipped_existing,
                "skipped_duplicate_content": skipped_duplicate,
                "total_unstored": len(failure_records),
                "reason_counts": failure_reason_counts,
                "fetch_error_counts": fetch_error_counts,
                "updated_at": utc_now_iso(),
            },
        )

        state_domains[slug] = {
            "domain": domain,
            "rank": rank,
            "last_run": utc_now_iso(),
            "stories_available": len(stories),
            "saved_articles_new": saved,
            "saved_articles_total": saved_total,
            "saved_articles": saved,
            "fetch_failures": fetch_fail,
            "extract_failures": extract_fail,
            "skipped_existing": skipped_existing,
            "skipped_duplicate_content": skipped_duplicate,
            "unstored_total": len(failure_records),
            "unstored_reason_counts": failure_reason_counts,
            "fetch_error_counts": fetch_error_counts,
        }

        print(
            f"[{rank:>3}] {domain:<35} available={len(stories):<4} "
            f"saved={saved:<4} skipped={skipped_existing:<4} dup={skipped_duplicate:<4} "
            f"failures={fetch_fail + extract_fail}"
        )

        run_results.append(
            {
                "domain": domain,
                "rank": rank,
                "stories_available": len(stories),
                "saved_articles_new": saved,
                "saved_articles_total": saved_total,
                "saved_articles": saved,
                "fetch_failures": fetch_fail,
                "extract_failures": extract_fail,
                "skipped_existing": skipped_existing,
                "skipped_duplicate_content": skipped_duplicate,
                "unstored_total": len(failure_records),
                "unstored_reason_counts": failure_reason_counts,
                "fetch_error_counts": fetch_error_counts,
            }
        )

    write_json(state_path, state)

    totals = {
        "domains": len(run_results),
        "stories_available": sum(int(r.get("stories_available", 0) or 0) for r in run_results),
        "saved_articles": sum(int(r.get("saved_articles", 0) or 0) for r in run_results),
        "fetch_failures": sum(int(r.get("fetch_failures", 0) or 0) for r in run_results),
        "extract_failures": sum(int(r.get("extract_failures", 0) or 0) for r in run_results),
        "skipped_existing": sum(int(r.get("skipped_existing", 0) or 0) for r in run_results),
        "skipped_duplicate_content": sum(
            int(r.get("skipped_duplicate_content", 0) or 0) for r in run_results
        ),
        "unstored_total": sum(int(r.get("unstored_total", 0) or 0) for r in run_results),
    }

    run_log = {
        "started_at": started_at,
        "ended_at": utc_now_iso(),
        "args": {
            "domains_file": args.domains_file,
            "index_root": args.index_root,
            "max_domains": args.max_domains,
            "domain": args.domain,
            "max_articles_per_domain": args.max_articles_per_domain,
            "min_article_chars": args.min_article_chars,
            "refresh_existing": args.refresh_existing,
        },
        "domain_results": run_results,
        "totals": totals,
    }

    timestamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = Path(args.logs_dir) / f"{timestamp}.json"
    write_json(log_path, run_log)

    print(
        "Run complete:",
        f"domains={totals['domains']}",
        f"saved_articles={totals['saved_articles']}",
        f"log={log_path}",
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
