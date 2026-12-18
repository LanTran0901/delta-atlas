# Delta Atlas

OptiBot answers OptiSigns questions using Gemini File Search and the [system prompt](optibot/prompt.txt). It cites up to three guides and declines questions without a verified source.

## Google AI Studio Build

Python [uploaded 40 guides as 160 Markdown chunks](docs/studio-run.json) to a separate demo store. For each question, the app automatically retrieves passages through the Gemini Interactions API and displays the guide titles and URLs from File Search citations.

![OptiBot answers “How do I add a YouTube video?” in AI Studio Build and cites the YouTube and YouTube Playlist guides](images/ai-studio-youtube.jpg)

## Run locally

Install [uv](https://docs.astral.sh/uv/), copy `.env.sample` to `.env` and set [GEMINI_API_KEY](https://aistudio.google.com/apikey). The default store is `alphasphere-en`. Set `GEMINI_FILE_SEARCH_STORE_NAME=fileSearchStores/<id>` to select an existing store.

```sh
uv sync --frozen
uv run python main.py
uv run python ask.py --verbose "How do I add a YouTube video?"
uv run uvicorn web:app --host 127.0.0.1 --port 8765
```

Open [local chat](http://127.0.0.1:8765) to inspect [source excerpts](images/demo-youtube.png) or try [screen pairing](images/demo-pair-screen.png). Without a key, run `uv run python main.py --scrape-only` and select **Local guides**. Run `uv run pytest -q` offline or `uv run pytest -q tests/live_smoke.py` with Gemini quota.

## How the sync works

- Python exports public Zendesk guides to `data/articles/<id>.md`. Each chunk includes the title and URL within 440 words. The splitter keeps headings with content, repeats table headers and closes code fences. Gemini uses a 500-token whitespace limit with no overlap.
- Preview changes with `uv run python main.py --dry-run`. The job compares SHA-256 hashes, activates replacements before removing stale chunks and verifies the inventory. Optional `--prune-missing` requires individual HTTP 404/410 checks and stops above five candidates.

## Daily job and evidence

```sh
docker compose run --rm --build sync
docker compose up --build web
```

The container exits after one sync and shares its library with the [Docker web app](http://127.0.0.1:8766). [GitHub Actions](.github/workflows/daily.yml) schedules the job daily at 19:17 UTC using the `GEMINI_API_KEY` secret and keeps the report and sync log for 30 days.

The [initial sync](docs/initial.json) indexed 40 guides. A [chunking change](docs/reindex.json) reused 78 chunks and uploaded 82. The [scheduled run](https://github.com/LanTran0901/delta-atlas/actions/runs/50176581620/job/154738173527) verified all 160 chunks and skipped all 40 unchanged guides.

[Run history](https://github.com/LanTran0901/delta-atlas/actions/workflows/daily.yml) · [Run #2 summary](images/actions-summary.jpg) · [Detailed log](images/actions-log.jpg) · [JSON report](docs/github-run.json)
