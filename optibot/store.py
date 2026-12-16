"""Gemini File Search adapter. The remote documents double as a durable sync manifest."""

import io
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types

from .articles import Article

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
OWNER = "alphasphere-v1"
MODEL = os.getenv("GEMINI_MODEL") or "gemini-3.1-flash-lite"
STORE = os.getenv("STORE_DISPLAY_NAME") or "alphasphere-en"
RESOURCE = os.getenv("GEMINI_FILE_SEARCH_STORE_NAME", "").strip()


def api_key() -> str:
    key = os.getenv("GEMINI_API_KEY") or os.getenv("API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not key or not key.strip():
        raise ValueError("Set GEMINI_API_KEY or API_KEY in the environment or .env")
    return key.strip()


def connect() -> genai.Client:
    retry = types.HttpRetryOptions(
        attempts=4, initial_delay=1, max_delay=20, http_status_codes=[408, 429, 500, 502, 503, 504]
    )
    return genai.Client(
        api_key=api_key(), http_options=types.HttpOptions(timeout=60000, retry_options=retry)
    )


def chunks(article: Article) -> list[str]:
    """Pack paragraphs into separately tracked documents. Repeat provenance in each."""
    budget = 440 - len(article.header.split())
    if budget < 50:
        raise ValueError("Article title or URL is too large")
    parts, current = [], []
    count = 0
    for block in re.split(r"\n{2,}", article.body):
        words = list(re.finditer(r"\S+", block))
        if not words:
            continue
        if current and count + len(words) > budget:
            parts.append("\n\n".join(current))
            current, count = [], 0
        while len(words) > budget:
            end = words[budget].start()
            parts.append(block[:end].rstrip())
            block = block[end:]
            words = list(re.finditer(r"\S+", block))
        current.append(block)
        count += len(words)
    if current:
        parts.append("\n\n".join(current))
    return [article.header + text + "\n" for text in parts]


@dataclass(frozen=True)
class Remote:
    name: str
    article_id: int
    digest: str
    part: int
    state: str


def open_store(client: genai.Client, *, create: bool = False) -> str:
    stores = client.file_search_stores
    if RESOURCE:
        if not re.fullmatch(r"fileSearchStores/[a-z0-9][a-z0-9-]{0,39}", RESOURCE):
            raise ValueError("Expected GEMINI_FILE_SEARCH_STORE_NAME=fileSearchStores/<id>")
        # An explicit resource pins the web and job processes to the same store.
        # Never silently create a second store on a typo or permission error.
        stores.get(name=RESOURCE)
        return RESOURCE
    matches = [s.name for s in stores.list() if s.display_name == STORE]
    if len(matches) > 1:
        raise RuntimeError("Ambiguous Gemini store name. Choose a unique STORE_DISPLAY_NAME.")
    if matches:
        return matches[0]
    if not create:
        raise RuntimeError("Run the sync first to create a File Search store.")
    return stores.create(
        config={"display_name": STORE, "embedding_model": "models/gemini-embedding-2"}
    ).name


class GeminiStore:
    def __init__(self, client: genai.Client):
        self.client = client
        self.name = open_store(client, create=True)
        self.documents = client.file_search_stores.documents

    def inventory(self) -> list[Remote]:
        result = []
        for doc in self.documents.list(parent=self.name, config={"page_size": 20}):
            fields = {m.key: m.string_value for m in doc.custom_metadata or []}
            if fields.get("owner") == OWNER:
                result.append(
                    Remote(
                        doc.name,
                        int(fields["article_id"]),
                        fields["digest"],
                        int(fields["part"]),
                        doc.state,
                    )
                )
        return result

    def upload(self, article: Article, part: int, markdown: str) -> None:
        fields = {
            "owner": OWNER,
            "article_id": str(article.id),
            "digest": article.digest,
            "part": str(part),
            "url": article.url,
            "title": article.title,
        }
        operation = self.client.file_search_stores.upload_to_file_search_store(
            file_search_store_name=self.name,
            file=io.BytesIO(markdown.encode()),
            config=types.UploadToFileSearchStoreConfig(
                display_name=f"{article.id}-{part}.md",
                mime_type="text/markdown",
                custom_metadata=[
                    types.CustomMetadata(key=k, string_value=v) for k, v in fields.items()
                ],
                chunking_config=types.ChunkingConfig(
                    white_space_config=types.WhiteSpaceConfig(
                        max_tokens_per_chunk=500, max_overlap_tokens=0
                    )
                ),
            ),
        )
        deadline = time.monotonic() + 180
        while not operation.done:
            if time.monotonic() >= deadline:
                raise TimeoutError("Gemini indexing exceeded 180 seconds")
            time.sleep(2)
            operation = self.client.operations.get(operation)
        if operation.error or not operation.response or not operation.response.document_name:
            raise RuntimeError(f"Gemini indexing failed for {article.id}, part {part}")
        name = operation.response.document_name
        while time.monotonic() < deadline:
            state = self.documents.get(name=name).state
            if state == "STATE_ACTIVE":
                return
            if state == "STATE_FAILED":
                raise RuntimeError(f"Gemini document failed for {article.id}, part {part}")
            time.sleep(2)
        raise TimeoutError("Gemini document did not become active")

    def remove(self, name: str) -> None:
        self.documents.delete(name=name, config={"force": True})
