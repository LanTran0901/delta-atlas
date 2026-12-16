"""Fetch the public English Zendesk collection and turn article bodies into Markdown."""

import re
import time
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
from bs4 import BeautifulSoup
from markdownify import MarkdownConverter

HOST = "support.optisigns.com"
ENDPOINT = f"https://{HOST}/api/v2/help_center/en-us/articles.json?page%5Bsize%5D=100"
YOUTUBE = 360051014713
# Stable IDs keep the core support topics in scope even when their slugs change.
CORE = (
    YOUTUBE,
    18823504383891,
    360016374813,
    360016247974,
    28295104605843,
    360026559573,
    360016981853,
    360016484473,
    360017964153,
    360050642833,
    360016382473,
    360059386254,
    360060202914,
    4414355658899,
    360049518313,
    42087942047379,
    4414553099667,
    360051014773,
    360043621953,
    360025661053,
)


@dataclass(frozen=True)
class Article:
    id: int
    title: str
    url: str
    body: str

    @property
    def header(self) -> str:
        return f"# {self.title}\n\nArticle URL: {self.url}\n\n"

    @property
    def markdown(self) -> str:
        return f"{self.header}{self.body}\n"

    @property
    def digest(self) -> str:
        return sha256(self.markdown.encode()).hexdigest()

    def save(self, directory: Path) -> str:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.id}.md"
        status = "added"
        if path.exists():
            if path.read_bytes() == self.markdown.encode():
                return "skipped"
            status = "updated"
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(self.markdown.encode())
        temporary.replace(path)
        return status


class Converter(MarkdownConverter):
    def convert_pre(self, el, text, parent_tags):
        # Keep indentation, empty lines, and literal Markdown inside code samples.
        language = ""
        for tag in (el.code, el):
            if tag:
                for token in tag.get("class", []):
                    if re.fullmatch(r"language-[\w+#-]+", token):
                        language = token.removeprefix("language-")
                        break
        for br in el.find_all("br"):
            br.replace_with("\n")
        code = el.get_text().strip("\n")
        fence = chr(96) * max(3, 1 + max(map(len, re.findall(r"\x60+", code)), default=0))
        return f"\n\n{fence}{'' if language == 'auto' else language}\n{code}\n{fence}\n\n"


def clean_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for node in soup.select(
        "nav,script,style,footer,form,button,noscript,svg,[hidden],[role=navigation],"
        ".advertisement,.ads,.ad,.breadcrumbs,.article-footer,.share,.related-articles"
    ):
        node.decompose()

    for node in soup.find_all(["p", "h2", "h3", "h4"]):
        text = node.get_text(" ", strip=True).lower().replace("’", "'")
        if text in {"that's all!", "that's it!", "that's all."} or text.startswith(
            ("optisigns is the leader in", "if you have any additional questions, concerns")
        ):
            node.decompose()
    for tag in soup.find_all(["a", "img", "iframe"]):
        attr = "href" if tag.name == "a" else "src"
        value = tag.get(attr, "").strip()
        if urlsplit(value).scheme.lower() not in {"", "http", "https", "mailto", "tel"}:
            tag.unwrap()
            continue
        if tag.name == "iframe":
            tag.name = "a"
            tag.string = tag.get("title", "Watch video")
            attr = "href"
        # Keep relative paths relative, including fragments and query strings.
        if value:
            tag[attr] = quote(value, safe="/:@%?&=+#,;!$'~*")
        if tag.name == "img" and not tag.get("alt"):
            tag["alt"] = "Screenshot"
    # Keep fragment targets when Zendesk uses named anchors before headings.
    for link in soup.select('a[href^="#"]'):
        fragment = link["href"][1:]
        if not re.fullmatch(r"[\w-]+", fragment):
            continue
        target = soup.find(id=fragment) or soup.find("a", attrs={"name": fragment})
        if target and target.get("data-retained") is None:
            target.insert_before(f'<a id="{fragment}"></a>')
            target["data-retained"] = "1"
    return (
        Converter(
            heading_style="ATX",
            bullets="-",
            table_infer_header=True,
            escape_underscores=False,
            escape_asterisks=False,
        )
        .convert_soup(soup)
        .strip()
    )


def _fetch(client: httpx.Client, url: str) -> dict:
    for attempt in range(4):
        delay = 2**attempt
        try:
            response = client.get(url)
            if response.status_code not in (408, 429, 500, 502, 503, 504) or attempt == 3:
                return response.raise_for_status().json()
            retry = response.headers.get("retry-after", "")
            if retry.isdigit():
                delay = min(60, int(retry))
        except httpx.TransportError:
            if attempt == 3:
                raise
        time.sleep(delay)
    raise RuntimeError("Zendesk retry budget exhausted")


def catalog(client: httpx.Client) -> dict[int, dict]:
    result, seen = {}, set()
    url = ENDPOINT
    while True:
        if (
            not url.startswith(f"https://{HOST}/api/v2/help_center/en-us/articles")
            or url in seen
            or len(seen) >= 100
        ):
            raise ValueError("Invalid or repeated Zendesk page")
        seen.add(url)
        page = _fetch(client, url)
        for row in page["articles"]:
            if row.get("draft") or not row.get("body") or row.get("locale") != "en-us":
                continue
            article_id = int(row["id"])
            if not row["html_url"].startswith(f"https://{HOST}/hc/en-us/articles/{article_id}"):
                raise ValueError(f"Invalid article URL for {article_id}")
            result[article_id] = row
        if not page["meta"]["has_more"]:
            return result
        url = page["links"]["next"]


def select(rows: dict[int, dict], limit: int, previous: set[int]) -> list[Article]:
    if YOUTUBE not in rows or len(rows) < 30:
        raise ValueError("Incomplete Zendesk corpus, expected YouTube and at least 30 articles")
    newest = sorted(rows, key=lambda k: (rows[k]["created_at"], k), reverse=True)
    priority = list(dict.fromkeys(i for i in (*CORE, *newest) if i in rows))
    # Once indexed, keep checking an article even when newer articles displace it.
    ids = list(dict.fromkeys(priority[:limit] + sorted(previous.intersection(rows))))
    articles = []
    for key in ids:
        row = rows[key]
        body = clean_html(row["body"])
        if not body:
            raise ValueError(f"Empty Markdown for {key}")
        articles.append(Article(key, " ".join(row["title"].split()), row["html_url"], body))
    return articles
