from contextlib import nullcontext
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

import web
from optibot.articles import Article
from optibot.assistant import Reply, Source
from optibot.library import publish


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(web, "connect", lambda: nullcontext(object()))
    monkeypatch.setattr(web, "open_store", lambda _: "store")
    monkeypatch.setattr(web, "ROOT", tmp_path)
    with TestClient(web.app, base_url="http://localhost") as http:
        yield http


def test_home_library_and_no_secret_access(client, tmp_path):
    guide = Article(5, "Test", "https://support.optisigns.com/hc/en-us/articles/5", "Hello")
    guide.save(tmp_path / "data/articles")
    publish(tmp_path / "data/articles", [{"id": 5, "sha256": guide.digest, "chunks": 1}])
    (tmp_path / ".env").write_text("TEST_SECRET=value")
    home = client.get("/")
    assert home.is_success and "OptiBot" in home.text
    assert "frame-ancestors 'none'" in home.headers["content-security-policy"]
    assert client.get("/api/articles").json()[0]["title"] == "Test"
    assert client.get("/.env").status_code == 404
    assert client.get("/", headers={"Host": "other.example"}).status_code == 400


def test_question_and_history_validation(client):
    assert client.post("/api/ask", json={"question": " "}).status_code == 422
    assert client.post("/api/ask", json={"question": "z" * 1001}).status_code == 422
    assert client.post("/api/ask", json={"question": "z" * 81000}).status_code == 413
    assert client.post("/api/ask", content="hi").status_code == 415
    payload = {"question": "question", "history": [{"question": "hi", "answer": "a"}] * 4}
    assert client.post("/api/ask", json=payload).status_code == 422


def test_ask_and_rate_limit(client, monkeypatch):
    bot = Mock(return_value=Reply("answer", [Source("guide", "https://example.com")]))
    monkeypatch.setattr(web, "ask", bot)
    for _ in range(12):
        response = client.post("/api/ask", json={"question": "How?"})
        assert response.json()["sources"][0]["title"] == "guide"
    assert client.post("/api/ask", json={"question": "How?"}).status_code == 429
    assert bot.call_count == 12


def test_provider_errors_do_not_reach_browser(client, monkeypatch):
    monkeypatch.setattr(web, "ask", Mock(side_effect=RuntimeError("sensitive details")))
    response = client.post("/api/ask", json={"question": "test"})
    assert response.status_code == 503 and "sensitive" not in response.text
