"""Checks before the e2e run, and the app's own records after each test.

- What this computer can run: the screen size the click positions were set
  for, the VB-Audio cable the speech tests need, the Piper voice.
- The user's settings: the app is started with test arguments, so
  config.json and profiles.json are copied before the run and put back if the
  run changed them.
- The answers the app saved: each test also checks that the answer reached
  the session file, not only the popup.
"""

import json
import os
import time

from config import (
    SCREEN_SIZE,
    TTS_OUTPUT_DEVICE_NAME,
    TTS_RECORD_DEVICE_NAME,
    WORKING_DIR,
)

USER_FILES = ("config/config.json", "config/profiles.json")


def screen_problem() -> str:
    """Why the click positions may miss, or ""."""
    import pyautogui

    size = tuple(pyautogui.size())
    if size != SCREEN_SIZE:
        return (
            f"the screen is {size[0]}x{size[1]}; the click positions in config.py "
            f"are set for {SCREEN_SIZE[0]}x{SCREEN_SIZE[1]}"
        )
    return ""


def audio_problem() -> str:
    """Why the speech tests cannot run, or ""."""
    import pyaudio

    p = pyaudio.PyAudio()
    try:
        inputs, outputs = set(), set()
        for i in range(p.get_device_count()):
            info = p.get_device_info_by_index(i)
            name = str(info["name"])
            if int(info["maxInputChannels"]) > 0:
                inputs.add(name)
            if int(info["maxOutputChannels"]) > 0:
                outputs.add(name)
    finally:
        p.terminate()
    missing = []
    if not any(TTS_RECORD_DEVICE_NAME.lower() in n.lower() for n in inputs):
        missing.append(f"recording device '{TTS_RECORD_DEVICE_NAME}'")
    if TTS_OUTPUT_DEVICE_NAME not in outputs:
        missing.append(f"playback device '{TTS_OUTPUT_DEVICE_NAME}'")
    if missing:
        return (
            "VB-Audio Virtual Cable is not installed ("
            + ", ".join(missing)
            + " not found)"
        )
    if not voice_path():
        return "the Piper voice set as piper_model in config/config.json was not found"
    return ""


def voice_path() -> str:
    """The app's Piper voice (piper_model in config/config.json), or ""."""
    try:
        with open(os.path.join(WORKING_DIR, USER_FILES[0]), encoding="utf-8") as f:
            model = json.load(f).get("piper_model", "")
    except (OSError, ValueError):
        return ""
    if model and not os.path.isabs(model):
        model = os.path.join(WORKING_DIR, model)
    return model if model and os.path.exists(model) else ""


def saved_answers(since: float) -> list[str]:
    """Responses saved to any session after ``since`` (a time.time() value)."""
    root = os.path.join(WORKING_DIR, "sessions")
    answers = []
    if not os.path.isdir(root):
        return answers
    for sid in os.listdir(root):
        path = os.path.join(root, sid, "session.json")
        if not os.path.exists(path) or os.path.getmtime(path) < since:
            continue
        try:
            with open(path, encoding="utf-8") as f:
                history = json.load(f).get("history", [])
        except (OSError, ValueError):
            continue
        for item in history:
            try:
                stamp = float(item.get("timestamp", 0))
            except (TypeError, ValueError):
                continue
            if stamp >= since - 1:
                answers.append(item.get("response") or "")
    return answers


def answer_saved(word: str, since: float, timeout: float = 15) -> bool:
    """True once a response containing ``word`` is saved after ``since``."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if any(word.lower() in a.lower() for a in saved_answers(since)):
            return True
        time.sleep(1)
    return False
