#!/usr/bin/env python3
"""Phase 1 crawler for HN top domains.

Features:
- Loads domains from `data/domains/top100.csv`
- Discovers article URLs from RSS/Atom, sitemap, and lightweight crawl
- Extracts article text with adapter -> generic -> minimal fallback chain
- Saves normalized article JSON files per domain
- Tracks incremental state and run logs
"""

from __future__ import annotations

import argparse
import csv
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
import xml.etree.ElementTree as ET
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

USER_AGENT = (
    "Mozilla/5.0 (compatible; HNTop100Crawler/1.0; "
    "+https://refactoringenglish.com/tools/hn-popularity/)"
)

DEFAULT_DOMAINS_FILE = "data/domains/top100.csv"
DEFAULT_OUTPUT_ROOT = "data/domains"
DEFAULT_STATE_FILE = "state/crawl_state.json"
DEFAULT_LOGS_DIR = "logs/crawl_runs"

FEED_PATH_CANDIDATES = (
    "/feed",
    "/feed/",
    "/rss",
    "/rss.xml",
    "/atom.xml",
    "/index.xml",
    "/feeds/posts/default",
)

SITEMAP_PATH_CANDIDATES = (
    "/sitemap.xml",
    "/sitemap_index.xml",
    "/sitemap-index.xml",
)

CRAWL_SEED_PATHS = (
    "/",
    "/blog/",
    "/archive/",
    "/archives/",
    "/posts/",
    "/writing/",
)

BLOCKED_PATH_TOKENS = {
    "tag",
    "tags",
    "category",
    "categories",
    "author",
    "authors",
    "wp-admin",
    "wp-content",
    "search",
    "comment",
    "comments",
    "login",
    "signup",
    "account",
    "about",
    "contact",
    "privacy",
    "terms",
}

BLOCKED_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".svg",
    ".pdf",
    ".zip",
    ".mp3",
    ".mp4",
    ".mov",
    ".avi",
    ".css",
    ".js",
    ".xml",
    ".json",
    ".txt",
    ".ico",
}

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

BLOCK_PATTERN = re.compile(r"<(p|li|h1|h2|h3|h4|blockquote|pre)\b[^>]*>(.*?)</\1>", re.I | re.S)
ANCHOR_PATTERN = re.compile(r"<a\b[^>]*?href=[\"']?([^\"' >]+)", re.I)
LINK_PATTERN = re.compile(r"<link\b([^>]+)>", re.I)
ATTR_PATTERN = re.compile(r"([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*[\"']([^\"']+)[\"']")
TITLE_PATTERN = re.compile(r"<title\b[^>]*>(.*?)</title>", re.I | re.S)
H1_PATTERN = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.I | re.S)
OG_TITLE_PATTERN = re.compile(
    r"<meta\b[^>]*(?:property|name)=[\"'](?:og:title|twitter:title)[\"'][^>]*content=[\"']([^\"']+)[\"'][^>]*>",
    re.I,
)
ARTICLE_OR_MAIN_PATTERN = re.compile(r"<(article|main)\b[^>]*>(.*?)</\1>", re.I | re.S)


@dataclass
class TargetSite:
    rank: int
    domain_field: str
    author: str
    topics: str
    base_url: str
    netloc: str
    host_key: str
    base_path: str
    slug: str


@dataclass
class FetchResult:
    ok: bool
    url: str
    status: Optional[int]
    content_type: str
    text: str
    error: str = ""


@dataclass
class DomainRunStats:
    domain: str
    adapter: str
    discovery_counts: Dict[str, int]
    discovered_urls: int = 0
    fetched_articles: int = 0
    saved_articles: int = 0
    skipped_existing: int = 0
    skipped_duplicate_content: int = 0
    skipped_non_html: int = 0
    extraction_failures: int = 0
    fetch_failures: int = 0
    errors: List[str] = None

    def __post_init__(self) -> None:
        if self.errors is None:
            self.errors = []


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def local_name(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def strip_www(netloc: str) -> str:
    n = netloc.lower().strip()
    return n[4:] if n.startswith("www.") else n


def slugify_site(netloc: str, base_path: str) -> str:
    raw = f"{strip_www(netloc)}{base_path}".strip("/")
    if not raw:
        raw = strip_www(netloc)
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", raw).strip("_").lower()
    return slug or "site"


def ensure_url(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    if value.startswith("http://") or value.startswith("https://"):
        return value
    return f"https://{value}"


def normalize_url(url: str, base_url: Optional[str] = None) -> str:
    joined = urllib.parse.urljoin(base_url or "", url)
    parsed = urllib.parse.urlsplit(joined)
    scheme = parsed.scheme.lower() or "https"
    netloc = parsed.netloc.lower()
    path = parsed.path or "/"
    path = re.sub(r"//+", "/", path)
    if path != "/":
        path = path.rstrip("/")
    query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
    kept: List[Tuple[str, str]] = []
    for key, val in query_pairs:
        lk = key.lower()
        if lk in TRACKING_QUERY_KEYS:
            continue
        if any(lk.startswith(prefix) for prefix in TRACKING_QUERY_PREFIXES):
            continue
        kept.append((key, val))
    query = urllib.parse.urlencode(sorted(kept))
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def same_host(url: str, target: TargetSite) -> bool:
    try:
        host = strip_www(urllib.parse.urlsplit(url).netloc)
    except Exception:
        return False
    return host == target.host_key


def under_base_path(url: str, target: TargetSite) -> bool:
    if target.base_path == "/":
        return True
    path = urllib.parse.urlsplit(url).path or "/"
    return path.startswith(target.base_path)


def has_blocked_extension(url: str) -> bool:
    path = urllib.parse.urlsplit(url).path.lower()
    return any(path.endswith(ext) for ext in BLOCKED_EXTENSIONS)


def should_consider_article_url(url: str, target: TargetSite) -> bool:
    if not same_host(url, target):
        return False
    if not under_base_path(url, target):
        return False
    if has_blocked_extension(url):
        return False

    parsed = urllib.parse.urlsplit(url)
    path = parsed.path.lower()
    if path in {"", "/"}:
        return False

    segments = [seg for seg in path.split("/") if seg]
    if any(seg in BLOCKED_PATH_TOKENS for seg in segments):
        return False

    if re.search(r"/\d{4}/\d{1,2}", path):
        return True
    if path.endswith(".html") or path.endswith(".htm"):
        return True
    if any(tok in path for tok in ("/post/", "/posts/", "/blog/", "/writing/", "/articles/")):
        return True
    if len(segments) >= 2:
        return True

    return False


def should_crawl_link(url: str, target: TargetSite) -> bool:
    if not same_host(url, target):
        return False
    if not under_base_path(url, target):
        return False
    if has_blocked_extension(url):
        return False
    parsed = urllib.parse.urlsplit(url)
    if parsed.query:
        return False
    path = (parsed.path or "/").lower()
    if any(tok in path for tok in ("/wp-json/", "/api/", "/cdn-cgi/")):
        return False
    return True


def load_domains(domains_file: Path, max_domains: int, only_domain: str) -> List[TargetSite]:
    if not domains_file.exists():
        raise FileNotFoundError(f"domains file not found: {domains_file}")

    rows: List[TargetSite] = []
    with domains_file.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            domain_field = (row.get("Domain") or "").strip()
            if not domain_field:
                continue
            rank = int((row.get("Rank") or "0").strip() or "0")
            base = ensure_url(domain_field)
            parsed = urllib.parse.urlsplit(base)
            netloc = parsed.netloc.lower()
            host_key = strip_www(netloc)
            base_path = parsed.path or "/"
            if not base_path.startswith("/"):
                base_path = f"/{base_path}"
            if base_path != "/":
                base_path = base_path.rstrip("/")
            canonical_base = urllib.parse.urlunsplit(("https", netloc, base_path, "", ""))
            site = TargetSite(
                rank=rank,
                domain_field=domain_field,
                author=(row.get("Author") or "").strip(),
                topics=(row.get("Topics") or "").strip(),
                base_url=canonical_base,
                netloc=netloc,
                host_key=host_key,
                base_path=base_path,
                slug=slugify_site(netloc, base_path),
            )
            rows.append(site)

    if only_domain:
        needle = only_domain.lower().strip()
        rows = [r for r in rows if needle in {r.domain_field.lower(), r.netloc.lower(), r.host_key.lower()}]

    rows.sort(key=lambda r: r.rank)
    if max_domains > 0:
        rows = rows[:max_domains]
    return rows


def fetch_text(url: str, timeout: int, user_agent: str) -> FetchResult:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            ctype = resp.headers.get("Content-Type", "")
            raw = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
            text = raw.decode(charset, errors="replace")
            final_url = resp.geturl()
        return FetchResult(True, final_url, status, ctype, text)
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            body = ""
        return FetchResult(False, url, exc.code, "", body, f"HTTPError {exc.code}: {url}")
    except Exception as exc:
        return FetchResult(False, url, None, "", "", f"FetchError {url}: {exc}")


def parse_attrs(fragment: str) -> Dict[str, str]:
    attrs: Dict[str, str] = {}
    for k, v in ATTR_PATTERN.findall(fragment):
        attrs[k.lower()] = html.unescape(v)
    return attrs


def extract_links(html_text: str, base_url: str) -> Tuple[Set[str], Set[str]]:
    links: Set[str] = set()
    feed_links: Set[str] = set()

    for raw in ANCHOR_PATTERN.findall(html_text):
        if raw.startswith("#") or raw.startswith("javascript:"):
            continue
        norm = normalize_url(raw, base_url)
        if norm:
            links.add(norm)

    for raw in LINK_PATTERN.findall(html_text):
        attrs = parse_attrs(raw)
        href = attrs.get("href", "")
        if not href:
            continue
        norm = normalize_url(href, base_url)
        rel = attrs.get("rel", "").lower()
        typ = attrs.get("type", "").lower()
        if "alternate" in rel and ("rss" in typ or "atom" in typ or "xml" in typ):
            feed_links.add(norm)
        else:
            links.add(norm)

    return links, feed_links


def remove_noise_tags(html_text: str) -> str:
    cleaned = html_text
    for tag in NOISE_TAGS:
        cleaned = re.sub(rf"<{tag}\b[^>]*>.*?</{tag}>", " ", cleaned, flags=re.I | re.S)
    return cleaned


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


def extract_text_blocks(html_text: str) -> List[str]:
    blocks: List[str] = []
    for _, inner in BLOCK_PATTERN.findall(html_text):
        text = clean_fragment(inner)
        if len(text) >= 20:
            blocks.append(text)
    # preserve order while removing duplicates
    seen: Set[str] = set()
    deduped: List[str] = []
    for block in blocks:
        if block in seen:
            continue
        seen.add(block)
        deduped.append(block)
    return deduped


def extract_scoped_blocks(html_text: str) -> List[str]:
    scoped: List[str] = []
    for _, inner in ARTICLE_OR_MAIN_PATTERN.findall(html_text):
        scoped.extend(extract_text_blocks(inner))
    # preserve order while removing duplicates
    seen: Set[str] = set()
    deduped: List[str] = []
    for block in scoped:
        if block in seen:
            continue
        seen.add(block)
        deduped.append(block)
    return deduped


def minimal_extract(html_text: str) -> str:
    body = remove_noise_tags(html_text)
    body = re.sub(r"<[^>]+>", " ", body)
    body = html.unescape(body)
    body = re.sub(r"\s+", " ", body).strip()
    return body[:50000]


def compute_quality(url: str, title: str, text: str) -> Dict[str, object]:
    char_count = len(text)
    paragraph_count = text.count("\n\n") + 1 if text else 0
    score = 0.0
    if title:
        score += 0.2
    if char_count >= 2000:
        score += 0.4
    elif char_count >= 1200:
        score += 0.35
    elif char_count >= 800:
        score += 0.3
    elif char_count >= 400:
        score += 0.2
    elif char_count >= 200:
        score += 0.1
    if paragraph_count >= 8:
        score += 0.2
    elif paragraph_count >= 4:
        score += 0.1
    if should_consider_article_url(url, TargetSite(0, "", "", "", "", "", strip_www(urllib.parse.urlsplit(url).netloc), "/", "")):
        score += 0.1
    score = max(0.0, min(1.0, round(score, 3)))
    return {
        "score": score,
        "char_count": char_count,
        "paragraph_count": paragraph_count,
    }


def parse_feed_items(xml_text: str, base_url: str) -> Set[str]:
    urls: Set[str] = set()
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return urls

    root_name = local_name(root.tag)
    if root_name == "rss" or root_name == "rdf":
        for item in root.findall(".//item"):
            link = item.findtext("link")
            if link:
                urls.add(normalize_url(link.strip(), base_url))
    elif root_name == "feed":
        for entry in root.findall(".//{*}entry"):
            # Atom can have multiple links; prefer rel=alternate
            picked = ""
            for link in entry.findall("{*}link"):
                href = (link.attrib.get("href") or "").strip()
                rel = (link.attrib.get("rel") or "alternate").lower()
                if href and rel == "alternate":
                    picked = href
                    break
            if not picked:
                text_link = entry.findtext("{*}link")
                if text_link:
                    picked = text_link.strip()
            if picked:
                urls.add(normalize_url(picked, base_url))
    else:
        for elem in root.findall(".//{*}link"):
            text = (elem.text or "").strip()
            href = (elem.attrib.get("href") or "").strip() if hasattr(elem, "attrib") else ""
            chosen = href or text
            if chosen:
                urls.add(normalize_url(chosen, base_url))

    return {u for u in urls if u}


def parse_sitemap(xml_text: str, base_url: str) -> Tuple[Set[str], Set[str]]:
    urls: Set[str] = set()
    nested: Set[str] = set()

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return urls, nested

    name = local_name(root.tag)
    if name == "sitemapindex":
        for loc in root.findall(".//{*}loc"):
            val = (loc.text or "").strip()
            if val:
                nested.add(normalize_url(val, base_url))
        return urls, nested

    for loc in root.findall(".//{*}loc"):
        val = (loc.text or "").strip()
        if val:
            urls.add(normalize_url(val, base_url))
    return urls, nested


def parse_robots_sitemaps(robots_text: str, base_url: str) -> Set[str]:
    results: Set[str] = set()
    for line in robots_text.splitlines():
        if not line:
            continue
        parts = line.split(":", 1)
        if len(parts) != 2:
            continue
        key, value = parts[0].strip().lower(), parts[1].strip()
        if key == "sitemap" and value:
            results.add(normalize_url(value, base_url))
    return results


class DomainAdapter:
    name = "generic"

    def extra_feed_candidates(self, target: TargetSite) -> Iterable[str]:
        return []

    def extra_sitemap_candidates(self, target: TargetSite) -> Iterable[str]:
        return []

    def crawl_seed_urls(self, target: TargetSite) -> Iterable[str]:
        return []

    def extract_article(self, url: str, html_text: str) -> Optional[Dict[str, str]]:
        return None


class PaulGrahamAdapter(DomainAdapter):
    name = "paulgraham"

    def crawl_seed_urls(self, target: TargetSite) -> Iterable[str]:
        return [normalize_url("/articles.html", target.base_url), normalize_url("/index.html", target.base_url)]

    def extract_article(self, url: str, html_text: str) -> Optional[Dict[str, str]]:
        # paulgraham.com pages are simple HTML; generic extraction usually works.
        # Keep this adapter for discovery seeds and future tuning.
        return None


class KrebsAdapter(DomainAdapter):
    name = "krebsonsecurity"

    def extra_feed_candidates(self, target: TargetSite) -> Iterable[str]:
        return [normalize_url("/feed/", target.base_url)]


def get_adapter(target: TargetSite) -> DomainAdapter:
    host = target.host_key
    if host == "paulgraham.com":
        return PaulGrahamAdapter()
    if host == "krebsonsecurity.com":
        return KrebsAdapter()
    return DomainAdapter()


def discover_urls(
    target: TargetSite,
    adapter: DomainAdapter,
    timeout: int,
    user_agent: str,
    max_urls: int,
    crawl_depth: int,
    crawl_pages_limit: int,
    sleep_seconds: float,
) -> Tuple[Dict[str, Set[str]], DomainRunStats]:
    stats = DomainRunStats(
        domain=target.domain_field,
        adapter=adapter.name,
        discovery_counts={"feed": 0, "sitemap": 0, "crawl": 0},
    )

    discovered: Dict[str, Set[str]] = {}

    def add_url(url: str, source: str) -> None:
        if len(discovered) >= max_urls:
            return
        if not url:
            return
        norm = normalize_url(url)
        if not norm:
            return
        if not should_consider_article_url(norm, target):
            return
        discovered.setdefault(norm, set()).add(source)

    # 1) Homepage fetch for feed hints and crawl seeds
    home = fetch_text(target.base_url, timeout=timeout, user_agent=user_agent)
    home_links: Set[str] = set()
    home_feed_links: Set[str] = set()
    if home.ok and "html" in home.content_type.lower():
        home_links, home_feed_links = extract_links(home.text, home.url)
    elif not home.ok:
        stats.errors.append(home.error)

    if sleep_seconds > 0:
        time.sleep(sleep_seconds)

    # 2) Feed discovery
    feed_candidates: Set[str] = set()
    feed_candidates.update(normalize_url(path, target.base_url) for path in FEED_PATH_CANDIDATES)
    feed_candidates.update(normalize_url(url, target.base_url) for url in home_feed_links)
    feed_candidates.update(normalize_url(url, target.base_url) for url in adapter.extra_feed_candidates(target))

    for feed_url in sorted(feed_candidates):
        if len(discovered) >= max_urls:
            break
        res = fetch_text(feed_url, timeout=timeout, user_agent=user_agent)
        if not res.ok:
            continue
        if not ("xml" in res.content_type.lower() or "rss" in res.content_type.lower() or "atom" in res.content_type.lower()):
            # many feeds still return text/plain, keep parse attempt if it starts with XML
            if not res.text.lstrip().startswith("<"):
                continue
        items = parse_feed_items(res.text, res.url)
        for item in items:
            add_url(item, "feed")
        if items:
            stats.discovery_counts["feed"] += len(items)
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    # 3) Sitemap discovery (including robots declared sitemap)
    sitemap_candidates: Set[str] = set(normalize_url(path, target.base_url) for path in SITEMAP_PATH_CANDIDATES)
    sitemap_candidates.update(normalize_url(url, target.base_url) for url in adapter.extra_sitemap_candidates(target))

    robots_url = normalize_url("/robots.txt", target.base_url)
    robots = fetch_text(robots_url, timeout=timeout, user_agent=user_agent)
    if robots.ok and robots.text:
        sitemap_candidates.update(parse_robots_sitemaps(robots.text, target.base_url))

    seen_sitemaps: Set[str] = set()
    queue: deque[str] = deque(sorted(sitemap_candidates))
    while queue and len(discovered) < max_urls and len(seen_sitemaps) < 200:
        sitemap_url = queue.popleft()
        if sitemap_url in seen_sitemaps:
            continue
        seen_sitemaps.add(sitemap_url)

        res = fetch_text(sitemap_url, timeout=timeout, user_agent=user_agent)
        if not res.ok:
            continue
        if "xml" not in res.content_type.lower() and not res.text.lstrip().startswith("<"):
            continue
        urls, nested = parse_sitemap(res.text, res.url)
        for item in urls:
            add_url(item, "sitemap")
        stats.discovery_counts["sitemap"] += len(urls)
        for nested_url in nested:
            if nested_url not in seen_sitemaps:
                queue.append(nested_url)
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    # 4) Lightweight crawl as fallback discovery
    crawl_seeds = {normalize_url(path, target.base_url) for path in CRAWL_SEED_PATHS}
    crawl_seeds.update(home_links)
    crawl_seeds.update(normalize_url(url, target.base_url) for url in adapter.crawl_seed_urls(target))
    crawl_queue: deque[Tuple[str, int]] = deque((u, 0) for u in sorted(crawl_seeds) if should_crawl_link(u, target))
    visited_pages: Set[str] = set()

    while crawl_queue and len(discovered) < max_urls and len(visited_pages) < crawl_pages_limit:
        page_url, depth = crawl_queue.popleft()
        if page_url in visited_pages:
            continue
        visited_pages.add(page_url)

        res = fetch_text(page_url, timeout=timeout, user_agent=user_agent)
        if not res.ok or "html" not in res.content_type.lower():
            continue

        links, feed_links = extract_links(res.text, res.url)
        if feed_links:
            for feed_url in sorted(feed_links):
                f_res = fetch_text(feed_url, timeout=timeout, user_agent=user_agent)
                if not f_res.ok:
                    continue
                feed_items = parse_feed_items(f_res.text, f_res.url)
                for item in feed_items:
                    add_url(item, "feed")
                stats.discovery_counts["feed"] += len(feed_items)

        for link in links:
            if len(discovered) >= max_urls:
                break
            if should_consider_article_url(link, target):
                add_url(link, "crawl")
                stats.discovery_counts["crawl"] += 1
            if depth < crawl_depth and should_crawl_link(link, target):
                crawl_queue.append((link, depth + 1))

        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    stats.discovered_urls = len(discovered)
    return discovered, stats


def extract_article_content(url: str, html_text: str, adapter: DomainAdapter) -> Dict[str, object]:
    custom = adapter.extract_article(url, html_text)
    if custom and custom.get("text"):
        title = custom.get("title", "")
        text = custom.get("text", "")
        parser = f"adapter:{adapter.name}"
    else:
        title = extract_title(html_text)
        cleaned = remove_noise_tags(html_text)
        scoped = extract_scoped_blocks(cleaned)
        text_blocks = scoped if sum(len(b) for b in scoped) >= 700 else extract_text_blocks(cleaned)
        if text_blocks:
            text = "\n\n".join(text_blocks)
            parser = "generic_blocks"
        else:
            text = minimal_extract(cleaned)
            parser = "minimal_fallback"

    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    quality = compute_quality(url, title, text)
    return {
        "title": title,
        "text": text,
        "parser": parser,
        "quality": quality,
    }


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


def crawl_domain(
    target: TargetSite,
    args: argparse.Namespace,
    state: Dict[str, object],
) -> DomainRunStats:
    adapter = get_adapter(target)

    domain_root = Path(args.output_root) / target.slug
    raw_dir = domain_root / "raw"
    articles_dir = domain_root / "articles"
    index_path = domain_root / "index.json"
    discovered_path = domain_root / "urls_discovered.jsonl"
    config_path = domain_root / "domain_config.json"

    domain_root.mkdir(parents=True, exist_ok=True)
    articles_dir.mkdir(parents=True, exist_ok=True)
    if args.save_raw_html:
        raw_dir.mkdir(parents=True, exist_ok=True)

    if not config_path.exists():
        write_json(
            config_path,
            {
                "domain": target.domain_field,
                "base_url": target.base_url,
                "adapter": adapter.name,
                "notes": "Adjust include/exclude rules here when adding custom domain tuning.",
            },
        )

    index_data = read_json(index_path, {"urls": {}, "content_hashes": []})
    if not isinstance(index_data, dict):
        index_data = {"urls": {}, "content_hashes": []}
    known_urls = dict(index_data.get("urls", {}))
    known_hashes = set(index_data.get("content_hashes", []))

    discovered, stats = discover_urls(
        target=target,
        adapter=adapter,
        timeout=args.request_timeout,
        user_agent=args.user_agent,
        max_urls=args.max_urls_per_domain,
        crawl_depth=args.crawl_depth,
        crawl_pages_limit=args.crawl_pages_per_domain,
        sleep_seconds=args.sleep_seconds,
    )

    write_jsonl(
        discovered_path,
        (
            {
                "url": url,
                "sources": sorted(sources),
                "discovered_at": utc_now_iso(),
            }
            for url, sources in sorted(discovered.items())
        ),
    )

    if args.dry_run:
        return stats

    for url, sources in sorted(discovered.items()):
        if (not args.refresh_existing) and url in known_urls:
            stats.skipped_existing += 1
            continue

        fetch = fetch_text(url, timeout=args.request_timeout, user_agent=args.user_agent)
        if not fetch.ok:
            stats.fetch_failures += 1
            if fetch.error:
                stats.errors.append(fetch.error)
            continue

        if "html" not in fetch.content_type.lower():
            stats.skipped_non_html += 1
            continue

        stats.fetched_articles += 1

        extracted = extract_article_content(fetch.url, fetch.text, adapter)
        text = str(extracted["text"]).strip()
        if len(text) < args.min_article_chars:
            stats.extraction_failures += 1
            continue

        content_hash = hashlib.sha1(text.encode("utf-8")).hexdigest()
        if content_hash in known_hashes:
            stats.skipped_duplicate_content += 1
            continue

        article_id = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
        article_path = articles_dir / f"{article_id}.json"

        record = {
            "id": article_id,
            "rank": target.rank,
            "domain": target.domain_field,
            "base_url": target.base_url,
            "url": url,
            "final_url": fetch.url,
            "sources": sorted(sources),
            "author": target.author,
            "topics": target.topics,
            "title": extracted["title"],
            "text": text,
            "parser": extracted["parser"],
            "quality": extracted["quality"],
            "content_hash": content_hash,
            "fetched_at": utc_now_iso(),
            "http_status": fetch.status,
            "content_type": fetch.content_type,
        }

        write_json(article_path, record)
        if args.save_raw_html:
            raw_name = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16] + ".html"
            (raw_dir / raw_name).write_text(fetch.text, encoding="utf-8")

        known_urls[url] = article_id
        known_hashes.add(content_hash)
        stats.saved_articles += 1

        if args.sleep_seconds > 0:
            time.sleep(args.sleep_seconds)

    write_json(
        index_path,
        {
            "domain": target.domain_field,
            "base_url": target.base_url,
            "updated_at": utc_now_iso(),
            "urls": known_urls,
            "content_hashes": sorted(known_hashes),
        },
    )

    state_domains = state.setdefault("domains", {})
    domain_state = state_domains.setdefault(target.slug, {})
    domain_state.update(
        {
            "domain": target.domain_field,
            "base_url": target.base_url,
            "adapter": adapter.name,
            "last_run": utc_now_iso(),
            "discovered_urls": stats.discovered_urls,
            "saved_articles": stats.saved_articles,
            "fetch_failures": stats.fetch_failures,
            "extraction_failures": stats.extraction_failures,
        }
    )
    if stats.saved_articles > 0:
        domain_state["last_successful_run"] = utc_now_iso()

    return stats


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase 1 crawler for HN top domains")
    parser.add_argument("--domains-file", default=DEFAULT_DOMAINS_FILE)
    parser.add_argument("--output-root", default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--state-file", default=DEFAULT_STATE_FILE)
    parser.add_argument("--logs-dir", default=DEFAULT_LOGS_DIR)
    parser.add_argument("--max-domains", type=int, default=100)
    parser.add_argument("--domain", default="", help="Crawl only one domain value from CSV")
    parser.add_argument("--max-urls-per-domain", type=int, default=500)
    parser.add_argument("--crawl-depth", type=int, default=2)
    parser.add_argument("--crawl-pages-per-domain", type=int, default=30)
    parser.add_argument("--min-article-chars", type=int, default=200)
    parser.add_argument("--request-timeout", type=int, default=20)
    parser.add_argument("--sleep-seconds", type=float, default=0.2)
    parser.add_argument("--user-agent", default=USER_AGENT)
    parser.add_argument("--save-raw-html", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--refresh-existing", action="store_true")
    return parser.parse_args(argv)


def main(argv: List[str]) -> int:
    args = parse_args(argv)

    domains = load_domains(Path(args.domains_file), args.max_domains, args.domain)
    if not domains:
        print("No domains selected", file=sys.stderr)
        return 1

    state_path = Path(args.state_file)
    logs_dir = Path(args.logs_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)

    state = read_json(state_path, {"domains": {}})
    if not isinstance(state, dict):
        state = {"domains": {}}

    run_started = utc_now_iso()
    per_domain: List[Dict[str, object]] = []

    for target in domains:
        stats = crawl_domain(target, args, state)
        per_domain.append(
            {
                "domain": target.domain_field,
                "rank": target.rank,
                "adapter": stats.adapter,
                "discovered_urls": stats.discovered_urls,
                "fetched_articles": stats.fetched_articles,
                "saved_articles": stats.saved_articles,
                "skipped_existing": stats.skipped_existing,
                "skipped_duplicate_content": stats.skipped_duplicate_content,
                "skipped_non_html": stats.skipped_non_html,
                "fetch_failures": stats.fetch_failures,
                "extraction_failures": stats.extraction_failures,
                "discovery_counts": stats.discovery_counts,
                "errors": stats.errors[:20],
            }
        )
        print(
            f"[{target.rank:>3}] {target.domain_field:<35} discovered={stats.discovered_urls:<4} "
            f"saved={stats.saved_articles:<4} failures={stats.fetch_failures + stats.extraction_failures}"
        )

    run_ended = utc_now_iso()
    run_summary = {
        "started_at": run_started,
        "ended_at": run_ended,
        "args": {
            "domains_file": args.domains_file,
            "output_root": args.output_root,
            "max_domains": args.max_domains,
            "domain": args.domain,
            "max_urls_per_domain": args.max_urls_per_domain,
            "crawl_depth": args.crawl_depth,
            "crawl_pages_per_domain": args.crawl_pages_per_domain,
            "min_article_chars": args.min_article_chars,
            "dry_run": args.dry_run,
        },
        "domain_results": per_domain,
        "totals": {
            "domains": len(per_domain),
            "discovered_urls": sum(int(r["discovered_urls"]) for r in per_domain),
            "fetched_articles": sum(int(r["fetched_articles"]) for r in per_domain),
            "saved_articles": sum(int(r["saved_articles"]) for r in per_domain),
            "fetch_failures": sum(int(r["fetch_failures"]) for r in per_domain),
            "extraction_failures": sum(int(r["extraction_failures"]) for r in per_domain),
        },
    }

    write_json(state_path, state)
    timestamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    write_json(logs_dir / f"{timestamp}.json", run_summary)

    print(
        "Run complete:",
        f"domains={run_summary['totals']['domains']}",
        f"saved_articles={run_summary['totals']['saved_articles']}",
        f"log={logs_dir / (timestamp + '.json')}",
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
