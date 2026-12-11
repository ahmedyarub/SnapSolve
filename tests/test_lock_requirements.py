"""scripts/lock_requirements.py must lock what an install really pulls in."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "lock_requirements.py"
_spec = importlib.util.spec_from_file_location("lock_requirements", _SCRIPT)
assert _spec is not None and _spec.loader is not None  # a .py path: a source loader
lock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lock)

PADDLEX = SimpleNamespace(
    requires=[
        "numpy",
        'opencv-contrib-python==4.10.0.84; extra == "ocr-core"',
        'pandas; extra == "serving"',
        'pywin32; sys_platform == "nonexistent"',
    ]
)


def test_requires_skips_extras_nobody_asked_for():
    assert lock._requires(PADDLEX, {""}) == [("numpy", frozenset())]


def test_requires_follows_requested_extras():
    # paddleocr asks for paddlex[ocr-core]; its OpenCV build is installed, so locked.
    names = [name for name, _ in lock._requires(PADDLEX, {"", "ocr-core"})]
    assert names == ["numpy", "opencv-contrib-python"]


def test_top_level_keeps_extras(tmp_path):
    req = tmp_path / "requirements.txt"
    req.write_text("# comment\nPaddleX[OCR-Core]>=3  # inline\n\nwebsockets>=13\n")
    assert lock._top_level(req) == [
        ("paddlex", frozenset({"ocr-core"})),
        ("websockets", frozenset()),
    ]
