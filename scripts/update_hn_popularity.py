#!/usr/bin/env python3
"""Download and build the default HN popularity table from official data sources."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import sys
import urllib.request
from collections import defaultdict
from typing import Dict, Iterable, List

HN_DATA_URL = "https://hn-popularity.cdn.refactoringenglish.com/hn-data.csv"
DOMAINS_META_URL = (
    "https://raw.githubusercontent.com/mtlynch/hn-popularity-contest-data/"
    "master/data/domains-meta.csv"
)


def fetch_csv(url: str) -> List[Dict[str, str]]:
    with urllib.request.urlopen(url, timeout=60) as response:
        raw = response.read().decode("utf-8")
    return list(csv.DictReader(io.StringIO(raw)))


def parse_iso_date(value: str) -> dt.date:
    return dt.date.fromisoformat(value)


def write_csv(path: str, rows: Iterable[Dict[str, object]], headers: List[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def build_rankings(
    hn_rows: List[Dict[str, str]],
    meta_rows: List[Dict[str, str]],
    start_date: dt.date,
    end_date: dt.date,
    limit: int,
) -> List[Dict[str, object]]:
    aggregates: Dict[str, List[int]] = defaultdict(lambda: [0, 0])

    for row in hn_rows:
        date = parse_iso_date(row["date"])
        if not (start_date <= date <= end_date):
            continue
        domain = row["domain"].strip().lower()
        score = int(row["score"])
        aggregates[domain][0] += score
        aggregates[domain][1] += 1

    meta_by_domain = {r["domain"].strip().lower(): r for r in meta_rows}

    ranked = sorted(
        (
            {
                "domain": domain,
                "total_score": totals[0],
                "stories": totals[1],
                "average_score": round(totals[0] / totals[1], 2),
            }
            for domain, totals in aggregates.items()
        ),
        key=lambda r: (-int(r["total_score"]), str(r["domain"])),
    )

    output: List[Dict[str, object]] = []
    for idx, row in enumerate(ranked[:limit], start=1):
        meta = meta_by_domain.get(str(row["domain"]), {})
        output.append(
            {
                "Rank": idx,
                "Domain": row["domain"],
                "Total Score": row["total_score"],
                "Stories": row["stories"],
                "Average Score": f"{row['average_score']:.2f}",
                "Author": meta.get("author name", ""),
                "Bio": meta.get("bio", ""),
                "Topics": meta.get("topics", ""),
            }
        )

    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--start",
        help="Start date (YYYY-MM-DD). Default: 2006-10-09 (site default)",
    )
    parser.add_argument("--end", help="End date (YYYY-MM-DD). Default: dataset maximum date")
    parser.add_argument("--limit", type=int, default=100, help="Number of rows to output")
    parser.add_argument(
        "--table-output",
        default="hn_popularity_default_table.csv",
        help="Output CSV path for full ranking table",
    )
    parser.add_argument(
        "--authors-output",
        default="hn_popularity_authors_topics.csv",
        help="Output CSV path for rank/domain/author/bio/topics",
    )
    args = parser.parse_args()

    hn_rows = fetch_csv(HN_DATA_URL)
    meta_rows = fetch_csv(DOMAINS_META_URL)

    dates = [parse_iso_date(r["date"]) for r in hn_rows]
    default_start = dt.date(2006, 10, 9)
    default_end = max(dates)

    start_date = parse_iso_date(args.start) if args.start else default_start
    end_date = parse_iso_date(args.end) if args.end else default_end

    if start_date > end_date:
        raise ValueError("start date cannot be later than end date")

    ranking_rows = build_rankings(
        hn_rows=hn_rows,
        meta_rows=meta_rows,
        start_date=start_date,
        end_date=end_date,
        limit=args.limit,
    )

    write_csv(
        args.table_output,
        ranking_rows,
        [
            "Rank",
            "Domain",
            "Total Score",
            "Stories",
            "Average Score",
            "Author",
            "Bio",
            "Topics",
        ],
    )

    authors_rows = [
        {
            "Rank": r["Rank"],
            "Domain": r["Domain"],
            "Author": r["Author"],
            "Bio": r["Bio"],
            "Topics": r["Topics"],
        }
        for r in ranking_rows
    ]
    write_csv(args.authors_output, authors_rows, ["Rank", "Domain", "Author", "Bio", "Topics"])

    print(
        f"Wrote {len(ranking_rows)} rows to {args.table_output} and {args.authors_output} "
        f"for {start_date.isoformat()}..{end_date.isoformat()}"
    )
    if ranking_rows:
        top = ranking_rows[0]
        print(
            "Top rank:",
            f"#{top['Rank']} {top['Author']} ({top['Domain']}) total={top['Total Score']}",
        )

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
