import logging
import os
import re
import tempfile
import threading
import wave  # Import wave module

import pyaudio  # Import pyaudio for cross-platform audio playback

from .base import Sink

logger = logging.getLogger(__name__)

# Constant for file extension
PIPER_CONFIG_EXTENSION = ".json"


def clean_text(text: str) -> str:
    """
    Removes common Markdown symbols from a string and returns the cleaned plain text.
    """
    if not text:
        return ""

    # 1. Remove horizontal rules (---, ***, ___)
    text = re.sub(r"^[-*_]{3,}\s*$", "", text, flags=re.MULTILINE)

    # 2. Extract text from Links and Images: ![alt](url) -> alt, [text](url) -> text
    text = re.sub(r"!\[([^]]*)]\([^)]+\)", r"\1", text)
    text = re.sub(r"\[([^]]*)]\([^)]+\)", r"\1", text)

    # 3. Remove inline code backticks: `code` -> code
    text = re.sub(r"`(.*?)`", r"\1", text)

    # 4. Remove block code formatting (keeps the text inside)
    # The newline after the fence is matched exactly so it cannot overlap the
    # lazy body (overlap makes the match backtrack super-linearly).
    text = re.sub(r"```\w*\r?\n(.*?)```", r"\1", text, flags=re.DOTALL)

    # 5. Remove emphasis: bold, italic, strikethrough
    text = re.sub(r"(\*\*|__)(.*?)\1", r"\2", text)
    text = re.sub(r"([*_])(.*?)\1", r"\2", text)
    text = re.sub(r"~~(.*?)~~", r"\1", text)

    # 6. Remove headers: # Header -> Header
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)

    # 7. Remove blockquotes: > Quote -> Quote
    text = re.sub(r"^\s*>\s?", "", text, flags=re.MULTILINE)

    # 8. Remove list markers (unordered and ordered) at the start of a line
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.MULTILINE)

    # 9. Clean up excess whitespace/newlines left behind
    text = re.sub(r"\n{3,}", "\n\n", text)

    return text.strip()


class AudioSink(Sink):
    """
    A Sink that plays audio using the piper-tts Python package.
    """

    def __init__(self, config, cancel_event: threading.Event | None = None):
        super().__init__(cancel_event)
        self.config = config
        self.enabled = "audio" in self.config.get("output_mode", ["popup"])
        self.accumulated_text = ""
        self.piper_model = self.config.get("piper_model", "en_US-lessac-medium.onnx")
        self.tts_output_device_name = self.config.get("tts_output_device_name", None)

        self.voice = None
        # Warmup is now handled asynchronously from main.py, so no direct call here.

    def _check_piper_model_exists(self):
        """Check if Piper model and config exist."""
        if not os.path.exists(self.piper_model):
            logger.warning(
                f"Piper model not found at {self.piper_model}. Audio TTS will be skipped."
            )
            return False

        piper_config_path = self.piper_model + PIPER_CONFIG_EXTENSION
        if not os.path.exists(piper_config_path):
            logger.warning(
                f"Piper config file not found at {piper_config_path}. Audio TTS will be skipped."
            )
            return False

        return True

    def _load_piper_voice(self):
        """Load Piper voice model."""
        if not self.voice:
            logger.info("Loading Piper voice model for speaking...")
            piper_config_path = self.piper_model + PIPER_CONFIG_EXTENSION
            from piper import PiperVoice

            self.voice = PiperVoice.load(
                self.piper_model, config_path=piper_config_path
            )
            logger.info("Piper voice model loaded.")

    def _synthesize_audio_to_wav(self, text: str) -> str:
        """Synthesize audio to WAV file."""
        # A file of its own: an earlier answer may still be playing from its
        # file. In the temp folder: the working directory may be the repository.
        fd, wav_file = tempfile.mkstemp(prefix="snapsolve_tts_", suffix=".wav")
        os.close(fd)

        assert self.voice is not None  # _speak loads it first
        with wave.open(wav_file, "wb") as wav:
            self.voice.synthesize_wav(text, wav)

        logger.info(f"Audio synthesized to {wav_file}.")
        return wav_file

    def _find_audio_device_index(self, p):
        """Find audio device index by name."""
        target_device_index = None
        if self.tts_output_device_name:
            for i in range(p.get_device_count()):
                info = p.get_device_info_by_index(i)
                host_api_name = p.get_host_api_info_by_index(int(info["hostApi"]))[
                    "name"
                ]

                if (
                    info["name"] == self.tts_output_device_name
                    and host_api_name == "MME"
                ):
                    target_device_index = int(info["index"])
                    logger.info(
                        f"Found configured audio device: {self.tts_output_device_name} (MME) at index {target_device_index}"
                    )
                    break
            if target_device_index is None:
                logger.warning(
                    f"Configured audio device '{self.tts_output_device_name}' (MME) not found. Attempting playback with default device."
                )

        return target_device_index

    def _play_audio_file(self, wav_file: str):
        """Play audio file using PyAudio."""
        if not os.path.exists(wav_file):
            logger.warning(f"Audio file {wav_file} not found.")
            return

        # wf and the PyAudio instance are released even if both output
        # devices fail to open.
        with wave.open(wav_file, "rb") as wf:
            p = pyaudio.PyAudio()
            try:
                target_device_index = self._find_audio_device_index(p)

                try:
                    stream = p.open(
                        format=p.get_format_from_width(wf.getsampwidth()),
                        channels=wf.getnchannels(),
                        rate=wf.getframerate(),
                        output=True,
                        output_device_index=target_device_index,
                    )
                    device_name = (
                        self.tts_output_device_name
                        if target_device_index is not None
                        else "Default Device"
                    )
                    logger.info(f"Playing audio on {device_name}")

                except Exception as e:
                    device_name = (
                        self.tts_output_device_name
                        if target_device_index is not None
                        else "Default Device"
                    )
                    logger.error(
                        f"Failed to open audio stream on configured device {device_name}: {e}. Falling back to default output device.",
                        exc_info=True,
                    )
                    target_device_index = None
                    stream = p.open(
                        format=p.get_format_from_width(wf.getsampwidth()),
                        channels=wf.getnchannels(),
                        rate=wf.getframerate(),
                        output=True,
                        output_device_index=target_device_index,
                    )
                    logger.info("Playing audio on default output device.")

                data = wf.readframes(1024)
                while data:
                    stream.write(data)
                    data = wf.readframes(1024)

                stream.stop_stream()
                stream.close()
            finally:
                p.terminate()

        logger.info(f"Playback of {wav_file} completed.")

    def _speak(self, text: str):
        if not text.strip():
            logger.debug("AudioSink._speak called with empty text, skipping.")
            return

        text = clean_text(text)

        try:
            if not self._check_piper_model_exists():
                return

            self._load_piper_voice()

            logger.info("Synthesizing %d characters with Piper", len(text))

            wav_file = self._synthesize_audio_to_wav(text)
            try:
                self._play_audio_file(wav_file)
            finally:
                os.remove(wav_file)

        except ImportError:
            logger.error(
                "piper-tts package not installed. Please install it using 'pip install piper-tts'"
            )
        except Exception as e:
            logger.error(f"Failed to execute Piper TTS: {e}", exc_info=True)

    def warmup(self):
        """Pre-loads the Piper voice model into memory."""
        try:
            from piper import PiperVoice

            if not os.path.exists(self.piper_model):
                logger.warning(
                    f"Piper model not found at {self.piper_model}. TTS warmup skipped."
                )
                return

            piper_config_path = self.piper_model + PIPER_CONFIG_EXTENSION
            if not os.path.exists(piper_config_path):
                logger.warning(
                    f"Piper config file not found at {piper_config_path}. TTS warmup skipped."
                )
                return

            if not self.voice:
                logger.info("Warming up Piper TTS model...")
                self.voice = PiperVoice.load(
                    self.piper_model, config_path=piper_config_path
                )
                logger.info("Piper TTS warmup complete.")
                # Provide audible feedback that TTS is ready, asynchronously
                threading.Thread(
                    target=self._speak, args=("TTS ready",), daemon=True
                ).start()
        except ImportError:
            logger.error("piper-tts package not installed. Cannot warmup TTS.")
        except Exception as e:
            logger.error(f"Error warming up Piper TTS: {e}", exc_info=True)

    def process_chunk(self, chunk: str, is_main: bool = True, replace: bool = False):
        if not self.enabled:
            logger.debug(f"AudioSink disabled, ignoring chunk: '{chunk[:50]}...'")
            return

        if self.cancel_event.is_set():
            logger.debug("AudioSink cancelled, ignoring chunk.")
            return

        logger.debug(
            f"AudioSink received chunk (main={is_main}, replace={replace}): '{chunk[:50]}...'"
        )

        # If replace is True and the chunk is empty, it's likely a UI clear signal.
        # AudioSink should ignore this as it accumulates for a single final speech.
        if replace and not chunk.strip():
            logger.debug(
                "AudioSink ignoring empty chunk with replace=True (likely UI clear signal)."
            )
            return

        if replace:  # If replace is true and chunk is NOT empty, then replace.
            self.accumulated_text = chunk
        else:
            self.accumulated_text += chunk

    def finish(self):
        """Called when the LLM stream is complete."""
        if not self.enabled or self.cancel_event.is_set():
            logger.debug("AudioSink finish called but disabled or cancelled.")
            return

        if self.accumulated_text:
            logger.debug(
                f"AudioSink finish called. Accumulated text: '{self.accumulated_text[:50]}...'"
            )
            # Run speaking in a background thread so it doesn't block
            threading.Thread(
                target=self._speak, args=(self.accumulated_text,), daemon=True
            ).start()
            self.accumulated_text = ""
        else:
            logger.debug("AudioSink finish called but no accumulated text to speak.")
