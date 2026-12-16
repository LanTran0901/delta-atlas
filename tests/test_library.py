from contextlib import nullcontext
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

import web
from optibot.articles import Article
from optibot.assistant import NO_ANSWER, Reply, Source
from optibot.library import Library, publish

QUESTION = "How do I add a YouTube video?"
GUIDE = Article(
    123,
    "Using YouTube",
    "https://support.optisigns.com/hc/en-us/articles/123-Using-YouTube",
    "## Can't find YouTube video\n\nCheck your connection.\n\n"
    "## Creating a YouTube App\n\nChoose **Apps**. Paste the video link and save.\n\n"
    "## Related Articles\n\nSecond screen setup.",
)


@pytest.fixture
def library(tmp_path, monkeypatch):
    root = tmp_path / "data/articles"
    GUIDE.save(root)
    publish(root, [{"id": GUIDE.id, "sha256": GUIDE.digest, "chunks": 2}])
    monkeypatch.setattr(web, "ROOT", tmp_path)
    monkeypatch.setattr(web, "connect", lambda: nullcontext(object()))
    monkeypatch.setattr(web, "open_store", lambda _: "configured")
    return root


def test_snapshot_excludes_unlisted_or_modified_files(library):
    Article(987, "Old", "https://support.optisigns.com/hc/en-us/articles/987", "Stale").save(
        library
    )
    assert Library.load(library).articles == [GUIDE]
    path = library / "123.md"
    path.write_text(GUIDE.markdown + "Unpublished changes", encoding="utf8")
    assert Library.load(library).articles == []
    path.unlink()
    assert Library.load(library).chunk_count == 0


def test_local_ranking_and_no_matches(library):
    guides = Library.load(library)
    reply = guides.search(QUESTION)
    assert reply.mode == "local"
    assert "Choose Apps." in reply.text and "connection" not in reply.text
    assert reply.sources == [Source(GUIDE.title, GUIDE.url)]
    for question in ["second screen", "capital of Peru", "a or the", '"* - :()']:
        assert not guides.search(question).sources


def test_no_key_and_no_remote_call(library, monkeypatch):
    monkeypatch.setattr(web, "connect", Mock(side_effect=ValueError("no key")))
    remote = Mock()
    monkeypatch.setattr(web, "ask", remote)
    with TestClient(web.app, base_url="http://localhost") as http:
        status = http.get("/api/status").json()
        assert status["model"] is None
        assert status["articles"] == 1 and status["chunks"] == 2
        assert http.post("/api/ask", json={"question": QUESTION}).json()["mode"] == "local"
    remote.assert_not_called()


def test_explicit_local_mode_outage_and_unverified_answer(library, monkeypatch):
    remote = Mock(
        side_effect=[
            httpx.ConnectError("private"),
            Reply(NO_ANSWER, []),
            Reply("Removed", [Source("Old", "https://example.com")]),
        ]
    )
    monkeypatch.setattr(web, "ask", remote)
    with TestClient(web.app, base_url="http://localhost") as http:
        data = {"question": QUESTION}
        assert http.post("/api/ask", json=data | {"local": True}).json()["mode"] == "local"
        remote.assert_not_called()
        fallback = http.post("/api/ask", json=data).json()
        assert fallback["mode"] == "local" and "private" not in fallback["text"]
        for _ in range(2):
            denied = http.post("/api/ask", json=data).json()
            assert denied["mode"] == "gemini" and denied["text"] == NO_ANSWER
