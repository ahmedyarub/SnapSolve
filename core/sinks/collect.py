"""A sink that only keeps the streamed answer (for background, popup-less calls)."""

from .base import Sink


class CollectSink(Sink):
    """Collects the chunks an engine streams; ``text`` is the answer so far."""

    def __init__(self, cancel_event=None):
        super().__init__(cancel_event)
        self.chunks: list[str] = []

    def process_chunk(self, chunk: str, is_main: bool = True, replace: bool = False):
        if replace:
            self.chunks.clear()
        self.chunks.append(chunk)

    @property
    def text(self) -> str:
        return "".join(self.chunks)
