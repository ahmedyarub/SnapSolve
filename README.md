# Screen Capture & QA

A very fast and simple application that captures user-defined input (text, images, or audio), processes it to generate
answers, and provides responses via frameless popup notifications and/or local Text-to-Speech (TTS).

## Features Overview

* **Multiple Input Sources:** Support for text input, screen capture (images), and audio input with speech recognition.
* **Fast Screen Capture:** Capture user-defined areas with minimal overhead.
* **Multiple LLM Backends:** Claude through your Claude subscription (default), Gemini (via CLI or Python SDK), Google GenAI API, LiteLLM, or a local Ollama server.
* **Concurrent Fallback Model:** Process requests on two models at once; the fallback can use another provider
  (`fallback_llm_engine`) and is stopped as soon as the main model answers.
* **Chat History:** Maintain conversational context over multiple queries with session management.
* **Session Browser:** Browse past sessions, view prompts and formatted responses, rename sessions, add tags for
  filtering, and export a session as Markdown or JSON.
* **Configurable Profiles:** Switch between models, prompts, and settings while the app runs (panel selector or
  the tray's Profile menu); settings saved in ⚙ Settings apply without a restart for the profile's engines.
* **Advanced OCR:** Optional PaddleOCR integration for reliable text extraction before prompting.
* **Flexible Output Sinks:** Render rich Markdown answers in a floating popup and/or read them aloud via TTS.
* **Background Mode:** Run the app seamlessly from your system tray.
* **Multi-Capture Support:** Capture multiple screen regions in sequence for combined processing.
* **Audio Input:** Record and transcribe audio input using speech recognition. Real-time transcription is also available using WhisperLive.
* **Remote OCR Service:** Offload OCR processing to a remote server.
* **Android Remote:** Control the PC from your phone; pair it by scanning a QR code (see below).

For a full, detailed breakdown of all features, see [FEATURES.md](docs/FEATURES.md).
For technical details regarding how data flows through the application, see [ARCHITECTURE.md](docs/ARCHITECTURE.md).
For details regarding the real-time transcription feature, see [REALTIME_TRANSCRIPTION.md](REALTIME_TRANSCRIPTION.md).
For details on the session browser, see [SESSION_BROWSER.md](docs/SESSION_BROWSER.md).
For details on streaming screen and audio from a remote device, see [REMOTE_CAPTURE.md](docs/REMOTE_CAPTURE.md).

## Setup & Installation

1. Install Python 3.12.
2. Create the project's virtual environment in `.venv` (git ignores it) and activate it. SnapSolve gets its own
   environment so its pins (for example `mcp` 2) cannot clash with other tools installed in Python 3.12:
   ```powershell
   py -3.12 -m venv .venv
   .venv\Scripts\Activate.ps1
   ```
3. Install the exact versions known to work together (`requirements.lock`, regenerated with
   `scripts/lock_requirements.py` after an upgrade passes `check_gpu.py`), plus the lint and test tools.
   `paddlepaddle-gpu` comes from Paddle's CUDA 12.9 index:
   ```powershell
   python -m pip install -r requirements.lock -r requirements-dev.txt --extra-index-url https://www.paddlepaddle.org.cn/packages/stable/cu129/
   ```
   To upgrade instead, install the unpinned list with the GPU constraints, so pip can't swap the CUDA stack:
   ```powershell
   python -m pip install -U -r requirements.txt -c constraints-gpu.txt
   ```
   A weekly GitHub Actions job ("Dependency drift") tries this upgrade without installing it, lists the newer
   versions in its summary, and opens an issue when the pins stop resolving together.
4. Check that the NVIDIA GPU is used (PaddleOCR and faster-whisper must report `GPU`):
   ```powershell
   python scripts/check_gpu.py
   ```
   Run it again after any package upgrade. To move a GPU package to a new version, change its pin in
   `constraints-gpu.txt`, reinstall, and commit the pin only if this check passes.
5. Check that every model in `config/llm_models.json` answers (add `--engine claude-code` to check one engine):
   ```powershell
   python scripts/check_models.py
   ```
   Each model is reported as `OK`, `FAIL` (with the provider's error), or `SKIP` when its CLI, local service
   or API key is missing. Run it after an upgrade and when a provider announces retirements.

### Model retirements

Providers shut models down on announced dates, after which every request to them fails. A model entry in
`config/llm_models.json` can carry a `"retires": "YYYY-MM-DD"` date, copied from the provider's deprecation
page ([Anthropic](https://platform.claude.com/docs/en/about-claude/model-deprecations),
[Google](https://ai.google.dev/gemini-api/docs/deprecations),
[OpenAI](https://developers.openai.com/api/docs/deprecations),
[Groq](https://console.groq.com/docs/deprecations)). From 30 days before that date, Settings marks the model
"retires on …", and the "Ready" popup lists every model of the active profile (main, fallback, correction)
that retires soon or has retired. Pick a replacement in Settings before the date.

### Default: Claude with your Claude subscription

The default profile, "Claude (subscription)", uses the `claude-code` engine. It runs the Claude Code CLI in
headless mode with all tools turned off, so requests are billed to the Claude Pro/Max plan the CLI is logged in
with, not to an API key. `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` are removed from the CLI's environment
so a key set elsewhere (for example by the LiteLLM engine) can't switch billing to the API.

1. Install [Claude Code](https://code.claude.com/docs) and run `claude` once to log in with your Claude account.
2. Check the login: `claude auth status` should show `"authMethod": "claude.ai"`.
3. Models: `claude-opus-5-5` (default), `claude-sonnet-5-5`, `claude-haiku-5-5` (used for real-time
   corrections), `claude-fable-5-2`. Images are sent to Claude directly, so the profile needs no OCR engine.
4. If `claude` is not on `PATH`, set `claude_cli_path` in `config.json`.

### Option 1: Gemini CLI

To use the Gemini CLI:

1. Install Node.js (for `npx`)
2. Install the Gemini CLI:
   ```bash
   npx @google/gemini-cli
   ```
   *Note: Run the command `gemini` at least once from the terminal to log in using your browser.*

### Option 2: Local LLM with Ollama

1. Install [Ollama](https://ollama.com/).
2. Start your local Ollama server and pull a model (e.g., `ollama run llama3`).

### Option 3: Google GenAI Python SDK

Instead of the CLI, you can use the official Python SDK directly.

1. Make sure `google-genai` is installed (it's in `requirements.txt`).
2. Add your API key to `config.json` under `gemini_api_key`.

### Option 4: Local OCR with PaddleOCR

If you want to use PaddleOCR to extract text locally before sending it to an LLM:

Setting up PaddleOCR with CUDA on Windows is straightforward, provided your NVIDIA environment is properly configured.
Because PaddleOCR separates the underlying engine (PaddlePaddle) from the OCR logic, you must install them in a specific
order.

**1. Prerequisites (The NVIDIA Stack)**
Before touching Python, ensure your host machine has the following configured:

* **CUDA Toolkit**: Install a compatible version of the NVIDIA CUDA Toolkit (11.8, 12.6, or 12.9 are standard targets).
* **cuDNN**: Download the cuDNN library that matches your CUDA version. Extract it and ensure the `bin` folder
  containing the `.dll` files is added to your Windows system PATH environment variable.
* **Visual C++ Redistributable**: Ensure the latest Microsoft Visual C++ Redistributable is installed (required for the
  C++ backend of the Python bindings).

**2. Installation Commands**
Open your terminal (PowerShell, CMD, or your IDE's terminal) and set up your Python environment.

**Step A: Install the GPU Engine**
It is highly recommended to use the official Baidu mirror to get the correctly compiled Windows CUDA wheels. The default
PyPI package can sometimes fail to link against Windows CUDA binaries properly.

```bash
python -m pip install paddlepaddle-gpu==3.3.1 -i https://www.paddlepaddle.org.cn/packages/stable/cu129/
pip install "paddlex[base]"
paddlex --install PaddleOCR PaddleClas
```

**Step B: Install the OCR Toolkit**
Once the underlying GPU engine is installed, install the PaddleOCR package itself:

```bash
pip install timm
pip install torch
pip install paddleocr
```

### Option 5: Remote OCR Service

You can offload the OCR processing to a remote server running the PaddleOCR service.
This is useful if you want to run the main application on a low-end device while leveraging a more powerful machine for
text extraction.

1. Ensure the remote machine has the necessary dependencies installed (similar to Option 4).
2. Start the FastAPI service on the remote machine:
   ```bash
   uvicorn services.ocr_service:app --host 0.0.0.0 --port 8000
   ```
3. Update your `config.json` to point to the remote service using the `ocr_config` property.

### Option 6: Local TTS with Piper

If you want to use the high-quality local Text-to-Speech (TTS) feature:

1. Install the Piper TTS Python package (already included in `requirements.txt`).
2. Download a Piper voice model (`.onnx` and `.onnx.json` files). You can browse high-quality English
   voices [here](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US). A great default is
   `en_US-lessac-medium.onnx`.
3. Update your `config.json` to enable audio output and point to your Piper model:
   ```json
   {
   "output_mode": ["popup", "audio"],
   "piper_model": "path/to/en_US-lessac-medium.onnx",
   "warmup_tts": false
   }
   ```
    * `warmup_tts`: Set to `true` to preload the Piper model on application startup, reducing the delay for the first
      spoken output.

### Option 7: Real-time Transcription with WhisperLive

If you want to use real-time transcription via WhisperLive:

For setup instructions, please refer to the [Setup & Installation section in REALTIME_TRANSCRIPTION.md](REALTIME_TRANSCRIPTION.md#setup--installation).

### Option 8: Syntax Highlighting (No Setup Required)

The application uses **Shiki** for high-quality, VS Code-like syntax highlighting in its Markdown popups.
The Shiki engine and 32 common languages are pre-bundled into a local file (`core/web_assets/shiki.bundle.js`), meaning **no Node.js installation or setup is required to run the app**.
If you wish to add new languages, change the theme, or rebuild the bundle, see [docs/syntax-highlighting.md](docs/syntax-highlighting.md).

## Supported Engines

**LLM Engines (`llm_engine`):**

* `gemini` - Uses the Google Gemini CLI. Sends multimodal (image + text) directly or text-only if OCR is used.
* `ollama` - Uses a local Ollama server. Can process both images and text-only depending on the model.
* `google-genai` - Uses the official Python SDK for Google GenAI. Requires an API key. Supports both image and text
  inputs.
* `antigravity` - Uses the Google Antigravity SDK via a local FastAPI service. See [services/antigravity/README.md](services/antigravity/README.md).
* `litellm` - Universal API router that allows you to connect to over 100+ LLMs using the standard OpenAI format. Supports Claude, Groq, Mistral, DeepSeek, OpenRouter, and more.

**Input Sources (`default_source`):**

* `text` - Direct text input via the control panel.
* `image` - Screen capture using coordinate selection.
* `audio` - Audio recording with speech recognition.

**OCR Engines (`ocr_engine`):**

* `none` - Does not perform local OCR. The full image is sent directly to the LLM.
* `paddleocr` - Uses local PaddleOCR to extract text from the image, sending only the extracted text to the LLM.
* `remote_paddle` - Offloads OCR to a remote PaddleOCR service.

## Configuration

You can configure the application in two ways: command-line arguments or via a `config.json` file.

### Option 1: Using `config.json`

Create a file named `config.json` in the same directory as the script. Example:

```json
{
  "output_mode": [
    "popup",
    "audio"
  ],
  "hotkeys": [
    {
      "action": "capture",
      "key": "ctrl+alt+shift+c"
    },
    {
      "action": "reselect",
      "key": "ctrl+alt+shift+s"
    },
    {
      "action": "multi_capture",
      "key": "ctrl+alt+shift+m"
    },
    {
      "action": "end_multi_capture",
      "key": "ctrl+alt+shift+n"
    },
    {
      "action": "toggle_panel",
      "key": "ctrl+alt+shift+p"
    },
    {
      "action": "new_chat_session",
      "key": "ctrl+alt+shift+h"
    },
    {
      "action": "toggle_chat_sessions",
      "key": "ctrl+alt+shift+i"
    }
  ],
  "coordinates": null,
  "background": false,
  "piper_model": "en_US-lessac-medium.onnx",
  "active_profile_id": "programming",
  "ollama_url": "http://localhost:11434",
  "gemini_api_key": "",
  "auto_close_results": false,
  "popup_opacity": 0.9,
  "show_control_panel": false,
  "default_source": "text",
  "warmup_ocr": false,
  "warmup_llm": false,
  "warmup_tts": false,
  "warmup_speech_recognition": true,
  "tts_output_device_name": null,
  "audio_input_device_name": null,
  "ocr_config": {
    "remote_ocr_host": "127.0.0.1",
    "port": 8000
  }
}
```

* `output_mode`: Controls where the response is sent. Add `"audio"` to enable Piper TTS.
* `piper_model`: Path to the downloaded Piper `.onnx` voice model.
* `warmup_tts`: Set to `true` to preload the Piper model on application startup.
* `warmup_ocr`: Set to `true` to preload the OCR engine on application startup.
* `warmup_llm`: Set to `true` to preload the LLM engine on application startup.
* `warmup_speech_recognition`: Set to `true` to preload the speech recognition engine on application startup.
* `default_source`: Default input source (`"text"`, `"image"`, or `"audio"`).
* `tts_output_device_name`: Name of the audio device for TTS output (optional).
* `audio_input_device_name`: Name of the audio device for audio input/speech recognition (optional).
* `show_control_panel`: Set to `true` to show the control panel on startup.
* `active_profile_id`: ID of the profile to use from `profiles.json` (also set when you switch profiles in the app).
* `history_max_turns` / `history_max_chars`: How much chat history is sent with each request (default 10 turns,
  24,000 characters; older turns are dropped first).
* `claude_timeout` / `llm_request_timeout`: Longest a single answer may take, in seconds (default 600).
* `enable_api_server`, `api_server_host`, `api_server_port`, `api_server_key`: The remote-control API (see
  "Android Remote" below). The key is generated on first start.
* `ocr_config`: Configuration for remote OCR service (host and port).
* Profile-specific settings are managed in `profiles.json`, including `llm_engine`, `model`, `fallback_model`,
  `fallback_llm_engine` (optional; another provider for the fallback), `ocr_engine`, `prompt_id`, and
  `enable_chat_sessions`. An invalid profile (unknown engine, or a model that cannot read images with no OCR engine) is
  reported at startup or when you switch to it.

Command-line flags apply to that run only: they are never saved into `config.json`.

### Example Combinations

**Gemini Vision (Default)**
Sends the image directly to the Gemini API.

```json
{
  "active_profile_id": "default"
}
```

With corresponding profile in `profiles.json`:

```json
{
  "id": "default",
  "name": "Default Profile",
  "llm_engine": "gemini",
  "model": "gemini-3.5-flash-lite",
  "ocr_engine": "none",
  "prompt_id": "default",
  "enable_chat_sessions": true
}
```

**PaddleOCR + Ollama**
Extracts text locally, then asks a local LLM to answer the question.

```json
{
  "active_profile_id": "local-ocr"
}
```

With corresponding profile in `profiles.json`:

```json
{
  "id": "local-ocr",
  "name": "Local OCR with Ollama",
  "llm_engine": "ollama",
  "model": "llama3",
  "ocr_engine": "paddleocr",
  "prompt_id": "default",
  "enable_chat_sessions": true
}
```

**Audio Input with Speech Recognition**
Use audio input with speech recognition.

```json
{
  "default_source": "audio",
  "audio_input_device_name": "Microphone (Realtek Audio)"
}
```

### Option 2: Command Line Arguments

You can pass arguments directly when running the application. These will override the `config.json` settings:

```bash
python main.py --output-mode both --hotkey-capture "ctrl+shift+x" --hotkey-reselect "ctrl+shift+r" --piper-model "path/to/your/model.onnx" --warmup-tts --default-source audio --audio-input-device-name "Microphone (Realtek Audio)"
```

**Available Command Line Arguments:**

* `--output-mode`: Output mode (`popup`, `audio`, `both`)
* `--hotkey-capture`: Keyboard shortcut for capture
* `--hotkey-reselect`: Keyboard shortcut for reselect coordinates
* `--coords`: Capture coordinates (X1 Y1 X2 Y2)
* `--background`: Run in background (system tray)
* `--foreground`: Force run in foreground
* `--piper-model`: Path to Piper .onnx model
* `--active-profile`: Active profile ID
* `--ollama-url`: Ollama API URL
* `--gemini-api-key`: Gemini API Key
* `--auto-close-results`: Auto close result popups
* `--no-auto-close-results`: Do not auto close result popups
* `--popup-opacity`: Opacity of the popup (0.0 to 1.0)
* `--fallback-language`: Fallback language for code blocks
* `--show-control-panel`: Show the control panel overlay
* `--hide-control-panel`: Hide the control panel overlay
* `--continue-last`: Continue the last chat session
* `--continue-session`: Continue a specific chat session by ID
* `--default-source`: Default source (`text`, `image`, `audio`)
* `--disable-warmup-ocr`: Disable OCR engine warmup
* `--disable-warmup-llm`: Disable LLM engine warmup
* `--disable-warmup-tts`: Disable TTS engine warmup
* `--disable-warmup-speech-recognition`: Disable Speech Recognition warmup
* `--tts-output-device-name`: Name of the audio device for TTS output
* `--audio-input-device-name`: Name of the audio device for audio input

## Usage

1. Run the application with the project environment's Python:
   ```powershell
   .venv\Scripts\python.exe main.py
   ```
2. **First Run (Coordinate Selection):** If you haven't set `coordinates` in your configuration, and you're using image
   capture, the screen will turn slightly gray. Click and drag your mouse to draw a rectangle over the area where your
   questions will appear. The application will save these coordinates to `config.json` automatically.
3. Once running, you can:
    - **Text Input:** Type your question directly in the control panel and press Enter or click Submit.
    - **Image Capture:** Press the capture hotkey (default: `Ctrl + Alt + Shift + C`) to capture the configured screen
      region.
    - **Audio Input:** Switch to audio source and press the capture hotkey to start/stop recording.
    - **Multi-Capture:** Press the multi-capture hotkey (default: `Ctrl + Alt + Shift + M`) to capture multiple regions
      in sequence.
4. If you need to **reselect coordinates** while the app is running, press the reselect hotkey (default:
   `Ctrl + Alt + Shift + S`).
5. Use the **control panel** to switch between input sources, change profiles, open ⚙ Settings, pair a phone, and
   manage sessions. Right after start the engines load in the background; a "Ready" popup says when they are.
6. Use the **Context Manager** to configure per-session context: toggle which categories (transcriptions, questions,
   answers) are included in the prompt, set a project folder for agentic coding, or import context from previous sessions.

## Hotkeys

Default hotkeys (configurable in `config.json`):

* `Ctrl + Alt + Shift + C` - Capture (text/image/audio depending on active source)
* `Ctrl + Alt + Shift + S` - Reselect coordinates
* `Ctrl + Alt + Shift + M` - Start multi-capture mode
* `Ctrl + Alt + Shift + N` - End multi-capture mode
* `Ctrl + Alt + T` - Cancel multi-capture mode
* `Ctrl + Alt + Shift + P` - Toggle control panel
* `Ctrl + Alt + Shift + H` - New chat session
* `Ctrl + Alt + Shift + I` - Toggle context chat_sessions
* `Ctrl + Alt + Shift + V` - Toggle all widget visibility
* `Ctrl + Alt + U` - Open URL input
* `Ctrl + Alt + Shift + B` - Open session browser
* `Ctrl + Alt + Shift + Q` - Quit

Test hotkeys for subtitles (`Ctrl + Alt + Shift + T` and `+ 1` … `+ 5`) are off unless `"debug_hotkeys": true`.

## Background Mode

You can run the application minimized to your system tray by adding the `--background` flag or setting
`"background": true` in `config.json`. The tray menu also has Profile, Settings… and Pair Android Remote. To exit,
right-click the system tray icon and select "Exit".

## Android Remote

The companion app in `android_remote_control/` controls the PC (touchpad, actions, typing) over your local network.

1. In `config.json` set `"enable_api_server": true` and `"api_server_host": "0.0.0.0"`, then restart SnapSolve. It
   generates an API key on first start; every request and the WebSocket must carry it.
2. Click **📱 Pair Phone** in the panel (or the tray's **Pair Android Remote**) and scan the QR code with the app's
   **Scan code** button. You can also type the address, port and key shown in the dialog.

The API is also available to scripts: send the key in the `Authorization` header (`Bearer <key>` works too). See the
`bruno/` collection; set `api_key` in its environment.

## Development

* `pwsh -File scripts/verify.ps1` runs Ruff, basedpyright, the unit tests, Qodana and SonarQube (see `AGENTS.md`).
* `tests/e2e/tests.py` launches the app and clicks through it (see `tests/e2e/README.md`).
* CI (`.github/workflows/ci.yml`) runs Ruff and the unit tests on Windows for every push.

## License

This project is licensed under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0).