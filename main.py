"""Run the daily sync once, emit a machine-readable summary, and exit."""

import argparse
import json
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

import httpx
from google.genai.errors import APIError

from optibot.articles import catalog, confirmed_missing, select
from optibot.chunking import chunks
from optibot.library import publish
from optibot.store import GeminiStore, StoreNotFound, connect
from optibot.sync import Changes, Plan, group_by_article, plan_sync, verify


def sync_all(plans: list[Plan], store: GeminiStore, totals: Changes, workers: int):
    def process(plan: Plan):
        changes = Changes()
        try:
            status = plan.apply(store, changes)
            return status, changes, None
        except Exception as exc:
            return "failed", changes, exc

    failure = None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = {pool.submit(process, item): item.article.id for item in plans}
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
        excluded = Counter()
        http = stack.enter_context(
            httpx.Client(
                headers={
                    "Accept": "application/json",
                    "User-Agent": "Alphasphere/1.0 (daily support sync)",
                },
                timeout=httpx.Timeout(35, connect=10),
            )
        )
        rows = catalog(http, excluded)
        summary["excluded"] = dict(excluded)
        summary["discovered"] = len(rows)
        store = None
        inventory = []
        if not args.scrape_only:
            try:
                store = GeminiStore(stack.enter_context(connect()), create=not args.dry_run)
            except StoreNotFound:
                if not args.dry_run:
                    raise
                summary["would_create_store"] = True
            if store:
                inventory = store.inventory()
        grouped = group_by_article(inventory)
        articles = select(rows, args.limit, set(grouped))
        missing = set(grouped) - rows.keys()
        summary.update(
            selected=len(articles),
            missing_from_source=len(missing),
            missing_ids=sorted(missing),
            removed=0,
        )
        print(f"Found {len(rows)} articles. Selected {len(articles)}.", flush=True)
        sizes = sorted(len(a.markdown.split()) for a in articles)
        summary["article_words_p90"] = sizes[(9 * len(sizes) - 1) // 10]
        summary["article_words_max"] = sizes[-1]
        counts = {}
        if not args.scrape_only:
            plans = plan_sync(articles, inventory)
            counts = {p.article.id: p.total for p in plans}
            summary["planned_uploads"] = sum(len(p.uploads) for p in plans)
            summary["planned_replacements_or_duplicates"] = sum(len(p.retire) for p in plans)
            if args.dry_run:
                summary["changes"] = [
                    {
                        "id": p.article.id,
                        "status": p.status,
                        "upload_parts": list(p.uploads),
                        "retire": len(p.retire),
                    }
                    for p in plans
                    if p.status != "skipped"
                ]
                summary["unchanged"] = sum(p.status == "skipped" for p in plans)
                totals.chunks_total = sum(counts.values())
                return
            sync_all(plans, store, totals, args.workers)
            # A no-op run already compared every active document to the planned content.
            if totals.chunks_embedded or totals.chunks_removed:
                summary["verified_chunks"] = verify(articles, store.inventory())
            else:
                summary["verified_chunks"] = totals.chunks_total
            if args.prune_missing:
                for article_id in confirmed_missing(http, missing):
                    for doc in grouped[article_id]:
                        store.remove(doc.name)
                        totals.chunks_removed += 1
                    summary["removed"] += 1
                    print(f"{article_id} removed", flush=True)
        # Leave the current local snapshot untouched on upload or verification failure.
        manifest = []
        for article in articles:
            status = article.save(args.output)
            count = counts.get(article.id) or len(chunks(article))
            manifest.append({"id": article.id, "sha256": article.digest, "chunks": count})
            if args.scrape_only:
                setattr(totals, status, getattr(totals, status) + 1)
                totals.chunks_total += count
        publish(args.output, manifest)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Read Zendesk and Gemini and write only a change preview",
    )
    mode.add_argument("--scrape-only", action="store_true", help="Only export Markdown locally")
    mode.add_argument(
        "--prune-missing",
        action="store_true",
        help="After sync, remove managed Gemini documents confirmed gone by Zendesk",
    )
    parser.add_argument("--output", type=Path, default=Path("data/articles"))
    parser.add_argument("--report", type=Path)
    parser.add_argument(
        "--limit",
        type=int,
        default=os.getenv("ARTICLE_LIMIT", "40"),
        help="Initial article count, previously indexed articles stay in scope",
    )
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if args.report is None:
        args.report = Path("artifacts/plan.json" if args.dry_run else "artifacts/last-run.json")
    start = monotonic()
    summary = {
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": "preview" if args.dry_run else "scrape" if args.scrape_only else "sync",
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
