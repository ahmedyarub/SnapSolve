"""Session storage: concurrent writers must not lose each other's changes."""

import threading
import time
from typing import Any

import numpy as np
import pytest

from core.sessions import index, store


@pytest.fixture(autouse=True)
def sessions_dir(tmp_path, monkeypatch):
    # SESSIONS_DIR is relative ("sessions"); run each test in an empty folder.
    monkeypatch.chdir(tmp_path)
    return tmp_path / "sessions"


def _read(session_id: str) -> dict[str, Any]:
    """The stored session, which the test has just written."""
    data = store.read_session(session_id)
    assert data is not None
    return data


def _hammer(target, threads=8, per_thread=25):
    errors = []

    def run(t):
        try:
            for i in range(per_thread):
                target(t, i)
        except Exception as e:  # surfaced by the assert below
            errors.append(e)

    workers = [threading.Thread(target=run, args=(t,)) for t in range(threads)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    assert not errors


def test_concurrent_updates_keep_every_change():
    sid = "s1"

    def write(t, i):
        if t % 2:
            store.update_session(
                sid, lambda d: d.setdefault("history", []).append({"t": t, "i": i})
            )
        else:
            store.update_session(
                sid, lambda d: d.setdefault("corrections", []).append({"t": t, "i": i})
            )

    _hammer(write)
    data = _read(sid)
    assert len(data["history"]) == 4 * 25
    assert len(data["corrections"]) == 4 * 25


def test_read_session_returns_private_copy():
    store.update_session("s2", lambda d: d.__setitem__("tags", ["a"]))
    first = _read("s2")
    first["tags"].append("mutated")
    assert _read("s2")["tags"] == ["a"]


def test_rename_and_tags_only_touch_existing_sessions():
    store.rename_session("missing", "x")
    assert store.read_session("missing") is None
    store.update_session("s3", lambda d: None)
    store.rename_session("s3", "Name")
    store.set_session_tags("s3", ["t1", "t2"])
    data = _read("s3")
    assert (data["name"], data["tags"]) == ("Name", ["t1", "t2"])


def test_list_skips_empty_sessions_and_delete_empty(sessions_dir):
    store.update_session("empty", lambda d: None)
    store.update_session(
        "full",
        lambda d: d.update(history=[{"prompt": "p"}], updated_at=5),
    )
    assert [s["id"] for s in store.list_sessions()] == ["full"]
    assert store.count_empty_sessions() == 1
    assert store.delete_empty_sessions() == 1
    assert not (sessions_dir / "empty").exists()


def test_legacy_flat_file_is_migrated(sessions_dir):
    sessions_dir.mkdir()
    (sessions_dir / "old.json").write_text(
        '{"id": "old", "history": [{"prompt": "p"}]}'
    )
    data = _read("old")
    assert data["history"] == [{"prompt": "p"}]
    assert (sessions_dir / "old" / "session.json").exists()
    assert not (sessions_dir / "old.json").exists()


def test_latest_session_id(sessions_dir):
    assert store.latest_session_id() is None
    store.update_session("a", lambda d: None)
    assert store.latest_session_id() == "a"


class _FakeEngine:
    model_id = "fake/test"

    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def embed_texts(self, texts):
        from core.llm.embeddings import EmbeddingError

        self.calls.append(list(texts))
        if self.fail:
            raise EmbeddingError("offline")
        return np.ones((len(texts), 3), dtype=np.float32)


def _session_with_prompt(sid="s"):
    store.update_session(
        sid, lambda d: d.update(history=[{"prompt": "hello", "response": "world"}])
    )


def test_index_reuses_embeddings_and_redoes_zero_vectors(monkeypatch):
    import core.llm.embeddings as emb

    engine = _FakeEngine()
    monkeypatch.setattr(emb, "get_embedding_engine", lambda cfg: engine)
    _session_with_prompt()
    store.atomic_json_write(
        store.session_embeddings_path("s"),
        [
            {
                "type": "prompt",
                "index": 0,
                "text": "hello",
                "embedding": [0, 0, 0],
                "model": "fake/test",
            },
            {
                "type": "response",
                "index": 0,
                "text": "world",
                "embedding": [1, 2, 3],
                "model": "fake/test",
            },
        ],
    )
    index.index_session_sync({}, "s")
    # The stored zero vector (an old failure) is recomputed; the real one is kept.
    assert engine.calls == [["hello"]]
    chunks = {c["text"]: c["embedding"] for c in index.get_all_embeddings()}
    assert chunks == {"hello": [1.0, 1.0, 1.0], "world": [1, 2, 3]}


def test_index_redoes_vectors_of_another_model(monkeypatch):
    import core.llm.embeddings as emb

    engine = _FakeEngine()
    monkeypatch.setattr(emb, "get_embedding_engine", lambda cfg: engine)
    _session_with_prompt()
    store.atomic_json_write(
        store.session_embeddings_path("s"),
        [
            {
                "type": "prompt",
                "index": 0,
                "text": "hello",
                "embedding": [1, 2, 3],
                "model": "gemini/text-embedding-004",
            },
        ],
    )
    index.index_session_sync({}, "s")
    # Mixing models would make search compare vectors of different spaces.
    assert sorted(engine.calls[0]) == ["hello", "world"]
    assert {index.chunk_model(c) for c in index.get_all_embeddings()} == {"fake/test"}


def test_chunk_model_recognises_untagged_indexes():
    assert index.chunk_model({"embedding": [0.1] * 384}) == "local/all-MiniLM-L6-v2"
    assert index.chunk_model({"embedding": [0.1] * 768}) == "gemini/text-embedding-004"
    assert index.chunk_model({"embedding": [0.1] * 3, "model": "m"}) == "m"


def test_index_failure_keeps_previous_index(monkeypatch):
    import core.llm.embeddings as emb

    monkeypatch.setattr(emb, "get_embedding_engine", lambda cfg: _FakeEngine(fail=True))
    _session_with_prompt()
    index.index_session_sync({}, "s")
    assert index.get_all_embeddings() == []


def test_get_all_embeddings_tags_session_and_rereads_on_change():
    store.update_session("s", lambda d: None)
    path = store.session_embeddings_path("s")
    store.atomic_json_write(path, [{"type": "tag", "index": 0, "text": "a"}])
    assert [c["session_id"] for c in index.get_all_embeddings()] == ["s"]
    store.atomic_json_write(
        path,
        [
            {"type": "tag", "index": 0, "text": "a"},
            {"type": "tag", "index": 1, "text": "b"},
        ],
    )
    assert len(index.get_all_embeddings()) == 2


def test_schedule_index_merges_requests(monkeypatch):
    started = threading.Event()
    release = threading.Event()
    passes = []

    def slow_index(config, session_id):
        passes.append(session_id)
        started.set()
        release.wait(5)

    monkeypatch.setattr(index, "index_session_sync", slow_index)
    index.schedule_index({}, "s")
    assert started.wait(5)
    for _ in range(10):  # arrive while the first pass runs
        index.schedule_index({}, "s")
    release.set()
    for _ in range(100):
        with index._state_guard:
            if "s" not in index._running:
                break
        threading.Event().wait(0.05)
    assert passes == ["s", "s"]  # the first pass plus one merged re-run


def test_session_manager_writers_do_not_clobber_each_other(monkeypatch, tmp_path):
    from core.session_manager import SessionManager

    monkeypatch.setattr(index, "schedule_index", lambda config, sid: None)
    image = tmp_path / "shot.png"
    image.write_bytes(b"png")
    manager = SessionManager({"save_transcriptions": False})

    def write(t, i):
        if t % 2:
            manager.append_interaction(f"question {t}-{i}\nmore", str(image), "a", None)
        else:
            manager.append_corrections([{"t": t, "i": i}])

    _hammer(write, threads=6, per_thread=10)
    assert manager.current_session_id is not None
    data = _read(manager.current_session_id)
    assert len(data["history"]) == 30
    assert len(data["corrections"]) == 30
    assert data["title"].startswith("question ")
    # Every interaction kept its own copy of the image.
    assert len({h["image"] for h in data["history"]}) == 30
    assert manager.get_history() == data["history"]


def test_semantic_search_skips_chunks_of_another_model(monkeypatch):
    from fastapi.testclient import TestClient

    import core.api_server as api_server
    import core.llm.embeddings as emb

    class _QueryEngine:
        model_id = "fake/test"

        def embed_texts(self, texts):
            return np.ones((len(texts), 3), dtype=np.float32)

    monkeypatch.setattr(emb, "get_embedding_engine", lambda cfg: _QueryEngine())
    monkeypatch.setattr(api_server, "_api_key", "k")
    monkeypatch.setattr(api_server, "_app_config", {"api_server_key": "k"})
    _session_with_prompt()
    store.atomic_json_write(
        store.session_embeddings_path("s"),
        [
            {
                "type": "prompt",
                "index": 0,
                "text": "hello",
                "embedding": [1, 1, 1],
                "model": "fake/test",
            },
            # Another model's vector, of another size: must not break the search.
            {"type": "response", "index": 0, "text": "world", "embedding": [1] * 384},
        ],
    )
    response = TestClient(api_server.app).get(
        "/search", params={"q": "hi", "semantic": True}, headers={"Authorization": "k"}
    )
    assert response.status_code == 200
    assert [r["text"] for r in response.json()["data"]] == ["hello"]


def test_auto_reindex_covers_unindexed_and_other_model_sessions(monkeypatch):
    import core.llm.embeddings as emb

    engine = _FakeEngine()
    monkeypatch.setattr(emb, "get_embedding_engine", lambda cfg: engine)
    _session_with_prompt("never")
    _session_with_prompt("current")
    _session_with_prompt("other")
    store.update_session("empty", lambda d: None)
    index.index_session_sync({}, "current")
    store.atomic_json_write(
        store.session_embeddings_path("other"),
        [{"type": "prompt", "index": 0, "text": "hello", "embedding": [0.5] * 384}],
    )

    assert sorted(index.sessions_needing_index("fake/test")) == ["never", "other"]

    assert index.start_auto_reindex({})
    deadline = time.monotonic() + 10
    while index.reindex_progress() is not None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert index.reindex_progress() is None
    assert index.sessions_needing_index("fake/test") == []
    models = {index.chunk_model(c) for c in index.get_all_embeddings()}
    assert models == {"fake/test"}
