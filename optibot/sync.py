"""Plan replacements by article ID and content hash, resuming partial uploads safely."""

from collections import defaultdict
from dataclasses import dataclass

from .articles import Article
from .store import GeminiStore, Remote, chunks


@dataclass
class Changes:
    added: int = 0
    updated: int = 0
    skipped: int = 0
    files_embedded: int = 0
    chunks_embedded: int = 0
    chunks_removed: int = 0
    chunks_total: int = 0


def group_by_article(inventory: list[Remote]) -> dict[int, list[Remote]]:
    grouped = defaultdict(list)
    for doc in inventory:
        grouped[doc.article_id].append(doc)
    return grouped


def sync_article(
    store: GeminiStore, article: Article, existing: list[Remote], changes: Changes
) -> str:
    parts = chunks(article)
    if not parts:
        raise ValueError(f"No content for {article.id}")
    active = set()
    outdated = []
    previous_version = False
    for doc in existing:
        if doc.state not in {"STATE_ACTIVE", "STATE_FAILED"}:
            raise RuntimeError(f"Unfinished indexing for {article.id}. Retry when active.")
        if doc.state == "STATE_ACTIVE" and doc.digest != article.digest:
            previous_version = True
        if (
            doc.state == "STATE_ACTIVE"
            and doc.digest == article.digest
            and 1 <= doc.part <= len(parts)
            and doc.part not in active
        ):
            active.add(doc.part)
        else:
            outdated.append(doc)

    # Do not remove the last good version until every new part is searchable.
    for i, part in enumerate(parts, 1):
        if i not in active:
            store.upload(article, i, part)
            changes.chunks_embedded += 1
    for doc in outdated:
        store.remove(doc.name)
        changes.chunks_removed += 1
    changes.chunks_total += len(parts)
    if len(active) == len(parts):
        changes.skipped += 1
        return "skipped"
    changes.files_embedded += 1
    if previous_version:
        changes.updated += 1
        return "updated"
    changes.added += 1
    return "added"
