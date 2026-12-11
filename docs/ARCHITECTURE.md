# Architecture Overview

This project is structured around a flexible, decoupled pipeline that flows from data extraction to text generation and finally to user presentation.

The primary pipeline follows this sequence: **Source → Enrich Prompt → LLM Engine → Response Sink**.

Internally, this sequence is implemented as a **composable, frame-based pipeline** (inspired by [Pipecat](https://github.com/pipecat-ai/pipecat)). Typed `Frame` dataclasses flow through a chain of `Processor` objects — each performing a single stage of work. The `Pipeline` runner executes processors sequentially with automatic short-circuiting on errors or cancellation. New processing steps (PII filtering, translation, routing) can be added by implementing a `Processor` subclass.

### High-Level Architecture Flowchart

```mermaid
flowchart TD
    User([User Input / Hotkey]) --> Orchestrator[Pipeline Orchestrator]

    subgraph Source Layer
        Orchestrator --> SourceSelector{Source Type}
        SourceSelector --> Text[Text Source]
        SourceSelector --> Screen[Screen Capture]
        SourceSelector --> Audio[Audio Input]
        Screen --> OCR{OCR Enabled?}
        OCR -- Yes --> Extract[Extract Text]
        OCR -- No --> Raw[Raw Image]
        Audio --> Transcribe[Speech Recognition]
    end

    subgraph Enrichment Layer
        Text --> Enrich[Enrich Prompt]
        Extract --> Enrich
        Raw --> Enrich
        Transcribe --> Enrich
        Config[(Config & Prompts)] -.-> Enrich
        Session[(Chat History)] -.-> Enrich
    end

    subgraph LLM Layer
        Enrich --> MainLLM[Main Engine]
        Enrich --> FallbackLLM[Fallback Engine]
    end

    subgraph Sink Layer
        MainLLM --> Sinks[Concurrent Sink Wrapper]
        FallbackLLM --> Sinks
        Sinks --> Popup[PyQt6 Popup Sink]
        Sinks --> AudioOut[TTS Audio Sink]
    end

    Popup --> Output([User Output])
    AudioOut --> Output
```

### Execution Sequence Diagram

```mermaid
sequenceDiagram
    actor User
    participant Hotkey as Keyboard Listener (Background Thread)
    participant UI as PyQt6 Main UI Thread
    participant Pipe as Pipeline Orchestrator
    participant Source as Capture & OCR
    participant LLM as LLM Engine(s)
    participant Sink as Sinks (Popup/Audio)

    User->>Hotkey: Presses Capture Shortcut
    Hotkey->>Pipe: Trigger Capture Event
    activate Pipe
    Pipe->>Source: get_image() / get_text() / start_recording()
    activate Source
    
    alt Image Source
        Source-->>Pipe: Return Image/Text
    else Audio Source
        Source->>Source: Record Audio
        User->>Source: Stop Recording
        Source->>Source: Transcribe Audio
        Source-->>Pipe: Return Transcribed Text
    else Text Source
        Source-->>Pipe: Return Text
    end
    
    deactivate Source

    Pipe->>LLM: stream_response(data)
    activate LLM

    loop Every Chunk
        LLM-->>Sink: process_chunk()
        Sink->>UI: QTimer.singleShot(render_markdown)
        UI-->>User: Visual Update
    end

    LLM-->>Pipe: Streaming Complete
    deactivate LLM
    Pipe->>Sink: finalize()
    Sink->>UI: QTimer.singleShot(finalize_ui)
    deactivate Pipe
```

## 1. Source (`core/sources/`)
The Source is responsible for capturing the initial raw data.
*   **Multiple Source Types:**
    *   **TextSource:** Direct text input from the control panel.
    *   **ScreenshotSource:** Screen capture using coordinate selection.
    *   **SoundSource:** Audio recording with speech recognition — a thin orchestrator that delegates to three focused modules:
        *   `whisperlive_manager.py` — WhisperLive service lifecycle (start, health check, warmup, cleanup).
        *   `audio_recorder.py` — Device discovery, mic/loopback capture workers, volume metering, audio enhancement integration.
        *   `transcription.py` — WhisperLive client management, real-time segment callbacks, utterance finalization, translation processing, and Google STT fallback.
*   **OCR Integration (`core/sources/ocr/`):** If a local OCR engine (like PaddleOCR) or remote OCR service is configured, the pipeline attempts to extract text via the source's `get_text()` method.
*   **Speech Recognition:** The SoundSource uses WhisperLive for real-time transcription and Google Speech-to-Text as a fallback.
*   If OCR is disabled or fails, the pipeline falls back to capturing the raw image (`get_image()`), provided the downstream LLM engine supports multimodal inputs.
*   Image OCR extraction is optimized to run only once, regardless of how many LLM models are running concurrently.
*   Audio recording runs in a background thread to avoid blocking the UI during capture.

## 2. Enrich Prompt
Before sending data to the LLM, the application enriches the prompt:
*   **System Prompts:** Specific instructions dictating the structure and tone of the response are appended (configured via `config/prompts.json`).
*   **Chat Session History:** Context from previous queries is retrieved (via `core.session_manager.SessionManager`) and injected. Depending on the engine, this is either stitched directly into the user prompt string (e.g., Ollama) or passed as structured context objects (e.g., Google GenAI API).

## 3. LLM Engine (`core/llm/`)
The Engine layer handles communication with the AI models.
*   **Supported Engines:** `ClaudeCodeEngine` (`claude_code.py`, default, uses the Claude subscription via the `claude` CLI), `GoogleGenAIEngine` (`google_genai.py`), `GeminiCLIEngine` (`gemini_cli.py`), `OllamaEngine` (`ollama.py`), and `AntigravityEngine` (`antigravity.py`).
*   **Concurrency (`ConcurrentSinkWrapper`):** The architecture supports running a primary model and a fallback model concurrently using threading.
    *   Both models are warmed up upon application startup.
    *   If the fallback model begins generating first, its output is streamed to the user.
    *   If and when the main model responds, the fallback's output is abruptly replaced by the primary model's superior response.
    *   In the composable pipeline, this is encapsulated by the `ConcurrentLLMProcessor`.
*   **Streaming:** Engines process responses in chunks, yielding them to the Sink layer line-by-line to enable real-time UI updates.

## 4. Response Sink (`core/sinks/`)
The Sink layer is responsible for taking the generated text and presenting it to the user.
*   **Popup Sink:** Renders the response using a PyQt6 `QWebEngineView` powered by `marked.js`, `KaTeX`, and `Mermaid.js` (`core/output.py`). This enables rich Markdown, LaTeX math, syntax-highlighted code blocks, and diagram rendering, with streaming updates as chunks arrive.
*   **Audio Sink:** A separate daemon thread runs Piper TTS to read the completed response aloud without blocking the UI.

## Directory Structure
*   `core/`: Contains the main logic.
    *   `output.py`: Central UI module (928 lines) — `PopupWidget`, `PanelWidget`, `TextInputWidget`, `SubtitleWidget`, `RecordButton`, `UIManager`, and `UISignals` for thread-safe communication.
    *   `session_manager.py`: Chat session persistence and history management.
    *   `remote_control_server.py`: HTTP server for Android remote control (mouse, actions).
    *   `sources/`: Input sources (`TextSource`, `ScreenshotSource`, `SoundSource`) and a `manager.py` singleton.
    *   `sources/whisperlive_manager.py`: WhisperLive service lifecycle (start, health check, warmup, cleanup).
    *   `sources/audio_recorder.py`: Audio device discovery, mic/loopback recording workers, volume metering.
    *   `sources/transcription.py`: `TranscriptionProcessor` — WhisperLive client management, segment callbacks, utterance finalization.
    *   `sources/audio_processing.py`: `AudioEnhancer` — 3-stage DSP pipeline (highpass filter, noise reduction, loudness normalization).
    *   `sources/ocr/`: OCR engines (`LocalPaddleOCREngine`, `RemotePaddleOCREngine`, `NoOCREngine`) with custom exception hierarchy.
    *   `llm/`: LLM engine implementations (`GoogleGenAIEngine`, `GeminiCLIEngine`, `OllamaEngine`, `AntigravityEngine`).
    *   `sinks/`: Output sinks (`PopupSink`, `AudioSink`, `CompositeSink`).
    *   `pipeline/`: Composable pipeline architecture — `frames.py` (typed data containers), `processors.py` (`Processor` ABC + concrete implementations), `runner.py` (`Pipeline` runner + `build_pipeline()` factory), and `pipeline.py` (legacy `process_pipeline()` adapter + `ConcurrentSinkWrapper`).
*   `ui/`: PyQt6 dialog and overlay components.
    *   `config_ui.py`: Full configuration dialog (`ConfigUI`) with tabs for settings, profiles, shortcuts, warmup, and remote control.
    *   `selector.py`: Screen region selector overlay (`CoordinateSelector`) with DPI-aware coordinates.
    *   `session_browser.py`: Session browser dialog (`SessionBrowserDialog`) for browsing past sessions with prompt/response viewing, renaming, and tagging.
*   `config/`: Configuration files and parsing logic.
    *   `settings.py`: Config loading/saving, profile management, argument parsing, audio device helpers.
    *   `config.json` / `config.sample.json`: Active and sample configuration.
    *   `profiles.json`: Named profiles with engine, model, OCR, and prompt settings.
    *   `prompts.json`: System prompt definitions.
    *   `llm_models.json`: Model registry with capabilities (`supports_ocr`) and announced shutdown dates (`retires`).
*   `services/`: External services.
    *   `ocr_service.py`: FastAPI microservice for remote PaddleOCR.
    *   `whisperlive/`: Git submodule — WhisperLive real-time transcription server.
*   `sessions/`: Serialized JSON files for chat session history, captured images, and transcriptions.
*   `tests/`: Test suites.
    *   `e2e/`: End-to-end tests with image-recognition-based UI automation.
    *   `sanity/`: Standalone sanity check scripts (OCR, audio, WhisperLive warmup).
*   `scripts/`: Verification scripts (`verify.ps1`, `verify.sh`) for linting, formatting, and static analysis.
*   `android_remote_control/`: Companion Android app (Kotlin/Gradle) for remote control via HTTP.
*   `docs/`: Additional documentation (architecture, features, setup guides, roadmap).
*   `main.py`: Application entry point and orchestrator (1359 lines) — initializes Qt, config, engines, UI, hotkeys, and runs the event loop.

## Threading & UI State
*   **PyQt6 Event Loop:** The UI runs on the **main thread** via `QApplication.exec()`. All UI widgets must be accessed from this thread.
*   **Background Threads:** Global hotkeys (via the `keyboard` module), LLM streaming, audio recording, and OCR processing all run in background threads.
*   **Thread Safety:** All UI updates from background threads are dispatched to the main thread using `UISignals` (Qt signals/slots defined in `core/output.py`) or `QTimer.singleShot()`.
