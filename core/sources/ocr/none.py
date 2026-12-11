import threading

from .base import OCREngine


class NoOCREngine(OCREngine):
    def extract_text(
        self,
        image_path: str,
        status_callback=None,
        cancel_event: threading.Event | None = None,
    ) -> str:
        return ""
