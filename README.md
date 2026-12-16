# Alphasphere

OptiBot answers questions with Gemini File Search. It uses the [specified system prompt](optibot/prompt.txt) and cites up to three articles from Gemini's grounding metadata. Without a verified source, it declines to answer.

## Run locally

Install [uv](https://docs.astral.sh/uv/), copy `.env.sample` to `.env` and set [GEMINI_API_KEY](https://aistudio.google.com/apikey). The first sync creates the `alphasphere-en` store and consumes API quota.

```sh
uv sync --frozen
uv run python main.py
uv run python ask.py "How do I add a YouTube video?"
uv run uvicorn web:app --host 127.0.0.1 --port 8765
```

Keep [the chat](http://127.0.0.1:8765) local. It has no login. Use `uv run python main.py --scrape-only` without a key or `uv run pytest -q` for offline tests.

## How the sync works

- Page through English Zendesk articles. Save 40 core and recent guides to `data/articles/<id>.md` initially. Keep checking previously indexed IDs.
- Pack paragraphs into Markdown chunks of up to 440 words. Repeat the title and URL so each chunk stands alone. Upload each separately with a 500-token whitespace limit and zero overlap. Count active uploads.
- Compare Markdown SHA-256 hashes against Gemini metadata. Resume missing chunks and remove previous versions after successful replacement. Flag missing articles for review.

## Daily job and evidence

```sh
docker build -t alphasphere .
docker run --rm --env-file .env alphasphere
```

The container runs once. After pushing to GitHub, set the Actions secret `GEMINI_API_KEY`. The [workflow](.github/workflows/daily.yml) runs daily at 19:17 UTC or manually and retains JSON reports for 30 days.

[Initial sync](docs/initial.json) reused one test chunk and uploaded 158. The [Docker rerun](docs/last-run.json) skipped all 40 articles. Both runs and the [live Gemini answer](docs/youtube.png) were captured locally.

<a href="docs/youtube.png"><img src="docs/youtube.png" alt="OptiBot answers the YouTube question with a verified source" width="420"></a>
