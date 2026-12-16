from dataclasses import replace
from unittest.mock import Mock, call

import pytest
from google.genai import types

from main import sync_all
from optibot.articles import Article
from optibot.store import OWNER, GeminiStore, Remote, chunks, open_store
from optibot.sync import Changes, group_by_article, sync_article

ARTICLE = Article(7, "Demo", "https://support.optisigns.com/hc/en-us/articles/7", "word " * 620)
ACTIVE = "STATE_ACTIVE"


@pytest.fixture(autouse=True)
def isolate_store(monkeypatch):
    monkeypatch.setattr("optibot.store.RESOURCE", "")


def test_chunks_bound_size_preserve_order_repeat_source():
    parts = chunks(ARTICLE)
    assert len(parts) == 2
    assert all(len(p.split()) <= 440 and p.startswith(ARTICLE.header) for p in parts)
    assert [
        w for p in parts for w in p.removeprefix(ARTICLE.header).split()
    ] == ARTICLE.body.split()
    paragraphs = replace(ARTICLE, body="one " * 370 + "\n\n" + "two " * 100)
    assert chunks(paragraphs)[1].startswith(ARTICLE.header + "two")


def test_new_then_unchanged_on_fresh_machine():
    store = Mock()
    totals = Changes()
    sync_all([ARTICLE], store, {}, totals, 2)
    assert totals == Changes(added=1, files_embedded=1, chunks_embedded=2, chunks_total=2)
    existing = [Remote(f"doc-{i}", 7, ARTICLE.digest, i, ACTIVE) for i in (1, 2)]
    fresh = Mock()
    second = Changes()
    sync_all([ARTICLE], fresh, group_by_article(existing), second, 2)
    assert second == Changes(skipped=1, chunks_total=2)
    assert not fresh.mock_calls


def test_replace_after_complete_upload_only():
    store, totals = Mock(), Changes()
    old = Remote("old", 7, "previous", 1, ACTIVE)
    assert sync_article(store, ARTICLE, [old], totals) == "updated"
    assert totals.updated == 1 and totals.chunks_removed == 1
    assert store.mock_calls == [
        call.upload(ARTICLE, 1, chunks(ARTICLE)[0]),
        call.upload(ARTICLE, 2, chunks(ARTICLE)[1]),
        call.remove("old"),
    ]


def test_partial_failure_keeps_old_version_and_resumes():
    old = Remote("old", 7, "previous", 1, ACTIVE)
    store = Mock()
    store.upload.side_effect = [None, TimeoutError("timeout")]
    totals = Changes()
    with pytest.raises(TimeoutError):
        sync_all([ARTICLE], store, {7: [old]}, totals, 1)
    store.remove.assert_not_called()
    assert totals.chunks_embedded == 1 and totals.updated == 0
    new = Mock()
    partial = Remote("new-1", 7, ARTICLE.digest, 1, ACTIVE)
    assert sync_article(new, ARTICLE, [old, partial], Changes()) == "updated"
    new.upload.assert_called_once_with(ARTICLE, 2, chunks(ARTICLE)[1])
    new.remove.assert_called_once_with("old")


def test_pending_is_never_treated_as_success():
    store = Mock()
    with pytest.raises(RuntimeError, match="Unfinished"):
        sync_article(
            store, ARTICLE, [Remote("doc", 7, ARTICLE.digest, 1, "STATE_PENDING")], Changes()
        )
    assert not store.mock_calls


def test_store_ignores_unmanaged_documents(monkeypatch):
    client = Mock()
    monkeypatch.setattr("optibot.store.STORE", "test")
    fs = client.file_search_stores
    fs.list.return_value = [types.FileSearchStore(name="db", display_name="test")]
    fields = {"owner": OWNER, "digest": "abc", "part": "1", "article_id": "7"}
    fs.documents.list.return_value = [
        types.Document(name="other"),
        types.Document(
            name="mine",
            state=ACTIVE,
            custom_metadata=[
                types.CustomMetadata(key=k, string_value=v) for k, v in fields.items()
            ],
        ),
    ]
    store = GeminiStore(client)
    assert store.inventory() == [Remote("mine", 7, "abc", 1, ACTIVE)]
    fs.list.return_value *= 2
    with pytest.raises(RuntimeError, match="Ambiguous"):
        open_store(client)


def test_explicit_store_is_verified_without_display_name_discovery(monkeypatch):
    client = Mock()
    resource = "fileSearchStores/selected-1"
    monkeypatch.setattr("optibot.store.RESOURCE", resource)
    assert open_store(client, create=True) == resource
    client.file_search_stores.get.assert_called_once_with(name=resource)
    client.file_search_stores.list.assert_not_called()
    client.file_search_stores.get.side_effect = PermissionError()
    with pytest.raises(PermissionError):
        open_store(client, create=True)
    monkeypatch.setattr("optibot.store.RESOURCE", "display name")
    with pytest.raises(ValueError, match="fileSearchStores"):
        open_store(client, create=True)
    client.file_search_stores.create.assert_not_called()


def test_sdk_upload_polls_and_checks_active_state(monkeypatch):
    monkeypatch.setattr("optibot.store.time.sleep", lambda _: None)
    client = Mock()
    fs = client.file_search_stores
    fs.list.return_value = []
    fs.create.return_value.name = "db"
    fs.upload_to_file_search_store.return_value = types.UploadToFileSearchStoreOperation(done=False)
    client.operations.get.return_value = types.UploadToFileSearchStoreOperation(
        done=True, response=types.UploadToFileSearchStoreResponse(document_name="doc")
    )
    fs.documents.get.side_effect = [
        types.Document(state="STATE_PENDING"),
        types.Document(state=ACTIVE),
    ]
    store = GeminiStore(client)
    store.upload(ARTICLE, 1, "# Content")
    config = fs.upload_to_file_search_store.call_args.kwargs["config"]
    assert config.mime_type == "text/markdown"
    assert config.chunking_config.white_space_config.max_tokens_per_chunk == 500
    assert fs.documents.get.call_count == 2
    store.remove("doc")
    fs.documents.delete.assert_called_once_with(name="doc", config={"force": True})


def test_sdk_operation_failure_fails_the_job():
    client = Mock()
    client.file_search_stores.list.return_value = []
    client.file_search_stores.upload_to_file_search_store.return_value = Mock(
        done=True, error={"code": 400}
    )
    with pytest.raises(RuntimeError, match="indexing failed"):
        GeminiStore(client).upload(ARTICLE, 1, "# Content")
