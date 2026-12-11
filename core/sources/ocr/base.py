import abc
import threading


class OCREngine(abc.ABC):
    @abc.abstractmethod
    def extract_text(
        self,
        image_path: str,
        status_callback=None,
        cancel_event: threading.Event | None = None,
    ) -> str:
        pass
