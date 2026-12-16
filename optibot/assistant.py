"""Ground replies in uploaded documents and derive citations from retrieval metadata."""

import re
from dataclasses import dataclass
from pathlib import Path

from google import genai
from google.genai import types

from .articles import valid_url
from .store import MODEL, OWNER

PROMPT = Path(__file__).with_name("prompt.txt").read_text(encoding="utf-8").strip()
NO_ANSWER = "I couldn't verify that in the OptiSigns guides. Try rephrasing your question or contact support."


@dataclass(frozen=True)
class Source:
    title: str
    url: str
    excerpt: str = ""


@dataclass(frozen=True)
class Reply:
    text: str
    sources: list[Source]
    mode: str = "gemini"

    def render(self) -> str:
        return "\n".join([self.text, *(f"Article URL: {s.url}" for s in self.sources)])


def _passage(text: str, claim: str) -> tuple[int, str]:
    """Pick nearby source sentences for inspection, without another model call."""
    text = re.sub(r"^.*?Article URL:\s*https?://\S+", "", text, count=1, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)|<a id=[^>]+></a>|- \[[^\]]+\]\(#[^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[#|]+|---", ". ", text.replace("**", ""))
    text = re.sub(r"\s+([.,!?])", r"\1", text).lstrip(". ")
    phrases = re.split(r"(?<=[.!?])\s+", " ".join(text.split()))
    words = set(re.findall(r"\w{4,}", claim.lower()))
    scores = [len(words.intersection(re.findall(r"\w{4,}", s.lower()))) for s in phrases]
    best = scores.index(max(scores))
    if scores[best] < 2:
        return 0, ""
    excerpt = " ".join(phrases[best : best + 2]).strip("- ")
    if len(excerpt) > 350:
        excerpt = excerpt[:350].rsplit(" ", 1)[0] + "…"
    return scores[best], excerpt


def citations(grounding: types.GroundingMetadata | None) -> list[Source]:
    if not grounding:
        return []
    chunks = grounding.grounding_chunks or []
    references = [
        (i, support.segment.text if support.segment else "")
        for support in grounding.grounding_supports or []
        for i in support.grounding_chunk_indices or []
    ]
    sources = {}
    scores = {}
    for i, claim in references:
        if not 0 <= i < len(chunks):
            continue
        ctx = chunks[i].retrieved_context
        if not ctx:
            continue
        meta = {v.key: v.string_value for v in ctx.custom_metadata or []}
        if meta.get("owner") != OWNER:
            continue
        url = meta.get("url") or ""
        key = meta.get("article_id") or ""
        if not re.fullmatch(r"[0-9]{1,20}", key) or not valid_url(int(key), url):
            continue
        if url not in sources and len(sources) >= 3:
            continue
        score, excerpt = _passage(ctx.text or "", claim or "")
        if score > scores.get(url, -1):
            sources[url] = Source(meta.get("title") or "OptiSigns guide", url, excerpt)
            scores[url] = score
    return list(sources.values())


def verified_reply(response: types.GenerateContentResponse) -> Reply:
    if not response.candidates:
        return Reply(NO_ANSWER, [])
    sources = citations(response.candidates[0].grounding_metadata)
    if not sources or not response.text:
        return Reply(NO_ANSWER, [])

    # Never use model-generated link destinations, even if they resemble real sources.
    text = re.sub(r"(?im)^[ \t>*#-]*(?:\d+\.\s*)?Article URL[ *]*:.*$", "", response.text)
    text = re.sub(r"\[([^]\n]+)\]\(https?://[^)\n]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    lines = [line.rstrip() for line in text.strip().splitlines()]
    bullets = [i for i, line in enumerate(lines) if re.match(r"^\s*(?:[*•+-]|\d+[.)])\s+", line)]
    if len(bullets) > 5:
        lines = lines[: bullets[4] + 1]
        lines.append("See the linked guide for the remaining steps.")
    text = "\n".join(lines).strip()
    return Reply(text, sources) if text else Reply(NO_ANSWER, [])


def ask(
    client: genai.Client, store: str, question: str, history: list[tuple[str, str]] | None = None
) -> Reply:
    contents = []
    for user, bot in (history or [])[-3:]:
        contents.extend(
            [
                types.UserContent(parts=[types.Part(text=user)]),
                types.ModelContent(parts=[types.Part(text=bot)]),
            ]
        )
    contents.append(types.UserContent(parts=[types.Part(text=question)]))
    response = client.models.generate_content(
        model=MODEL,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=PROMPT,
            tools=[
                types.Tool(
                    file_search=types.FileSearch(
                        file_search_store_names=[store], metadata_filter=f'owner="{OWNER}"'
                    )
                )
            ],
        ),
    )
    return verified_reply(response)
