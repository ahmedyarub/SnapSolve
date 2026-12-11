"""Screen text read from the apps (UI Automation) before OCR."""

import contextlib
import sys

import pytest

from core.sources import ui_text
from core.sources.ocr.base import OCREngine
from core.sources.screenshot import ScreenshotSource
from core.sources.ui_text import assemble_lines


def test_pieces_become_lines_in_reading_order():
    pieces = [
        (40, 60, 300, "world"),
        (10, 30, 10, "Title"),
        (42, 58, 10, "Hello"),
        (42, 58, 10, "Hello"),  # a parent repeating its child
        (80, 100, 10, "Last line"),
    ]
    assert assemble_lines(pieces) == "Title\nHello world\nLast line"


class _OCR(OCREngine):
    def __init__(self):
        self.calls = 0

    def extract_text(self, image_path, status_callback=None, cancel_event=None):
        self.calls += 1
        return "from OCR"


@pytest.fixture
def source(monkeypatch):
    src = ScreenshotSource(_OCR())
    monkeypatch.setattr(src, "_capture", lambda coords, cancel_event=None: "x.png")
    monkeypatch.setattr(ScreenshotSource, "read_ui_text", True)
    return src


def test_ui_text_is_used_when_the_apps_expose_enough(source, monkeypatch):
    monkeypatch.setattr(ui_text, "read_region", lambda region, cancel: "exact app text")
    assert source.get_text(coords=[0, 0, 100, 100]) == "exact app text"
    assert source.ocr_engine.calls == 0


def test_ocr_is_used_when_the_apps_expose_too_little(source, monkeypatch):
    monkeypatch.setattr(ui_text, "read_region", lambda region, cancel: "")
    assert source.get_text(coords=[0, 0, 100, 100]) == "from OCR"
    assert source.ocr_engine.calls == 1


def test_setting_off_goes_straight_to_ocr(source, monkeypatch):
    monkeypatch.setattr(ScreenshotSource, "read_ui_text", False)
    monkeypatch.setattr(ui_text, "read_region", pytest.fail)
    assert source.get_text(coords=[0, 0, 100, 100]) == "from OCR"


def test_other_platforms_read_nothing(monkeypatch):
    monkeypatch.setattr(ui_text.sys, "platform", "linux")
    assert ui_text.read_region((0, 0, 10, 10)) == ""


class _Rect:
    def __init__(self, left, top, right, bottom):
        self.left, self.top, self.right, self.bottom = left, top, right, bottom

    def width(self):
        return self.right - self.left


class _Control:
    def __init__(self, name, rect, kind="TextControl", on_top=True, parent=None):
        self.Name, self.BoundingRectangle = name, _Rect(*rect)
        self.ControlTypeName, self.on_top, self.parent = kind, on_top, parent
        self.IsOffscreen = self.IsPassword = False
        self.ProcessId, self.NativeWindowHandle = -1, 1

    def GetTopLevelControl(self):
        return _WINDOW

    def GetParentControl(self):
        return self.parent


_WINDOW = _Control("window", (0, 0, 1000, 1000), kind="WindowControl")


class _FakeAutomation:
    """UI Automation over a flat list of text controls. Hit-testing finds a
    control only where it is on top; elsewhere it finds the page."""

    def __init__(self, controls):
        self.controls = controls

    @staticmethod
    def UIAutomationInitializerInThread():
        return contextlib.nullcontext()

    def ControlFromPoint(self, x, y):
        for c in self.controls:
            r = c.BoundingRectangle
            if c.on_top and r.left <= x <= r.right and r.top <= y <= r.bottom:
                return c
        return _WINDOW

    def WalkControl(self, window, maxDepth):
        return [(c, 1) for c in self.controls]

    @staticmethod
    def ControlsAreSame(a, b):
        return a is b


def _read(monkeypatch, controls):
    monkeypatch.setitem(sys.modules, "uiautomation", _FakeAutomation(controls))
    monkeypatch.setattr(ui_text.sys, "platform", "win32")
    return ui_text.read_region((0, 0, 1000, 1000))


def test_covered_text_is_left_out(monkeypatch):
    controls = [
        _Control("A line that is really on screen", (10, 10, 500, 30)),
        _Control("Another visible line of text", (10, 40, 500, 60)),
        _Control("Third visible line, still here", (10, 70, 500, 90)),
        _Control("SECRET in a covered pane", (10, 100, 500, 120), on_top=False),
    ]
    text = _read(monkeypatch, controls)
    assert "SECRET" not in text
    assert text.splitlines()[0] == "A line that is really on screen"


def test_reading_is_not_trusted_when_much_cannot_be_verified(monkeypatch):
    controls = [_Control("The only verifiable line of text", (10, 10, 500, 30))] + [
        _Control(f"unverifiable {i}", (10, 40 + 30 * i, 500, 60 + 30 * i), on_top=False)
        for i in range(3)
    ]
    assert _read(monkeypatch, controls) == ""
