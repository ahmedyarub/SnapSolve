import os

# --- Configuration variables ---
# Paths are absolute, so the suite runs from any folder.
_HERE = os.path.dirname(os.path.abspath(__file__))
WORKING_DIR = os.path.normpath(os.path.join(_HERE, "..", ".."))
# The interpreter the app runs with (the project venv, see README).
APP_PYTHON = os.path.join(WORKING_DIR, ".venv", "Scripts", "python.exe")
CANCEL_SOURCE = os.path.join(_HERE, "images", "button_cancel.png")
CYCLE_SOURCE = os.path.join(_HERE, "images", "button_cycle_source.png")
RESELECT_SOURCE = os.path.join(_HERE, "images", "button_reselect.png")
CAPTURE_BUTTON = os.path.join(_HERE, "images", "button_capture.png")
START_MULTISELECT_SOURCE = os.path.join(_HERE, "images", "button_start_multiselect.png")
END_MULTISELECT_SOURCE = os.path.join(_HERE, "images", "button_end_multiselect.png")
RECORD_BUTTON = os.path.join(_HERE, "images", "button_record.png")
STOP_RECORD_BUTTON = os.path.join(_HERE, "images", "button_record_stop.png")
# The click positions below are set for this screen size (preflight warns).
SCREEN_SIZE = (3840, 2160)
TARGET_WORD_BASIC = "Brazil"
TARGET_WORD_PROGRAMMING = "class"
PROMPT_X, PROMPT_Y = 1900, 1900
POPUP_X, POPUP_Y = 3500, 1800
BASIC_QUESTION = "What is the fifth largest country in the world?"
PROGRAMMING_QUESTION1 = "Write a Python hello world."
PROGRAMMING_QUESTION2 = "Use classes"
# VB-Audio Virtual Cable: what is played into "CABLE Input" (a playback
# device) comes out of "CABLE Output" (a recording device).
TTS_LOOPBACK_DEVICE_NAME = "CABLE Input (VB-Audio Virtual Cable)"  # the app's loopback
TTS_OUTPUT_DEVICE_NAME = "CABLE Input (VB-Audio Virtual C"  # MME names are cut at 31
TTS_RECORD_DEVICE_NAME = "CABLE Output (VB-Audio Virtual"  # where the tests listen
# The app's microphone: the cable, not Windows' default mic. The app matches
# the name exactly; this is the MME name its Settings list offers (MME cuts
# names at 31 characters, hence the trailing space).
APP_MIC_DEVICE_NAME = "CABLE Output (VB-Audio Virtual "

# --- Subprocess Configuration ---
MAIN_SCRIPT_PATH = "main.py"
MAIN_SCRIPT_ARGS = [
    "--active-profile=quick",
    "--popup-opacity=1.0",
    f"--tts-output-device-name={TTS_OUTPUT_DEVICE_NAME}",
    f"--audio-loopback-device-name={TTS_LOOPBACK_DEVICE_NAME}",
    f"--audio-input-device-name={APP_MIC_DEVICE_NAME}",
    "--default-source=text",
    "--output-mode=both",
    "--transcription-language=en",
    "--tts-language=en",
    "--no-hide-from-capture",
]
# The app logs this once its engines are loaded and requests are accepted.
APP_READY_LINE = "Ready."
APP_READY_TIMEOUT = 180
SERVICE_SCRIPT_PATH = "services/ocr_service.py"
ERROR_RESPONSES = ["No speech recognized."]
