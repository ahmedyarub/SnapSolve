"""Replay a session's prompts against several models and report side by side.

Each interaction's stored prompt is sent again, without chat history, to every
chosen model; screenshots go along only for interactions that were answered
from the image itself (no OCR text). The report, an HTML page in
``sessions/<id>/comparisons/``, shows the original answer and each model's
answer with its time, plus a summary per model.

Models are ``engine:model`` slots, e.g. ``claude-code:claude-opus-5-5``. The
default pair is Claude Opus 5.5 and Claude Sonnet 5.5 on the Claude
subscription.
"""

import concurrent.futures
import html
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from core.sessions.store import read_session, session_dir_path

DEFAULT_SLOTS = ("claude-code:claude-opus-5-5", "claude-code:claude-sonnet-5-5")


def parse_slot(slot: str) -> tuple[str, str]:
    """``"engine:model"`` -> ``(engine, model)``; the model may contain colons."""
    engine, sep, model = slot.partition(":")
    if not sep or not engine or not model:
        raise ValueError(f"Expected engine:model, got {slot!r}")
    return engine, model


@dataclass
class Answer:
    text: str = ""
    seconds: float = 0.0
    error: str = ""


@dataclass
class Row:
    index: int
    prompt: str
    original: str
    image: str | None
    answers: dict[str, Answer] = field(default_factory=dict)


def _rows(session_id: str, limit: int | None) -> list[Row]:
    data = read_session(session_id)
    if not data:
        raise ValueError(f"No session {session_id}")
    rows = []
    for i, item in enumerate(data.get("history", [])):
        prompt = (item.get("prompt") or "").strip()
        if not prompt:
            continue
        images = item.get("image") or []
        if isinstance(images, str):
            images = [images]
        # Attach the screenshot only where the model read it itself (no OCR text).
        image = None
        if images and not item.get("extracted_text"):
            path = os.path.join(session_dir_path(session_id), images[0])
            image = path if os.path.isfile(path) else None
        rows.append(Row(i, prompt, item.get("response") or "", image))
        if limit and len(rows) >= limit:
            break
    return rows


def _ask(engine, row: Row, cancel: threading.Event | None) -> Answer:
    from core.llm.errors import LLMError
    from core.sinks.collect import CollectSink

    start = time.monotonic()
    try:
        text = engine.generate(
            row.prompt,
            image_path=row.image,
            enable_chat_sessions=False,
            sink=CollectSink(),
            is_main=False,
            cancel_event=cancel,
        )
        return Answer(text.strip(), time.monotonic() - start)
    except LLMError as e:
        return Answer("", time.monotonic() - start, str(e))


def replay(
    session_id: str,
    slots: list[str],
    config: dict,
    limit: int | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
) -> list[Row]:
    """Every prompt of the session, answered by every slot (slots in parallel)."""
    from app.engine_init import create_llm_engine

    engines = {}
    for slot in slots:
        engine_type, model = parse_slot(slot)
        engines[slot] = create_llm_engine(engine_type, model, config, None)
    rows = _rows(session_id, limit)
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(slots)) as pool:
        for done, row in enumerate(rows, 1):
            if cancel and cancel.is_set():
                break
            futures = {s: pool.submit(_ask, e, row, cancel) for s, e in engines.items()}
            row.answers = {s: f.result() for s, f in futures.items()}
            if on_progress:
                on_progress(done, len(rows))
    return rows


def summary(rows: list[Row], slots: list[str]) -> dict[str, dict[str, float]]:
    """Per slot: answered, failed, mean seconds and mean answer length."""
    result = {}
    for slot in slots:
        answers = [r.answers[slot] for r in rows if slot in r.answers]
        ok = [a for a in answers if not a.error]
        result[slot] = {
            "answered": len(ok),
            "failed": len(answers) - len(ok),
            "mean_seconds": sum(a.seconds for a in ok) / len(ok) if ok else 0.0,
            "mean_chars": sum(len(a.text) for a in ok) / len(ok) if ok else 0.0,
        }
    return result


_STYLE = """
body { font-family: Segoe UI, sans-serif; background: #1e2127; color: #abb2bf; margin: 24px; }
h1, h2 { color: #e5c07b; } table { border-collapse: collapse; width: 100%; margin-bottom: 24px; }
th, td { border: 1px solid #3e4451; padding: 8px; vertical-align: top; text-align: left; }
th { background: #282c34; color: #61afef; } pre { white-space: pre-wrap; margin: 0; font-family: inherit; }
.prompt { color: #98c379; } .error { color: #e06c75; } .time { color: #636d83; font-size: 12px; }
"""


def render_html(session_id: str, slots: list[str], rows: list[Row]) -> str:
    esc = html.escape
    out = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'>",
        f"<title>Model comparison {esc(session_id)}</title><style>{_STYLE}</style></head><body>",
        f"<h1>Model comparison</h1><p>Session {esc(session_id)}, "
        f"{datetime.now():%Y-%m-%d %H:%M}. Each prompt was sent again without chat history.</p>",
        "<h2>Summary</h2><table><tr><th>Model</th><th>Answered</th><th>Failed</th>"
        "<th>Mean time</th><th>Mean length</th></tr>",
    ]
    for slot, s in summary(rows, slots).items():
        out.append(
            f"<tr><td>{esc(slot)}</td><td>{s['answered']}</td><td>{s['failed']}</td>"
            f"<td>{s['mean_seconds']:.1f} s</td><td>{s['mean_chars']:.0f} chars</td></tr>"
        )
    out.append("</table><h2>Answers</h2><table><tr><th>#</th><th>Original</th>")
    out += [f"<th>{esc(slot)}</th>" for slot in slots]
    out.append("</tr>")
    for row in rows:
        out.append(
            f"<tr><td colspan='{len(slots) + 2}' class='prompt'><pre>"
            f"#{row.index + 1}{' (with screenshot)' if row.image else ''}: "
            f"{esc(row.prompt)}</pre></td></tr>"
        )
        out.append(f"<tr><td></td><td><pre>{esc(row.original)}</pre></td>")
        for slot in slots:
            a = row.answers.get(slot, Answer(error="not run"))
            body = (
                f"<pre class='error'>{esc(a.error)}</pre>"
                if a.error
                else f"<pre>{esc(a.text)}</pre>"
            )
            out.append(f"<td>{body}<div class='time'>{a.seconds:.1f} s</div></td>")
        out.append("</tr>")
    out.append("</table></body></html>")
    return "\n".join(out)


def write_report(session_id: str, slots: list[str], rows: list[Row]) -> str:
    """Save the HTML report in the session folder; returns its path."""
    folder = os.path.join(session_dir_path(session_id), "comparisons")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{datetime.now():%Y-%m-%d_%H-%M-%S}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(render_html(session_id, slots, rows))
    return path
