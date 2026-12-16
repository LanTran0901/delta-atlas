from collections import Counter
from dataclasses import replace

import httpx
import pytest

from optibot.articles import (
    ENDPOINT,
    HOST,
    YOUTUBE,
    Article,
    catalog,
    clean_html,
    confirmed_missing,
    select,
)


def row(key: int):
    return dict(
        id=key,
        title=f"Guide {key}",
        html_url=f"https://{HOST}/hc/en-us/articles/{key}",
        body="<p>Instructions</p>",
        locale="en-us",
        created_at=f"{key:016d}",
    )


def test_markdown_preserves_structure_and_removes_boilerplate():
    md = clean_html("""
    <nav>Menu</nav><div class="ad">Promotion</div><h2>Use it</h2>
    <p>Visit <a href="../guide?q=a#setup">the guide</a> and <a href="#Demo">demo</a>.</p>
    <a name="Demo"></a><ul><li><strong>One</strong></li><li>Two</li></ul>
    <pre><code class="language-python">if x &lt; 2:<br>    <span>print(x)</span></code></pre>
    <img src="/hc/example.png" alt="Example"><script>surprise()</script>
    <p>OptiSigns is the leader in digital signage.</p>
    <a href="javascript:alert(1)">unsafe</a>
    """)
    assert "## Use it" in md
    assert "[the guide](../guide?q=a#setup)" in md
    assert "[demo](#Demo)" in md and '<a id="Demo"></a>' in md
    assert "- **One**" in md
    assert "```python\nif x < 2:\n    print(x)\n```" in md
    assert "![Example](/hc/example.png)" in md
    for noise in ("Menu", "Promotion", "leader", "surprise", "javascript:"):
        assert noise not in md


def test_code_fence_survives_nested_backticks():
    assert clean_html("<pre>a\n```\nb</pre>") == "````\na\n```\nb\n````"


def test_fragmented_url_label_keeps_original_link_target():
    html = (
        '<a href="/guide">https://</a><a href="/guide">docs.example</a><a href="../other">More</a>'
    )
    assert clean_html(html) == "[https://docs.example](/guide)[More](../other)"


def test_only_public_valid_sources_are_kept():
    page = {
        "meta": {"has_more": False},
        "articles": [
            row(1),
            row(2) | {"user_segment_id": 9},
            row(3) | {"user_segment_ids": [9]},
            row(4) | {"title": " "},
            row(5) | {"body": None},
            row(6) | {"html_url": row(60)["html_url"]},
            row(7) | {"locale": "fr"},
        ],
    }
    excluded = Counter()
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=page))
    ) as http:
        assert list(catalog(http, excluded)) == [1]
    assert excluded == {"not_public": 2, "incomplete": 2, "invalid_source": 1, "locale": 1}


def test_removals_require_independent_confirmation_and_stop_on_uncertainty():
    replies = iter([200, 404, 410, 403])
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(next(replies), json={}))
    ) as http:
        assert confirmed_missing(http, {1, 2, 3}) == [2, 3]
        with pytest.raises(httpx.HTTPStatusError):
            confirmed_missing(http, {4})
        with pytest.raises(RuntimeError, match="five"):
            confirmed_missing(http, set(range(10)))


def test_retry_cursor_and_dedup(monkeypatch):
    pages = iter(
        [
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(
                200,
                json={
                    "meta": {"has_more": True},
                    "links": {"next": ENDPOINT + "&cursor=2"},
                    "articles": [row(1), row(2), row(3) | {"draft": True}],
                },
            ),
            httpx.Response(200, json={"meta": {"has_more": False}, "articles": [row(1), row(4)]}),
        ]
    )
    sleeps = []
    monkeypatch.setattr("optibot.articles.time.sleep", sleeps.append)
    with httpx.Client(transport=httpx.MockTransport(lambda request: next(pages))) as http:
        assert list(catalog(http)) == [1, 2, 4]
        assert sleeps == [2]


@pytest.mark.parametrize("url", [ENDPOINT, "https://example.com/cursor"])
def test_catalog_rejects_invalid_pagination(url):
    page = {"meta": {"has_more": True}, "links": {"next": url}, "articles": []}
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=page))
    with httpx.Client(transport=transport) as http, pytest.raises(ValueError, match="page"):
        catalog(http)


def test_select_keeps_core_new_and_previously_indexed_articles():
    entries = {i: row(i) for i in [*range(51), YOUTUBE]}
    chosen = select(entries, 30, {1})
    assert len(chosen) == 31
    assert [chosen[0].id, chosen[1].id, chosen[-1].id] == [YOUTUBE, 50, 1]
    del entries[YOUTUBE]
    with pytest.raises(ValueError, match="Incomplete"):
        select(entries, 30, set())


def test_export_only_rewrites_changed_content(tmp_path):
    article = Article(123, "Title", "https://example.com", "Body")
    assert article.save(tmp_path) == "added"
    assert article.save(tmp_path) == "skipped"
    assert replace(article, body="Changed").save(tmp_path) == "updated"
    assert (
        tmp_path / "123.md"
    ).read_bytes() == b"# Title\n\nArticle URL: https://example.com\n\nChanged\n"
