"""scripts/dependency_drift.py: lock vs pip's resolution report."""

import importlib.util
import os

_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "scripts",
    "dependency_drift.py",
)
_spec = importlib.util.spec_from_file_location("dependency_drift", _PATH)
assert _spec is not None and _spec.loader is not None  # a .py path: a source loader
drift = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drift)


def test_read_lock_normalizes_names_and_skips_comments():
    lock = "# header\nPyYAML==6.0.2\nopencv_contrib_python==4.10.0.84\nfoo[bar]==1.0 ; python_version>'3'\n"
    assert drift.read_lock(lock) == {
        "pyyaml": "6.0.2",
        "opencv-contrib-python": "4.10.0.84",
        "foo": "1.0",
    }


def test_compare_lists_changed_added_and_removed():
    report = {
        "install": [
            {"metadata": {"name": "PyYAML", "version": "6.0.2"}},
            {"metadata": {"name": "litellm", "version": "1.113.2"}},
            {"metadata": {"name": "new_pkg", "version": "0.1"}},
        ]
    }
    locked = {"pyyaml": "6.0.2", "litellm": "1.103.11", "paddlex": "3.8.0"}
    diff = drift.compare(locked, drift.read_report(report))
    assert diff == {
        "changed": [("litellm", "1.103.11", "1.113.2")],
        "added": [("new-pkg", "0.1")],
        "removed": [("paddlex", "3.8.0")],
    }
    text = drift.to_markdown(diff)
    assert "| litellm | 1.103.11 | 1.113.2 |" in text
    assert drift.to_markdown({"changed": [], "added": [], "removed": []}).startswith(
        "The upgrade resolves"
    )
