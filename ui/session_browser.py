import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QIcon,
    QKeySequence,
    QPainter,
    QPixmap,
    QShortcut,
)
from PyQt6.QtWebEngineCore import QWebEngineSettings
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStatusBar,
    QTextBrowser,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.output import PopupWebPage
from core.session_manager import SessionManager
from ui.timeline_widget import SessionTimelineWidget

logger = logging.getLogger(__name__)

_PANE_HEADER_HEIGHT = 28


def _screenshot_time(filename: str) -> float | None:
    """When a periodic screenshot was taken, from its ``<stamp>.png`` name."""
    from datetime import datetime

    from core.periodic_screenshots import DATE_FORMAT

    try:
        return datetime.strptime(filename.rsplit(".", 1)[0], DATE_FORMAT).timestamp()
    except ValueError:
        return None


class _CollapsiblePane(QWidget):
    """A widget with a header bar and a collapsible content area.

    When collapsed, the pane shrinks to just the header bar and signals
    the parent splitter to reclaim the freed space.
    """

    def __init__(
        self,
        title: str,
        color: str,
        content_widget: QWidget,
        parent: QWidget | None = None,
    ) -> None:
        # PyQt6 6.12 stubs type parent as typing.Self
        super().__init__(cast(Any, parent))
        self._content_widget = content_widget
        self._collapsed = False
        self._title = title

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.setSpacing(0)

        # Header
        header = QWidget()
        header.setFixedHeight(_PANE_HEADER_HEIGHT)
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(8, 2, 4, 2)
        h_layout.setSpacing(6)

        self._label = QLabel(title)
        self._label.setStyleSheet(
            f"font-size: 13px; font-weight: bold; color: {color};"
            " padding: 2px 0; background: transparent;"
        )
        h_layout.addWidget(self._label)
        h_layout.addStretch()

        self._btn = QPushButton("▼")
        self._btn.setFixedSize(20, 20)
        self._btn.setToolTip("Collapse / Expand")
        self._btn.setStyleSheet("""
            QPushButton {
                background-color: #282c34; color: #8b95a7;
                border: 1px solid #333840; border-radius: 3px;
                font-size: 9px; font-weight: bold;
            }
            QPushButton:hover { background-color: #3e4451; color: #61afef; }
        """)
        self._btn.clicked.connect(self.toggle)
        h_layout.addWidget(self._btn)

        layout.addWidget(header)
        layout.addWidget(content_widget)

    def set_title(self, text: str) -> None:
        self._label.setText(text)

    def toggle(self) -> None:
        self._collapsed = not self._collapsed
        if self._collapsed:
            self._content_widget.hide()
            self.setFixedHeight(_PANE_HEADER_HEIGHT)
            self._btn.setText("▶")
        else:
            self._content_widget.show()
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)  # QWIDGETSIZE_MAX
            self._btn.setText("▼")

    @property
    def collapsed(self) -> bool:
        return self._collapsed


class _ImageLabel(QLabel):
    """A QLabel that correctly scales its pixmap while maintaining aspect ratio,
    without artificially forcing the layout to grow."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(1, 1)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._pixmap: QPixmap | None = None

    # noinspection PyPep8Naming
    def setPixmap(self, p: QPixmap) -> None:
        self._pixmap = p
        self.update()

    # noinspection PyPep8Naming
    def paintEvent(self, event) -> None:
        if self._pixmap and not self._pixmap.isNull():
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

            scaled = self._pixmap.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )

            x = (self.width() - scaled.width()) // 2
            y = (self.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
        else:
            super().paintEvent(event)


class SessionBrowserDialog(QDialog):
    """Maximized dialog for browsing past sessions, prompts, and formatted responses."""

    def __init__(self, parent: QWidget | None = None, selection_mode: bool = False):
        super().__init__(parent)
        self.selection_mode = selection_mode
        title = (
            "Select Session — SnapSolve"
            if selection_mode
            else "Session Browser — SnapSolve"
        )
        self.setWindowTitle(title)

        # Standard window with minimize/maximize/close + always on top
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowStaysOnTopHint
        )

        # Load app icon (same as system tray)
        icon_path = Path(__file__).parent.parent / "assets" / "icon.ico"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        else:
            self.setWindowIcon(QIcon())

        # Instance attributes
        self._sessions_meta: list[dict] = []
        self._loaded_sessions: dict[str, dict] = {}
        self._current_session_id: str | None = None
        self._response_loaded = False
        self._pending_response_js: list = []
        self._response_page: PopupWebPage | None = None
        self.selected_session_id: str | None = None
        self._empty_count: int = 0
        self.btn_delete_empty: QPushButton | None = None
        self.timeline: SessionTimelineWidget | None = None
        self.screenshot_label: QLabel | None = None
        self.screenshot_pane: _CollapsiblePane | None = None
        self.prompt_pane: _CollapsiblePane | None = None
        self.response_pane: _CollapsiblePane | None = None
        self._search_matches: list[dict] = []
        self._current_match_idx: int = -1
        self.search_types = {
            "prompt": True,
            "response": True,
            "transcription": True,
            "app_name": True,
            "screenshot": True,
            "summary": True,
            "tag": True,
        }

        # Build UI
        self._build_ui()
        self._apply_dark_theme()
        self._load_sessions()

    # ------------------------------------------------------------------ #
    #  UI construction
    # ------------------------------------------------------------------ #

    def _build_ui(self):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # --- Filter bar ---
        filter_bar = QHBoxLayout()
        filter_bar.setContentsMargins(12, 8, 12, 4)
        filter_icon = QLabel("🔍")
        filter_icon.setStyleSheet("font-size: 16px; background: transparent;")
        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("Filter by tag or session name…")
        self.filter_input.setClearButtonEnabled(True)
        # Filter once typing pauses, not on every keystroke.
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(250)
        self._filter_timer.timeout.connect(
            lambda: self._apply_filter(self.filter_input.text())
        )
        self.filter_input.textChanged.connect(lambda _text: self._filter_timer.start())
        filter_bar.addWidget(filter_icon)
        filter_bar.addWidget(self.filter_input)

        self.btn_prev_search = QPushButton("<")
        self.btn_next_search = QPushButton(">")
        self.btn_prev_search.setToolTip("Previous match")
        self.btn_next_search.setToolTip("Next match")
        self.btn_prev_search.setEnabled(False)
        self.btn_next_search.setEnabled(False)
        self.btn_prev_search.clicked.connect(self._search_prev)
        self.btn_next_search.clicked.connect(self._search_next)
        self.btn_search_settings = QPushButton("⚙️")
        self.btn_search_settings.setToolTip("Search Configuration")
        self.btn_search_settings.clicked.connect(self._open_search_settings)

        filter_bar.addWidget(self.btn_prev_search)
        filter_bar.addWidget(self.btn_next_search)
        filter_bar.addWidget(self.btn_search_settings)

        # "Delete Empty Sessions" button
        self.btn_delete_empty = QPushButton("🗑️ Delete Empty")
        self.btn_delete_empty.setToolTip(
            "Delete all sessions with no interactions and no screenshots"
        )
        self.btn_delete_empty.setStyleSheet("""
            QPushButton {
                background-color: #3e4451; color: #e06c75; font-weight: bold;
                border: 1px solid #e06c75; border-radius: 4px; padding: 4px 12px;
                font-size: 12px;
            }
            QPushButton:hover { background-color: #4b5263; }
            QPushButton:disabled { color: #636d83; border-color: #636d83; }
        """)
        self.btn_delete_empty.clicked.connect(self._handle_delete_empty_sessions)
        filter_bar.addWidget(self.btn_delete_empty)

        root_layout.addLayout(filter_bar)

        # --- Main horizontal splitter ---
        self.h_splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left: session tree
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(20)
        self.tree.setAnimated(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        self.tree.currentItemChanged.connect(self._on_tree_selection)
        if self.selection_mode:
            self.tree.itemDoubleClicked.connect(self._on_tree_double_click)
        self.h_splitter.addWidget(self.tree)

        # Delete key shortcut
        delete_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.tree)
        delete_shortcut.activated.connect(self._handle_delete_selected)

        # Right: vertical splitter with 3 collapsible panes
        self.v_splitter = QSplitter(Qt.Orientation.Vertical)

        # ── Screenshot pane ──
        self.screenshot_label = _ImageLabel()
        self.screenshot_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.screenshot_label.setStyleSheet(
            "background: #1e1e1e; border: 1px solid #333840; border-radius: 4px;"
        )
        self.screenshot_label.setScaledContents(False)
        self.screenshot_label.setWordWrap(True)
        self.screenshot_label.setText(
            '<span style="color:#636d83; font-style:italic;">'
            "Select a screenshot from the timeline</span>"
        )
        self.screenshot_pane = _CollapsiblePane(
            "📸 Screenshot", "#d19a66", self.screenshot_label
        )
        self.v_splitter.addWidget(self.screenshot_pane)

        # ── Prompt pane ──
        self.prompt_view = QTextBrowser()
        self.prompt_view.setOpenLinks(False)
        self.prompt_view.anchorClicked.connect(QDesktopServices.openUrl)
        self.prompt_view.setReadOnly(True)
        self.prompt_pane = _CollapsiblePane("📝 Prompt", "#61afef", self.prompt_view)
        self.v_splitter.addWidget(self.prompt_pane)

        # ── Response pane ──
        response_wrapper = QWidget()
        response_wrapper_layout = QVBoxLayout(response_wrapper)
        response_wrapper_layout.setContentsMargins(0, 0, 0, 0)
        response_wrapper_layout.setSpacing(0)
        self.response_view = QWebEngineView()
        self._response_page = PopupWebPage(self.response_view)
        self.response_view.setPage(self._response_page)
        response_settings = self.response_view.settings()
        assert response_settings is not None
        response_settings.setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True
        )
        self._response_page.setBackgroundColor(QColor(30, 30, 30))
        self.response_view.loadFinished.connect(self._on_response_loaded)
        response_wrapper_layout.addWidget(self.response_view)
        self.response_pane = _CollapsiblePane(
            "💬 Response", "#98c379", response_wrapper
        )
        self.v_splitter.addWidget(self.response_pane)

        # Default split: 25% screenshot, 25% prompt, 50% response
        self.v_splitter.setSizes([200, 200, 400])

        self.h_splitter.addWidget(self.v_splitter)

        # Default split: 30% tree, 70% content
        self.h_splitter.setSizes([350, 850])

        # --- Outer vertical splitter: content area (tree + panels) ---
        self.outer_v_splitter = QSplitter(Qt.Orientation.Vertical)
        self.outer_v_splitter.addWidget(self.h_splitter)

        root_layout.addWidget(self.outer_v_splitter, stretch=1)

        # Timeline widget (fixed height, not inside the splitter)
        self.timeline = SessionTimelineWidget()
        self.timeline.screenshotSelected.connect(self._on_timeline_screenshot_selected)
        self.timeline.interactionSelected.connect(
            self._on_timeline_interaction_selected
        )
        root_layout.addWidget(self.timeline)

        # --- Status bar and Optional Select Button ---
        bottom_layout = QHBoxLayout()
        bottom_layout.setContentsMargins(0, 0, 0, 0)

        self.status_bar = QStatusBar()
        self.status_bar.setStyleSheet(
            "QStatusBar { background: #21252b; color: #636d83; font-size: 12px;"
            " border-top: 1px solid #333840; padding: 2px 8px; }"
        )
        bottom_layout.addWidget(self.status_bar, stretch=1)

        # Progress of the automatic re-index (core.sessions.index).
        self._reindex_label = QLabel()
        self._reindex_label.setStyleSheet("color: #e5c07b; background: transparent;")
        self._reindex_label.hide()
        self.status_bar.addPermanentWidget(self._reindex_label)
        self._reindex_was_running = False
        self._reindex_timer = QTimer(self)
        self._reindex_timer.setInterval(1000)
        self._reindex_timer.timeout.connect(self._show_reindex_progress)
        self._reindex_timer.start()
        self._show_reindex_progress()

        self.btn_webhook = QPushButton("🚀 Trigger Webhook")
        self.btn_webhook.setStyleSheet("""
            QPushButton {
                background-color: #3e4451; color: #61afef; font-weight: bold;
                border: 1px solid #61afef; border-radius: 4px; padding: 4px 12px; margin: 2px;
            }
            QPushButton:hover { background-color: #4b5263; }
            QPushButton:disabled { color: #636d83; border-color: #636d83; }
        """)
        self.btn_webhook.setEnabled(False)
        self.btn_webhook.clicked.connect(self._handle_trigger_webhook)
        self.btn_webhook.setToolTip("Send this session to the configured webhook URL")
        bottom_layout.addWidget(self.btn_webhook)

        self.btn_export = QPushButton("💾 Export…")
        self.btn_export.setStyleSheet(self.btn_webhook.styleSheet())
        self.btn_export.setEnabled(False)
        self.btn_export.clicked.connect(self._handle_export)
        self.btn_export.setToolTip("Save this session as Markdown or JSON")
        bottom_layout.addWidget(self.btn_export)

        self.btn_compare = QPushButton("⚖ Compare Models…")
        self.btn_compare.setStyleSheet(self.btn_webhook.styleSheet())
        self.btn_compare.setEnabled(False)
        self.btn_compare.clicked.connect(self._handle_compare)
        self.btn_compare.setToolTip(
            "Ask other models this session's prompts again and compare the answers"
        )
        bottom_layout.addWidget(self.btn_compare)

        if self.selection_mode:
            self.btn_select = QPushButton("✔️ Select Session")
            self.btn_select.setStyleSheet("""
                QPushButton {
                    background-color: #61afef; color: #282c34; font-weight: bold;
                    border: none; border-radius: 4px; padding: 6px 16px; margin: 4px;
                }
                QPushButton:hover { background-color: #528bff; }
                QPushButton:disabled { background-color: #3e4451; color: #abb2bf; }
            """)
            self.btn_select.setEnabled(False)
            self.btn_select.clicked.connect(self._accept_selection)
            bottom_layout.addWidget(self.btn_select)

        root_layout.addLayout(bottom_layout)

        # Load the popup.html for response rendering
        assets_dir = Path(__file__).parent.parent / "core" / "web_assets"
        popup_html = assets_dir / "popup.html"
        self.response_view.setUrl(QUrl.fromLocalFile(str(popup_html)))

    def _open_search_settings(self):
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu { background-color: #21252b; color: #abb2bf; border: 1px solid #333840; }
            QMenu::item { padding: 4px 20px 4px 24px; }
            QMenu::indicator { width: 13px; height: 13px; }
        """)

        for key, display in [
            ("prompt", "Search Prompts"),
            ("response", "Search Responses"),
            ("transcription", "Search Transcriptions"),
            ("app_name", "Search App Names"),
            ("screenshot", "Search Screenshot Descriptions"),
            ("summary", "Search Summaries"),
            ("tag", "Search Tags"),
        ]:
            action = menu.addAction(display)
            assert action is not None
            action.setCheckable(True)
            action.setChecked(self.search_types.get(key, True))
            action.triggered.connect(
                lambda checked, k=key: self._toggle_search_type(k, checked)
            )

        menu.exec(
            self.btn_search_settings.mapToGlobal(
                self.btn_search_settings.rect().bottomLeft()
            )
        )

    def _handle_trigger_webhook(self):
        if not self._current_session_id:
            return

        from config.settings import load_config
        from core.webhook import trigger_webhook

        config = load_config()
        webhook_url = config.get("webhook_url", "").strip()

        if not webhook_url:
            QMessageBox.warning(
                self,
                "Webhook Not Configured",
                "Please configure a Webhook URL in the application settings first.",
            )
            return

        trigger_webhook(config, self._current_session_id)
        self.status_bar.showMessage("Webhook triggered manually.", 3000)

    def _handle_compare(self):
        """Replay the selected session's prompts against chosen models."""
        if not self._current_session_id:
            return
        from ui.compare_dialog import run_comparison

        data = self._get_session_data(self._current_session_id) or {}
        prompts = sum(
            1 for h in data.get("history", []) if (h.get("prompt") or "").strip()
        )
        run_comparison(self, self._current_session_id, prompts)

    def _handle_export(self):
        """Save the selected session as Markdown or JSON."""
        if not self._current_session_id:
            return
        from core.sessions.export import export_session

        path, chosen_filter = QFileDialog.getSaveFileName(
            self,
            "Export session",
            f"session-{self._current_session_id[:8]}.md",
            "Markdown (*.md);;JSON (*.json)",
        )
        if not path:
            return
        fmt = (
            "json"
            if path.lower().endswith(".json") or "JSON" in chosen_filter
            else "md"
        )
        content = export_session(self._current_session_id, fmt)
        if content is None:
            QMessageBox.warning(self, "Export", "This session no longer exists.")
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
        except OSError as e:
            QMessageBox.warning(self, "Export", f"Could not save the file:\n{e}")
            return
        self.status_bar.showMessage(f"Exported to {path}", 5000)

    def _toggle_search_type(self, key: str, checked: bool):
        self.search_types[key] = checked
        self._apply_filter(self.filter_input.text())

    # ------------------------------------------------------------------ #
    #  Dark theme
    # ------------------------------------------------------------------ #

    def _apply_dark_theme(self):
        self.setStyleSheet("""
            QDialog {
                background-color: #282c34;
                color: #abb2bf;
            }
            QSplitter::handle {
                background-color: #333840;
            }
            QSplitter::handle:horizontal { width: 3px; }
            QSplitter::handle:vertical   { height: 3px; }
            QTreeWidget {
                background-color: #21252b;
                color: #abb2bf;
                border: none;
                font-size: 13px;
                padding: 4px;
            }
            QTreeWidget::item {
                padding: 4px 6px;
                border-radius: 4px;
            }
            QTreeWidget::item:selected {
                background-color: #2c313a;
                color: #e5c07b;
            }
            QTreeWidget::item:hover {
                background-color: #2c313a;
            }
            QTextEdit {
                background-color: #1e2127;
                color: #c8ccd4;
                border: 1px solid #333840;
                border-radius: 6px;
                font-family: 'Consolas', 'Fira Code', 'Courier New', monospace;
                font-size: 13px;
                padding: 8px;
                selection-background-color: #3e4451;
            }
            QLineEdit {
                background-color: #21252b;
                color: #abb2bf;
                border: 1px solid #333840;
                border-radius: 6px;
                padding: 6px 10px;
                font-size: 13px;
                selection-background-color: #3e4451;
            }
            QLineEdit:focus {
                border-color: #528bff;
            }
            QWebEngineView {
                border: 1px solid #333840;
                border-radius: 6px;
            }
            /* Scrollbar styling */
            QScrollBar:vertical {
                background: transparent;
                width: 8px;
            }
            QScrollBar::handle:vertical {
                background: #555;
                border-radius: 4px;
                min-height: 20px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0;
            }
            QScrollBar:horizontal {
                background: transparent;
                height: 8px;
            }
            QScrollBar::handle:horizontal {
                background: #555;
                border-radius: 4px;
                min-width: 20px;
            }
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
                width: 0;
            }
        """)

    def _show_reindex_progress(self) -> None:
        from core.screenshot_descriptions import description_progress
        from core.sessions.index import reindex_progress

        progress = reindex_progress()
        described = description_progress()
        if progress or described:
            parts = []
            if progress and progress[1]:
                parts.append(
                    f"Indexing sessions for search: {progress[0]}/{progress[1]}"
                )
            if described:
                parts.append(f"Describing screenshots: {described[0]}/{described[1]}")
            self._reindex_label.setText("   ".join(parts))
            self._reindex_label.setVisible(bool(parts))
            self._reindex_was_running = True
        elif self._reindex_was_running:
            # Finished: search results may now include more sessions.
            self._reindex_was_running = False
            self._reindex_label.hide()
            if self.filter_input.text().strip():
                self._apply_filter(self.filter_input.text())

    # ------------------------------------------------------------------ #
    #  Data loading
    # ------------------------------------------------------------------ #

    def _load_sessions(self):
        self._sessions_meta = SessionManager.list_all_sessions()
        self._empty_count = SessionManager.count_empty_sessions()
        self._populate_tree()

    def _populate_tree(self, filter_text: str = ""):
        self.tree.clear()
        filter_lower = filter_text.strip().lower()

        total_prompts = 0
        visible_sessions = 0

        self._search_matches = []
        self._current_match_idx = -1
        matching_session_ids = set()

        if filter_lower:
            from core.sessions.index import get_all_embeddings

            allowed_types = {k for k, v in self.search_types.items() if v}
            # Cached per file; cheap to call on every (debounced) keystroke.
            for c in get_all_embeddings():
                if (
                    c.get("type") in allowed_types
                    and filter_lower in c.get("text", "").lower()
                ):
                    s_id = c.get("session_id")
                    if s_id:
                        matching_session_ids.add(s_id)
                        self._search_matches.append(c)

        for idx, meta in enumerate(self._sessions_meta):
            s_id = meta.get("id")
            # Filter logic: match on name, title, or tags
            if filter_lower:
                searchable = " ".join(
                    [
                        meta.get("name") or "",
                        meta.get("title") or "",
                        " ".join(meta.get("tags", [])),
                    ]
                ).lower()

                match_meta = filter_lower in searchable
                match_chunks = s_id in matching_session_ids

                if not match_meta and not match_chunks:
                    continue

                if match_meta and not match_chunks:
                    self._search_matches.append({"session_id": s_id, "type": "meta"})

            visible_sessions += 1

            # Build root item text
            dt = datetime.fromtimestamp(meta["updated_at"])
            date_str = dt.strftime("%Y-%m-%d  %H:%M")
            display_name = meta.get("name") or meta.get("title") or "(untitled)"
            root_text = f"📁  {date_str}  —  {display_name}"

            root_item = QTreeWidgetItem([root_text])
            root_item.setData(0, Qt.ItemDataRole.UserRole, meta["id"])
            root_item.setData(0, Qt.ItemDataRole.UserRole + 1, "session")

            # Font for root items
            font = QFont()
            font.setBold(True)
            font.setPointSize(10)
            root_item.setFont(0, font)

            if meta["interaction_count"] == 0:
                root_item.setForeground(0, QColor("#636d83"))

            # Add tag badges as a tooltip and suffix
            tags = meta.get("tags", [])
            if tags:
                tag_parts = [f"[{t}]" for t in tags]
                root_item.setText(0, root_text + "  " + " ".join(tag_parts))
                # QTreeWidgetItem has no rich text, so tags are shown in brackets
                # with the full list in the tooltip.
                root_item.setToolTip(0, "Tags: " + ", ".join(tags))

            self.tree.addTopLevelItem(root_item)

            # Load interaction excerpts (lazy — only populate children for first load)
            self._populate_session_children(root_item, meta["id"])
            total_prompts += meta["interaction_count"]

            # Expand only the latest session (first in sorted order)
            if idx == 0 and not filter_lower:
                root_item.setExpanded(True)

        self.status_bar.showMessage(
            f"{visible_sessions} sessions  •  {total_prompts} prompts"
            f"  •  {self._empty_count} empty (hidden)"
        )
        if self.btn_delete_empty is not None:
            self.btn_delete_empty.setEnabled(self._empty_count > 0)

        if self._search_matches:
            self._current_match_idx = 0

        self._update_search_navigation()

    def _update_search_navigation(self):
        has_matches = len(self._search_matches) > 0
        self.btn_prev_search.setEnabled(has_matches and self._current_match_idx > 0)
        self.btn_next_search.setEnabled(
            has_matches and self._current_match_idx < len(self._search_matches) - 1
        )
        if has_matches:
            self.filter_input.setToolTip(
                f"Match {self._current_match_idx + 1} of {len(self._search_matches)}"
            )
        else:
            self.filter_input.setToolTip("")

    def _search_prev(self):
        if self._current_match_idx > 0:
            self._current_match_idx -= 1
            self._jump_to_current_match()

    def _search_next(self):
        if self._current_match_idx < len(self._search_matches) - 1:
            self._current_match_idx += 1
            self._jump_to_current_match()

    def _jump_to_current_match(self):
        if 0 <= self._current_match_idx < len(self._search_matches):
            match_data = self._search_matches[self._current_match_idx]
            session_id = match_data.get("session_id")

            for i in range(self.tree.topLevelItemCount()):
                item = self.tree.topLevelItem(i)
                assert item is not None
                if item.data(0, Qt.ItemDataRole.UserRole) == session_id:
                    self.tree.setCurrentItem(item)

                    idx = match_data.get("index")
                    mtype = match_data.get("type")
                    if (
                        idx is not None
                        and mtype in ("prompt", "response")
                        and self.timeline
                    ):
                        self.timeline.navigate_to_interaction(idx)
                    elif mtype == "screenshot" and self.timeline:
                        taken = _screenshot_time(match_data.get("file", ""))
                        if taken is not None:
                            self.timeline.navigate_to_time(taken)
                    break
        self._update_search_navigation()

    def _populate_session_children(self, root_item: QTreeWidgetItem, session_id: str):
        """Add prompt excerpt children to a session root item."""
        data = self._get_session_data(session_id)
        if not data:
            return

        history = data.get("history", [])
        for i, interaction in enumerate(history):
            prompt = interaction.get("prompt", "")
            excerpt = prompt.replace("\n", " ").strip()[:100]
            if len(prompt.strip()) > 100:
                excerpt += "…"
            if not excerpt:
                excerpt = "(empty prompt)"

            # Source type icon
            source = interaction.get("source", "text")

            # Retroactive fix for old sessions
            images = interaction.get("image", [])
            if isinstance(images, str):
                images = [images] if images else []

            if source == "text":
                if interaction.get("speaker_name"):
                    source = "audio"
                elif len(images) > 1:
                    source = "image_multi"
                elif len(images) == 1:
                    source = "image"
            elif source == "image" and len(images) > 1:
                source = "image_multi"

            from ui.timeline_widget import _EVENT_ICONS

            icon = _EVENT_ICONS.get(source, "💬")

            child = QTreeWidgetItem([f"{icon}  {excerpt}"])
            child.setData(0, Qt.ItemDataRole.UserRole, session_id)
            child.setData(0, Qt.ItemDataRole.UserRole + 1, "prompt")
            child.setData(0, Qt.ItemDataRole.UserRole + 2, i)

            child_font = QFont()
            child_font.setPointSize(9)
            child.setFont(0, child_font)
            child.setForeground(0, QColor("#8b95a7"))

            root_item.addChild(child)

    def _get_session_data(self, session_id: str) -> dict | None:
        """Get session data, using cache."""
        if session_id not in self._loaded_sessions:
            data = SessionManager.load_session_data(session_id)
            if data:
                self._loaded_sessions[session_id] = data
        return self._loaded_sessions.get(session_id)

    # ------------------------------------------------------------------ #
    #  Tree interaction
    # ------------------------------------------------------------------ #

    def _on_tree_selection(
        self, current: QTreeWidgetItem | None, _previous: QTreeWidgetItem | None
    ):
        if current is None:
            return

        item_type = current.data(0, Qt.ItemDataRole.UserRole + 1)
        if item_type != "prompt":
            # Clicked a session root — load timeline + clear panels
            session_id = current.data(0, Qt.ItemDataRole.UserRole)
            if session_id and self.timeline:
                self._current_session_id = session_id
                self.timeline.load_session(session_id)
                if hasattr(self, "btn_webhook"):
                    self.btn_webhook.setEnabled(True)
                if hasattr(self, "btn_export"):
                    self.btn_export.setEnabled(True)
                if hasattr(self, "btn_compare"):
                    self.btn_compare.setEnabled(True)

            # Show transcription if it exists for the root session
            data = self._get_session_data(session_id)
            if data:
                transcription_file = data.get("transcription_file")
                if transcription_file:
                    import html
                    import os

                    from core.session_manager import session_dir_path

                    abs_trans_path = os.path.abspath(
                        os.path.join(session_dir_path(session_id), transcription_file)
                    )
                    if os.path.exists(abs_trans_path):
                        try:
                            with open(abs_trans_path, encoding="utf-8") as tf:
                                trans_text = tf.read()
                            if trans_text:
                                import re

                                # Highlight speakers: lines starting with [Speaker]
                                trans_text = re.sub(
                                    r"^\[(.*?)]",
                                    r'<span style="color:#98c379;font-weight:bold;">[\1]</span>',
                                    html.escape(trans_text),
                                    flags=re.MULTILINE,
                                )
                                trans_html = trans_text.replace("\n", "<br>")
                                full_prompt = f"""
                                <div style="margin-top: 16px; border-top: 1px dashed #555; padding-top: 8px;">
                                    <b style="color: #98c379;">Transcription Context:</b><br><br>
                                    {trans_html}
                                </div>
                                """
                                self.prompt_view.setHtml(full_prompt)
                                self._highlight_prompt_search()
                                self._render_response("")
                                return
                        except Exception:
                            logger.exception(
                                "Cannot show the transcription context of %s",
                                session_id,
                            )

            self.prompt_view.clear()
            self._render_response("")
            return

        session_id = current.data(0, Qt.ItemDataRole.UserRole)
        prompt_index = current.data(0, Qt.ItemDataRole.UserRole + 2)

        self._current_session_id = session_id
        if hasattr(self, "btn_webhook"):
            self.btn_webhook.setEnabled(True)
        if hasattr(self, "btn_export"):
            self.btn_export.setEnabled(True)

        data = self._get_session_data(session_id)
        if not data:
            return

        history = data.get("history", [])
        if prompt_index < 0 or prompt_index >= len(history):
            return

        interaction = history[prompt_index]

        # Show speaker name in prompt header
        speaker = interaction.get("speaker_name", "")
        prompt_text = interaction.get("prompt", "")

        import html
        import os

        from core.session_manager import session_dir_path

        # Build prompt display with metadata
        display_parts = []
        if speaker:
            display_parts.append(f"<b>[{html.escape(speaker)}]</b>")

        source = interaction.get("source", "text")
        if source != "text":
            display_parts.append(f"<i>({html.escape(source)})</i>")

        images_data = interaction.get("image", [])
        if isinstance(images_data, str):
            images_data = [images_data] if images_data else []

        for img in images_data:
            abs_image_path = os.path.abspath(
                os.path.join(session_dir_path(session_id), img)
            )
            abs_image_path_fwd = abs_image_path.replace(os.sep, "/")
            file_url = f"file:///{abs_image_path_fwd}"
            display_parts.append(
                f"📎 <a href='{file_url}' style='color: #61afef;'>{html.escape(img)}</a>"
            )

        transcription_file = data.get("transcription_file")
        transcription_text = ""
        if transcription_file:
            abs_trans_path = os.path.abspath(
                os.path.join(session_dir_path(session_id), transcription_file)
            )
            if os.path.exists(abs_trans_path):
                trans_url = f"file:///{abs_trans_path.replace(os.sep, '/')}"
                display_parts.append(
                    f"📝 <a href='{trans_url}' style='color: #98c379;'>{html.escape(transcription_file)}</a>"
                )
                try:
                    with open(abs_trans_path, encoding="utf-8") as tf:
                        transcription_text = tf.read()
                except (OSError, ValueError):  # unreadable or not UTF-8
                    pass

        header = "  ".join(display_parts)
        prompt_html = html.escape(prompt_text).replace("\n", "<br>")

        full_prompt = (
            f"""
        <div style="font-family: monospace; font-size: 13px;">
            <div style="margin-bottom: 8px;">{header}</div>
            <div style="border-top: 1px solid #555; margin-bottom: 8px;"></div>
            <div>{prompt_html}</div>
        </div>
        """
            if header
            else f'<div style="font-family: monospace; font-size: 13px;">{prompt_html}</div>'
        )

        for img in images_data:
            abs_image_path = os.path.abspath(
                os.path.join(session_dir_path(session_id), img)
            )
            abs_image_path_fwd = abs_image_path.replace(os.sep, "/")

            from PyQt6.QtGui import QImageReader

            reader = QImageReader(abs_image_path)
            size = reader.size()

            # Default to a reasonable width if read fails
            img_w = size.width() if size.width() > 0 else 800

            # Scale down to fit the panel nicely, but keep it large ("expanded")
            display_width = min(img_w, 750)

            full_prompt += (
                f"<br><br><img src='{abs_image_path_fwd}' width='{display_width}'>"
            )

        if transcription_text:
            trans_html = html.escape(transcription_text).replace("\n", "<br>")
            full_prompt += f"""
            <div style="margin-top: 16px; border-top: 1px dashed #555; padding-top: 8px;">
                <b style="color: #98c379;">Transcription Context:</b><br><br>
                {trans_html}
            </div>
            """

        self.prompt_view.setHtml(full_prompt)
        self._highlight_prompt_search()
        self._render_response(interaction.get("response", ""))

        # Navigate the timeline to this interaction's timestamp
        if self.timeline and session_id:
            if self._current_session_id != session_id:
                self._current_session_id = session_id
                self.timeline.load_session(session_id)
            self.timeline.navigate_to_interaction(prompt_index)

        if self.selection_mode:
            self.btn_select.setEnabled(True)

    def _highlight_prompt_search(self):
        # Highlight search term if active
        search_term = self.filter_input.text().strip()

        if self.timeline:
            self.timeline.highlight_search_term(search_term)

        if search_term:
            from PyQt6.QtCore import QRegularExpression
            from PyQt6.QtGui import QColor, QTextCharFormat

            fmt = QTextCharFormat()
            fmt.setBackground(QColor("#e5c07b"))
            fmt.setForeground(QColor("#282c34"))

            doc = self.prompt_view.document()
            assert doc is not None

            regex = QRegularExpression(
                search_term, QRegularExpression.PatternOption.CaseInsensitiveOption
            )
            cursor = doc.find(regex)
            first_cursor = None
            while not cursor.isNull():
                if not first_cursor:
                    first_cursor = cursor
                cursor.mergeCharFormat(fmt)
                cursor = doc.find(regex, cursor)

            # Scroll to first match
            if first_cursor:
                self.prompt_view.setTextCursor(first_cursor)
                self.prompt_view.ensureCursorVisible()

    def _on_tree_double_click(self, item: QTreeWidgetItem, _column: int):
        if not self.selection_mode:
            return

        session_id = item.data(0, Qt.ItemDataRole.UserRole)
        if session_id:
            self.selected_session_id = session_id
            self.accept()

    def _accept_selection(self):
        current = self.tree.currentItem()
        if current:
            self.selected_session_id = current.data(0, Qt.ItemDataRole.UserRole)
            if self.selected_session_id:
                self.accept()

    def _render_response(self, markdown_text: str):
        """Render markdown response in the QWebEngineView using popup.html's updateContent."""
        js_text = json.dumps(markdown_text)
        js_code = f"updateContent({js_text});"

        def _highlight_after_render(_res=None):
            search_term = self.filter_input.text().strip()
            if search_term:
                self.response_view.findText(search_term)
            else:
                self.response_view.findText("")

        if self._response_loaded:
            page = self.response_view.page()
            assert page is not None
            page.runJavaScript(js_code, _highlight_after_render)
        else:
            self._pending_response_js.clear()
            self._pending_response_js.append((js_code, _highlight_after_render))

    def _on_response_loaded(self, _ok: bool):
        self._response_loaded = True
        page = self.response_view.page()
        assert page is not None
        for item in self._pending_response_js:
            if isinstance(item, tuple):
                js_code, callback = item
                page.runJavaScript(js_code, callback)
            else:
                page.runJavaScript(item)
        self._pending_response_js.clear()

    # ------------------------------------------------------------------ #
    #  Timeline signal handlers
    # ------------------------------------------------------------------ #

    def _on_timeline_screenshot_selected(self, path: str):
        """Display a full-resolution screenshot in the dedicated screenshot pane."""
        import os
        from datetime import datetime

        if not self.screenshot_label:
            return

        abs_path = os.path.abspath(path)
        pix = QPixmap(abs_path)
        if pix.isNull():
            self.screenshot_label.setText(
                '<span style="color:#e06c75;">Failed to load screenshot</span>'
            )
            return

        self.screenshot_label.setPixmap(pix)

        # Update pane header with timestamp
        fname = os.path.basename(path)
        stem = os.path.splitext(fname)[0]
        try:
            dt = datetime.strptime(stem, "%Y-%m-%d_%H-%M-%S")
            time_str = dt.strftime("%H:%M:%S")
        except ValueError:
            time_str = fname

        if self.screenshot_pane:
            self.screenshot_pane.set_title(f"📸 Screenshot at {time_str}")

    def _on_timeline_interaction_selected(self, index: int):
        """Select the corresponding prompt child in the tree when an event marker is clicked."""
        if not self._current_session_id:
            return

        # Find the session root item
        for i in range(self.tree.topLevelItemCount()):
            root_item = self.tree.topLevelItem(i)
            if root_item is None:
                continue
            sid = root_item.data(0, Qt.ItemDataRole.UserRole)
            if sid != self._current_session_id:
                continue

            # Find the child at the given interaction index
            if index < root_item.childCount():
                child = root_item.child(index)
                # Expand parent and select child (block signals to avoid loop)
                root_item.setExpanded(True)
                self.tree.blockSignals(True)
                self.tree.setCurrentItem(child)
                self.tree.blockSignals(False)
                # Manually trigger the selection handler
                self._on_tree_selection(child, None)
            break

    # ------------------------------------------------------------------ #
    #  Context menu (rename / tags)
    # ------------------------------------------------------------------ #

    def _show_context_menu(self, position):
        item = self.tree.itemAt(position)
        if item is None:
            return

        item_type = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if item_type != "session":
            # For prompt items, find the parent session
            parent = item.parent()
            if parent and parent.data(0, Qt.ItemDataRole.UserRole + 1) == "session":
                item = parent
            else:
                return

        session_id = item.data(0, Qt.ItemDataRole.UserRole)

        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background-color: #21252b;
                color: #abb2bf;
                border: 1px solid #333840;
                border-radius: 6px;
                padding: 4px;
            }
            QMenu::item {
                padding: 6px 20px;
                border-radius: 4px;
            }
            QMenu::item:selected {
                background-color: #2c313a;
                color: #e5c07b;
            }
        """)

        rename_action = menu.addAction("✏️  Rename Session")
        tags_action = menu.addAction("🏷️  Edit Tags")
        menu.addSeparator()
        delete_action = menu.addAction("🗑️  Delete Session")

        # Check if multiple sessions are selected
        selected_session_ids = self._get_selected_session_ids()
        if len(selected_session_ids) > 1:
            assert delete_action is not None
            delete_action.setText(f"🗑️  Delete {len(selected_session_ids)} Sessions")

        viewport = self.tree.viewport()
        assert viewport is not None
        action = menu.exec(viewport.mapToGlobal(position))

        if action == rename_action:
            self._handle_rename(session_id)
        elif action == tags_action:
            self._handle_edit_tags(session_id)
        elif action == delete_action:
            if len(selected_session_ids) > 1:
                self._handle_delete_sessions(selected_session_ids)
            else:
                self._handle_delete_sessions([session_id])

    def _handle_rename(self, session_id: str):
        data = self._get_session_data(session_id)
        current_name = ""
        if data:
            current_name = data.get("name") or data.get("title") or ""

        new_name, ok = QInputDialog.getText(
            self, "Rename Session", "New name:", text=current_name
        )
        if ok and new_name.strip():
            SessionManager.rename_session(session_id, new_name.strip())
            # Invalidate cache
            self._loaded_sessions.pop(session_id, None)
            # Refresh tree
            self._load_sessions()

    def _handle_edit_tags(self, session_id: str):
        data = self._get_session_data(session_id)
        current_tags = []
        if data:
            current_tags = data.get("tags", [])

        tags_str, ok = QInputDialog.getText(
            self,
            "Edit Tags",
            "Tags (comma-separated):",
            text=", ".join(current_tags),
        )
        if ok:
            new_tags = [t.strip() for t in tags_str.split(",") if t.strip()]
            SessionManager.set_session_tags(session_id, new_tags)
            # Invalidate cache
            self._loaded_sessions.pop(session_id, None)
            # Refresh tree
            self._load_sessions()

    # ------------------------------------------------------------------ #
    #  Delete
    # ------------------------------------------------------------------ #

    def _get_selected_session_ids(self) -> list[str]:
        """Get unique session IDs from all selected tree items."""
        session_ids: list[str] = []
        seen: set[str] = set()
        for item in self.tree.selectedItems():
            item_type = item.data(0, Qt.ItemDataRole.UserRole + 1)
            if item_type == "session":
                sid = item.data(0, Qt.ItemDataRole.UserRole)
            else:
                parent = item.parent()
                if parent:
                    sid = parent.data(0, Qt.ItemDataRole.UserRole)
                else:
                    continue
            if sid and sid not in seen:
                seen.add(sid)
                session_ids.append(sid)
        return session_ids

    def _handle_delete_selected(self):
        """Handle Delete key press — delete all selected sessions."""
        session_ids = self._get_selected_session_ids()
        if session_ids:
            self._handle_delete_sessions(session_ids)

    def _handle_delete_sessions(self, session_ids: list[str]):
        """Delete one or more sessions with confirmation."""
        count = len(session_ids)
        if count == 0:
            return

        if count == 1:
            data = self._get_session_data(session_ids[0])
            name = ""
            if data:
                name = data.get("name") or data.get("title") or session_ids[0][:8]
            msg = f'Delete session "{name}" and all its contents?\n\nThis action cannot be undone.'
        else:
            msg = f"Delete {count} selected sessions and all their contents?\n\nThis action cannot be undone."

        reply = QMessageBox.warning(
            self,
            "Confirm Deletion",
            msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )

        if reply != QMessageBox.StandardButton.Yes:
            return

        deleted = 0
        for sid in session_ids:
            if SessionManager.delete_session(sid):
                self._loaded_sessions.pop(sid, None)
                deleted += 1

        # Clear panels and refresh
        self.prompt_view.clear()
        self._render_response("")
        self._load_sessions()
        self.status_bar.showMessage(f"Deleted {deleted} session(s)", 5000)

    def _handle_delete_empty_sessions(self):
        """Delete all empty sessions (no interactions and no screenshots)."""
        if self._empty_count == 0:
            return

        reply = QMessageBox.warning(
            self,
            "Delete Empty Sessions",
            f"Delete {self._empty_count} empty session(s) with no interactions"
            f" and no screenshots?\n\nThis action cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        deleted = SessionManager.delete_empty_sessions()
        self._loaded_sessions.clear()
        self.prompt_view.clear()
        self._render_response("")
        self._load_sessions()
        self.status_bar.showMessage(f"Deleted {deleted} empty session(s)", 5000)

    # ------------------------------------------------------------------ #
    #  Filter
    # ------------------------------------------------------------------ #

    def _apply_filter(self, text: str):
        self._populate_tree(filter_text=text)
        # Expand all when filtering
        if text.strip():
            for i in range(self.tree.topLevelItemCount()):
                item = self.tree.topLevelItem(i)
                assert item is not None
                item.setExpanded(True)
        self._update_search_navigation()

    # ------------------------------------------------------------------ #
    #  Show maximized
    # ------------------------------------------------------------------ #

    # noinspection PyPep8Naming
    def showEvent(self, event):
        super().showEvent(event)
        if not self.isMaximized():
            self.showMaximized()


def open_session_browser(parent: QWidget | None = None):
    """Create and show the session browser dialog."""
    dialog = SessionBrowserDialog(parent)
    dialog.exec()


def select_session(parent: QWidget | None = None) -> str | None:
    """Open the browser in selection mode and return the selected session ID."""
    dialog = SessionBrowserDialog(parent, selection_mode=True)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.selected_session_id
    return None
