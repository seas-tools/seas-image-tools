"""Drag-and-drop window for the Seas image tools (Qt/PySide6).

One window, three tabs (background removal, compress, convert). Each tab
exposes a :class:`DropZone` that accepts files *and* folders from Explorer
and hands back real absolute paths - the whole reason this is a native
toolkit rather than a webview.

Long work runs on a :class:`JobThread` (QThread) and talks to the UI only
through Qt signals, so no widget is ever touched off the main thread. The
``core`` and ``tools`` packages are reused unchanged; this file is a shell.

A shared results panel below the tabs shows progress, a colour-coded log and
a before/after table for whatever tab ran last; double-clicking a row reveals
the output file in Explorer.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from collections import deque
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QThread, Qt, Signal
from PySide6.QtGui import QColor, QPalette, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from seas_image import __version__
from seas_image.core.config import (
    APP_TITLE,
    BGREMOVE_MODELS,
    CONVERT_FORMATS,
    AppPaths,
    Settings,
)
from seas_image.tools import bgremove, compress, convert

MAX_LOG_LINES = 3000

_LEVEL_COLORS_LIGHT = {"ok": "#1b6b35", "error": "#b3261e", "muted": "#5a6b7d"}
_LEVEL_COLORS_DARK = {"ok": "#63d48f", "error": "#ff6b6b", "muted": "#9aa7b4"}

#: statuses that read as success / warning in the log and table
_GOOD_STATUSES = {compress.STATUS_DONE, compress.STATUS_CLEAN,
                  bgremove.STATUS_DONE, convert.STATUS_DONE}


# ---------------------------------------------------------------------------
# theme helpers (adapted from seas-audio-tools)
# ---------------------------------------------------------------------------

def _blend(a: QColor, b: QColor, t: float) -> QColor:
    """Linearly blend two colours; ``t`` is the weight of ``b`` (0..1)."""
    return QColor(
        int(a.red() + (b.red() - a.red()) * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue() + (b.blue() - a.blue()) * t),
    )


def _is_dark(palette: QPalette) -> bool:
    return palette.color(QPalette.ColorRole.Window).lightness() < 128


def _theme_colors(palette: QPalette) -> dict[str, QColor]:
    """Resolve the colour roles the app draws itself, for the current theme."""
    base = palette.color(QPalette.ColorRole.Base)
    text = palette.color(QPalette.ColorRole.Text)
    highlight = palette.color(QPalette.ColorRole.Highlight)
    accents = _LEVEL_COLORS_DARK if _is_dark(palette) else _LEVEL_COLORS_LIGHT
    drop_bg = _blend(base, text, 0.08) if _is_dark(palette) else QColor("#f4f7fb")
    return {
        "text": text,
        "muted": QColor(accents["muted"]),
        "error": QColor(accents["error"]),
        "ok": QColor(accents["ok"]),
        "drop_bg": drop_bg,
        "drop_active": _blend(drop_bg, highlight, 0.30),
        "border": _blend(base, text, 0.22),
        "border_active": highlight,
    }


def _box_css(palette: QPalette) -> str:
    return f"border: 1px solid {_theme_colors(palette)['border'].name()};"


def _muted_css(palette: QPalette) -> str:
    return f"color: {_theme_colors(palette)['muted'].name()};"


def _table_css(palette: QPalette) -> str:
    base = palette.color(QPalette.ColorRole.Base)
    text = palette.color(QPalette.ColorRole.Text)
    return (
        f"QTableWidget {{ border: 1px solid {_theme_colors(palette)['border'].name()};"
        f" alternate-background-color: {_blend(base, text, 0.06).name()};"
        f" gridline-color: {_blend(base, text, 0.14).name()}; }}"
    )


def _norm(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _reveal_in_explorer(path: str) -> None:
    """Open Explorer with the file selected."""
    target = os.path.normpath(path)
    try:
        if os.name == "nt":
            subprocess.run(["explorer", "/select,", target], check=False)
        else:  # pragma: no cover - Windows is the target platform
            subprocess.run(["xdg-open", os.path.dirname(target) or "."], check=False)
    except OSError:
        pass


class JobCancelled(Exception):
    """Raised inside a worker when the user presses Cancel."""


# ---------------------------------------------------------------------------
# widgets
# ---------------------------------------------------------------------------

class LogPane(QTextEdit):
    """Read-only scrolling log with colour-coded lines and a visible border."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self._lines: deque[tuple[str, str | None]] = deque(maxlen=MAX_LOG_LINES)
        self._restyle()

    def append(self, message: str, level: str | None = None) -> None:
        self._lines.append((message, level))
        follow = self.verticalScrollBar().value() >= self.verticalScrollBar().maximum()
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.document().isEmpty():
            cursor.insertBlock()
        fmt = QTextCharFormat()
        fmt.setForeground(self._theme.get(level, self._theme["text"]))
        cursor.insertText(message, fmt)
        self._trim()
        if follow:
            self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())

    def clear(self) -> None:
        self._lines.clear()
        super().clear()

    def _trim(self) -> None:
        document = self.document()
        while document.blockCount() > MAX_LOG_LINES:
            cursor = QTextCursor(document.firstBlock())
            cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
            cursor.removeSelectedText()
            cursor.deleteChar()

    def _restyle(self) -> None:
        palette = self.palette()
        self._theme = _theme_colors(palette)
        self.setStyleSheet(_box_css(palette))
        self.document().clear()
        for index, (message, level) in enumerate(self._lines):
            cursor = QTextCursor(self.document())
            cursor.movePosition(QTextCursor.MoveOperation.End)
            if index:
                cursor.insertBlock()
            fmt = QTextCharFormat()
            fmt.setForeground(self._theme.get(level, self._theme["text"]))
            cursor.insertText(message, fmt)

    def changeEvent(self, event) -> None:
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange):
            self._restyle()
        super().changeEvent(event)


class DropZone(QWidget):
    """A target that accepts dropped files and folders and keeps their paths."""

    def __init__(self, title: str, *, hint: str = "",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._paths: list[Path] = []
        self._enabled = True

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        title_label = QLabel(title)
        title_label.setStyleSheet("font-weight: bold;")
        layout.addWidget(title_label)

        self._target = QLabel("Drop files or folders here (or click to browse)")
        self._target.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._target.setMinimumHeight(52)
        self._target.setCursor(Qt.CursorShape.PointingHandCursor)
        self._target.setToolTip("Drop files or folders, or click to browse")
        self._target.installEventFilter(self)
        self._paint(active=False)
        layout.addWidget(self._target)

        self._listbox = QListWidget()
        self._listbox.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._listbox.setStyleSheet(_box_css(self.palette()))
        self._listbox.setMaximumHeight(90)
        layout.addWidget(self._listbox)

        buttons = QWidget()
        row = QHBoxLayout(buttons)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.browse_files_button = QPushButton("Add files...")
        self.browse_folder_button = QPushButton("Add folder...")
        self.remove_button = QPushButton("Remove selected")
        self.clear_button = QPushButton("Clear")
        self.browse_files_button.clicked.connect(self.browse_files)
        self.browse_folder_button.clicked.connect(self.browse_folder)
        self.remove_button.clicked.connect(self.remove_selected)
        self.clear_button.clicked.connect(self.clear)
        for button in (self.browse_files_button, self.browse_folder_button,
                       self.remove_button, self.clear_button):
            row.addWidget(button)
        row.addStretch(1)
        layout.addWidget(buttons)

        self._hint = QLabel(hint)
        self._hint.setStyleSheet(_muted_css(self.palette()))
        self._hint.setWordWrap(True)
        layout.addWidget(self._hint)

        self.setAcceptDrops(True)
        self._refresh()

    def _paint(self, *, active: bool) -> None:
        theme = _theme_colors(self.palette())
        background = theme["drop_active"] if active else theme["drop_bg"]
        border = theme["border_active"] if active else theme["border"]
        colour = theme["text"] if active else theme["muted"]
        self._target.setStyleSheet(
            f"background: {background.name()}; color: {colour.name()};"
            f" border: 1px solid {border.name()}; padding: 12px;"
        )

    def eventFilter(self, watched, event) -> bool:
        if (watched is self._target
                and self._enabled
                and event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton):
            self.browse_files()
            return True
        return super().eventFilter(watched, event)

    def changeEvent(self, event) -> None:
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange):
            self._paint(active=False)
            self._listbox.setStyleSheet(_box_css(self.palette()))
            self._hint.setStyleSheet(_muted_css(self.palette()))
        super().changeEvent(event)

    @property
    def paths(self) -> list[Path]:
        return list(self._paths)

    def add_paths(self, raw_paths) -> int:
        """Add paths, keeping the dropped order and skipping duplicates."""
        added = 0
        seen = {_norm(p) for p in self._paths}
        for raw in raw_paths:
            if not raw:
                continue
            path = Path(str(raw).strip().strip('"'))
            key = _norm(path)
            if key in seen:
                continue
            seen.add(key)
            self._paths.append(path)
            added += 1
        if added:
            self._refresh()
        return added

    def clear(self) -> None:
        if not self._paths:
            return
        self._paths.clear()
        self._refresh()

    def remove_selected(self) -> None:
        rows = sorted({i.row() for i in self._listbox.selectedIndexes()}, reverse=True)
        if not rows:
            return
        for row in rows:
            del self._paths[row]
        self._refresh()

    def browse_files(self) -> None:
        if not self._enabled:
            return
        chosen, _ = QFileDialog.getOpenFileNames(self, "Choose files")
        if chosen:
            self.add_paths(chosen)

    def browse_folder(self) -> None:
        if not self._enabled:
            return
        chosen = QFileDialog.getExistingDirectory(self, "Choose a folder")
        if chosen:
            self.add_paths([chosen])

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        for button in (self.browse_files_button, self.browse_folder_button,
                       self.remove_button, self.clear_button):
            button.setEnabled(enabled)
        self._listbox.setEnabled(enabled)
        self._target.setCursor(
            Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ArrowCursor)

    def _refresh(self) -> None:
        self._listbox.clear()
        for path in self._paths:
            suffix = "\\" if path.is_dir() else ""
            self._listbox.addItem(f"{path}{suffix}")
        self._hint.setText("Nothing queued yet." if not self._paths
                           else f"{len(self._paths)} path(s) queued.")

    def dragEnterEvent(self, event) -> None:
        if self._enabled and (event.mimeData().hasUrls() or event.mimeData().hasText()):
            event.acceptProposedAction()
            self._paint(active=True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._paint(active=False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self._paint(active=False)
        if not self._enabled:
            event.ignore()
            return
        paths: list[str] = []
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                local = url.toLocalFile()
                if local:
                    paths.append(local)
        elif event.mimeData().hasText():
            for part in event.mimeData().text().splitlines():
                part = part.strip().strip('"')
                if part:
                    paths.append(part)
        if paths:
            self.add_paths(paths)
            event.acceptProposedAction()
        else:
            event.ignore()


# ---------------------------------------------------------------------------
# worker plumbing
# ---------------------------------------------------------------------------

class JobThread(QThread):
    """Run one worker function off the UI thread, relaying events via signals."""

    log = Signal(str, str)            # message, level
    progress = Signal(int, int, str)  # done, total, current name (may be "")
    results = Signal(object)          # list of tool result objects
    failed = Signal(str)
    done = Signal()

    def __init__(self, fn, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._fn = fn
        self._cancel = threading.Event()

    def run(self) -> None:
        try:
            self._fn(self)
        except JobCancelled:
            self.log.emit("cancelled", "error")
        except Exception as exc:  # keep the window alive whatever happens
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self.done.emit()

    def request_cancel(self) -> None:
        self._cancel.set()

    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def guarded_progress(self):
        """A progress callback that aborts the job when Cancel is pressed."""
        def cb(done: int, total: int, name: str) -> None:
            if self._cancel.is_set():
                raise JobCancelled()
            self.progress.emit(done, total, name)
        return cb


class ResultsPanel(QWidget):
    """Shared progress bar + log + results table under the tabs."""

    COLUMNS = ("File", "Status", "Size", "Note", "Output")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        layout.addWidget(self.progress)

        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemDoubleClicked.connect(self._reveal_row)
        layout.addWidget(self.table, 3)

        self.log = LogPane()
        layout.addWidget(self.log, 2)
        self._restyle()

    def begin_job(self) -> None:
        self.table.setRowCount(0)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)  # busy pulse until the total is known

    def end_job(self) -> None:
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        self.progress.setVisible(False)

    def update_progress(self, done: int, total: int, name: str) -> None:
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(done)
            if name:
                self.progress.setFormat(f"%v / %m  -  {name}")

    def add_results(self, results) -> None:
        palette = self.palette()
        theme = _theme_colors(palette)
        for r in results:
            row = self.table.rowCount()
            self.table.insertRow(row)
            before = getattr(r, "before_bytes", 0) or 0
            after = getattr(r, "after_bytes", 0) or 0
            if before and after:
                size_text = f"{before // 1024} KB -> {after // 1024} KB"
            elif before:
                size_text = f"{before // 1024} KB"
            else:
                size_text = ""
            note = getattr(r, "note", "") or getattr(r, "message", "")
            output = getattr(r, "output", None)
            values = (
                Path(r.path).name,
                getattr(r, "status", ""),
                size_text,
                note,
                str(output) if output else "",
            )
            good = getattr(r, "status", "") in _GOOD_STATUSES
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column == 1:
                    item.setForeground(theme["ok"] if good else theme["error"])
                self.table.setItem(row, column, item)

    def clear_log(self) -> None:
        self.log.clear()

    def log_message(self, message: str, level: str | None = None) -> None:
        self.log.append(message, level)

    def _reveal_row(self, item: QTableWidgetItem) -> None:
        row = item.row()
        output_item = self.table.item(row, 4)
        file_item = self.table.item(row, 0)
        target = output_item.text() if output_item and output_item.text() else ""
        if not target and file_item:
            target = file_item.text()
        if target:
            _reveal_in_explorer(target)

    def _restyle(self) -> None:
        self.table.setStyleSheet(_table_css(self.palette()))


class JobTab(QWidget):
    """A tab that runs one background job at a time."""

    def __init__(self, app: "App") -> None:
        super().__init__(app)
        self.app = app
        self._thread: JobThread | None = None

    def start_job(self, fn) -> None:
        if self._thread is not None and self._thread.isRunning():
            return
        panel = self.app.panel
        panel.begin_job()
        panel.clear_log()
        thread = JobThread(fn, self)
        thread.log.connect(panel.log_message)
        thread.progress.connect(panel.update_progress)
        thread.results.connect(panel.add_results)
        thread.failed.connect(self._handle_error)
        thread.done.connect(self._handle_done)
        thread.finished.connect(thread.deleteLater)
        self._thread = thread
        self.on_job_start()
        thread.start()

    def request_cancel(self) -> None:
        if self._thread is not None and self._thread.isRunning():
            self._thread.request_cancel()

    def shutdown(self) -> None:
        """Cancel and join the worker so closing cannot destroy a live QThread."""
        thread = self._thread
        if thread is not None and thread.isRunning():
            thread.request_cancel()
            thread.wait()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.isRunning()

    # --- hooks ---
    def on_job_start(self) -> None: ...
    def on_job_finish(self) -> None: ...
    def collect_settings(self, settings: Settings) -> None: ...

    def _handle_error(self, message: str) -> None:
        QMessageBox.critical(self, APP_TITLE, message)

    def _handle_done(self) -> None:
        self._thread = None
        self.app.panel.end_job()
        self.on_job_finish()


# ---------------------------------------------------------------------------
# tabs
# ---------------------------------------------------------------------------

class BgRemoveTab(JobTab):
    """Drop images, get transparent-background versions."""

    def __init__(self, app: "App") -> None:
        super().__init__(app)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.drop = DropZone(
            "Images",
            hint="PNG JPG WebP BMP TIFF HEIC. Every output is a new PNG (WebP stays WebP); "
                 "originals are never touched. First run of a model downloads it once (~176 MB).",
        )
        layout.addWidget(self.drop, 1)

        options = QGroupBox("Options")
        form = QFormLayout(options)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.model = QComboBox()
        self.model.addItems(BGREMOVE_MODELS)
        self.model.setToolTip(
            "isnet-anime: sketches/manga. isnet-general-use: photos. "
            "u2net: classic default. u2net_human_seg: people.")
        form.addRow("Model", self.model)

        self.suffix = QLineEdit("_nobg")
        form.addRow("Name suffix", self.suffix)

        switches = QWidget()
        row = QHBoxLayout(switches)
        row.setContentsMargins(0, 0, 0, 0)
        self.seal = QCheckBox("Seal interior (keep sketch/line-art inside opaque)")
        self.trim = QCheckBox("Trim transparent border")
        row.addWidget(self.seal)
        row.addWidget(self.trim)
        row.addStretch(1)
        form.addRow(switches)
        layout.addWidget(options)

        controls = QWidget()
        crow = QHBoxLayout(controls)
        crow.setContentsMargins(0, 0, 0, 0)
        self.run_button = QPushButton("Remove background")
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.run_button.clicked.connect(self.run)
        self.cancel_button.clicked.connect(self.request_cancel)
        crow.addWidget(self.run_button)
        crow.addWidget(self.cancel_button)
        crow.addStretch(1)
        layout.addWidget(controls)
        layout.addStretch(1)

    def run(self) -> None:
        paths = self.drop.paths
        if not paths:
            QMessageBox.information(self, APP_TITLE, "Drop some images first.")
            return
        model = self.model.currentText()
        suffix = self.suffix.text() or "_nobg"
        seal = self.seal.isChecked()
        trim = self.trim.isChecked()

        def work(thread: JobThread) -> None:
            progress = thread.guarded_progress()
            results = []
            total = len(paths)
            for i, path in enumerate(paths):
                results.append(bgremove.bgremove_file(
                    path, model=model, suffix=suffix, seal=seal, trim=trim))
                r = results[-1]
                if r.output is not None:
                    thread.log.emit(
                        f"{r.status}  {path.name} -> {r.output.name} "
                        f"({r.before_bytes // 1024} KB -> {r.after_bytes // 1024} KB)",
                        "ok" if r.ok else "error")
                else:
                    thread.log.emit(f"{r.status}  {path.name} ({r.message})",
                                    "error" if r.status == bgremove.STATUS_ERROR else None)
                progress(i + 1, total, path.name)
            thread.results.emit(results)

        self.start_job(work)

    def on_job_start(self) -> None:
        self.run_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.drop.set_enabled(False)

    def on_job_finish(self) -> None:
        self.run_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.drop.set_enabled(True)

    def collect_settings(self, settings: Settings) -> None:
        settings.default_model = self.model.currentText()
        settings.bgremove_suffix = self.suffix.text()
        settings.bgremove_seal_interior = self.seal.isChecked()
        settings.bgremove_trim = self.trim.isChecked()


class CompressTab(JobTab):
    """Drop images and PDFs, hit a KB target."""

    def __init__(self, app: "App") -> None:
        super().__init__(app)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.drop = DropZone(
            "Images and PDFs",
            hint="Outputs land beside the originals as 'name (target).ext'. PDFs keep their "
                 "text layer; originals are never modified. PDFs need Ghostscript.",
        )
        layout.addWidget(self.drop, 1)

        options = QGroupBox("Options")
        form = QFormLayout(options)

        row = QWidget()
        r = QHBoxLayout(row)
        r.setContentsMargins(0, 0, 0, 0)
        self.target_kb = QSpinBox()
        self.target_kb.setRange(1, 1_000_000)
        self.target_kb.setValue(1000)
        self.target_kb.setSuffix(" KB")
        r.addWidget(self.target_kb)
        r.addWidget(QLabel("per file"))
        form.addRow("Target size", row)

        self.budget = QCheckBox(
            "Budget mode - target is the SUM of all outputs (one quality for the whole set)")
        form.addRow(self.budget)

        self.skip_small = QCheckBox("Skip files already under the target (report 'clean')")
        self.skip_small.setChecked(True)
        form.addRow(self.skip_small)
        layout.addWidget(options)

        controls = QWidget()
        crow = QHBoxLayout(controls)
        crow.setContentsMargins(0, 0, 0, 0)
        self.run_button = QPushButton("Compress")
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.run_button.clicked.connect(self.run)
        self.cancel_button.clicked.connect(self.request_cancel)
        crow.addWidget(self.run_button)
        crow.addWidget(self.cancel_button)
        crow.addStretch(1)
        layout.addWidget(controls)
        layout.addStretch(1)

    def run(self) -> None:
        paths = self.drop.paths
        if not paths:
            QMessageBox.information(self, APP_TITLE, "Drop some files first.")
            return
        target_kb = self.target_kb.value()
        use_budget = self.budget.isChecked()
        skip_small = self.skip_small.isChecked()
        gs_saved = self.app.settings.ghostscript_path

        def work(thread: JobThread) -> None:
            def log(message: str) -> None:
                level = "ok" if message.startswith(("done", "clean")) else \
                    ("error" if message.startswith(("error", "over")) else None)
                thread.log.emit(message, level)

            results = compress.compress(
                paths,
                target_bytes=target_kb * 1024,
                use_budget=use_budget,
                skip_small=skip_small,
                gs_saved_path=gs_saved,
                progress=thread.guarded_progress(),
                log=log,
            )
            thread.results.emit(results)

        self.start_job(work)

    def on_job_start(self) -> None:
        self.run_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.drop.set_enabled(False)

    def on_job_finish(self) -> None:
        self.run_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.drop.set_enabled(True)

    def collect_settings(self, settings: Settings) -> None:
        settings.compress_target_kb = self.target_kb.value()
        settings.compress_use_budget = self.budget.isChecked()
        settings.compress_skip_small = self.skip_small.isChecked()


class ConvertTab(JobTab):
    """Drop images and PDFs, convert formats."""

    def __init__(self, app: "App") -> None:
        super().__init__(app)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.drop = DropZone(
            "Images and PDFs",
            hint="PNG JPG WebP HEIC -> PNG/JPG/WebP/PDF; PDF -> PNG (one per page). "
                 "'name.ext' becomes 'name.target' beside the original.",
        )
        layout.addWidget(self.drop, 1)

        options = QGroupBox("Options")
        form = QFormLayout(options)

        self.format = QComboBox()
        self.format.addItems(CONVERT_FORMATS)
        form.addRow("Convert to", self.format)

        self.quality = QSpinBox()
        self.quality.setRange(1, 100)
        self.quality.setValue(85)
        form.addRow("JPEG/WebP quality", self.quality)

        self.max_px = QSpinBox()
        self.max_px.setRange(0, 30000)
        self.max_px.setValue(0)
        self.max_px.setSpecialValueText("original size")
        form.addRow("Longest side", self.max_px)

        self.dpi = QSpinBox()
        self.dpi.setRange(36, 600)
        self.dpi.setValue(150)
        self.dpi.setToolTip("Raster resolution for PDF -> PNG")
        form.addRow("PDF dpi", self.dpi)

        self.merge = QCheckBox("Merge all images into one PDF (when converting to PDF)")
        form.addRow(self.merge)
        layout.addWidget(options)

        controls = QWidget()
        crow = QHBoxLayout(controls)
        crow.setContentsMargins(0, 0, 0, 0)
        self.run_button = QPushButton("Convert")
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.run_button.clicked.connect(self.run)
        self.cancel_button.clicked.connect(self.request_cancel)
        crow.addWidget(self.run_button)
        crow.addWidget(self.cancel_button)
        crow.addStretch(1)
        layout.addWidget(controls)
        layout.addStretch(1)

    def run(self) -> None:
        paths = self.drop.paths
        if not paths:
            QMessageBox.information(self, APP_TITLE, "Drop some files first.")
            return
        target = self.format.currentText()
        quality = self.quality.value()
        max_px = self.max_px.value()
        dpi = self.dpi.value()
        merge = self.merge.isChecked()
        gs_saved = self.app.settings.ghostscript_path

        def work(thread: JobThread) -> None:
            results = convert.convert(
                paths,
                target=target,
                quality=quality,
                max_px=max_px,
                dpi=dpi,
                merge_pdf=merge,
                gs_saved_path=gs_saved,
                progress=thread.guarded_progress(),
                log=lambda m: thread.log.emit(
                    m, "ok" if m.startswith("done") else
                    ("error" if m.startswith(("error",)) else None)),
            )
            thread.results.emit(results)

        self.start_job(work)

    def on_job_start(self) -> None:
        self.run_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.drop.set_enabled(False)

    def on_job_finish(self) -> None:
        self.run_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.drop.set_enabled(True)

    def collect_settings(self, settings: Settings) -> None:
        settings.convert_format = self.format.currentText()
        settings.convert_quality = self.quality.value()
        settings.convert_max_px = self.max_px.value()


# ---------------------------------------------------------------------------
# settings dialog & main window
# ---------------------------------------------------------------------------

class SettingsDialog(QDialog):
    """Small modal for the knobs that are not tied to one tab."""

    def __init__(self, settings: Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self._settings = settings

        form = QFormLayout(self)
        self.gs_path = QLineEdit(settings.ghostscript_path)
        self.gs_path.setPlaceholderText("Auto-detect (PATH and common locations)")
        browse = QPushButton("...")
        browse.setFixedWidth(32)
        browse.clicked.connect(self._browse)
        gs_row = QWidget()
        row = QHBoxLayout(gs_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.gs_path)
        row.addWidget(browse)
        form.addRow("Ghostscript", gs_row)

        hint = QLabel(
            "PDF compression and PDF -> PNG need Ghostscript (gswin64c.exe). "
            "Leave empty to auto-detect.")
        hint.setWordWrap(True)
        form.addRow(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _browse(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(self, "Locate gswin64c.exe")
        if chosen:
            self.gs_path.setText(chosen)

    def apply_to(self, settings: Settings) -> None:
        settings.ghostscript_path = self.gs_path.text().strip()


class App(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.paths = AppPaths.default().ensure()
        self.settings = Settings.load(self.paths.settings_file)

        self.setWindowTitle(f"{APP_TITLE} {__version__}")
        self.resize(980, 700)

        self.tabs = QTabWidget()
        self.bg_tab = BgRemoveTab(self)
        self.compress_tab = CompressTab(self)
        self.convert_tab = ConvertTab(self)
        self.tabs.addTab(self.bg_tab, "Remove background")
        self.tabs.addTab(self.compress_tab, "Compress")
        self.tabs.addTab(self.convert_tab, "Convert")

        self.panel = ResultsPanel()

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(self.panel, 1)
        self.setCentralWidget(central)

        self._build_menu()
        self._load_settings_into_tabs()

    def _build_menu(self) -> None:
        menu = self.menuBar().addMenu("&File")
        settings_action = menu.addAction("Se&ttings...")
        settings_action.triggered.connect(self._open_settings)
        about_action = menu.addAction("&About")
        about_action.triggered.connect(self._show_about)

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec():
            dialog.apply_to(self.settings)
            self._save_settings()

    def _show_about(self) -> None:
        QMessageBox.about(
            self, APP_TITLE,
            f"{APP_TITLE} {__version__}\n\n"
            "Background removal, compression and conversion for images and PDFs.\n"
            "Everything runs locally - files never leave this machine.\n\n"
            "Powered by Pillow, rembg (U^2-Net / IS-Net), onnxruntime and Ghostscript.",
        )

    def _load_settings_into_tabs(self) -> None:
        s = self.settings
        index = self.bg_tab.model.findText(s.default_model)
        if index >= 0:
            self.bg_tab.model.setCurrentIndex(index)
        self.bg_tab.suffix.setText(s.bgremove_suffix)
        self.bg_tab.seal.setChecked(s.bgremove_seal_interior)
        self.bg_tab.trim.setChecked(s.bgremove_trim)
        self.compress_tab.target_kb.setValue(s.compress_target_kb)
        self.compress_tab.budget.setChecked(s.compress_use_budget)
        self.compress_tab.skip_small.setChecked(s.compress_skip_small)
        fi = self.convert_tab.format.findText(s.convert_format)
        if fi >= 0:
            self.convert_tab.format.setCurrentIndex(fi)
        self.convert_tab.quality.setValue(s.convert_quality)
        self.convert_tab.max_px.setValue(s.convert_max_px)

    def _save_settings(self) -> None:
        for tab in (self.bg_tab, self.compress_tab, self.convert_tab):
            tab.collect_settings(self.settings)
        self.settings.save(self.paths.settings_file)

    def closeEvent(self, event) -> None:
        for tab in (self.bg_tab, self.compress_tab, self.convert_tab):
            tab.shutdown()
        self._save_settings()
        super().closeEvent(event)


def main(argv: list[str] | None = None) -> int:
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_TITLE)
    window = App()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
