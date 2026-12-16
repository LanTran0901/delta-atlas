import json
import sys
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

import main
from optibot.articles import YOUTUBE
from optibot.store import api_key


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
    monkeypatch.setattr(main, "catalog", lambda _: rows)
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
    fake = Mock()
    fake.inventory.return_value = []
    monkeypatch.setattr(main, "GeminiStore", lambda _: fake)
    assert main.main() == 0
    report = json.loads(job.read_text())
    assert report["status"] == "ok" and report["files_embedded"] == 30
    assert fake.upload.call_count == 30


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
