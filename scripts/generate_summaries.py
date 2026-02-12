#!/usr/bin/env python3
"""Generate AI summaries for articles using the gemini CLI."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterable, List

DEFAULT_INDEX_ROOT = "data/hn_index"
DEFAULT_TIMEOUT = 120
MAX_RETRIES = 2
MAX_TEXT_CHARS = 800000
PROMPT_TEMPLATE = (
    "Read the following article carefully. Produce a structured summary with:\n"
    "1. **Core thesis** (1-2 sentences): What is the author's main claim?\n"
    "2. **Key arguments** (bullet points): What reasoning or evidence supports it?\n"
    "3. **Takeaways** (bullet points): What should a thoughtful reader remember or act on?\n"
    "Be thorough — capture every important insight. Assume the reader is intelligent "
    "and wants density, not simplification.\n\n{text}"
)


def read_json(path: Path, default: object) -> object:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def generate_summary(text: str, timeout: int, dry_run: bool = False) -> str:
    """Pipe truncated text to gemini CLI and return the summary."""
    truncated = text[:MAX_TEXT_CHARS]
    prompt = PROMPT_TEMPLATE.format(text=truncated)

    if dry_run:
        print(f"  [dry-run] Would send {len(truncated)} chars to gemini")
        return ""

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            result = subprocess.run(
                ["gemini"],
                input=prompt,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            if result.returncode != 0:
                print(f"  gemini error (code {result.returncode}): {result.stderr.strip()[:200]}")
                return ""
            return result.stdout.strip()
        except FileNotFoundError:
            print("  Error: 'gemini' CLI not found in PATH")
            sys.exit(1)
        except subprocess.TimeoutExpired:
            if attempt < MAX_RETRIES:
                retry_timeout = timeout * 2
                print(f"  timed out after {timeout}s, retrying with {retry_timeout}s (attempt {attempt + 1}/{MAX_RETRIES})...")
                timeout = retry_timeout
                time.sleep(2)
            else:
                print(f"  gemini timed out after {MAX_RETRIES} attempts")
                return ""
    return ""


def parse_args(argv: Iterable[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate AI summaries for hn_index articles")
    parser.add_argument("--index-root", default=DEFAULT_INDEX_ROOT)
    parser.add_argument("--domain", help="Process only this domain slug (e.g. paulgraham_com)")
    parser.add_argument("--max-articles", type=int, default=0, help="Max articles to process (0=all)")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="Timeout per gemini call in seconds (default: 120)")
    parser.add_argument("--skip-existing", action="store_true", help="Skip articles that already have summaries")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be done without calling gemini")
    return parser.parse_args(list(argv))


def main(argv: Iterable[str]) -> int:
    args = parse_args(argv)
    index_root = Path(args.index_root)
    if not index_root.exists():
        raise SystemExit(f"index root not found: {index_root}")

    # Collect domain dirs
    if args.domain:
        domain_dir = index_root / args.domain
        if not domain_dir.exists():
            raise SystemExit(f"domain not found: {domain_dir}")
        domain_dirs = [domain_dir]
    else:
        domain_dirs = sorted([p for p in index_root.iterdir() if p.is_dir()])

    processed = 0
    updated = 0
    failed = 0

    for ddir in domain_dirs:
        articles_dir = ddir / "articles"
        if not articles_dir.exists():
            continue

        article_files = sorted(articles_dir.glob("*.json"))
        print(f"\n{ddir.name}: {len(article_files)} articles")

        for af in article_files:
            if args.max_articles and processed >= args.max_articles:
                break

            rec = read_json(af, {})
            if not isinstance(rec, dict):
                continue

            if args.skip_existing and rec.get("summary"):
                continue

            text = str(rec.get("text") or "")
            if not text or len(text) < 100:
                print(f"  skip {af.stem}: text too short ({len(text)} chars)")
                continue

            title = str(rec.get("title") or "Untitled")
            print(f"  [{processed + 1}] {title[:60]}...")

            summary = generate_summary(text, timeout=args.timeout, dry_run=args.dry_run)
            processed += 1

            if summary and not args.dry_run:
                rec["summary"] = summary
                af.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
                updated += 1
                print(f"    -> {summary[:100]}...")
            elif not args.dry_run and not summary:
                failed += 1

        if args.max_articles and processed >= args.max_articles:
            break

    print(f"\nDone: {processed} processed, {updated} updated, {failed} failed")
    if updated:
        print("Run 'python scripts/build_frontend_data.py' to update frontend data.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv[1:]))
