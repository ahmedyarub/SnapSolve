"""Model comparison: replaying a session's prompts against several models."""

import os

import pytest

from core import model_compare
from core.llm.errors import LLMError
from core.sessions import store


@pytest.fixture(autouse=True)
def sessions_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path / "sessions"


class _Model:
    def __init__(self, name):
        self.name = name
        self.calls = []

    def generate(self, prompt, image_path=None, **_kwargs):
        self.calls.append((prompt, image_path))
        if "fail" in prompt and self.name == "b":
            raise LLMError("quota exceeded")
        return f" {self.name}: {prompt} "


def _session(sid="s"):
    store.update_session(
        sid,
        lambda d: d.update(
            history=[
                {"prompt": "What is 2+2?", "response": "4"},
                {"prompt": "", "response": "skipped"},
                {
                    "prompt": "Read this <b>",
                    "response": "ok",
                    "image": "images\\interaction_2.png",
                },
                {
                    "prompt": "OCR'd prompt, please fail",
                    "response": "x",
                    "image": ["images\\interaction_3.png"],
                    "extracted_text": "text from OCR",
                },
            ]
        ),
    )
    images = os.path.join(store.session_dir_path(sid), "images")
    os.makedirs(images, exist_ok=True)
    for n in (2, 3):
        with open(os.path.join(images, f"interaction_{n}.png"), "wb") as f:
            f.write(b"png")


def test_parse_slot():
    assert model_compare.parse_slot("litellm:groq/openai/gpt-oss-20b") == (
        "litellm",
        "groq/openai/gpt-oss-20b",
    )
    assert model_compare.parse_slot("ollama:qwen3:8b") == ("ollama", "qwen3:8b")
    with pytest.raises(ValueError):
        model_compare.parse_slot("no-engine")


def test_replay_sends_each_prompt_to_each_model(monkeypatch):
    import app.engine_init

    models = {}

    def create(engine_type, model, _config, _manager):
        models[model] = _Model(model)
        return models[model]

    monkeypatch.setattr(app.engine_init, "create_llm_engine", create)
    _session()
    progress = []
    rows = model_compare.replay(
        "s", ["e:a", "e:b"], {}, on_progress=lambda d, t: progress.append((d, t))
    )

    assert [r.index for r in rows] == [0, 2, 3]
    assert progress == [(1, 3), (2, 3), (3, 3)]
    # The screenshot goes along only where no OCR text was used.
    images = [image for _prompt, image in models["a"].calls]
    assert images[0] is None
    assert images[1].endswith("interaction_2.png")
    assert images[2] is None
    assert rows[0].answers["e:a"].text == "a: What is 2+2?"
    assert rows[2].answers["e:b"].error == "quota exceeded"

    summary = model_compare.summary(rows, ["e:a", "e:b"])
    assert summary["e:a"]["answered"] == 3
    assert (summary["e:b"]["answered"], summary["e:b"]["failed"]) == (2, 1)

    page = model_compare.render_html("s", ["e:a", "e:b"], rows)
    assert "Read this &lt;b&gt;" in page
    path = model_compare.write_report("s", ["e:a", "e:b"], rows)
    assert os.path.isfile(path) and path.endswith(".html")
