import abc
import threading


class Sink(abc.ABC):
    def __init__(self, cancel_event: threading.Event | None = None):
        self.cancel_event = cancel_event or threading.Event()

    @abc.abstractmethod
    def process_chunk(self, chunk: str, is_main: bool = True, replace: bool = False):
        pass

    def finish(self):  # noqa: B027  (optional hook, empty by default)
        """Called once the answer is complete; sinks that buffer flush here."""
