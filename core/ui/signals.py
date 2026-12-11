"""Signal brokers, module-level globals, and tiny helpers shared across UI widgets."""

import logging
import threading
from collections.abc import Callable
from typing import Any, cast

from PyQt6.QtCore import QObject, pyqtSignal

logger = logging.getLogger(__name__)

# PyQt6 6.12's stub marks pyqtSignal's ``arguments`` keyword as required, but at
# runtime it is optional (defaults to no argument names). This is pyqtSignal
# itself, typed with a call signature that matches the runtime.
pyqt_signal = cast("Callable[..., pyqtSignal]", pyqtSignal)


# --- Signal Broker ---
class UISignals(QObject):
    toggle_panel = pyqt_signal(object)
    set_multi_state = pyqt_signal(bool)
    set_source = pyqt_signal(str, float)
    set_processing_state = pyqt_signal(bool)
    show_popup = pyqt_signal(dict)
    close_popup = pyqt_signal()
    capture_popup_screenshot = pyqt_signal()
    request_active_source = pyqt_signal(object)
    show_subtitle = pyqt_signal(str)
    update_subtitle = pyqt_signal(str, bool)
    clear_subtitles = pyqt_signal()
    toggle_all_visibility = pyqt_signal()
    show_url_input = pyqt_signal()
    open_url = pyqt_signal(str)
    open_session_browser = pyqt_signal()
    open_context_manager = pyqt_signal()
    show_pairing = pyqt_signal()
    open_settings = pyqt_signal()
    # [(profile_id, name), ...], active profile id
    set_profiles = pyqt_signal(list, str)
    set_transcription_language = pyqt_signal(str)
    update_chat_sessions_btn = pyqt_signal(bool)
    update_periodic_screenshots_btn = pyqt_signal(bool)
    ocr_text_to_input = pyqt_signal(str)
    update_volume = pyqt_signal(int)
    # Real-time correction signals
    show_correction = pyqt_signal(dict)
    clear_corrections = pyqt_signal()
    toggle_correction_panel = pyqt_signal()


class SelectorSignals(QObject):
    request_coords = pyqt_signal(object)
    coords_ready = pyqt_signal(object)


ui_signals = UISignals()
selector_signals = SelectorSignals()
# Action name -> callable, registered by the app (see app.startup).
app_callbacks: dict[str, Callable[..., Any]] = {}
_last_user_prompt: str | None = None


def set_last_user_prompt(prompt: str | None) -> None:
    """Store the latest user prompt so it can be injected into IDE-opened files."""
    global _last_user_prompt
    _last_user_prompt = prompt


def call_action(action, *args):
    if action in app_callbacks:
        try:
            # Run callback in background thread so it doesn't block UI
            threading.Thread(
                target=app_callbacks[action], args=args, daemon=True
            ).start()
        except Exception as e:
            logger.error("Error calling %s: %s", action, e)
