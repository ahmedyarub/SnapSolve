"""Text of the UI elements inside a screen rectangle, through Windows UI Automation.

The text apps expose for accessibility (browsers, Office, Qt, WinUI, Electron):
exact, with no OCR errors and no GPU. Apps that draw their own pixels (games,
remote desktops, pictures, videos) expose little or nothing there, and the
caller falls back to OCR. Password fields are never read.

Text counts only when hit-testing finds it on top at its own position: apps
keep hidden panes and covered windows in their accessibility tree. When too
many pieces fail that check (Electron apps often hit-test only to the page),
the reading is not trusted and OCR is used.
"""

import logging
import os
import sys
import threading
import time

logger = logging.getLogger(__name__)

# A reading shorter than this is treated as empty, so OCR is used instead.
MIN_CHARS = 20
# Elements walked per window, which bounds the time spent on huge pages.
MAX_ELEMENTS = 5000
_MAX_DEPTH = 80
# Share of the pieces that must pass the visibility check to trust the reading.
MIN_VISIBLE_SHARE = 0.75


def _center_inside(rect, region) -> bool:
    x0, y0, x1, y1 = region
    cx = (rect.left + rect.right) / 2
    cy = (rect.top + rect.bottom) / 2
    return x0 <= cx <= x1 and y0 <= cy <= y1


def assemble_lines(pieces: list[tuple[int, int, int, str]]) -> str:
    """``(top, bottom, left, text)`` pieces as lines in reading order.

    Pieces whose vertical centres are within half a line of each other share a
    line, joined left to right. A piece repeating the one before it (a parent
    and its child often carry the same name) is dropped.
    """
    lines: list[list[tuple[int, str]]] = []
    line_centres: list[float] = []
    line_heights: list[int] = []
    for top, bottom, left, text in sorted(pieces):
        centre, height = (top + bottom) / 2, max(bottom - top, 1)
        if lines and abs(centre - line_centres[-1]) < min(height, line_heights[-1]) / 2:
            lines[-1].append((left, text))
        else:
            lines.append([(left, text)])
            line_centres.append(centre)
            line_heights.append(height)
    out: list[str] = []
    for line in lines:
        words: list[str] = []
        for _, text in sorted(line):
            if not words or words[-1] != text:
                words.append(text)
        joined = " ".join(words)
        if not out or out[-1] != joined:
            out.append(joined)
    return "\n".join(out)


def _windows_at(auto, region) -> list:
    """Top-level windows under the region (centre and inner corners), not ours."""
    x0, y0, x1, y1 = region
    dx, dy = (x1 - x0) // 4, (y1 - y0) // 4
    points = [
        ((x0 + x1) // 2, (y0 + y1) // 2),
        (x0 + dx, y0 + dy),
        (x1 - dx, y0 + dy),
        (x0 + dx, y1 - dy),
        (x1 - dx, y1 - dy),
    ]
    found: dict[int, object] = {}
    for x, y in points:
        control = auto.ControlFromPoint(x, y)
        top = control.GetTopLevelControl() if control else None
        if top is None or top.ProcessId == os.getpid():
            continue
        found.setdefault(top.NativeWindowHandle, top)
    return list(found.values())


def _on_top(auto, control, rect) -> bool:
    """True when the element hit at the centre of ``rect`` is ``control`` or
    a child of it (not something covering it, nor just the page around it)."""
    hit = auto.ControlFromPoint(
        (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
    )
    for _ in range(3):
        if hit is None:
            return False
        if auto.ControlsAreSame(hit, control):
            return True
        hit = hit.GetParentControl()
    return False


def _piece(auto, control, region):
    """``(top, bottom, left, text)`` for a visible text element in the region."""
    kind = control.ControlTypeName
    if kind not in ("TextControl", "EditControl"):
        return None
    rect = control.BoundingRectangle
    if rect.width() <= 0 or control.IsOffscreen or not _center_inside(rect, region):
        return None
    if kind == "TextControl":
        text = control.Name
    elif control.IsPassword:
        return None
    else:
        pattern = control.GetPattern(auto.PatternId.ValuePattern)
        text = pattern.Value if pattern else ""
    text = " ".join((text or "").split())
    if not text:
        return None
    return (rect.top, rect.bottom, rect.left, text), _on_top(auto, control, rect)


def read_region(
    region: tuple[int, int, int, int], cancel_event: threading.Event | None = None
) -> str:
    """The UI text inside ``region`` (screen pixels), or "" when there is too
    little of it to trust (then use OCR)."""
    if sys.platform != "win32":
        return ""
    try:
        import uiautomation as auto
    except ImportError:
        logger.warning("uiautomation is not installed; reading the screen with OCR")
        return ""

    started = time.perf_counter()
    pieces: list[tuple[int, int, int, str]] = []
    hidden = 0
    try:
        with auto.UIAutomationInitializerInThread():
            for window in _windows_at(auto, region):
                walked = 0
                for control, _depth in auto.WalkControl(window, maxDepth=_MAX_DEPTH):
                    walked += 1
                    if walked > MAX_ELEMENTS or (
                        cancel_event and cancel_event.is_set()
                    ):
                        break
                    try:
                        found = _piece(auto, control, region)
                    except Exception:  # an element that went away mid-walk
                        continue
                    if found:
                        piece, visible = found
                        if visible:
                            pieces.append(piece)
                        else:
                            hidden += 1
    except Exception:
        logger.exception("Reading the UI text failed; using OCR")
        return ""

    text = assemble_lines(pieces)
    trusted = len(pieces) >= MIN_VISIBLE_SHARE * (len(pieces) + hidden)
    logger.info(
        "UI text: %d characters from %d visible elements (%d hidden or "
        "unverifiable) in %.2f s%s",
        len(text),
        len(pieces),
        hidden,
        time.perf_counter() - started,
        "" if trusted else "; not trusted",
    )
    return text if trusted and len(text) >= MIN_CHARS else ""
