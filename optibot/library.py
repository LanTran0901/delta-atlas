"""Public Markdown snapshot for the sidebar and offline guide search."""

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .articles import Article, valid_url
from .assistant import Reply, Source

DEFAULT_LIBRARY = Path(__file__).resolve().parents[1] / "data/articles"
STOP = set(
    [
        "a",
        "an",
        "the",
        "is",
        "to",
        "do",
        "i",
        "can",
        "my",
        "on",
        "in",
        "for",
        "with",
        "how",
        "what",
        "why",
        "and",
        "or",
        "me",
        "you",
        "please",
        "add",
        "optisigns",
    ]
)


def publish(directory: Path, entries: list[dict]) -> None:
    """Publish an allowlist after all files are written. Older Markdown may remain on disk."""
    snapshot = {"exported_at": datetime.now(UTC).isoformat(timespec="seconds"), "articles": entries}
    temp = directory / "index.tmp"
    temp.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    temp.replace(directory / "index.json")


@dataclass
class Library:
    articles: list[Article]
    chunk_count: int
    exported_at: str | None

    @classmethod
    def load(cls, directory: Path = DEFAULT_LIBRARY):
        path = directory / "index.json"
        if not path.exists():
            return cls([], 0, None)
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        articles, total = [], 0
        for row in snapshot["articles"]:
            key = int(row["id"])
            try:
                content = (directory / f"{key}.md").read_text(encoding="utf-8")
            except FileNotFoundError:
                continue
            fields = content.split("\n\n", 2)
            if len(fields) != 3:
                continue
            title, link, body = fields
            url = link.removeprefix("Article URL: ")
            article = Article(key, title.removeprefix("# "), url, body.removesuffix("\n"))
            if valid_url(key, url) and article.digest == row["sha256"]:
                articles.append(article)
                total += row["chunks"]
        return cls(articles, total, snapshot["exported_at"])

    def search(self, query: str) -> Reply:
        """Return a verbatim excerpt, never fabricate a model answer during an outage."""
        if not self.articles:
            return Reply("No local guides yet. Run the article sync first.", [], "local")
        keywords = set(re.findall(r"\w{2,}", query.casefold())) - STOP
        if len(keywords) > 1:
            keywords.discard("content")
        terms = sorted(keywords)[:12]
        empty = Reply("No matching passages. Try a product name or a shorter search.", [], "local")
        if not terms:
            return empty
        # Use only quoted tokens with AND. A user query cannot supply FTS operators.
        match = " AND ".join(f'"{word}"' for word in terms)
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(
                "CREATE VIRTUAL TABLE passages USING fts5(guide UNINDEXED, title, heading, body, tokenize='porter unicode61')"
            )
            db.executemany(
                "INSERT INTO passages VALUES(?,?,?,?)",
                (
                    (a.id, a.title, section, content)
                    for a in self.articles
                    for section, content in sections(a.body)
                ),
            )
            matches = db.execute(
                """
                SELECT guide, heading, body
                FROM passages WHERE passages MATCH ?
                ORDER BY bm25(passages, 0, 3, 14, 1), rowid LIMIT 12
                """,
                (match,),
            ).fetchall()
        if not matches:
            return empty
        hit = matches[0]
        # Troubleshooting headings often repeat the exact query more than setup steps do.
        if re.match(r"how (do|can|to)\b", query, re.I):
            instruction = re.compile(
                r"^(?:creat(?:e|ing)|pair|add|install|set up|connect|upload|assign)\b", re.I
            )
            hit = next((row for row in matches if instruction.match(row[1])), hit)
        best = next(a for a in self.articles if a.id == hit[0])
        heading, body = hit[1:]
        if len(body) > 600:
            end = body.rfind(". ", 200, 600)
            body = body[: end + 1] if end != -1 else body[:600].rsplit(" ", 1)[0] + "…"
        label = f"**{heading}**\n" if heading else ""
        return Reply(label + body, [Source(best.title, best.url)], "local")


def sections(markdown: str):
    # Exclude navigation and cross-sells so a related article does not outrank its source.
    clean = re.sub(r"(?m)^[ \t]*- \[.*?\]\(#[^)]*\)[ \t]*$", "", markdown)
    for part in re.split(r"(?m)(?=^#{1,6} )", clean):
        heading = ""
        if part.startswith("#"):
            title, _, part = part.partition("\n")
            heading = plain_text(title)
            if heading.lower() in {"related articles", "see also"}:
                continue
            if len(heading) > 110:
                heading = ""
        body = plain_text(part)
        if body:
            yield heading, body


def plain_text(markdown: str) -> str:
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)|<a id=[^>]+></a>", "", markdown)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(?m)^[ \t]*(?:[-#]+|\d+\.)\s*|\|[ -]+\|", "", text)
    return " ".join(text.replace("**", "").replace("|", " ").split())
