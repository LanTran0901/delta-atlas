"""Pack Markdown into independently citable documents for Gemini File Search."""

import re
from collections.abc import Iterator
from hashlib import sha256

from .articles import Article

MAX_WORDS = 440
FENCE = re.compile(r"(?m)^(?P<fence>\x60{3,}|~{3,})[^\n]*\n.*?^(?P=fence)[ \t]*$", re.S)
PREFIX = re.compile(r'^(?:#{1,6} .+|<a id="[^"]+"></a>|---)$')


def fingerprint(markdown: str) -> str:
    return sha256(markdown.encode()).hexdigest()


def _blocks(body: str) -> Iterator[str]:
    """Separate prose paragraphs without splitting fenced code at blank lines."""
    cursor = 0
    for fence in FENCE.finditer(body):
        yield from re.split(r"\n{2,}", body[cursor : fence.start()].strip("\n"))
        yield fence[0]
        cursor = fence.end()
    yield from re.split(r"\n{2,}", body[cursor:].strip("\n"))


def _split_words(text: str, limit: int) -> Iterator[str]:
    words = list(re.finditer(r"\S+", text))
    start = 0
    for match in words[limit::limit]:
        yield text[start : match.start()].rstrip()
        start = match.start()
    yield text[start:]


def _split_large(block: str, limit: int) -> Iterator[str]:
    """Repeat the syntax required to read an oversized code sample or table."""
    lines = block.splitlines()
    if FENCE.fullmatch(block):
        top, bottom, rows = lines[0] + "\n", "\n" + lines[-1], lines[1:-1]
    elif len(lines) > 2 and lines[0].startswith("|") and re.fullmatch(r"[|:\- ]+", lines[1]):
        top, bottom, rows = "\n".join(lines[:2]) + "\n", "", lines[2:]
    else:
        yield from _split_words(block, limit)
        return
    budget = limit - len(top.split()) - len(bottom.split())
    if budget < 1:
        raise ValueError("A Markdown block header exceeds the chunk budget")
    current, count = [], 0
    for row in rows:
        if len(row.split()) > budget and not bottom:
            raise ValueError("A single table row exceeds the chunk budget")
        for piece in _split_words(row, budget):
            size = len(piece.split())
            if current and count + size > budget:
                yield top + "\n".join(current) + bottom
                current, count = [], 0
            current.append(piece)
            count += size
    if current:
        yield top + "\n".join(current) + bottom


def _units(body: str, limit: int) -> Iterator[str]:
    # Reserve space for the first paragraph before committing a heading or anchor.
    pending = []
    for block in _blocks(body):
        if not block.strip():
            continue
        if PREFIX.fullmatch(block):
            pending.append(block)
            continue
        prefix = "\n\n".join(pending)
        available = limit - len(prefix.split())
        if available < 1:
            raise ValueError("Heading group exceeds chunk budget")
        pieces = _split_large(block, available) if len(block.split()) > available else [block]
        for piece in pieces:
            yield "\n\n".join([*pending, piece])
            pending = []
    while pending and pending[-1] == "---":
        pending.pop()
    if pending:
        yield "\n\n".join(pending)


def chunks(article: Article, *, legacy: bool = False) -> list[str]:
    """Reconstruct the old paragraph layout only to compare older remote documents."""
    budget = MAX_WORDS - len(article.header.split())
    if budget < 50:
        raise ValueError("Article title or URL is too large")
    blocks = re.split(r"\n{2,}", article.body) if legacy else _units(article.body, budget)
    parts, current, count = [], [], 0
    for block in blocks:
        if not block.strip():
            continue
        if current and count + len(block.split()) > budget:
            parts.append("\n\n".join(current))
            current, count = [], 0
        # The old packer cut long paragraphs at the word limit, even inside markup.
        if legacy and len(block.split()) > budget:
            *full, block = _split_words(block, budget)
            parts.extend(full)
        current.append(block)
        count += len(block.split())
    if current:
        parts.append("\n\n".join(current))
    return [article.header + text + "\n" for text in parts]
