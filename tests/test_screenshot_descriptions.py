"""Screenshot descriptions: written to the sidecar, then indexed for search."""

import json
import os
import time

import numpy as np
import pytest
from PIL import Image

from core import screenshot_descriptions as sd
from core.sessions import index, store


@pytest.fixture(autouse=True)
def sessions_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path / "sessions"


class _Vision:
    model = "fake-vision"

    def __init__(self):
        self.images = []

    def generate(self, prompt, image_path=None, **_kwargs):
        assert image_path is not None  # descriptions always send the screenshot
        with Image.open(image_path) as img:
            self.images.append(img.size)
        return "  Terminal showing a KeyError traceback in main.py  "


class _Embed:
    model_id = "fake/test"

    def embed_texts(self, texts):
        return np.ones((len(texts), 3), dtype=np.float32)


def _screenshot(session_id, stamp, size=(3000, 2000), sidecar=None):
    store.update_session(session_id, lambda d: None)
    folder = store.session_screenshots_dir(session_id)
    store.ensure_session_dirs(session_id)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{stamp}.png")
    Image.new("RGB", size, "white").save(path)
    if sidecar is not None:
        with open(os.path.join(folder, f"{stamp}.json"), "w", encoding="utf-8") as f:
            json.dump(sidecar, f)
    return path


def test_describe_shrinks_the_image_and_keeps_window_metadata():
    path = _screenshot("s", "2026-12-11_10-00-00", sidecar={"app_name": "Terminal"})
    engine = _Vision()
    sd.save_description(path, sd.describe(engine, path), engine.model)

    assert max(engine.images[0]) == sd.MAX_EDGE
    sidecar = sd.read_sidecar(path)
    assert sidecar["app_name"] == "Terminal"
    assert sidecar["description"].startswith("Terminal showing a KeyError")
    assert sidecar["description_model"] == "fake-vision"
    assert sd.undescribed_screenshots("s") == []


def test_described_screenshots_are_indexed_and_searchable(monkeypatch):
    import core.llm.embeddings as emb

    monkeypatch.setattr(emb, "get_embedding_engine", lambda cfg: _Embed())
    first = _screenshot("s", "2026-12-11_10-00-00")
    _screenshot("s", "2026-12-11_10-00-15")
    assert len(sd.undescribed_screenshots("s")) == 2

    sd.save_description(first, "KeyError traceback", "m")
    index.index_session_sync({}, "s")
    shots = [c for c in index.get_all_embeddings() if c["type"] == "screenshot"]
    assert [(c["text"], c["file"], c["index"]) for c in shots] == [
        ("KeyError traceback", "2026-12-11_10-00-00.png", 0)
    ]
    assert "screenshot" in index.SEARCHABLE_TYPES


def test_describer_works_through_the_queue_and_reports_sessions(monkeypatch):
    import app.engine_init

    monkeypatch.setattr(app.engine_init, "create_llm_engine", lambda *_a: _Vision())
    done = []
    describer = sd.ScreenshotDescriber({}, done.append)
    shots = [_screenshot("s", f"2026-12-11_10-00-0{i}") for i in range(3)]
    describer.enqueue("s", shots)

    deadline = time.monotonic() + 10
    while not done and time.monotonic() < deadline:
        time.sleep(0.05)
    assert done == ["s"]
    assert describer.progress is None
    assert sd.undescribed_screenshots("s") == []
