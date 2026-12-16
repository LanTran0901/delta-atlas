"""Run the daily sync once, emit a machine-readable summary, and exit."""

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

import httpx
from google.genai.errors import APIError

from optibot.articles import Article, catalog, select
from optibot.store import GeminiStore, chunks, connect
from optibot.sync import Changes, group_by_article, sync_article


def sync_all(articles, store, grouped, totals, workers):
    def process(article: Article):
        changes = Changes()
        try:
            status = sync_article(store, article, grouped.get(article.id, []), changes)
            return status, changes, None
        except Exception as exc:
            return "failed", changes, exc

    failure = None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = {pool.submit(process, item): item.id for item in articles}
        for future in as_completed(jobs):
            if future.cancelled():
                continue
            status, changes, exc = future.result()
            for key, count in asdict(changes).items():
                setattr(totals, key, getattr(totals, key) + count)
            print(f"{jobs[future]} {status} embedded={changes.chunks_embedded}", flush=True)
            if exc and not failure:
                failure = exc
                for job in jobs:
                    job.cancel()
    if failure:
        raise failure


def run(args, summary: dict, totals: Changes):
    if args.limit < 30 or not 1 <= args.workers <= 8:
        raise ValueError("Use --limit >= 30 and 1 to 8 workers.")
    with ExitStack() as stack:
        with httpx.Client(
            headers={
                "Accept": "application/json",
                "User-Agent": "Alphasphere/1.0 (daily support sync)",
            },
            timeout=httpx.Timeout(35, connect=10),
        ) as http:
            rows = catalog(http)
        summary["discovered"] = len(rows)
        store = None
        grouped = {}
        if not args.scrape_only:
            store = GeminiStore(stack.enter_context(connect()))
            grouped = group_by_article(store.inventory())
        articles = select(rows, args.limit, set(grouped))
        summary.update(selected=len(articles), missing_from_source=len(set(grouped) - rows.keys()))
        print(f"Found {len(rows)} articles. Selected {len(articles)}.", flush=True)
        for article in articles:
            status = article.save(args.output)
            if args.scrape_only:
                setattr(totals, status, getattr(totals, status) + 1)
                totals.chunks_total += len(chunks(article))
        if store:
            sync_all(articles, store, grouped, totals, args.workers)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scrape-only", action="store_true", help="Only export Markdown locally")
    parser.add_argument("--output", type=Path, default=Path("data/articles"))
    parser.add_argument("--report", type=Path, default=Path("artifacts/last-run.json"))
    parser.add_argument(
        "--limit",
        type=int,
        default=os.getenv("ARTICLE_LIMIT", "40"),
        help="Initial article count, previously indexed articles stay in scope",
    )
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    start = monotonic()
    summary = {
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": "scrape" if args.scrape_only else "sync",
        "status": "ok",
    }
    totals = Changes()
    try:
        run(args, summary, totals)
    except Exception as exc:
        # Avoid recording request data, auth headers or signed upload URLs.
        reason = type(exc).__name__
        if isinstance(exc, APIError):
            reason += f" HTTP {exc.code} {exc.status}"
        elif isinstance(exc, httpx.HTTPStatusError):
            reason += f" HTTP {exc.response.status_code}"
        elif type(exc) in (ValueError, RuntimeError, TimeoutError):
            reason += f" {exc}"
        for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "API_KEY"):
            if key := os.getenv(name):
                reason = reason.replace(key, "[redacted]")
        print(f"Sync failed: {reason}", file=sys.stderr)
        summary.update(status="failed", error=reason)
    summary.update(asdict(totals), duration_seconds=round(monotonic() - start, 2))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    report = json.dumps(summary, indent=2)
    args.report.write_text(report + "\n", encoding="utf-8")
    print(report)
    return int(summary["status"] != "ok")


if __name__ == "__main__":
    raise SystemExit(main())
