"""Each Piper answer gets its own wav: an earlier one may still be playing."""

import os

from core.sinks.audio import AudioSink


class _Voice:
    def synthesize_wav(self, text, wav):
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\0\0" * 160)


def test_answers_do_not_share_a_file(monkeypatch):
    sink = AudioSink.__new__(AudioSink)
    monkeypatch.setattr(sink, "voice", _Voice(), raising=False)
    first = sink._synthesize_audio_to_wav("one")
    # The first file stays open, as during its playback.
    with open(first, "rb"):
        second = sink._synthesize_audio_to_wav("two")
    try:
        assert first != second
        assert os.path.getsize(second) > 0
    finally:
        os.remove(first)
        os.remove(second)
