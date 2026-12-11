import logging
import os
import tempfile
import threading

from PIL import ImageGrab

from .base import ImageSource
from .ocr.base import OCREngine

CAPTURE_CANCELLED_MSG = "Capture cancelled."

logger = logging.getLogger(__name__)


class ScreenshotSource(ImageSource):
    # Try the apps' own text (core/sources/ui_text.py) before OCR. Set from the
    # read_screen_text setting by app.profiles.apply_profile_engines.
    read_ui_text = False

    def __init__(self, ocr_engine: OCREngine | None = None):
        self.ocr_engine = ocr_engine
        self.temp_files: list[str] = []

    def _capture(self, coords, cancel_event: threading.Event | None = None) -> str:
        if cancel_event and cancel_event.is_set():
            raise ValueError(CAPTURE_CANCELLED_MSG)

        if not coords or len(coords) != 4:
            raise ValueError(
                "Invalid coordinates. Please run coordinate selection again."
            )

        bbox = tuple(coords)
        try:
            img = ImageGrab.grab(bbox=bbox)
        except Exception as e:
            raise ValueError(f"Error capturing screen: {e!s}") from e

        if cancel_event and cancel_event.is_set():
            raise ValueError(CAPTURE_CANCELLED_MSG)

        fd, temp_file_path = tempfile.mkstemp(suffix=".png")
        os.close(fd)

        self.temp_files.append(temp_file_path)
        img.save(temp_file_path)

        return temp_file_path

    def get_text(
        self,
        coords=None,
        status_callback=None,
        cancel_event: threading.Event | None = None,
        *args,
        **kwargs,
    ) -> str:
        if cancel_event and cancel_event.is_set():
            raise ValueError(CAPTURE_CANCELLED_MSG)

        if self.read_ui_text and coords and len(coords) == 4:
            from .ui_text import read_region

            text = read_region(tuple(coords), cancel_event)
            if text:
                return text
            logger.info("Too little UI text in the region; using OCR")

        if not self.ocr_engine or self.ocr_engine.__class__.__name__ == "NoOCREngine":
            raise ValueError(
                "ScreenshotSource cannot provide text without an active OCR engine."
            )

        image_path = self._capture(coords, cancel_event)

        if cancel_event and cancel_event.is_set():
            raise ValueError(CAPTURE_CANCELLED_MSG)

        if (
            hasattr(self.ocr_engine, "extract_text")
            and "cancel_event" in self.ocr_engine.extract_text.__code__.co_varnames
        ):
            text = self.ocr_engine.extract_text(
                image_path, status_callback, cancel_event
            )
        else:
            text = self.ocr_engine.extract_text(image_path, status_callback)
        if not text:
            raise ValueError("OCR engine found no text.")
        return text

    def get_image(
        self, coords=None, cancel_event: threading.Event | None = None, *args, **kwargs
    ) -> str:
        return self._capture(coords, cancel_event)

    def cleanup_file(self, filepath):
        if filepath in self.temp_files:
            self.temp_files.remove(filepath)
        # Intentionally not deleting the file as requested

    def cleanup_all(self):
        for f in list(self.temp_files):
            self.cleanup_file(f)
