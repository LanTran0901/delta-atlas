# Delta Atlas

OptiBot uses Gemini File Search and the [specified prompt](optibot/prompt.txt). It cites up to three guides from grounding metadata and declines unsupported questions. Expand a source excerpt to inspect the retrieved text.

## Run locally

Install [uv](https://docs.astral.sh/uv/), copy `.env.sample` to `.env` and set [GEMINI_API_KEY](https://aistudio.google.com/apikey). Sync creates `alphasphere-en` or uses `GEMINI_FILE_SEARCH_STORE_NAME=fileSearchStores/<id>` if set.

```sh
uv sync --frozen
uv run python main.py
uv run python ask.py --verbose "How do I add a YouTube video?"
uv run uvicorn web:app --host 127.0.0.1 --port 8765
```

Keep [chat](http://127.0.0.1:8765) local. Without a key run `uv run python main.py --scrape-only` and select **Local guides** for SQLite search. Run `uv run pytest -q` offline or `uv run pytest -q tests/live_smoke.py` for three live Gemini checks using API quota.

## How the sync works

- Export 40 core and recent public Zendesk guides to `data/articles/<id>.md`. Each Markdown chunk repeats the title and URL. Keep headings with content, repeat table headers and close code fences within 440 words. Gemini uses a 500-token whitespace limit without overlap.
- Preview via `uv run python main.py --dry-run`. Sync compares SHA-256 hashes, activates replacements before retiring stale parts, then verifies the inventory before publishing locally. Optional `--prune-missing` requires individual 404/410 checks and stops above five candidates.

## Daily job and evidence

```sh
docker compose run --rm --build sync
docker compose up --build web
```

Sync exits after one run and shares its library with [web](http://127.0.0.1:8766). Configure the GitHub Actions secret `GEMINI_API_KEY`. The [workflow](.github/workflows/daily.yml) runs daily at 19:17 UTC, supports manual previews and retains logs for 30 days.

After the [initial sync](docs/initial.json), the [new chunk layout](docs/reindex.json) kept 78 chunks and uploaded 82. The [Docker rerun](docs/last-run.json) verified all 160 with zero uploads. The [live Gemini answer](docs/youtube.png) was captured in the local app.

<a href="docs/youtube.png"><img src="docs/youtube.png" alt="OptiBot answers the YouTube question with a verified source" width="420"></a>
