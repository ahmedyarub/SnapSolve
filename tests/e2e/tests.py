import contextlib
import os
import queue
import sys
import tempfile
import threading
import time

import pyautogui
import pyperclip
import speech_recognition as sr
from audio_utils import get_microphone_index, record_audio_in_background, speak
from desktop import (
    InputGuard,
    back_up_settings,
    forget_state,
    minimize_windows,
    mute_notifications,
    recover,
    restore_settings,
    restore_windows,
    unmute_notifications,
)
from network_utils import check_port_in_use, poll_port
from preflight import (
    USER_FILES,
    answer_saved,
    audio_problem,
    screen_problem,
    voice_path,
)
from process_utils import (
    cleanup,
    init_tests,
    launch_app,
    launch_service,
    show_test_ui,
    wait_for_app_log,
    wait_for_subtitles_to_settle,
)
from ui_utils import (
    click_button,
    click_in_app,
    cycle_until,
    find_text,
    mouse_down_button,
    mouse_up_button,
    poll_button,
    release_mouse,
    set_app_process,
)

from config import (
    APP_PYTHON,
    APP_READY_LINE,
    APP_READY_TIMEOUT,
    BASIC_QUESTION,
    CANCEL_SOURCE,
    CAPTURE_BUTTON,
    CYCLE_SOURCE,
    END_MULTISELECT_SOURCE,
    MAIN_SCRIPT_ARGS,
    MAIN_SCRIPT_PATH,
    POPUP_X,
    POPUP_Y,
    PROGRAMMING_QUESTION1,
    PROGRAMMING_QUESTION2,
    PROMPT_X,
    PROMPT_Y,
    RECORD_BUTTON,
    RESELECT_SOURCE,
    SERVICE_SCRIPT_PATH,
    START_MULTISELECT_SOURCE,
    STOP_RECORD_BUTTON,
    TARGET_WORD_BASIC,
    TARGET_WORD_PROGRAMMING,
    TTS_OUTPUT_DEVICE_NAME,
    TTS_RECORD_DEVICE_NAME,
    WORKING_DIR,
)

# --- Global variables for background recording ---
_stop_recording_event = threading.Event()
_recorded_audio_queue = queue.Queue()
_recording_thread: threading.Thread | None = None

# --- Test result tracking ---
test_results = {
    "test_text_source": "NOT_RUN",  # Text prompt test
    "test_tts": "NOT_RUN",  # TTS test (part of test_text_source)
    "test_capture": "NOT_RUN",  # Single image capture test
    "test_multi_capture": "NOT_RUN",  # Multi-select image capture test
    "test_audio_record": "NOT_RUN",  # Audio record test
    "test_audio_transcription": "NOT_RUN",  # Audio transcription test
}

# Why a test was skipped or failed, shown in the summary.
test_notes: dict[str, str] = {}

# --- Test timing tracking ---
test_times: dict[str, float] = {}
test_steps: dict[str, list[tuple[str, float]]] = {}


def _format_duration(seconds: float) -> str:
    """Format a duration in seconds to a human-readable string."""
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes = int(seconds // 60)
    remaining_seconds = seconds % 60
    return f"{minutes}m {remaining_seconds:.1f}s"


@contextlib.contextmanager
def _step(test_name: str, step_label: str):
    """Context manager to time a sub-step within a test."""
    step_start = time.perf_counter()
    yield
    elapsed = time.perf_counter() - step_start
    test_steps.setdefault(test_name, []).append((step_label, elapsed))


def show_test_summary():
    """Display a summary of all test results."""
    print("\n" + "=" * 60)
    print("TEST SUMMARY")
    print("=" * 60)

    symbols = {"NOT_RUN": "❓", "PASSED": "✅", "SKIPPED": "⏭"}
    for test_name, result in test_results.items():
        status_symbol = symbols.get(result, "❌")
        elapsed = test_times.get(test_name)
        time_str = f" ({_format_duration(elapsed)})" if elapsed is not None else ""
        note = f" — {test_notes[test_name]}" if test_name in test_notes else ""
        print(f"{status_symbol} {test_name}: {result}{time_str}{note}")

        steps = test_steps.get(test_name, [])
        for step_label, step_elapsed in steps:
            print(f"     ⏱ {step_label}: {_format_duration(step_elapsed)}")

    print("=" * 60)

    passed_count = sum(1 for result in test_results.values() if result == "PASSED")
    failed_count = sum(1 for result in test_results.values() if result == "FAILED")
    not_run_count = sum(1 for result in test_results.values() if result == "NOT_RUN")
    skipped_count = sum(1 for result in test_results.values() if result == "SKIPPED")

    total_time = sum(test_times.values())

    print(f"Total: {len(test_results)} tests")
    print(f"Passed: {passed_count}")
    print(f"Failed: {failed_count}")
    print(f"Skipped: {skipped_count}")
    print(f"Not Run: {not_run_count}")
    print(f"Total Time: {_format_duration(total_time)}")
    print("=" * 60)


def _skip(names, reason):
    for name in names:
        test_results[name] = "SKIPPED"
        test_notes[name] = reason


AUDIO_TESTS = ("test_tts", "test_audio_record", "test_audio_transcription")


def run_tests() -> int:
    """Run the suite; returns the process exit code.

    0: everything that ran passed. 1: a test FAILED or did NOT_RUN.
    2: the user used the mouse or keyboard, which stops the run.
    """
    for what in recover():
        print(f"⚠ The last run was killed before cleaning up: {what}.")
    problem = screen_problem()
    if problem:
        print(f"⚠ Warning: {problem}. Clicks may miss.")
    no_audio = audio_problem()
    if no_audio:
        print(f"⚠ Speech tests will be skipped: {no_audio}.")

    backup = back_up_settings(USER_FILES)
    windows = minimize_windows()
    notifications = mute_notifications()
    guard = InputGuard()
    guard.start()
    print("Using the mouse or keyboard stops the run.")
    app_process = service_process = None
    try:
        app_process, service_process = init_tests(
            lambda: launch_service(SERVICE_SCRIPT_PATH, WORKING_DIR, APP_PYTHON),
            lambda: launch_app(
                MAIN_SCRIPT_PATH,
                MAIN_SCRIPT_ARGS,
                WORKING_DIR,
                APP_PYTHON,
                APP_READY_LINE,
                APP_READY_TIMEOUT,
            ),
            check_port_in_use,
        )
        if not app_process:
            print("❌ The app did not start: no tests were run.")
            return 1

        set_app_process(app_process.pid)
        poll_button(CYCLE_SOURCE)
        test_text_source(audio_ok=not no_audio)
        if no_audio:
            _skip(("test_tts",), no_audio)
        test_image_source()
        if no_audio:
            _skip(("test_audio_record", "test_audio_transcription"), no_audio)
        else:
            test_audio_record()
    except KeyboardInterrupt:
        print(f"\n⏹ Run stopped: {guard.reason or 'Ctrl+C'}.")
    finally:
        guard.stop()
        release_mouse()
        _stop_recording_event.set()
        if _recording_thread and _recording_thread.is_alive():
            _recording_thread.join(timeout=2)
        cleanup(app_process, service_process)
        unmute_notifications(notifications)
        restore_windows(windows)
        for rel in restore_settings(backup):
            print(f"⚠ The run changed {rel}; the original was put back.")
        forget_state()
        show_test_summary()
        if guard.reason:
            print(f"⏹ Stopped early ({guard.reason}): the results are incomplete.")
    if guard.reason:
        return 2
    return 1 if any(r in ("FAILED", "NOT_RUN") for r in test_results.values()) else 0


def _setup_recording_thread():
    """Setup recording thread for TTS test."""
    global _recording_thread

    _stop_recording_event.clear()
    while not _recorded_audio_queue.empty():
        try:
            _recorded_audio_queue.get_nowait()
        except queue.Empty:
            pass

    mic_index = get_microphone_index(TTS_RECORD_DEVICE_NAME)

    _recording_thread = threading.Thread(
        target=record_audio_in_background,
        args=(_stop_recording_event, _recorded_audio_queue, mic_index),
    )
    _recording_thread.daemon = True

    assert _recording_thread is not None
    _recording_thread.start()
    print("Started background recording thread for TTS test.")


def _perform_text_input_test():
    """Perform text input test."""
    print(f"Clicking specific position ({PROMPT_X}, {PROMPT_Y})...")
    if not click_in_app(PROMPT_X, PROMPT_Y):
        return

    print("Pasting the question...")
    pyperclip.copy(BASIC_QUESTION + " Answer with one word only.")
    time.sleep(0.1)
    pyautogui.hotkey("ctrl", "v")

    pyautogui.press("enter")

    time.sleep(2)

    found_target_word = find_text(TARGET_WORD_BASIC, POPUP_X, POPUP_Y)

    time.sleep(3)

    return found_target_word


def _process_recorded_audio():
    """Process recorded audio for TTS recognition."""
    r: sr.Recognizer = sr.Recognizer()
    audio_filename = "recorded_tts_output.wav"

    try:
        if not _recorded_audio_queue.empty():
            audio = _recorded_audio_queue.get(timeout=5)

            with open(audio_filename, "wb") as f:
                f.write(audio.get_wav_data())
            print(f"Audio recorded to {audio_filename}")

            recognized_text = r.recognize_google(audio)  # type: ignore[attr-defined]
            print(f"Recognized text: '{recognized_text}'")

            if TARGET_WORD_BASIC.lower() in recognized_text.lower():
                print(
                    f"\n✅ SUCCESS (TTS): The word '{TARGET_WORD_BASIC}' was found in the spoken audio!"
                )
                test_results["test_tts"] = "PASSED"
            else:
                print(
                    f"\n❌ FAILURE (TTS): The word '{TARGET_WORD_BASIC}' was NOT found in the spoken audio."
                )
        else:
            print(
                "\n❌ FAILURE (TTS): No audio data was recorded by the background thread."
            )

    except queue.Empty:
        print(
            "\n❌ FAILURE (TTS): Timed out waiting for recorded audio data from the queue."
        )
    except sr.UnknownValueError:
        print("\n❌ FAILURE (TTS): Speech Recognition could not understand audio.")
    except sr.RequestError as e:
        print(
            f"\n❌ FAILURE (TTS): Could not request results from Google Speech Recognition service; {e}"
        )
    except Exception as e:
        print(f"\n❌ FAILURE (TTS): An error occurred during speech recognition: {e}")


def _cleanup_test():
    """Cleanup test resources."""
    _stop_recording_event.set()
    if _recording_thread and _recording_thread.is_alive():
        print("Waiting for background recording thread to finish...")
        _recording_thread.join(timeout=5)
        if _recording_thread.is_alive():
            print("Warning: Background recording thread did not terminate in time.")
    print("Signaled background recording thread to stop.")

    click_button(CANCEL_SOURCE, True)
    poll_button(CANCEL_SOURCE, visible=False)
    time.sleep(1)


def test_text_source(audio_ok: bool = True):
    start_time = time.perf_counter()
    test_results["test_text_source"] = "FAILED"
    if audio_ok:
        test_results["test_tts"] = "FAILED"
        with _step("test_text_source", "Setup recording thread"):
            _setup_recording_thread()

    asked_at = time.time()
    with _step("test_text_source", "Text input and LLM response"):
        found_target_word = _perform_text_input_test()

    with _step("test_text_source", "Answer saved to the session"):
        saved = answer_saved(TARGET_WORD_BASIC, asked_at)
    if found_target_word and not saved:
        test_notes["test_text_source"] = "shown in the popup but not saved"
        found_target_word = False

    with _step("test_text_source", "Cleanup"):
        _cleanup_test()

    if found_target_word:
        print(f"\n✅ SUCCESS: The word '{TARGET_WORD_BASIC}' was found in the text!")
        test_results["test_text_source"] = "PASSED"
    else:
        print(
            f"\n❌ FAILURE: The word '{TARGET_WORD_BASIC}' was NOT found after multiple retries."
        )
        test_times["test_text_source"] = time.perf_counter() - start_time
        return

    test_times["test_text_source"] = time.perf_counter() - start_time
    if not audio_ok:
        return

    print("\n--- Starting TTS Recognition Test (Processing recorded audio) ---")
    tts_start_time = time.perf_counter()
    with _step("test_tts", "Process recorded audio"):
        _process_recorded_audio()
    test_times["test_tts"] = time.perf_counter() - tts_start_time


def test_image_source():
    if not poll_port("127.0.0.1", 8000):
        print("OCR service not available. Aborting image tests.")
        for name in ("test_capture", "test_multi_capture"):
            test_results[name] = "FAILED"
            test_notes[name] = "the OCR service on port 8000 did not start"
        return

    cycle_until(CAPTURE_BUTTON)

    time.sleep(1)

    test_capture()

    time.sleep(1)

    test_multi_capture()


def test_audio_record():
    cycle_until(RECORD_BUTTON)

    test_audio_recording()
    test_audio_transcription()


def test_audio_transcription():
    start_time = time.perf_counter()
    test_results["test_audio_transcription"] = "FAILED"
    asked_at = time.time()

    with _step("test_audio_transcription", "Start recording"):
        clicked_at = time.monotonic()
        click_button(RECORD_BUTTON)
        # The first recording starts the WhisperLive server (a few seconds):
        # speech before the app is connected to it is never transcribed.
        if not wait_for_app_log("WhisperLive clients initialized", clicked_at):
            print("The app never started transcribing; speaking anyway.")

    with _step("test_audio_transcription", "Speak question"):
        speak(
            "Answer with one word only:\n" + BASIC_QUESTION,
            TTS_OUTPUT_DEVICE_NAME,
            voice_path(),
        )
        if not wait_for_subtitles_to_settle():
            print("The subtitles were still changing; submitting them anyway.")

    with _step("test_audio_transcription", "Click transcription"):
        print("Clicking on transcription...")
        click_in_app(1700, 2000, double=True)
        time.sleep(2)

    with _step("test_audio_transcription", "Find transcription text"):
        # The popup may still show the previous test's answer: only an
        # answer saved since this test started counts.
        if not find_text(TARGET_WORD_BASIC, POPUP_X, POPUP_Y):
            test_notes["test_audio_transcription"] = (
                f"'{TARGET_WORD_BASIC}' not in the popup"
            )
            print(
                f"\n❌ FAILURE: The word '{TARGET_WORD_BASIC}' was NOT found after multiple retries."
            )
        elif not answer_saved(TARGET_WORD_BASIC, asked_at):
            test_notes["test_audio_transcription"] = (
                "no new answer saved (the popup showed an old one)"
            )
            print("\n❌ FAILURE: no new answer was saved to the session.")
        else:
            print(
                f"\n✅ SUCCESS: The word '{TARGET_WORD_BASIC}' was found in the transcription!"
            )
            test_results["test_audio_transcription"] = "PASSED"

    with _step("test_audio_transcription", "Stop recording"):
        click_button(STOP_RECORD_BUTTON)
        time.sleep(1)

    test_times["test_audio_transcription"] = time.perf_counter() - start_time


def test_audio_recording():
    start_time = time.perf_counter()
    test_results["test_audio_record"] = "FAILED"
    asked_at = time.time()

    with _step("test_audio_record", "Hold record button"):
        mouse_down_button(RECORD_BUTTON)
        time.sleep(1)

    with _step("test_audio_record", "Speak question"):
        speak(BASIC_QUESTION, TTS_OUTPUT_DEVICE_NAME, voice_path())
        time.sleep(1)

    with _step("test_audio_record", "Release record button"):
        mouse_up_button()
        time.sleep(1)

    with _step("test_audio_record", "Find response text"):
        # The popup may still show the previous test's answer: only an
        # answer saved since this test started counts.
        if not find_text(TARGET_WORD_BASIC, POPUP_X, POPUP_Y):
            test_notes["test_audio_record"] = f"'{TARGET_WORD_BASIC}' not in the popup"
            print(
                f"\n❌ FAILURE: The word '{TARGET_WORD_BASIC}' was NOT found after multiple retries."
            )
        elif not answer_saved(TARGET_WORD_BASIC, asked_at):
            test_notes["test_audio_record"] = (
                "no new answer saved (the popup showed an old one)"
            )
            print("\n❌ FAILURE: no new answer was saved to the session.")
        else:
            print(
                f"\n✅ SUCCESS: The word '{TARGET_WORD_BASIC}' was found in the audio!"
            )
            test_results["test_audio_record"] = "PASSED"

    test_times["test_audio_record"] = time.perf_counter() - start_time


def finalize_image_test(capture_button, target_word, ui_process, test_name):
    test_results["test_capture_temp"] = "FAILED"

    asked_at = time.time()
    if not click_button(capture_button):
        test_notes[test_name] = "capture button not found"
        return

    # What was on screen when the capture ran, to judge a failure by.
    shot = os.path.join(tempfile.gettempdir(), f"snapsolve-e2e-{test_name}.png")
    pyautogui.screenshot(shot)

    time.sleep(1)

    ui_process.kill()
    ui_process.wait()

    if not find_text(target_word, POPUP_X, POPUP_Y):
        test_notes[test_name] = f"'{target_word}' not in the popup; screen: {shot}"
        print(
            f"\n❌ FAILURE: The word '{target_word}' was NOT found after multiple retries."
        )
    elif not answer_saved(target_word, asked_at):
        test_notes[test_name] = "shown in the popup but not saved"
        print("\n❌ FAILURE: the answer was not saved to the session.")
    else:
        print(f"\n✅ SUCCESS: The word '{target_word}' was found in the text!")
        test_results["test_capture_temp"] = "PASSED"

    click_button(CANCEL_SOURCE, True)

    poll_button(CANCEL_SOURCE, visible=False)

    time.sleep(1)


def test_capture():
    start_time = time.perf_counter()
    test_results["test_capture"] = "FAILED"

    with _step("test_capture", "Show test UI"):
        ui_process = show_test_ui(
            ui_data=[{"text": BASIC_QUESTION, "x": 500, "y": 300}]
        )
        time.sleep(2)

    with _step("test_capture", "Click reselect"):
        if not click_button(RESELECT_SOURCE):
            test_times["test_capture"] = time.perf_counter() - start_time
            return
        time.sleep(1)

    with _step("test_capture", "Drag selection region"):
        pyautogui.moveTo(x=1000, y=700)
        time.sleep(1)
        pyautogui.dragTo(x=3400, y=1100, duration=1)
        time.sleep(1)

    with _step("test_capture", "Capture and find text"):
        finalize_image_test(
            CAPTURE_BUTTON, TARGET_WORD_BASIC, ui_process, "test_capture"
        )

    # Update result based on whether the test passed
    if test_results.get("test_capture_temp") == "PASSED":
        test_results["test_capture"] = "PASSED"
    # Clean up temp result
    test_results.pop("test_capture_temp", None)

    test_times["test_capture"] = time.perf_counter() - start_time


def test_multi_capture():
    start_time = time.perf_counter()
    test_results["test_multi_capture"] = "FAILED"

    with _step("test_multi_capture", "Show test UI"):
        ui_process = show_test_ui(
            ui_data=[
                {"text": PROGRAMMING_QUESTION1, "x": 500, "y": 100},
                {"text": PROGRAMMING_QUESTION2, "x": 500, "y": 400},
            ]
        )
        time.sleep(2)

    with _step("test_multi_capture", "First selection"):
        if not click_button(START_MULTISELECT_SOURCE):
            test_times["test_multi_capture"] = time.perf_counter() - start_time
            return
        time.sleep(1)
        pyautogui.moveTo(x=1000, y=200)
        time.sleep(1)
        pyautogui.dragTo(x=2600, y=400, duration=1)

    with _step("test_multi_capture", "Verify first capture"):
        find_text("Captured", POPUP_X, POPUP_Y)

    with _step("test_multi_capture", "Second selection"):
        if not click_button(START_MULTISELECT_SOURCE):
            test_times["test_multi_capture"] = time.perf_counter() - start_time
            return
        time.sleep(1)
        pyautogui.moveTo(x=1000, y=900)
        time.sleep(1)
        pyautogui.dragTo(x=2500, y=1200, duration=1)

    with _step("test_multi_capture", "Verify second capture"):
        find_text("Captured", POPUP_X, POPUP_Y)

    with _step("test_multi_capture", "Finalize and find text"):
        finalize_image_test(
            END_MULTISELECT_SOURCE,
            TARGET_WORD_PROGRAMMING,
            ui_process,
            "test_multi_capture",
        )

    # Update result based on whether the test passed
    if test_results.get("test_capture_temp") == "PASSED":
        test_results["test_multi_capture"] = "PASSED"
    # Clean up temp result
    test_results.pop("test_capture_temp", None)

    test_times["test_multi_capture"] = time.perf_counter() - start_time


if __name__ == "__main__":
    sys.exit(run_tests())
