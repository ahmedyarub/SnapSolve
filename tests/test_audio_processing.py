"""Audio enhancement must keep digital silence clean.

A virtual cable or an idle loopback device delivers chunks of exact zeros;
noisereduce divides by the signal level and turned them into NaN.
"""

import numpy as np
import pytest

from core.sources.audio_processing import AudioEnhancer


@pytest.fixture
def enhancer():
    return AudioEnhancer(sample_rate=16000)


def test_silence_stays_silent(enhancer):
    out = enhancer.enhance(np.zeros(1024, np.float32))
    assert np.all(np.isfinite(out))
    assert not np.any(out)


def test_sound_is_still_enhanced(enhancer):
    t = np.arange(1024)
    half = np.zeros(1024, np.float32)
    half[:512] = 0.3 * np.sin(t[:512] * 2 * np.pi * 440 / 16000)
    out = enhancer.enhance(half)
    assert np.all(np.isfinite(out))
    assert not np.array_equal(out, half)
