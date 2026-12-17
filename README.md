# Delta Atlas

OptiBot answers questions using Gemini File Search and the [specified prompt](optibot/prompt.txt). It cites up to three guides from grounding metadata and declines unsupported questions. Expand a citation to inspect the passage Gemini retrieved.

## Run locally

Install [uv](https://docs.astral.sh/uv/), copy `.env.sample` to `.env` and set [GEMINI_API_KEY](https://aistudio.google.com/apikey). The sync reuses or creates the `alphasphere-en` store. Set `GEMINI_FILE_SEARCH_STORE_NAME=fileSearchStores/<id>` to pin an existing store.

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

The container exits after one sync and shares its library with [web](http://127.0.0.1:8766). The [workflow](.github/workflows/daily.yml) runs at 19:17 UTC daily using the `GEMINI_API_KEY` secret. It supports manual previews and retains artifacts for 30 days.

The [initial sync](docs/initial.json) indexed 40 guides. A [chunking change](docs/reindex.json) reused 78 chunks and uploaded 82. [GitHub Actions run #2](https://github.com/LanTran0901/delta-atlas/actions/runs/49983430486) verified all 160 and skipped 40 unchanged guides. See the [job log](https://github.com/LanTran0901/delta-atlas/actions/runs/49983430486/job/154069749711#step:4:73), [saved report](docs/github-run.json) and [run history](https://github.com/LanTran0901/delta-atlas/actions/workflows/daily.yml).

For the [AI Studio check](images/ai-studio-youtube.jpg), Python [indexed a separate store](docs/studio-run.json) and queried it through the Gemini Interactions API. Six excerpts and their source URL were entered in the Playground function response field. The [web app](images/demo-youtube.png) retrieves sources automatically.

| [AI Studio](images/ai-studio-youtube.jpg) · [Pairing example](images/demo-pair-screen.png) | [Sync summary](images/actions-summary.jpg) · [Detailed log](images/actions-log.jpg) |
| --- | --- |
| ![AI Studio answers the YouTube question and cites the original guide](images/ai-studio-youtube.jpg) | ![GitHub Actions verified 160 chunks and skipped 40 guides](images/actions-summary.jpg) |
