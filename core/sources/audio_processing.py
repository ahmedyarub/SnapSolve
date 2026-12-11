import logging

import numpy as np

try:
    from scipy.signal import butter, lfilter

    HAS_SCIPY = True
except ImportError:
    butter = lfilter = None
    HAS_SCIPY = False

try:
    import noisereduce as nr

    HAS_NOISEREDUCE = True
except ImportError:
    nr = None
    HAS_NOISEREDUCE = False

try:
    import pyloudnorm as pyln

    HAS_PYLOUDNORM = True
except ImportError:
    pyln = None
    HAS_PYLOUDNORM = False

logger = logging.getLogger(__name__)


class AudioEnhancer:
    def __init__(self, sample_rate: int = 16000):
        self.sample_rate = sample_rate
        self.meter = None
        self._check_dependencies()

        if pyln is not None:
            self.meter = pyln.Meter(sample_rate)

    @staticmethod
    def _check_dependencies():
        missing = []
        if not HAS_SCIPY:
            missing.append("scipy")
        if not HAS_NOISEREDUCE:
            missing.append("noisereduce")
        if not HAS_PYLOUDNORM:
            missing.append("pyloudnorm")
        if missing:
            logger.warning(
                f"Audio enhancement dependencies missing: {', '.join(missing)}. Stages will be skipped."
            )

    @staticmethod
    def butter_highpass(cutoff, fs, order=5):
        nyq = 0.5 * fs
        normal_cutoff = cutoff / nyq
        assert butter is not None  # highpass_filter checks for scipy first
        b, a = butter(order, normal_cutoff, btype="high", analog=False)
        return b, a

    def highpass_filter(self, data, cutoff=80.0):
        if lfilter is None:
            return data
        b, a = self.butter_highpass(cutoff, self.sample_rate)
        return lfilter(b, a, data)

    def denoise(self, data):
        if nr is None:
            return data
        try:
            return nr.reduce_noise(
                y=data, sr=self.sample_rate, prop_decrease=0.8, n_jobs=1
            )
        except Exception as e:
            logger.error(f"Denoise error: {e}")
            return data

    def normalize_loudness(self, data, target_lufs=-23.0):
        if pyln is None or self.meter is None:
            return data
        try:
            loudness = self.meter.integrated_loudness(data)
            if not np.isinf(loudness):
                return pyln.normalize.loudness(data, loudness, target_lufs)
            return data
        except Exception:
            return data

    def enhance(self, audio_array: np.ndarray) -> np.ndarray:
        """
        Applies a 3-stage audio processing pipeline:
        1. High-pass filter at 80 Hz
        2. Neural noise suppression
        3. EBU R128 loudness normalization

        Input audio should be float32 between -1.0 and 1.0.
        """
        if not np.any(audio_array):
            # Empty, or digital silence (a virtual cable, an idle loopback):
            # nothing to enhance, and noisereduce would divide by zero (NaN).
            return audio_array

        y = self.highpass_filter(audio_array, cutoff=80.0)
        y = self.denoise(y)
        y = self.normalize_loudness(y, target_lufs=-23.0)

        return y.astype(np.float32)
