"""Searchable descriptions of periodic screenshots, written by a vision model.

Each screenshot ``sessions/<id>/screenshots/<stamp>.png`` gets a short text
description in its JSON sidecar (``<stamp>.json``, key ``description``). The
session index embeds those descriptions, so "the error dialog in the terminal"
finds the moment it was on screen.

Descriptions come from Claude by default (``claude-code`` engine, Claude Haiku):
the Claude subscription pays for them, not an API key. Set
``screenshot_description_engine`` / ``screenshot_description_model`` to use
another engine. New screenshots are described when ``describe_screenshots`` is
on; older ones only on request (Settings), since each is one model call.
"""

import json
import logging
import os
import queue
import tempfile
import threading
from collections.abc import Callable

from core.sessions.store import session_screenshots_dir

logger = logging.getLogger(__name__)

DEFAULT_ENGINE = "claude-code"
DEFAULT_MODEL = "claude-haiku-5-5"
# Claude's recommended longest edge; larger images are scaled down by the API anyway.
MAX_EDGE = 1568

PROMPT = (
    "This is a screenshot of a desktop. Describe it so it can be found later by "
    "search: the application and what the user is doing, then the most important "
    "visible text (titles, headings, errors, names, code identifiers). Plain text, "
    "no preamble, at most 120 words."
)


def _sidecar_path(png_path: str) -> str:
    return os.path.splitext(png_path)[0] + ".json"


def read_sidecar(png_path: str) -> dict:
    try:
        with open(_sidecar_path(png_path), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def undescribed_screenshots(session_id: str) -> list[str]:
    """The session's screenshots (oldest first) that have no description yet."""
    folder = session_screenshots_dir(session_id)
    if not os.path.isdir(folder):
        return []
    return [
        os.path.join(folder, name)
        for name in sorted(os.listdir(folder))
        if name.endswith(".png")
        and not read_sidecar(os.path.join(folder, name)).get("description")
    ]


def _shrunk_copy(png_path: str) -> str:
    """A JPEG copy no larger than MAX_EDGE on its longest side (caller deletes it)."""
    from PIL import Image

    with Image.open(png_path) as img:
        img = img.convert("RGB")
        img.thumbnail((MAX_EDGE, MAX_EDGE))
        fd, path = tempfile.mkstemp(suffix=".jpg", prefix="snapsolve-shot-")
        os.close(fd)
        img.save(path, "JPEG", quality=85)
    return path


def describe(engine, png_path: str) -> str:
    """The model's description of one screenshot (raises LLMError on failure)."""
    from core.sinks.collect import CollectSink

    small = _shrunk_copy(png_path)
    try:
        answer = engine.generate(
            PROMPT, image_path=small, enable_chat_sessions=False, sink=CollectSink()
        )
    finally:
        os.remove(small)
    return answer.strip()


def save_description(png_path: str, description: str, model: str) -> None:
    from core.sessions.store import atomic_json_write

    sidecar = read_sidecar(png_path)
    sidecar["description"] = description
    sidecar["description_model"] = model
    atomic_json_write(_sidecar_path(png_path), sidecar)


class ScreenshotDescriber:
    """One background worker that describes queued screenshots in order.

    ``on_session_done(session_id)`` runs after a session's queued screenshots are
    described (used to re-index the session). ``progress`` is ``(done, queued)``.
    """

    def __init__(self, config: dict, on_session_done: Callable[[str], None]):
        self._config = config
        self._on_session_done = on_session_done
        self._queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self._engine = None
        self._guard = threading.Lock()
        self._thread: threading.Thread | None = None
        self.done = 0
        self.queued = 0

    def _get_engine(self):
        if self._engine is None:
            from app.engine_init import create_llm_engine

            self._engine = create_llm_engine(
                self._config.get("screenshot_description_engine", DEFAULT_ENGINE),
                self._config.get("screenshot_description_model", DEFAULT_MODEL),
                self._config,
                None,
            )
        return self._engine

    def enqueue(self, session_id: str, png_paths: list[str]) -> None:
        if not png_paths:
            return
        with self._guard:
            for path in png_paths:
                self._queue.put((session_id, path))
            self.queued += len(png_paths)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._work, daemon=True, name="describe-screenshots"
                )
                self._thread.start()

    @property
    def progress(self) -> tuple[int, int] | None:
        with self._guard:
            return (self.done, self.queued) if self.done < self.queued else None

    def _work(self) -> None:
        from core.llm.errors import LLMError

        pending_sessions: set[str] = set()
        while True:
            try:
                session_id, path = self._queue.get(timeout=2)
            except queue.Empty:
                for session_id in pending_sessions:
                    self._on_session_done(session_id)
                with self._guard:
                    if self._queue.empty():
                        self._thread = None
                        return
                pending_sessions = set()
                continue
            try:
                engine = self._get_engine()
                save_description(path, describe(engine, path), engine.model)
                pending_sessions.add(session_id)
            except (LLMError, OSError) as e:
                logger.warning("Could not describe %s: %s", path, e)
            except Exception:
                logger.exception("Describing %s failed", path)
            with self._guard:
                self.done += 1


_describer: ScreenshotDescriber | None = None
_describer_guard = threading.Lock()


def get_describer(config: dict) -> ScreenshotDescriber:
    """The app's describer; finished sessions are re-indexed for search."""
    global _describer
    with _describer_guard:
        if _describer is None:
            from core.sessions import index

            _describer = ScreenshotDescriber(
                config, lambda sid: index.schedule_index(config, sid)
            )
        return _describer


def description_progress() -> tuple[int, int] | None:
    """``(done, queued)`` while screenshots are being described, else None."""
    with _describer_guard:
        describer = _describer
    return describer.progress if describer else None


def describe_all_existing(config: dict, session_ids: list[str]) -> int:
    """Queue every undescribed screenshot of these sessions; returns how many."""
    describer = get_describer(config)
    total = 0
    for session_id in session_ids:
        shots = undescribed_screenshots(session_id)
        describer.enqueue(session_id, shots)
        total += len(shots)
    return total
