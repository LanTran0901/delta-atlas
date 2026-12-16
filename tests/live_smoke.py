"""Opt-in Gemini checks. Run explicitly with uv run pytest -q tests/live_smoke.py."""

import re

import pytest

from optibot.articles import YOUTUBE, valid_url
from optibot.assistant import NO_ANSWER, ask
from optibot.store import connect, open_store


@pytest.fixture(scope="module")
def assistant():
    with connect() as client:
        yield client, open_store(client)


@pytest.mark.parametrize(
    ("question", "expected", "keywords"),
    [
        ("How do I add a YouTube video?", YOUTUBE, ("youtube", "apps", "save")),
        ("How do I pair a screen?", 360016374813, ("screen", "pair", "code")),
    ],
)
def test_gemini_support_answers(assistant, question, expected, keywords):
    reply = ask(*assistant, question)
    assert all(term in reply.text.lower() for term in keywords)
    assert 1 <= len(reply.sources) <= 3
    assert any(valid_url(expected, s.url) for s in reply.sources)
    assert reply.render().count("Article URL:") == len(reply.sources)
    assert len(re.findall(r"(?m)^\s*(?:[*•+-]|\d+[.)])\s+", reply.text)) <= 5


def test_unrelated_question_has_no_answer(assistant):
    reply = ask(*assistant, "What is the capital of Peru?")
    assert reply.text == NO_ANSWER and not reply.sources
