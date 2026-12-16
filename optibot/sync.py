"""Plan replacements by article ID and content hash, resuming partial uploads safely."""

from collections import defaultdict
from dataclasses import dataclass

from .articles import Article
from .chunking import chunks, fingerprint
from .store import GeminiStore, Remote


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


@dataclass(frozen=True)
class Plan:
    article: Article
    total: int
    uploads: dict[int, str]
    retire: list[str]
    status: str

    def apply(self, store: GeminiStore, changes: Changes) -> str:
        # Never retire an old copy before every replacement part is active.
        for index, text in self.uploads.items():
            store.upload(self.article, index, text)
            changes.chunks_embedded += 1
        for name in self.retire:
            store.remove(name)
            changes.chunks_removed += 1
        changes.chunks_total += self.total
        changes.files_embedded += bool(self.uploads)
        setattr(changes, self.status, getattr(changes, self.status) + 1)
        return self.status


def plan_article(article: Article, existing: list[Remote]) -> Plan:
    parts = chunks(article)
    if not parts:
        raise ValueError(f"No content for {article.id}")
    needed = dict(enumerate(parts, 1))
    retire = []
    legacy = None
    had_active = False
    for doc in existing:
        if doc.state not in {"STATE_ACTIVE", "STATE_FAILED"}:
            raise RuntimeError(f"Unfinished indexing for {article.id}. Retry when active.")
        if doc.state == "STATE_ACTIVE":
            had_active = True
            if doc.part in needed:
                expected = needed[doc.part]
                matches = doc.chunk_hash == fingerprint(expected)
                if not doc.chunk_hash and doc.digest == article.digest:
                    # Original uploads only have a full-article hash. Recreate their exact
                    # bytes before retaining them across a change to the split algorithm.
                    if legacy is None:
                        legacy = dict(enumerate(chunks(article, legacy=True), 1))
                    matches = legacy.get(doc.part) == expected
                if matches:
                    del needed[doc.part]
                    continue
        retire.append(doc.name)
    status = "skipped"
    if needed or retire:
        status = "updated" if had_active else "added"
    return Plan(article, len(parts), needed, retire, status)


def plan_sync(articles: list[Article], inventory: list[Remote]) -> list[Plan]:
    grouped = group_by_article(inventory)
    return [plan_article(article, grouped[article.id]) for article in articles]


def verify(articles: list[Article], inventory: list[Remote]) -> int:
    plans = plan_sync(articles, inventory)
    drift = [p.article.id for p in plans if p.status != "skipped"]
    if drift:
        raise RuntimeError(f"Gemini inventory differs after sync for article IDs {drift}")
    return sum(p.total for p in plans)
