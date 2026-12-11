import argparse
import copy
import json
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

CONFIG_FILE = os.path.join("config", "config.json")
PROFILES_FILE = os.path.join("config", "profiles.json")
PROMPTS_FILE = os.path.join("config", "prompts.json")


def _write_json_atomic(path: str, data) -> None:
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4)
    os.replace(tmp_path, path)


def load_profiles():
    if os.path.exists(PROFILES_FILE):
        try:
            with open(PROFILES_FILE, encoding="utf-8") as f:
                return json.load(f)
        except json.JSONDecodeError:
            logger.warning(
                "%s is not valid JSON; using the default profile.", PROFILES_FILE
            )
    return [
        {
            "id": "claude",
            "name": "Claude (subscription)",
            "llm_engine": "claude-code",
            "model": "claude-opus-5-5",
            "ocr_engine": "none",
            "prompt_id": "default",
            "enable_chat_sessions": True,
        }
    ]


def save_profiles(profiles):
    _write_json_atomic(PROFILES_FILE, profiles)


def load_prompts():
    if os.path.exists(PROMPTS_FILE):
        try:
            with open(PROMPTS_FILE, encoding="utf-8") as f:
                return json.load(f)
        except json.JSONDecodeError:
            logger.warning("%s is not valid JSON.", PROMPTS_FILE)
    return [
        {
            "id": "default",
            "description": "Quick answer",
            "text": "answer the following question quickly and briefly",
        }
    ]


def get_audio_devices():
    """
    Lists all available audio output devices, filtering to include only "MME" devices.
    Returns their name and index.
    """
    import pyaudio

    p = pyaudio.PyAudio()

    output_devices = []

    for i in range(p.get_device_count()):
        info = p.get_device_info_by_index(i)

        # Only consider output devices
        if int(info["maxOutputChannels"]) > 0:
            host_api_name = p.get_host_api_info_by_index(int(info["hostApi"]))["name"]

            # Filter for "MME" devices
            if host_api_name == "MME":
                output_devices.append(
                    {
                        "index": info["index"],
                        "name": info["name"],
                        # 'hostApiName': host_api_name # No longer storing hostApiName
                    }
                )

    p.terminate()

    # Sort devices by name for consistent ordering
    output_devices.sort(key=lambda x: x["name"].lower())

    return output_devices


def get_audio_input_devices():
    """
    Lists all available audio input devices.
    Returns their name and index.
    """
    import pyaudio

    p = pyaudio.PyAudio()

    input_devices = []

    for i in range(p.get_device_count()):
        info = p.get_device_info_by_index(i)

        # Only consider input devices
        if int(info["maxInputChannels"]) > 0:
            host_api_name = p.get_host_api_info_by_index(int(info["hostApi"]))["name"]

            # Filter for "MME" devices to match output behavior, or just MME
            if host_api_name == "MME":
                input_devices.append(
                    {
                        "index": info["index"],
                        "name": info["name"],
                    }
                )

    p.terminate()

    input_devices.sort(key=lambda x: x["name"].lower())

    return input_devices


def get_audio_loopback_devices():
    """
    Lists all available system loopback devices (speakers) via soundcard.
    Returns their name.
    """
    try:
        import soundcard as sc

        loopback_devices = [
            {"name": speaker.name, "id": speaker.id} for speaker in sc.all_speakers()
        ]
        loopback_devices.sort(key=lambda x: x["name"].lower())
        return loopback_devices
    except Exception as e:
        logger.warning("Failed to load loopback devices: %s", e)
        return []


def _get_default_config():
    """Get default configuration."""
    return {
        "output_mode": ["popup"],
        "hotkeys": [
            {"action": "capture", "key": "ctrl+alt+shift+c"},
            {"action": "reselect", "key": "ctrl+alt+shift+s"},
            {"action": "multi_capture", "key": "ctrl+alt+shift+m"},
            {"action": "end_multi_capture", "key": "ctrl+alt+shift+n"},
            {"action": "cancel_multi_capture", "key": "ctrl+alt+t"},
            {"action": "toggle_panel", "key": "ctrl+alt+shift+p"},
            {"action": "new_chat_session", "key": "ctrl+alt+shift+h"},
            {"action": "toggle_chat_sessions", "key": "ctrl+alt+shift+i"},
            {"action": "toggle_all_widgets", "key": "ctrl+alt+shift+v"},
            {"action": "open_url", "key": "ctrl+alt+u"},
            {"action": "open_session_browser", "key": "ctrl+alt+shift+b"},
            {"action": "quit_app", "key": "ctrl+alt+shift+q"},
        ],
        "save_images": True,
        "save_transcriptions": True,
        "auto_summarize_transcription": False,
        "summarize_transcription_prompt": "Summarize the following transcribed conversation:\n",
        "speaker_name": "interviewer",
        "coordinates": None,
        "background": False,
        "piper_model": "en_US-lessac-medium.onnx",
        "active_profile_id": "claude",
        "ollama_url": "http://localhost:11434",
        "gemini_api_key": "",
        "auto_close_results": False,
        "opacity": 0.8,
        "show_control_panel": False,
        "default_source": "text",
        "warmup_ocr": True,
        "warmup_llm": True,
        "warmup_tts": False,
        "warmup_speech_recognition": True,
        "warmup_realtime_transcription": False,
        "tts_output_device_name": None,
        "audio_input_device_name": None,
        "audio_loopback_device_name": None,
        "realtime_transcription": True,
        "show_audio_volume_bar": True,
        "transcription_pause_threshold": 1.0,
        "transcription_language": "en",
        "transcription_model": "small",
        "tts_language": "en",
        "translation_language": "",
        # API & Remote Control server
        "enable_api_server": False,
        "api_server_host": "127.0.0.1",
        "api_server_port": 3031,
        "api_server_key": "",
        "remote_mouse_idle_timeout": 3.0,
        "share_response_with_android": False,
        "ide_pycharm_path": "pycharm",
        "ide_antigravity_path": str(
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "Programs"
            / "Antigravity IDE"
            / "Antigravity IDE.exe"
        ),
        # LLM retry on transient errors (503, rate limits, etc.)
        "llm_max_retries": 3,
        "llm_retry_base_delay": 5,
        # Chat history sent with each request (oldest turns dropped first)
        "history_max_turns": 10,
        "history_max_chars": 24000,
        # Longest a single answer may take, in seconds
        "claude_timeout": 600,
        "llm_request_timeout": 600,
        # Maximum number of prompts to keep in text input history
        "max_prompt_history": 100,
        # Periodic screenshots
        "periodic_screenshots_enabled": False,
        "periodic_screenshots_interval": 15,
        "periodic_screenshots_on_activity": False,
        "periodic_screenshots_activity_min_delay": 5,
        # Describe each new screenshot with a vision model so search can find it
        # (core/screenshot_descriptions.py). Claude Haiku via the subscription.
        "describe_screenshots": False,
        # Replace e-mails, phone and card numbers, IBANs and these names with
        # placeholders before prompts go to a cloud model (core/privacy.py).
        "redact_personal_data": False,
        # Read the captured region's text from the apps (Windows UI
        # Automation) and use OCR only when they expose too little.
        "read_screen_text": False,
        "redact_names": [],
        "screenshot_description_engine": "claude-code",
        "screenshot_description_model": "claude-haiku-5-5",
        "track_active_window": True,
        "webhook_url": "",
        "webhook_trigger_on_summary": False,
        "post_recording_diarization": False,
        "delete_wav_after_diarization": True,
        "enable_audio_enhancement": False,
        # LanguageTool grammar correction
        "realtime_correction_grammar_engine": "llm",
        "languagetool_mode": "local",
        "languagetool_url": "http://localhost:8081",
        "languagetool_username": "",
        "languagetool_api_key": "",
        "languagetool_language": "auto",
        "languagetool_level": "picky",
        # Real-time correction
        "realtime_correction_enabled": False,
        "realtime_correction_audio_source": "both",
        "realtime_correction_window_size": 4,
        "realtime_correction_grammar": True,
        "realtime_correction_fact_check": True,
        "realtime_correction_content_suggestions": False,
        # Provider keys (LiteLLM)
        "anthropic_api_key": "",
        "openai_api_key": "",
        "groq_api_key": "",
        "openrouter_api_key": "",
        # Services
        "ocr_config": {"remote_ocr_host": "127.0.0.1", "port": 8000},
        "antigravity_service_url": "http://localhost:8200",
        "diarization_model": "base",
        "embedding_engine": "local",
        # Test hotkeys for subtitles (ctrl+alt+shift+t, ctrl+alt+shift+1..5)
        "debug_hotkeys": False,
        # Remote control
        "mouse_sensitivity": 1.5,
        "hide_from_capture": False,
        # Logging
        "log_file": "logs/snapsolve.log",
        "log_level": "INFO",
        "log_rotation": "10 MB",
        "log_retention": "7 days",
        "log_levels": {
            "urllib3": "WARNING",
            "PIL": "WARNING",
            "google": "WARNING",
            "httpx": "WARNING",
            "soundcard": "WARNING",
            "matplotlib": "WARNING",
        },
    }


def _migrate_legacy_config():
    """Migrate legacy config if it exists."""
    legacy_config = "config.json"
    if os.path.exists(legacy_config) and not os.path.exists(CONFIG_FILE):
        import shutil

        shutil.move(legacy_config, CONFIG_FILE)


def _migrate_hotkey_format(file_config):
    """Migrate old hotkey format to new format."""
    if "hotkey" in file_config and "hotkeys" not in file_config:
        file_config["hotkeys"] = [
            {"action": "capture", "key": file_config["hotkey"]},
            {"action": "reselect", "key": "ctrl+alt+shift+r"},
        ]
        del file_config["hotkey"]


def _ensure_hotkey_actions(file_config):
    """Ensure all required hotkey actions exist."""
    if "hotkeys" not in file_config:
        return

    current_actions = {hk["action"]: hk["key"] for hk in file_config["hotkeys"]}

    required_actions = {
        "capture": "ctrl+alt+shift+s",
        "reselect": "ctrl+alt+shift+r",
        "multi_capture": "ctrl+alt+shift+m",
        "end_multi_capture": "ctrl+alt+shift+n",
        "cancel_multi_capture": "ctrl+alt+t",
        "toggle_panel": "ctrl+alt+p",
        "toggle_all_widgets": "ctrl+alt+shift+v",
        "open_url": "ctrl+alt+u",
        "open_session_browser": "ctrl+alt+shift+b",
        "quit_app": "ctrl+alt+shift+q",
    }

    for action, default_key in required_actions.items():
        if action not in current_actions:
            file_config["hotkeys"].append({"action": action, "key": default_key})


def _load_config_from_file():
    """Load config from file."""
    if not os.path.exists(CONFIG_FILE):
        return {}

    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            file_config = json.load(f)

        _migrate_hotkey_format(file_config)
        _ensure_hotkey_actions(file_config)

        return file_config
    except json.JSONDecodeError:
        logger.warning("%s is not valid JSON; using the default settings.", CONFIG_FILE)
        return {}


def load_config():
    config = _get_default_config()

    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)

    _migrate_legacy_config()

    file_config = _load_config_from_file()

    # Migrate renamed keys
    if "popup_opacity" in file_config and "opacity" not in file_config:
        file_config["opacity"] = file_config.pop("popup_opacity")
    elif "popup_opacity" in file_config:
        del file_config["popup_opacity"]

    if (
        "enable_remote_control" in file_config
        and "enable_api_server" not in file_config
    ):
        file_config["enable_api_server"] = file_config.pop("enable_remote_control")
    elif "enable_remote_control" in file_config:
        del file_config["enable_remote_control"]

    if "remote_control_host" in file_config and "api_server_host" not in file_config:
        file_config["api_server_host"] = file_config.pop("remote_control_host")
    elif "remote_control_host" in file_config:
        del file_config["remote_control_host"]

    if "remote_control_port" in file_config and "api_server_port" not in file_config:
        file_config["api_server_port"] = file_config.pop("remote_control_port")
    elif "remote_control_port" in file_config:
        del file_config["remote_control_port"]

    config.update(_drop_mistyped(file_config, config))

    return config


def _same_kind(value, default) -> bool:
    if default is None or value is None:
        return True
    if isinstance(default, bool) or isinstance(value, bool):
        return isinstance(value, bool) and isinstance(default, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float))
    return isinstance(value, type(default))


def _drop_mistyped(file_config: dict, defaults: dict) -> dict:
    """File values whose type matches the default's; others fall back to the default.

    A hand-edited ``"opacity": "high"`` would otherwise crash code far from here.
    """
    kept = {}
    for key, value in file_config.items():
        if key in defaults and not _same_kind(value, defaults[key]):
            logger.warning(
                "config.json: %s should be %s, not %r; using the default %r",
                key,
                type(defaults[key]).__name__,
                value,
                defaults[key],
            )
            continue
        kept[key] = value
    return kept


class AppConfig(dict):
    """The live configuration: defaults, then config.json, then command-line flags.

    ``cli_overrides`` remembers what the command line set, so :func:`save_config`
    never makes a one-off flag (an API key, ``--continue-last``) permanent.
    """

    def __init__(self, values: dict, cli_overrides: dict | None = None):
        super().__init__(values)
        self.cli_overrides: dict = dict(cli_overrides or {})


def update_config_file(changes: dict) -> None:
    """Set `changes` in config.json, leaving every other stored key as it is.

    Unlike save_config, this never writes defaults or command-line overrides
    into the file.
    """
    stored = {}
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, encoding="utf-8") as f:
            stored = json.load(f)
    stored.update(changes)
    _write_json_atomic(CONFIG_FILE, stored)


def _stored_config() -> dict:
    if not os.path.exists(CONFIG_FILE):
        return {}
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(config):
    """Write the live config to config.json, minus unchanged command-line overrides."""
    # Ensure backward compatibility field is removed before saving
    config.pop("hotkey", None)

    to_write = dict(config)
    overrides = getattr(config, "cli_overrides", {})
    if overrides:
        stored = _stored_config()
        for key, cli_value in overrides.items():
            if to_write.get(key) != cli_value:
                continue  # changed since startup (e.g. in the UI): a real setting
            if key in stored:
                to_write[key] = stored[key]
            else:
                to_write.pop(key, None)
    _write_json_atomic(CONFIG_FILE, to_write)


def parse_args():
    parser = argparse.ArgumentParser(description="Screen Capture & Gemini QA")
    parser.add_argument(
        "--output-mode",
        type=str,
        nargs="+",
        choices=["popup", "audio", "both"],
        help="Output mode: popup, audio, both",
    )
    parser.add_argument(
        "--hotkey-capture",
        type=str,
        help="Keyboard shortcut to trigger capture (e.g., ctrl+alt+shift+s)",
    )
    parser.add_argument(
        "--hotkey-reselect",
        type=str,
        help="Keyboard shortcut to reselect coordinates (e.g., ctrl+alt+shift+r)",
    )
    parser.add_argument(
        "--coords",
        type=int,
        nargs=4,
        metavar=("X1", "Y1", "X2", "Y2"),
        help="Capture coordinates",
    )
    parser.add_argument(
        "--background", action="store_true", help="Run in background (system tray)"
    )
    parser.add_argument(
        "--foreground", action="store_true", help="Force run in foreground"
    )
    parser.add_argument("--piper-model", type=str, help="Path to Piper .onnx model")
    parser.add_argument("--active-profile", type=str, help="Active profile ID")
    parser.add_argument(
        "--ollama-url",
        type=str,
        help="Ollama API URL (default: http://localhost:11434)",
    )
    parser.add_argument("--gemini-api-key", type=str, help="Gemini API Key")
    parser.add_argument(
        "--api-server-host", type=str, help="Host/IP for the API Server"
    )
    parser.add_argument("--api-server-port", type=int, help="Port for the API Server")
    parser.add_argument(
        "--api-key", type=str, help="API Key required for REST endpoints"
    )
    parser.add_argument(
        "--auto-close-results", action="store_true", help="Auto close result popups"
    )
    parser.add_argument(
        "--no-auto-close-results",
        action="store_true",
        help="Do not auto close result popups",
    )
    parser.add_argument(
        "--popup-opacity",
        type=float,
        help="Opacity of all overlay windows (0.0 to 1.0)",
    )
    parser.add_argument(
        "--fallback-language",
        type=str,
        help="Fallback language for code blocks (default: python)",
    )
    parser.add_argument(
        "--show-control-panel",
        action="store_true",
        help="Show the control panel overlay",
    )
    parser.add_argument(
        "--hide-control-panel",
        action="store_true",
        help="Hide the control panel overlay",
    )
    parser.add_argument(
        "--continue-last", action="store_true", help="Continue the last chat session"
    )
    parser.add_argument(
        "--continue-session", type=str, help="Continue a specific chat session by ID"
    )
    parser.add_argument(
        "--default-source",
        type=str,
        choices=["text", "image", "audio"],
        help="Default source (text or image)",
    )
    parser.add_argument(
        "--disable-warmup-ocr", action="store_true", help="Disable OCR engine warmup"
    )
    parser.add_argument(
        "--disable-warmup-llm", action="store_true", help="Disable LLM engine warmup"
    )
    parser.add_argument(
        "--disable-warmup-tts", action="store_true", help="Disable TTS engine warmup"
    )
    parser.add_argument(
        "--disable-warmup-speech-recognition",
        action="store_true",
        help="Disable Speech Recognition warmup",
    )
    parser.add_argument(
        "--disable-warmup-realtime-transcription",
        action="store_true",
        help="Disable Real-time Transcription warmup",
    )
    parser.add_argument(
        "--disable-save-transcriptions",
        action="store_true",
        help="Disable saving transcriptions to files",
    )
    parser.add_argument(
        "--tts-output-device-name",
        type=str,
        help="Name of the audio device for TTS output",
    )
    parser.add_argument(
        "--audio-input-device-name",
        type=str,
        help="Name of the audio device for audio input",
    )
    parser.add_argument(
        "--audio-loopback-device-name",
        type=str,
        help="Name of the audio device for system loopback capture",
    )
    parser.add_argument(
        "--disable-realtime-transcription",
        action="store_true",
        help="Disable real-time transcription during recording",
    )
    parser.add_argument(
        "--transcription-pause-threshold",
        type=float,
        help="Pause threshold in seconds for real-time transcription (default: 1.0)",
    )
    parser.add_argument(
        "--transcription-language",
        type=str,
        help="Language code for speech recognition / transcription (e.g., en, es, fr)",
    )
    parser.add_argument(
        "--transcription-model",
        type=str,
        help="Whisper model size for transcription (e.g., tiny, base, small, medium, large-v3)",
    )
    parser.add_argument(
        "--tts-language",
        type=str,
        help="Language code for text-to-speech (e.g., en, es, fr)",
    )
    parser.add_argument(
        "--translation-language",
        type=str,
        help="Target language code for real-time translation (e.g., en, es, fr). Empty to disable.",
    )
    parser.add_argument(
        "--enable-chat-sessions",
        action="store_true",
        help="Enable chat sessions",
    )
    parser.add_argument(
        "--disable-chat-sessions",
        action="store_true",
        help="Disable chat sessions",
    )
    parser.add_argument(
        "--no-hide-from-capture",
        action="store_true",
        help="Disable hiding windows from screen capture (useful for e2e tests)",
    )
    parser.add_argument(
        "--enable-periodic-screenshots",
        action="store_true",
        help="Enable periodic screenshots during sessions",
    )
    parser.add_argument(
        "--disable-periodic-screenshots",
        action="store_true",
        help="Disable periodic screenshots during sessions",
    )
    parser.add_argument(
        "--periodic-screenshots-interval",
        type=int,
        help="Seconds between periodic screenshot captures (default: 15)",
    )
    parser.add_argument(
        "--enable-periodic-screenshots-on-activity",
        action="store_true",
        help="Enable screenshot capture on keyboard/mouse activity",
    )
    parser.add_argument(
        "--disable-periodic-screenshots-on-activity",
        action="store_true",
        help="Disable screenshot capture on keyboard/mouse activity",
    )
    parser.add_argument(
        "--periodic-screenshots-activity-min-delay",
        type=int,
        help="Minimum seconds between activity-triggered screenshots (default: 5)",
    )
    parser.add_argument(
        "--enable-post-recording-diarization",
        action="store_true",
        help="Enable post-recording speaker diarization using WhisperX",
    )
    parser.add_argument(
        "--disable-post-recording-diarization",
        action="store_true",
        help="Disable post-recording speaker diarization",
    )
    parser.add_argument(
        "--enable-delete-wav-after-diarization",
        action="store_true",
        help="Enable automatically deleting .wav files after diarization",
    )
    parser.add_argument(
        "--disable-delete-wav-after-diarization",
        action="store_true",
        help="Disable automatically deleting .wav files after diarization",
    )
    parser.add_argument(
        "--enable-audio-enhancement",
        action="store_true",
        help="Enable real-time audio enhancement pipeline (denoise, normalize)",
    )
    parser.add_argument(
        "--disable-audio-enhancement",
        action="store_true",
        help="Disable real-time audio enhancement pipeline",
    )

    return parser.parse_args()


def _apply_output_mode_config(config, args):
    """Apply output mode configuration from command line args."""
    if args.output_mode:
        if "both" in args.output_mode:
            config["output_mode"] = ["popup", "audio"]
        else:
            config["output_mode"] = args.output_mode


def _apply_hotkey_config(config, args):
    """Apply hotkey configuration from command line args."""
    if args.hotkey_capture or args.hotkey_reselect:
        for hk in config["hotkeys"]:
            if hk["action"] == "capture" and args.hotkey_capture:
                hk["key"] = args.hotkey_capture
            if hk["action"] == "reselect" and args.hotkey_reselect:
                hk["key"] = args.hotkey_reselect


def _apply_basic_config(config, args):
    """Apply basic configuration options from command line args."""
    if args.coords:
        config["coordinates"] = args.coords

    if args.background:
        config["background"] = True
    elif args.foreground:
        config["background"] = False

    if args.piper_model:
        config["piper_model"] = args.piper_model

    if args.active_profile:
        config["active_profile_id"] = args.active_profile

    if args.ollama_url:
        config["ollama_url"] = args.ollama_url

    if args.gemini_api_key:
        config["gemini_api_key"] = args.gemini_api_key

    if args.api_server_host:
        config["api_server_host"] = args.api_server_host

    if args.api_server_port:
        config["api_server_port"] = args.api_server_port

    if args.api_key is not None:
        config["api_server_key"] = args.api_key

    if args.auto_close_results:
        config["auto_close_results"] = True
    elif args.no_auto_close_results:
        config["auto_close_results"] = False

    if args.popup_opacity is not None:
        config["opacity"] = args.popup_opacity

    if args.show_control_panel:
        config["show_control_panel"] = True
    elif args.hide_control_panel:
        config["show_control_panel"] = False

    if args.continue_last:
        config["continue_last"] = True

    if args.continue_session:
        config["continue_session"] = args.continue_session

    if args.default_source:
        config["default_source"] = args.default_source

    if args.enable_chat_sessions:
        config["enable_chat_sessions"] = True
    elif args.disable_chat_sessions:
        config["enable_chat_sessions"] = False

    if args.no_hide_from_capture:
        config["hide_from_capture"] = False


def _apply_warmup_config(config, args):
    """Apply warmup configuration options from command line args."""
    if args.disable_warmup_ocr:
        config["warmup_ocr"] = False

    if args.disable_warmup_llm:
        config["warmup_llm"] = False

    if args.disable_warmup_tts:
        config["warmup_tts"] = False

    if args.disable_warmup_speech_recognition:
        config["warmup_speech_recognition"] = False

    if args.disable_warmup_realtime_transcription:
        config["warmup_realtime_transcription"] = False


def _apply_audio_config(config, args):
    """Apply audio configuration options from command line args."""
    if args.tts_output_device_name is not None:
        config["tts_output_device_name"] = args.tts_output_device_name

    if args.audio_input_device_name is not None:
        config["audio_input_device_name"] = args.audio_input_device_name

    if args.audio_loopback_device_name is not None:
        config["audio_loopback_device_name"] = args.audio_loopback_device_name

    if args.enable_audio_enhancement:
        config["enable_audio_enhancement"] = True
    elif args.disable_audio_enhancement:
        config["enable_audio_enhancement"] = False


def _apply_transcription_config(config, args):
    """Apply transcription configuration options from command line args."""
    if args.disable_save_transcriptions:
        config["save_transcriptions"] = False

    if args.disable_realtime_transcription:
        config["realtime_transcription"] = False

    if args.transcription_pause_threshold is not None:
        config["transcription_pause_threshold"] = args.transcription_pause_threshold

    if args.transcription_language is not None:
        config["transcription_language"] = args.transcription_language

    if args.transcription_model is not None:
        config["transcription_model"] = args.transcription_model

    if args.tts_language is not None:
        config["tts_language"] = args.tts_language

    if args.translation_language is not None:
        config["translation_language"] = args.translation_language

    if args.enable_post_recording_diarization:
        config["post_recording_diarization"] = True
    elif args.disable_post_recording_diarization:
        config["post_recording_diarization"] = False

    if args.enable_delete_wav_after_diarization:
        config["delete_wav_after_diarization"] = True
    elif args.disable_delete_wav_after_diarization:
        config["delete_wav_after_diarization"] = False


def _apply_periodic_screenshots_config(config, args):
    """Apply periodic screenshots configuration options from command line args."""
    if args.enable_periodic_screenshots:
        config["periodic_screenshots_enabled"] = True
    elif args.disable_periodic_screenshots:
        config["periodic_screenshots_enabled"] = False

    if args.periodic_screenshots_interval is not None:
        config["periodic_screenshots_interval"] = args.periodic_screenshots_interval

    if args.enable_periodic_screenshots_on_activity:
        config["periodic_screenshots_on_activity"] = True
    elif args.disable_periodic_screenshots_on_activity:
        config["periodic_screenshots_on_activity"] = False

    if args.periodic_screenshots_activity_min_delay is not None:
        config["periodic_screenshots_activity_min_delay"] = (
            args.periodic_screenshots_activity_min_delay
        )


def get_config() -> AppConfig:
    config = load_config()
    from_file = copy.deepcopy(config)
    args = parse_args()

    _apply_output_mode_config(config, args)
    _apply_hotkey_config(config, args)
    _apply_basic_config(config, args)
    _apply_warmup_config(config, args)
    _apply_audio_config(config, args)
    _apply_transcription_config(config, args)
    _apply_periodic_screenshots_config(config, args)

    overrides = {
        k: v for k, v in config.items() if k not in from_file or from_file[k] != v
    }
    return AppConfig(config, cli_overrides=overrides)
