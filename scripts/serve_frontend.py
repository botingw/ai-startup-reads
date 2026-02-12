#!/usr/bin/env python3
"""Dev server for the HN article browser frontend.

Serves frontend/ as static root and provides a dynamic API endpoint
for fetching full article content.
"""

from __future__ import annotations

import argparse
import json
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from typing import Iterable

DEFAULT_PORT = 8080
DEFAULT_FRONTEND_DIR = "frontend"
DEFAULT_INDEX_ROOT = "data/hn_index"


class FrontendHandler(SimpleHTTPRequestHandler):
    """Serves static files from frontend/ and handles /api/article/ requests."""

    index_root: Path = Path(DEFAULT_INDEX_ROOT)

    def do_GET(self) -> None:
        # API route: /api/article/<domain_slug>/<article_id>
        if self.path.startswith("/api/article/"):
            self.handle_article_api()
            return
        super().do_GET()

    def handle_article_api(self) -> None:
        parts = self.path.strip("/").split("/")
        # Expected: ["api", "article", "<domain_slug>", "<article_id>"]
        if len(parts) != 4:
            self.send_error_json(400, "Expected /api/article/<domain_slug>/<article_id>")
            return

        domain_slug = parts[2]
        article_id = parts[3]

        # Sanitize to prevent path traversal
        if ".." in domain_slug or ".." in article_id:
            self.send_error_json(400, "Invalid path")
            return
        if not all(c.isalnum() or c == "_" for c in domain_slug):
            self.send_error_json(400, "Invalid domain slug")
            return
        if not all(c.isalnum() for c in article_id):
            self.send_error_json(400, "Invalid article ID")
            return

        article_path = self.index_root / domain_slug / "articles" / f"{article_id}.json"
        if not article_path.exists():
            self.send_error_json(404, "Article not found")
            return

        try:
            data = json.loads(article_path.read_text(encoding="utf-8"))
        except Exception as e:
            self.send_error_json(500, f"Failed to read article: {e}")
            return

        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, code: int, message: str) -> None:
        body = json.dumps({"error": message}).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        # Suppress favicon.ico noise
        if len(args) >= 1 and "favicon.ico" in str(args[0]):
            return
        super().log_message(format, *args)


def parse_args(argv: Iterable[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Dev server for HN article browser")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--frontend-dir", default=DEFAULT_FRONTEND_DIR)
    parser.add_argument("--index-root", default=DEFAULT_INDEX_ROOT)
    return parser.parse_args(list(argv))


def main(argv: Iterable[str]) -> int:
    args = parse_args(argv)
    frontend_dir = Path(args.frontend_dir)
    if not frontend_dir.exists():
        raise SystemExit(f"frontend directory not found: {frontend_dir}")

    FrontendHandler.index_root = Path(args.index_root)

    import os
    os.chdir(frontend_dir)

    server = HTTPServer(("", args.port), FrontendHandler)
    print(f"Serving {frontend_dir} on http://localhost:{args.port}")
    print(f"Article API: http://localhost:{args.port}/api/article/<domain_slug>/<article_id>")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv[1:]))
