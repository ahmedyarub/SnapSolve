"""scripts/check_models.py: the registry notes and one model check."""

import importlib.util
import os

from core.llm.base import LLMEngine

_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "scripts",
    "check_models.py",
)
_spec = importlib.util.spec_from_file_location("check_models", _PATH)
assert _spec is not None and _spec.loader is not None  # a .py path: a source loader
check_models = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_models)


def test_registry_notes_flag_retired_and_unlisted_models():
    models = {"google-genai": [{"id": "gone", "retires": "2020-01-01"}, {"id": "ok"}]}
    profiles = [
        {"id": "p1", "llm_engine": "google-genai", "model": "ok"},
        {"id": "p2", "llm_engine": "google-genai", "model": "typo"},
    ]
    notes = check_models.registry_notes(models, profiles)
    assert notes == [
        "google-genai/gone retired on 2020-01-01",
        "profile 'p2': Model 'typo' is not in llm_models.json under 'google-genai'",
    ]


class _Echo(LLMEngine):
    """Streams a fixed answer through the sink, like google-genai does."""

    answer = "OK"

    @property
    def supports_images(self):
        return False

    def warmup(self, status_callback=None):
        return True

    def process_text(
        self,
        prompt,
        status_callback=None,
        enable_chat_sessions=True,
        sink=None,
        is_main=True,
        cancel_event=None,
    ):
        assert sink is not None  # check_model streams into a CollectSink
        sink.process_chunk(self.answer)
        return self.answer

    def process_image(self, *args, **kwargs):
        raise NotImplementedError


def test_check_model_reports_ok_and_failures(monkeypatch):
    monkeypatch.setattr(check_models, "create_llm_engine", lambda *_args: _Echo("m"))
    assert check_models.check_model("e", "m", {}, 5).status == "OK"

    monkeypatch.setattr(_Echo, "answer", "  ")
    result = check_models.check_model("e", "m", {}, 5)
    assert (result.status, result.detail) == ("FAIL", "empty answer")
