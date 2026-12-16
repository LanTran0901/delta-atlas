"""Ground replies in uploaded documents and derive citations from retrieval metadata."""

import re
from dataclasses import dataclass
from pathlib import Path

from google import genai
from google.genai import types

from .articles import HOST
from .store import MODEL, OWNER

PROMPT = Path(__file__).with_name("prompt.txt").read_text(encoding="utf-8").strip()
NO_ANSWER = "I couldn't verify that in the OptiSigns guides. Try rephrasing your question or contact support."


@dataclass(frozen=True)
class Source:
    title: str
    url: str


@dataclass(frozen=True)
class Reply:
    text: str
    sources: list[Source]

    def render(self) -> str:
        return "\n".join([self.text, *(f"Article URL: {s.url}" for s in self.sources)])


def citations(grounding: types.GroundingMetadata | None) -> list[Source]:
    if not grounding:
        return []
    chunks = grounding.grounding_chunks or []
    indices = [
        i
        for support in grounding.grounding_supports or []
        for i in support.grounding_chunk_indices or []
    ]
    sources = {}
    for i in indices:
        if not 0 <= i < len(chunks):
            continue
        ctx = chunks[i].retrieved_context
        if not ctx:
            continue
        meta = {v.key: v.string_value for v in ctx.custom_metadata or []}
        if meta.get("owner") != OWNER:
            continue
        url = meta.get("url") or ""
        match = re.fullmatch(
            rf"https://{re.escape(HOST)}/hc/en-us/articles/(\d+)(?:-[^\s?#]*)?", url
        )
        if match and match[1] == meta.get("article_id"):
            sources[url] = Source(meta.get("title") or "OptiSigns guide", url)
        if len(sources) == 3:
            break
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
    bullets = 0
    lines = []
    for line in text.strip().splitlines():
        if re.match(r"^\s*(?:[*•+-]|\d+[.)])\s+", line):
            bullets += 1
        if bullets > 5:
            lines.append("See the linked guide for the remaining steps.")
            break
        lines.append(line.rstrip())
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
