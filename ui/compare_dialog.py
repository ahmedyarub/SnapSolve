"""Session Browser: replay a session's prompts against chosen models."""

import threading
from typing import Any, cast

from PyQt6.QtCore import QObject, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QMessageBox,
    QProgressDialog,
    QWidget,
)

from app.config_validation import load_models_data
from core import model_compare
from core.ui.signals import pyqt_signal

SLOT_COUNT = 3


class _Relay(QObject):
    """Carries progress and the result from the worker thread to the GUI."""

    step = pyqt_signal(int, int)
    finished = pyqt_signal(str, str)  # report path, error


def model_choices(models_data: dict) -> list[tuple[str, str]]:
    """``(label, "engine:model")`` for every registered model."""
    return [
        (f"{m.get('name', m['id'])} ({engine})", f"{engine}:{m['id']}")
        for engine, models in models_data.items()
        for m in models
    ]


class CompareModelsDialog(QDialog):
    """Pick up to three models; the default pair is Claude Opus and Sonnet."""

    def __init__(self, session_id: str, prompt_count: int, parent: QWidget | None):
        super().__init__(parent)
        self.session_id = session_id
        self.setWindowTitle("Compare Models")
        layout = QFormLayout(self)
        layout.addRow(
            QLabel(
                f"Send this session's {prompt_count} prompts again to each model "
                "(one call per prompt and model) and open a side-by-side report."
            )
        )
        choices = model_choices(load_models_data())
        self.combos: list[QComboBox] = []
        for i in range(SLOT_COUNT):
            combo = QComboBox()
            if i >= 2:
                combo.addItem("(none)", "")
            for label, slot in choices:
                combo.addItem(label, slot)
            if i < len(model_compare.DEFAULT_SLOTS):
                index = combo.findData(model_compare.DEFAULT_SLOTS[i])
                if index >= 0:
                    combo.setCurrentIndex(index)
            self.combos.append(combo)
            layout.addRow(f"Model {i + 1}:", combo)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def slots(self) -> list[str]:
        chosen = [c.currentData() for c in self.combos if c.currentData()]
        return list(dict.fromkeys(chosen))  # drop repeats, keep order


def run_comparison(parent: QWidget, session_id: str, prompt_count: int) -> None:
    """Ask for the models, replay in the background, then open the report."""
    if not prompt_count:
        QMessageBox.information(
            parent, "Compare Models", "This session has no prompts."
        )
        return
    dialog = CompareModelsDialog(session_id, prompt_count, parent)
    if not dialog.exec():
        return
    slots = dialog.slots()
    if len(slots) < 2:
        QMessageBox.warning(parent, "Compare Models", "Pick at least two models.")
        return

    from config.settings import load_config

    progress = QProgressDialog(
        "Asking the models...", "Cancel", 0, prompt_count, parent
    )
    progress.setWindowTitle("Compare Models")
    cancel = threading.Event()
    progress.canceled.connect(cancel.set)
    # PyQt6 6.12 stubs type parent as typing.Self
    relay = _Relay(cast(Any, progress))

    def on_step(done: int, total: int) -> None:
        progress.setMaximum(total)
        progress.setValue(done)
        progress.setLabelText(f"Answered {done} of {total} prompts...")

    def on_finished(path: str, error: str) -> None:
        progress.close()
        if error:
            QMessageBox.warning(parent, "Compare Models", error)
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    relay.step.connect(on_step)
    relay.finished.connect(on_finished)

    def work() -> None:
        try:
            rows = model_compare.replay(
                session_id,
                slots,
                load_config(),
                on_progress=relay.step.emit,
                cancel=cancel,
            )
            relay.finished.emit(model_compare.write_report(session_id, slots, rows), "")
        except Exception as e:  # shown to the user; the worker must not die silently
            relay.finished.emit("", f"The comparison failed: {e}")

    progress.show()
    threading.Thread(target=work, daemon=True, name="compare-models").start()
