import json
import sys
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

import main
from optibot.articles import YOUTUBE
from optibot.chunking import fingerprint
from optibot.store import Remote, api_key


@pytest.fixture
def job(monkeypatch, tmp_path):
    rows = {
        i: dict(
            title="Article",
            html_url=f"https://support.optisigns.com/hc/en-us/articles/{i}",
            body="<p>How to pair</p>",
            created_at=str(i),
        )
        for i in [*range(30), YOUTUBE]
    }
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main, "catalog", lambda *_: rows)
    monkeypatch.setattr(main, "connect", lambda: nullcontext(None))
    monkeypatch.setattr(sys, "argv", ["main.py", "--limit", "30"])
    return tmp_path / "artifacts/last-run.json"


def test_local_mode_reports_changes_without_gemini(job):
    sys.argv.append("--scrape-only")
    assert main.main() == 0
    assert json.loads(job.read_text())["added"] == 30
    assert main.main() == 0
    report = json.loads(job.read_text())
    assert report["skipped"] == 30 and report["chunks_embedded"] == 0


def test_sync_writes_status_and_totals(job, monkeypatch):
    fake = working_store(monkeypatch)
    assert main.main() == 0
    report = json.loads(job.read_text())
    assert report["status"] == "ok" and report["files_embedded"] == 30
    assert fake.upload.call_count == 30
    assert report["verified_chunks"] == 30


def working_store(monkeypatch):
    fake = Mock()
    documents = []
    fake.inventory.side_effect = lambda: list(documents)
    fake.upload.side_effect = lambda a, i, md: documents.append(
        Remote(f"{a.id}-{i}", a.id, a.digest, i, "STATE_ACTIVE", fingerprint(md))
    )
    monkeypatch.setattr(main, "GeminiStore", lambda *a, **kw: fake)
    return fake


def test_preview_reads_without_updating_store_snapshot_or_last_run(job, monkeypatch):
    store = working_store(monkeypatch)
    constructor = Mock(return_value=store)
    monkeypatch.setattr(main, "GeminiStore", constructor)
    sys.argv.append("--dry-run")
    assert main.main() == 0
    assert constructor.call_args.kwargs["create"] is False
    assert not job.exists() and not (job.parent.parent / "data").exists()
    preview = json.loads(job.with_name("plan.json").read_text())
    assert preview["planned_uploads"] == 30 and preview["chunks_embedded"] == 0
    store.upload.assert_not_called()
    store.remove.assert_not_called()


def test_preview_without_existing_store_never_creates_it(job, monkeypatch):
    constructor = Mock(side_effect=main.StoreNotFound("missing"))
    monkeypatch.setattr(main, "GeminiStore", constructor)
    sys.argv.append("--dry-run")
    assert main.main() == 0
    assert constructor.call_args.kwargs["create"] is False
    preview = json.loads(job.with_name("plan.json").read_text())
    assert preview["would_create_store"] and preview["planned_uploads"] == 30


def test_incomplete_inventory_fails_before_publishing_local_snapshot(job, monkeypatch):
    store = working_store(monkeypatch)
    store.inventory.side_effect = lambda: []
    assert main.main() == 1
    assert "differs" in json.loads(job.read_text())["error"]
    assert not (job.parent.parent / "data").exists()


def test_missing_sources_are_reported_and_only_pruned_when_enabled(job, monkeypatch):
    store = working_store(monkeypatch)
    inventory = store.inventory.side_effect
    store.inventory.side_effect = lambda: (
        inventory() + [Remote(f"doc-{i}", i, "old", 1, "STATE_ACTIVE") for i in (101, 102)]
    )
    check = Mock(return_value=[101])
    monkeypatch.setattr(main, "confirmed_missing", check)
    assert main.main() == 0
    assert json.loads(job.read_text())["missing_ids"] == [101, 102]
    check.assert_not_called()
    store.remove.assert_not_called()
    sys.argv.append("--prune-missing")
    assert main.main() == 0
    store.remove.assert_called_once_with("doc-101")
    assert json.loads(job.read_text())["removed"] == 1


def test_failed_sync_returns_nonzero_and_writes_report(job, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setattr(main, "catalog", Mock(side_effect=TimeoutError("timeout not-a-real-key")))
    assert main.main() == 1
    assert json.loads(job.read_text())["status"] == "failed"
    out = capsys.readouterr()
    assert "not-a-real-key" not in job.read_text() + out.out + out.err


def test_key_selection(monkeypatch):
    for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "API_KEY"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValueError, match="API_KEY"):
        api_key()
    monkeypatch.setenv("API_KEY", "docker")
    assert api_key() == "docker"
    monkeypatch.setenv("GEMINI_API_KEY", "primary")
    assert api_key() == "primary"
