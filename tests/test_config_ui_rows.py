"""The General tab hides its advanced rows by index: pin them by label, so an
inserted row cannot silently hide or show the wrong settings."""

import os

import pytest
from PyQt6.QtWidgets import QApplication, QFormLayout

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def settings_dialog(tmp_path_factory):
    from ui.config_ui import ConfigUI

    app = QApplication.instance() or QApplication([])
    folder = tmp_path_factory.mktemp("cfg")
    dialog = ConfigUI(
        str(folder / "config.json"),
        "config/llm_models.json",
        str(folder / "profiles.json"),
        str(folder / "prompts.json"),
    )
    yield dialog
    dialog.deleteLater()
    app.processEvents()


def _label(layout, row):
    item = layout.itemAt(row, QFormLayout.ItemRole.LabelRole)
    if item and item.widget() and item.widget().text():
        return item.widget().text()
    item = layout.itemAt(row, QFormLayout.ItemRole.SpanningRole)
    return item.widget().text() if item and item.widget() else ""


def test_general_tab_advanced_rows(settings_dialog):
    layout = settings_dialog.app_tab.layout()
    advanced = [
        _label(layout, row)
        for owner, row in settings_dialog._advanced_rows
        if owner is layout
    ]
    assert advanced == [
        "Opacity:",
        "PyCharm Executable Path:",
        "Antigravity IDE Path:",
        "Antigravity Service URL:",
        "Screenshot Interval (s):",
        "Activity Trigger:",
        "Activity Min Delay (s):",
        "Window Tracking:",
        "Screenshot Search:",
        "<b>Semantic Search</b>",
        "Embedding Engine:",
        "Index:",
    ]
