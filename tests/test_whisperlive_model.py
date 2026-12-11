"""WhisperLive's server refuses plain model sizes: they become local folders."""

import sys
import types

from core.sources.whisperlive_manager import model_for_server


def test_size_becomes_the_model_folder(monkeypatch, tmp_path):
    # CI leaves faster-whisper out (scripts/ci_requirements.py): a stand-in.
    utils = types.ModuleType("faster_whisper.utils")
    monkeypatch.setattr(
        utils, "download_model", lambda size: str(tmp_path / size), raising=False
    )
    monkeypatch.setitem(
        sys.modules, "faster_whisper", types.ModuleType("faster_whisper")
    )
    monkeypatch.setitem(sys.modules, "faster_whisper.utils", utils)
    assert model_for_server("large-v3") == str(tmp_path / "large-v3")


def test_paths_and_hub_ids_pass_through(tmp_path):
    assert model_for_server(str(tmp_path)) == str(tmp_path)
    assert model_for_server("Systran/faster-whisper-small") == (
        "Systran/faster-whisper-small"
    )
