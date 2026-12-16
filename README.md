# Alphasphere

OptiBot answers questions with Gemini File Search. It uses the [specified system prompt](optibot/prompt.txt) and cites up to three articles from Gemini's grounding metadata. Without a verified source, it declines to answer.

## Run locally

Install [uv](https://docs.astral.sh/uv/), copy `.env.sample` to `.env` and set [GEMINI_API_KEY](https://aistudio.google.com/apikey). The first sync creates `alphasphere-en` and uses API quota. To pin an existing store, set `GEMINI_FILE_SEARCH_STORE_NAME=fileSearchStores/<id>` for both web and sync.

```sh
uv sync --frozen
uv run python main.py
uv run python ask.py "How do I add a YouTube video?"
uv run uvicorn web:app --host 127.0.0.1 --port 8765
```

Keep [the chat](http://127.0.0.1:8765) local. It has no login. Without a key, use `main.py --scrape-only` above. **Local guides** searches Markdown with SQLite FTS5 and displays sourced excerpts when Gemini is unavailable. Try `uv run python ask.py --local` or run offline tests with `uv run pytest -q`.

## How the sync works

- Page through public English Zendesk articles. Export 40 core and recent guides to `data/articles/<id>.md` initially. The local library verifies file hashes against `index.json`.
- Pack paragraphs into Markdown chunks of up to 440 words. Repeat the title and URL so each chunk stands alone. Upload each separately with a 500-token whitespace limit and zero overlap. Count active uploads.
- Compare SHA-256 against Gemini metadata. Resume partial uploads and retire old versions after replacement. Missing IDs are reported. Optional `--prune-missing` removes managed documents only after individual 404/410 checks, aborting above five candidates.

## Daily job and evidence

```sh
docker compose run --rm --build sync
docker compose up --build web
```

The sync exits after one run. Compose shares its library with the [web container](http://127.0.0.1:8766). On GitHub set the Actions secret `GEMINI_API_KEY` and optional store variable. The [workflow](.github/workflows/daily.yml) runs at 19:17 UTC daily and retains JSON reports for 30 days.

[Initial sync](docs/initial.json) reused one test chunk and uploaded 158. The [Docker rerun](docs/last-run.json) skipped all 40 articles. Both runs and the [live Gemini answer](docs/youtube.png) were captured locally.

<a href="docs/youtube.png"><img src="docs/youtube.png" alt="OptiBot answers the YouTube question with a verified source" width="420"></a>
