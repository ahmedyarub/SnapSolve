"""PopupWidget — rich Markdown/LaTeX/Mermaid popup overlay."""

import json
import os
import tempfile
from pathlib import Path

from PyQt6.QtCore import QSize, Qt, QTimer, QUrl
from PyQt6.QtWebEngineCore import QWebEngineSettings
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.ui.ide_integration import PopupWebPage
from core.ui.mixins import DraggableWidgetMixin, ResizableWidgetMixin


class PopupWidget(ResizableWidgetMixin, DraggableWidgetMixin, QWidget):
    def __init__(self):
        super().__init__()
        self._init_draggable()
        self._init_resizable(QSize(250, 120))
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._bg_opacity = 0.8
        self.setStyleSheet(
            "background-color: rgba(30, 30, 30, 204); border: 2px solid #555; border-radius: 10px;"
        )

        self.main_layout = QVBoxLayout(self)

        # Top Bar
        self.top_bar = QHBoxLayout()
        self.close_btn = QPushButton("✕")
        self.close_btn.setFixedSize(36, 36)
        self.close_btn.setStyleSheet(
            "QPushButton { background-color: rgba(0, 0, 0, 1); color: white; border: none; font-size: 20px; font-weight: bold; } QPushButton:hover { color: red; }"
        )
        self.close_btn.clicked.connect(self.hide)
        self.top_bar.addStretch()
        self.top_bar.addWidget(self.close_btn)
        self.main_layout.addLayout(self.top_bar)

        # WebEngine View for Markdown/Math — uses custom page for IDE interception
        self.web_view = QWebEngineView()
        self._popup_page = PopupWebPage(self.web_view)
        self.web_view.setPage(self._popup_page)
        web_settings = self.web_view.settings()
        assert web_settings is not None
        web_settings.setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True
        )
        self._popup_page.setBackgroundColor(Qt.GlobalColor.transparent)
        self.web_view.setStyleSheet("background-color: transparent; border: none;")
        self.main_layout.addWidget(self.web_view)

        self.auto_close_timer = QTimer(self)
        self.auto_close_timer.timeout.connect(self.hide)

        self._is_loaded = False
        self._pending_js = []
        self.web_view.loadFinished.connect(self._on_load_finished)

        # Load HTML using a file:// URL to avoid IPC size limits
        _assets_dir = Path(__file__).resolve().parent.parent / "web_assets"
        _popup_html = _assets_dir / "popup.html"
        self.web_view.setUrl(QUrl.fromLocalFile(str(_popup_html)))

    def _on_load_finished(self, _ok: bool):
        self._is_loaded = True
        for js in self._pending_js:
            self._popup_page.runJavaScript(js)
        if self._pending_js:
            self._fit_to_content()
        self._pending_js.clear()

    def apply_opacity(self, opacity: float):
        """Apply opacity to the popup window.

        Because QWebEngineView has an opaque background (#1e1e1e) to prevent
        scrolling shadows, we use setWindowOpacity to make the entire window
        translucent as requested.
        """
        self._bg_opacity = opacity
        self.setStyleSheet(
            "background-color: #1e1e1e; border: 2px solid #555; border-radius: 10px;"
        )
        self.setWindowOpacity(opacity)

    def show_content(self, data):
        text = data.get("text", "")
        auto_close = data.get("auto_close", 5000)
        opacity = data.get("opacity", 0.8)
        is_result = data.get("is_result", False)

        self.apply_opacity(opacity)

        # Safely serialize string for JS injection using json.dumps
        js_text = json.dumps(text)
        js_code = f"updateContent({js_text});"

        # Update via JS evaluation (buffer if page is not yet loaded)
        if self._is_loaded:
            self._popup_page.runJavaScript(js_code)
        else:
            self._pending_js.append(js_code)

        # Width from the text (prose reads better wide); height, and the
        # width code lines need, from the rendered page.
        screen = self._screen_size()
        is_long = is_result and len(text.split()) > 10
        self.resize(int(screen.width() * 0.5) if is_long else 400, self.height())
        self._fit_to_content()
        # Diagrams render after the text: measure again once they have.
        QTimer.singleShot(500, self._fit_to_content)

        if auto_close:
            self.close_btn.hide()
            self.auto_close_timer.start(auto_close)
        else:
            self.close_btn.show()
            self.auto_close_timer.stop()

        self.show()

    @staticmethod
    def _screen_size() -> QSize:
        primary_screen = QApplication.primaryScreen()
        assert primary_screen is not None
        return primary_screen.size()

    def _fit_to_content(self):
        """Size the popup to the rendered answer, within half the screen.

        The size can't be told from the text: five lines of code are nine
        "words" and got a box two lines high.
        """
        if self._is_loaded:
            self._popup_page.runJavaScript("contentSize()", self._apply_content_size)
        else:
            self._apply_content_size(None)

    def _apply_content_size(self, size):
        screen = self._screen_size()
        max_w, max_h = int(screen.width() * 0.5), int(screen.height() * 0.5)
        if isinstance(size, dict):
            chrome_h = self.height() - self.web_view.height()
            w = min(max_w, self.width() + int(size.get("extraWidth", 0)))
            h = min(max_h, max(150, int(size.get("height", 0)) + chrome_h))
        else:
            w, h = self.width(), max(150, self.height())
        self.resize(w, h)
        # Bottom right
        self.move(screen.width() - w - 50, screen.height() - h - 100)

    def load_url(self, url: str):
        self._is_loaded = False
        primary_screen = QApplication.primaryScreen()
        assert primary_screen is not None
        screen = primary_screen.size()
        w, h = int(screen.width() * 0.6), int(screen.height() * 0.6)
        x = (screen.width() - w) // 2
        y = (screen.height() - h) // 2
        self.setGeometry(x, y, w, h)

        self.web_view.setUrl(QUrl(url))
        self.show()
        self.raise_()
        self.activateWindow()

    def capture_full_page_screenshot(self):
        """Capture the full web view content as a PNG and send to remote control server."""
        import logging

        logger = logging.getLogger(__name__)

        def on_size_eval(size_data):
            width = self.width()  # Keep current width to avoid text reflow
            content_height = size_data.get("height", self.height())

            # Account for layout margins and the top bar's height
            extra_height = self.height() - self.web_view.height()
            total_height = content_height + extra_height + 20  # Add some padding

            original_size = self.size()

            # Force size past screen limits
            self.setFixedSize(width, int(total_height))

            # Wait longer for Chromium to reflow and repaint the larger surface
            QTimer.singleShot(600, lambda: capture_now(original_size))

        def capture_now(original_size):
            pixmap = self.grab()

            # Restore normal resizing
            self.setMinimumSize(0, 0)
            self.setMaximumSize(16777215, 16777215)
            self.resize(original_size)

            try:
                fd, temp_path = tempfile.mkstemp(
                    suffix=".png", prefix="snapsolve_response_"
                )
                os.close(fd)
                pixmap.save(temp_path, "PNG")

                from core.remote_control_server import set_response_image_path

                set_response_image_path(temp_path)
            except Exception as e:
                logger.error(f"Failed to capture and save popup screenshot: {e}")

        # Scroll to top and get the actual scroll dimensions
        self._popup_page.runJavaScript(
            "window.scrollTo(0, 0); ({ width: document.documentElement.scrollWidth, height: Math.max(document.body.scrollHeight, document.documentElement.scrollHeight) })",
            on_size_eval,
        )
