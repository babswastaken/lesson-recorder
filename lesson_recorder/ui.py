"""PySide6 UI: a small dark window, a big record button, live typing transcript, tray icon."""
from __future__ import annotations

import ctypes
import logging
import math
import os
import subprocess
import sys
import threading
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QFont, QIcon, QKeySequence, QPainter,
                           QPainterPath, QPen, QPixmap, QTextBlockFormat, QTextCharFormat, QTextCursor)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
                               QKeySequenceEdit, QLabel, QLineEdit, QMenu, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QSpinBox, QSystemTrayIcon,
                               QTabWidget, QTextEdit, QVBoxLayout, QWidget)

from . import autosave, claude_code, winutils
from .audio import list_input_devices
from .config import (APP_DIR, AUTO_CLASS, CLAUDE_MODELS, EFFORTS, ENGLISH_MODELS, MULTILINGUAL_MODELS,
                     Settings)
from .notes import NoteGenerationError
from .pipeline import SaveResult, build_and_save, save_leftover
from .session import LessonSession
from .transcript import Segment

# ----------------------------------------------------------------------------- theme
BG, CARD, CARD2, BORDER = "#0E1014", "#161920", "#1D212A", "#272C37"
TEXT, MUTED, DIM = "#ECEEF2", "#8A92A3", "#555D6E"
RED, AMBER, GREEN, BLUE = "#FF4D5E", "#FFB020", "#3DDC97", "#7AA7FF"
KIND_COLORS = {"": "#C9CDD6", "teacher": TEXT, "discussion": "#D9D2FF", "question": BLUE, "chatter": DIM}


def _chevron_png() -> str:
    path = APP_DIR / "ui" / "chevron.png"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        pm = QPixmap(24, 24)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(MUTED), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline([QPointF(7, 10), QPointF(12, 15), QPointF(17, 10)])
        p.end()
        pm.save(str(path))
    return str(path).replace("\\", "/")


def _check_png() -> str:
    path = APP_DIR / "ui" / "check.png"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        pm = QPixmap(32, 32)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#FFFFFF"), 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline([QPointF(8, 17), QPointF(14, 23), QPointF(25, 10)])
        p.end()
        pm.save(str(path))
    return str(path).replace("\\", "/")


def stylesheet() -> str:
    return f"""
    * {{ font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: 10.5pt; color: {TEXT}; }}
    QWidget#root, QDialog {{ background: {BG}; }}
    QLabel {{ background: transparent; }}
    QLabel#muted {{ color: {MUTED}; font-size: 9pt; }}
    QLabel#title {{ font-size: 12pt; font-weight: 600; }}
    QLabel#timer {{ font-family: "Segoe UI Variable Display", "Segoe UI"; font-size: 30pt;
                    font-weight: 300; letter-spacing: 1px; }}
    QFrame#card {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 14px; }}
    QComboBox {{ background: {CARD2}; border: 1px solid {BORDER}; border-radius: 10px;
                 padding: 9px 14px; font-size: 11pt; }}
    QComboBox:hover {{ border-color: #343B49; }}
    QComboBox:disabled {{ color: {MUTED}; }}
    QComboBox::drop-down {{ border: none; width: 30px; }}
    QComboBox::down-arrow {{ image: url("{_chevron_png()}"); width: 14px; height: 14px; }}
    QComboBox QAbstractItemView {{ background: {CARD2}; border: 1px solid {BORDER}; outline: 0;
                                   selection-background-color: #2B3140; padding: 4px; }}
    QPushButton {{ background: {CARD2}; border: 1px solid {BORDER}; border-radius: 10px;
                   padding: 7px 16px; }}
    QPushButton:hover {{ background: #252A35; }}
    QPushButton:pressed {{ background: #2C3240; }}
    QPushButton#primary {{ background: {TEXT}; color: {BG}; border: none; font-weight: 600; }}
    QPushButton#primary:hover {{ background: #FFFFFF; }}
    QPushButton#icon {{ background: transparent; border: none; padding: 4px; }}
    QPushButton#icon:hover {{ background: {CARD2}; border-radius: 8px; }}
    QPushButton#pill {{ border-radius: 15px; padding: 5px 18px; color: {MUTED}; }}
    QTextEdit {{ background: transparent; border: none; font-size: 10.5pt;
                 selection-background-color: #2E3647; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: #2C3240; border-radius: 3px; min-height: 30px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QProgressBar {{ background: {CARD2}; border: none; border-radius: 2px; max-height: 4px; }}
    QProgressBar::chunk {{ background: {TEXT}; border-radius: 2px; }}
    QLineEdit, QPlainTextEdit, QSpinBox, QKeySequenceEdit {{ background: {CARD2};
        border: 1px solid {BORDER}; border-radius: 8px; padding: 6px 8px; }}
    QLineEdit:focus, QPlainTextEdit:focus {{ border-color: #3A4253; }}
    QTabWidget::pane {{ border: none; }}
    QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 8px 14px; border: none; }}
    QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {RED}; }}
    QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid #3A4253;
                            background: {CARD2}; }}
    QCheckBox::indicator:checked {{ background: {RED}; border-color: {RED}; image: url("{_check_png()}"); }}
    QCheckBox {{ spacing: 8px; }}
    QMenu {{ background: {CARD2}; border: 1px solid {BORDER}; padding: 4px; }}
    QMenu::item {{ padding: 6px 20px; border-radius: 6px; }}
    QMenu::item:selected {{ background: #2B3140; }}
    QToolTip {{ background: {CARD2}; color: {TEXT}; border: 1px solid {BORDER}; }}
    """


def dark_title_bar(widget: QWidget) -> None:
    if sys.platform == "win32":
        try:
            v = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(int(widget.winId()), 20, ctypes.byref(v), 4)
        except Exception:
            pass


def app_icon(color: str = RED, size: int = 256) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 64
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#15181F"))
    p.drawRoundedRect(QRectF(2 * s, 2 * s, 60 * s, 60 * s), 16 * s, 16 * s)
    p.setBrush(QColor(color))
    p.drawEllipse(QRectF(18 * s, 18 * s, 28 * s, 28 * s))
    p.end()
    return QIcon(pm)


def fmt_time(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


# ----------------------------------------------------------------------------- widgets
class RecordButton(QAbstractButton):
    """Big round button: red dot = start, square = stop. A soft ring follows your voice."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(150, 150)
        self.setCursor(Qt.PointingHandCursor)
        self.state = "idle"   # idle | rec | pause
        self.level = 0.0
        self._phase = 0.0
        self._hover = False

    def sizeHint(self):
        return QSize(150, 150)

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def animate(self, level: float):
        self.level = self.level * 0.6 + level * 0.4
        self._phase = (self._phase + 0.05) % (2 * math.pi)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        base = QColor(AMBER if self.state == "pause" else RED)
        r = 46.0
        if self.state == "rec":
            for k, a in ((1.0, 40), (0.55, 70)):
                ring = QColor(base)
                ring.setAlpha(a)
                rr = r + 6 + k * (8 + self.level * 22) + 2 * math.sin(self._phase)
                p.setPen(Qt.NoPen)
                p.setBrush(ring)
                p.drawEllipse(c, rr, rr)
        # outer track
        p.setPen(QPen(QColor(BORDER), 2))
        p.setBrush(QColor(CARD))
        p.drawEllipse(c, r + 4, r + 4)
        fill = QColor(base)
        if self._hover:
            fill = fill.lighter(112)
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawEllipse(c, r, r)
        p.setBrush(QColor("#FFFFFF"))
        if self.state == "idle":
            p.drawEllipse(c, 13, 13)
        else:
            p.drawRoundedRect(QRectF(c.x() - 14, c.y() - 14, 28, 28), 6, 6)


class LevelBars(QWidget):
    """Scrolling bar visualizer of the last couple of seconds of mic level."""

    def __init__(self, n: int = 44, parent=None):
        super().__init__(parent)
        self.hist = deque([0.0] * n, maxlen=n)
        self.active = False
        self.setFixedHeight(34)

    def push(self, level: float, active: bool):
        self.active = active
        self.hist.append(min(1.0, level) if active else 0.0)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        n = len(self.hist)
        w = self.width() / n
        bw = max(2.0, w * 0.5)
        h = self.height()
        for i, v in enumerate(self.hist):
            bh = max(3.0, (v ** 0.7) * (h - 2))
            col = QColor(GREEN if self.active else BORDER)
            col.setAlphaF(0.35 + 0.65 * (i / n) if self.active else 1.0)
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(i * w + (w - bw) / 2, (h - bh) / 2, bw, bh), bw / 2, bw / 2)


class LiveTranscriptView(QTextEdit):
    """One paragraph per spoken sentence, typed out character by character.

    When the live corrector fixes a sentence, its paragraph is rewritten in
    place and recolored by speech type.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFrameStyle(QFrame.NoFrame)
        self.setPlaceholderText("Your lesson will appear here as it's spoken.")
        self.document().setDocumentMargin(2)
        self.segs: list[dict] = []
        self._cur = 0
        self._timer = QTimer(self, interval=16, timeout=self._tick)
        self._timer.start()

    def clear_all(self):
        self.clear()
        self.segs, self._cur = [], 0

    def _fmt(self, kind: str) -> QTextCharFormat:
        f = QTextCharFormat()
        f.setForeground(QColor(KIND_COLORS.get(kind, TEXT)))
        f.setFontItalic(kind == "chatter")
        return f

    def _cursor_for(self, i: int) -> QTextCursor:
        cur = QTextCursor(self.document().findBlockByNumber(i))
        return cur

    def add_segment(self, seg: Segment):
        cur = QTextCursor(self.document())
        cur.movePosition(QTextCursor.End)
        if self.segs:
            bf = QTextBlockFormat()
            bf.setTopMargin(7)
            cur.insertBlock(bf)
        self.segs.append({"target": seg.text, "kind": seg.kind, "shown": 0})

    def update_segment(self, seg: Segment):
        if seg.id >= len(self.segs):
            return
        s = self.segs[seg.id]
        fully = s["shown"] >= len(s["target"])
        s["target"], s["kind"] = seg.text, seg.kind
        s["shown"] = len(seg.text) if fully else min(s["shown"], len(seg.text))
        self._rewrite(seg.id)

    def _rewrite(self, i: int):
        s = self.segs[i]
        cur = self._cursor_for(i)
        cur.movePosition(QTextCursor.StartOfBlock)
        cur.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
        cur.insertText(s["target"][:s["shown"]], self._fmt(s["kind"]))

    def _tick(self):
        while self._cur < len(self.segs) and self.segs[self._cur]["shown"] >= len(self.segs[self._cur]["target"]):
            self._cur += 1
        if self._cur >= len(self.segs):
            return
        bar = self.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 8
        backlog = sum(len(s["target"]) - s["shown"] for s in self.segs[self._cur:])
        n = max(1, min(60, backlog // 30 + 1))
        s = self.segs[self._cur]
        chunk = s["target"][s["shown"]:s["shown"] + n]
        cur = self._cursor_for(self._cur)
        cur.movePosition(QTextCursor.EndOfBlock)
        cur.insertText(chunk, self._fmt(s["kind"]))
        s["shown"] += len(chunk)
        if at_bottom:
            bar.setValue(bar.maximum())


class ResultCard(QFrame):
    """Inline status after Stop: working -> saved (open in Obsidian) or error (retry)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        top = QHBoxLayout()
        self.dot = QLabel("●")
        self.title = QLabel()
        self.title.setObjectName("title")
        self.title.setStyleSheet("font-size: 10.5pt;")
        top.addWidget(self.dot)
        top.addWidget(self.title, 1)
        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("icon")
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.clicked.connect(self.hide)
        top.addWidget(self.close_btn)
        lay.addLayout(top)
        self.detail = QLabel()
        self.detail.setObjectName("muted")
        self.detail.setWordWrap(True)
        lay.addWidget(self.detail)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        lay.addWidget(self.bar)
        self.btns = QHBoxLayout()
        self.btn1, self.btn2 = QPushButton(), QPushButton()
        self.btn1.setObjectName("primary")
        self.btns.addWidget(self.btn1)
        self.btns.addWidget(self.btn2)
        self.btns.addStretch()
        lay.addLayout(self.btns)
        self._h1 = self._h2 = None
        self.btn1.clicked.connect(lambda: self._h1 and self._h1())
        self.btn2.clicked.connect(lambda: self._h2 and self._h2())
        self.hide()

    def _set(self, color, title, detail, progress, b1=None, b2=None):
        self.dot.setStyleSheet(f"color: {color}; font-size: 11pt;")
        self.title.setText(title)
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        self.bar.setVisible(progress)
        for btn, spec, attr in ((self.btn1, b1, "_h1"), (self.btn2, b2, "_h2")):
            btn.setVisible(spec is not None)
            if spec:
                btn.setText(spec[0])
                setattr(self, attr, spec[1])
        self.close_btn.setVisible(not progress)
        self.show()

    def working(self, title, detail=""):
        self._set(AMBER, title, detail, True)

    def done(self, title, detail, b1, b2):
        self._set(GREEN, title, detail, False, b1, b2)

    def error(self, title, detail, b1, b2):
        self._set(RED, title, detail, False, b1, b2)


# ----------------------------------------------------------------------------- jobs
class Bridge(QObject):
    """Thread -> GUI signals (Qt queues them onto the main thread)."""
    seg_added = Signal(object)
    seg_updated = Signal(object)
    status = Signal(str)
    hotkey = Signal()
    job_status = Signal(object, str)
    job_done = Signal(object, object)
    job_failed = Signal(object, str)
    leftovers_saved = Signal(list)


class Job:
    """Background work after Stop: finish transcription, write notes, save."""

    def __init__(self, class_name, started, prepare, autosaver, bridge: Bridge, settings: Settings,
                 vocabulary=None, transcript_only=False):
        self.class_name, self.started = class_name, started
        self.prepare, self.autosaver = prepare, autosaver       # prepare() -> (notes_text, raw_text)
        self.bridge, self.settings = bridge, settings
        self.vocabulary = vocabulary or []
        self.transcript_only = transcript_only
        self.texts: tuple[str, str] | None = None

    def run_async(self):
        threading.Thread(target=self._run, daemon=True, name="note-job").start()

    def _run(self):
        say = lambda m: self.bridge.job_status.emit(self, m)  # noqa: E731
        try:
            if self.texts is None:
                say("Finishing the last sentence ...")
                self.texts = self.prepare()
            notes_text, raw = self.texts
            res = build_and_save(self.settings, self.class_name, notes_text, self.started.date(),
                                 on_status=say, transcript_only=self.transcript_only,
                                 raw_transcript=raw, vocabulary=self.vocabulary)
            if self.autosaver:
                self.autosaver.discard()
            self.bridge.job_done.emit(self, res)
        except NoteGenerationError as e:
            logging.getLogger(__name__).warning("notes failed for %s: %s", self.class_name, e)
            self.bridge.job_failed.emit(self, str(e))
        except Exception as e:  # keep autosave so nothing is lost
            logging.getLogger(__name__).exception("notes job crashed for %s", self.class_name)
            self.bridge.job_failed.emit(self, f"{type(e).__name__}: {e}")


class _OrphanAutosaver:
    def __init__(self, path):
        self.path = path

    def discard(self):
        self.path.unlink(missing_ok=True)


# ----------------------------------------------------------------------------- settings
class NewClassDialog(QDialog):
    """Name a class; creates its folder, home note and index link in the vault."""

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.s = settings
        self.created_name = ""
        self.setWindowTitle("New class")
        self.setFixedWidth(360)
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 14)
        v.setSpacing(10)
        t = QLabel("Add a class")
        t.setObjectName("title")
        v.addWidget(t)
        hint = QLabel(f"Creates a folder and home note in {settings.school_folder} in Obsidian.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        v.addWidget(hint)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Class name, e.g. Chemistry")
        v.addWidget(self.name)
        self.lang = QCheckBox("Language class (transcribe more than English)")
        v.addWidget(self.lang)
        self.err = QLabel()
        self.err.setStyleSheet(f"color: {RED}; font-size: 9pt;")
        self.err.hide()
        v.addWidget(self.err)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        ok = bb.button(QDialogButtonBox.Ok)
        ok.setText("Create")
        ok.setObjectName("primary")
        bb.accepted.connect(self._create)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        dark_title_bar(self)

    def _create(self):
        from .vault import clean_class_name, ensure_class

        name = clean_class_name(self.name.text())
        if not name:
            return self._fail("Type a class name.")
        if name.lower() in (c.lower() for c in self.s.classes) or name == AUTO_CLASS:
            return self._fail(f"{name} is already in your list.")
        try:
            ensure_class(self.s.school_dir, name)
        except OSError as e:
            return self._fail(f"Couldn't create it in the vault: {e}")
        self.s.classes.append(name)
        if self.lang.isChecked() and name not in self.s.multilingual_classes:
            self.s.multilingual_classes.append(name)
        self.s.save()
        self.created_name = name
        self.accept()

    def _fail(self, msg: str):
        self.err.setText(msg)
        self.err.show()


class SettingsDialog(QDialog):
    _sub_text = Signal(str)

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(460)
        self.s = settings
        outer = QVBoxLayout(self)
        tabs = QTabWidget()
        outer.addWidget(tabs)

        def page():
            w = QWidget()
            f = QFormLayout(w)
            f.setContentsMargins(6, 14, 6, 6)
            f.setVerticalSpacing(10)
            f.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
            tabs.addTab(w, "")
            return f

        # --- General
        f = page()
        tabs.setTabText(0, "General")
        self.vault = QLineEdit(settings.vault_path)
        browse = QPushButton("Browse")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.vault)
        row.addWidget(browse)
        f.addRow("Obsidian vault", row)
        self.school = QLineEdit(settings.school_folder)
        f.addRow("School folder", self.school)
        self.hotkey = QKeySequenceEdit(QKeySequence(settings.hotkey))
        try:
            self.hotkey.setMaximumSequenceLength(1)
        except AttributeError:
            pass
        f.addRow("Start/stop hotkey", self.hotkey)
        self.mic = QComboBox()
        self.mic.addItem("System default")
        self.mic.addItems(list_input_devices())
        if settings.mic_device:
            self.mic.setCurrentText(settings.mic_device)
        f.addRow("Microphone", self.mic)

        # --- Transcription
        f = page()
        tabs.setTabText(1, "Transcription")
        self.live_typing = QCheckBox("Type text live while recording")
        self.live_typing.setChecked(settings.live_typing)
        f.addRow("", self.live_typing)
        self.live_corr = QCheckBox("Fix words live using class context (API option only)")
        self.live_corr.setChecked(settings.live_corrections)
        f.addRow("", self.live_corr)
        self.wmodel = QComboBox()
        self.wmodel.addItems(ENGLISH_MODELS)
        self.wmodel.setCurrentText(settings.whisper_model)
        f.addRow("Whisper model", self.wmodel)
        self.wmulti = QComboBox()
        self.wmulti.addItems(MULTILINGUAL_MODELS)
        self.wmulti.setCurrentText(settings.whisper_multilingual_model)
        f.addRow("Language-class model", self.wmulti)
        self.mlang = QComboBox()
        self.mlang.addItems(["auto (mixed)", "es", "en"])
        self.mlang.setCurrentText(settings.multilingual_language or "auto (mixed)")
        f.addRow("Language-class language", self.mlang)
        self.threads = QComboBox()
        self.threads.addItems([str(n) for n in (1, 2, 3, 4, 6, 8)])
        self.threads.setCurrentText(str(settings.num_threads))
        f.addRow("CPU threads", self.threads)
        self.vocab = QPlainTextEdit("\n".join(settings.custom_vocabulary))
        self.vocab.setPlaceholderText("Names, places and terms to spell right, one per line\n"
                                      "(your vault's note titles and past Key Terms are used automatically)")
        self.vocab.setFixedHeight(110)
        f.addRow("Extra vocabulary", self.vocab)

        # --- Notes
        f = page()
        tabs.setTabText(2, "Notes")
        self.backend = QComboBox()
        self.backend.addItem("My Claude subscription (no extra cost)", "subscription")
        self.backend.addItem("API key (pay per use)", "api")
        self.backend.setCurrentIndex(0 if settings.notes_backend == "subscription" else 1)
        f.addRow("Write notes with", self.backend)
        self.sub_status = QLabel("Checking ...")
        self.sub_status.setWordWrap(True)
        signin = QPushButton("Sign in")
        signin.clicked.connect(self._sign_in)
        srow = QHBoxLayout()
        srow.addWidget(self.sub_status, 1)
        srow.addWidget(signin)
        f.addRow("Claude account", srow)
        self._sub_text.connect(self.sub_status.setText)
        self._check_sub()
        self.cmodel = QComboBox()
        self.cmodel.setEditable(True)
        self.cmodel.addItems(CLAUDE_MODELS)
        self.cmodel.setCurrentText(settings.claude_model)
        f.addRow("Claude model", self.cmodel)
        self.effort = QComboBox()
        self.effort.addItems(EFFORTS)
        self.effort.setCurrentText(settings.claude_effort)
        f.addRow("Effort", self.effort)
        key_ok = bool(os.environ.get("ANTHROPIC_API_KEY"))
        key = QLabel("Found" if key_ok else
                     f"<span style='color:{MUTED}'>Not set (only needed for the API option)</span>")
        key.setWordWrap(True)
        f.addRow("API key", key)

        # --- Classes
        f = page()
        tabs.setTabText(3, "Classes")
        self.classes = QPlainTextEdit("\n".join(settings.classes))
        self.classes.setFixedHeight(200)
        f.addRow("Classes", self.classes)
        self.mclasses = QLineEdit(", ".join(settings.multilingual_classes))
        f.addRow("Language classes", self.mclasses)

        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setObjectName("primary")
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        outer.addWidget(bb)
        dark_title_bar(self)

    def _check_sub(self):
        def work():
            st = claude_code.auth_status()
            if st.get("loggedIn"):
                txt = f"<span style='color:{GREEN}'>Signed in</span>"
            elif "not installed" in str(st.get("error", "")):
                txt = f"<span style='color:{RED}'>Claude Code not installed</span>"
            else:
                txt = f"<span style='color:{AMBER}'>Not signed in</span>"
            try:
                self._sub_text.emit(txt)
            except RuntimeError:
                pass  # dialog already closed
        threading.Thread(target=work, daemon=True).start()

    def _sign_in(self):
        if claude_code.open_login_window():
            self.sub_status.setText("Finish signing in in your browser, then reopen Settings.")
        else:
            self.sub_status.setText(f"<span style='color:{RED}'>Claude Code not installed</span> "
                                    "(see README)")

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Obsidian vault", self.vault.text())
        if d:
            self.vault.setText(os.path.normpath(d))

    def _save(self):
        hk = self.hotkey.keySequence().toString(QKeySequence.PortableText)
        if hk:
            try:
                winutils.parse_hotkey(hk)
            except ValueError as e:
                QMessageBox.warning(self, "Hotkey", f"Invalid hotkey '{hk}': {e}")
                return
        classes = [c.strip() for c in self.classes.toPlainText().splitlines() if c.strip()]
        if not classes:
            QMessageBox.warning(self, "Classes", "Add at least one class.")
            return
        s = self.s
        s.vault_path = self.vault.text().strip()
        s.school_folder = self.school.text().strip()
        s.whisper_model = self.wmodel.currentText()
        s.whisper_multilingual_model = self.wmulti.currentText()
        s.multilingual_classes = [c.strip() for c in self.mclasses.text().split(",") if c.strip()]
        lang = self.mlang.currentText()
        s.multilingual_language = "" if lang.startswith("auto") else lang
        s.notes_backend = self.backend.currentData()
        s.claude_model = self.cmodel.currentText().strip()
        s.claude_effort = self.effort.currentText()
        s.hotkey = hk or s.hotkey
        s.mic_device = "" if self.mic.currentIndex() == 0 else self.mic.currentText()
        s.num_threads = int(self.threads.currentText())
        s.live_typing = self.live_typing.isChecked()
        s.live_corrections = self.live_corr.isChecked()
        s.custom_vocabulary = [t.strip() for t in self.vocab.toPlainText().splitlines() if t.strip()]
        s.classes = classes
        s.save()
        self.accept()


# ----------------------------------------------------------------------------- main window
class MainWindow(QWidget):
    def __init__(self, settings: Settings):
        super().__init__()
        self.setObjectName("root")
        self.s = settings
        self.session: LessonSession | None = None
        self.jobs: set[Job] = set()
        self.bridge = Bridge()
        self.hotkey: winutils.GlobalHotkey | None = None
        self._tray_hint_shown = False
        self.icons = {"idle": app_icon(MUTED), "rec": app_icon(RED), "pause": app_icon(AMBER)}

        self.setWindowTitle("Lesson Recorder")
        self.setWindowIcon(app_icon(RED))
        self.setFixedWidth(400)
        self.setMinimumHeight(640)

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 14, 18, 14)
        v.setSpacing(10)

        top = QHBoxLayout()
        title = QLabel("Lesson Recorder")
        title.setObjectName("title")
        top.addWidget(title)
        top.addStretch()
        gear = QPushButton("⚙")
        gear.setObjectName("icon")
        gear.setToolTip("Settings")
        gear.setStyleSheet(f"font-family: 'Segoe UI Symbol'; font-size: 14pt; color: {MUTED};")
        gear.clicked.connect(self.open_settings)
        top.addWidget(gear)
        v.addLayout(top)

        crow = QHBoxLayout()
        crow.setSpacing(8)
        self.cls = QComboBox()
        self.cls.setCursor(Qt.PointingHandCursor)
        self._fill_classes()
        crow.addWidget(self.cls, 1)
        self.add_cls = QPushButton("+")
        self.add_cls.setToolTip("Add a new class")
        self.add_cls.setCursor(Qt.PointingHandCursor)
        self.add_cls.setFixedSize(42, 42)
        self.add_cls.setStyleSheet("font-size: 16pt; padding: 0; border-radius: 10px;")
        self.add_cls.clicked.connect(self.new_class)
        crow.addWidget(self.add_cls)
        v.addLayout(crow)

        v.addSpacing(6)
        self.rec_btn = RecordButton()
        self.rec_btn.clicked.connect(self.toggle_record)
        v.addWidget(self.rec_btn, 0, Qt.AlignHCenter)

        self.timer_lbl = QLabel("00:00:00")
        self.timer_lbl.setObjectName("timer")
        self.timer_lbl.setAlignment(Qt.AlignCenter)
        v.addWidget(self.timer_lbl)

        self.bars = LevelBars()
        v.addWidget(self.bars)

        self.pause_btn = QPushButton("Pause")
        self.pause_btn.setObjectName("pill")
        self.pause_btn.setCursor(Qt.PointingHandCursor)
        self.pause_btn.clicked.connect(self.toggle_pause)
        prow = QHBoxLayout()
        prow.addStretch()
        prow.addWidget(self.pause_btn)
        prow.addStretch()
        v.addLayout(prow)

        card = QFrame()
        card.setObjectName("card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 10, 8, 10)
        hdr = QHBoxLayout()
        lt = QLabel("Live transcript")
        lt.setStyleSheet(f"color: {MUTED}; font-size: 9pt; font-weight: 600;")
        hdr.addWidget(lt)
        hdr.addStretch()
        self.live_chip = QLabel()
        self.live_chip.setStyleSheet("font-size: 9pt;")
        hdr.addWidget(self.live_chip)
        hdr.addSpacing(6)
        cl.addLayout(hdr)
        self.view = LiveTranscriptView()
        cl.addWidget(self.view, 1)
        legend = QLabel(f"<span style='color:{BLUE}'>●</span> student question &nbsp; "
                        f"<span style='color:{DIM}'>●</span> <i>chatter (left out of notes)</i>")
        legend.setStyleSheet(f"color: {MUTED}; font-size: 8.5pt;")
        cl.addWidget(legend)
        v.addWidget(card, 1)

        self.result = ResultCard()
        v.addWidget(self.result)

        self.status = QLabel()
        self.status.setObjectName("muted")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setWordWrap(True)
        v.addWidget(self.status)

        # tray
        self.tray = QSystemTrayIcon(self.icons["idle"], self)
        menu = QMenu()
        self.act_show = QAction("Show window", self, triggered=self.show_window)
        self.act_toggle = QAction("Start recording", self, triggered=self.toggle_record)
        self.act_pause = QAction("Pause", self, triggered=self.toggle_pause)
        for a in (self.act_show, self.act_toggle, self.act_pause):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(QAction("Quit", self, triggered=self.quit))
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda r: self.show_window() if r == QSystemTrayIcon.Trigger else None)
        self.tray.show()

        b = self.bridge
        b.seg_added.connect(self.view.add_segment)
        b.seg_updated.connect(self.view.update_segment)
        b.status.connect(self._on_session_status)
        b.hotkey.connect(self.toggle_record)
        b.job_status.connect(lambda job, m: self.result.working(f"{job.class_name}: writing notes", m))
        b.job_done.connect(self._on_job_done)
        b.job_failed.connect(self._on_job_failed)
        b.leftovers_saved.connect(self._on_leftovers_saved)

        self.tick = QTimer(self, interval=33, timeout=self._update_ui)
        self.tick.start()
        self._register_hotkey()
        self._update_state()
        dark_title_bar(self)
        QTimer.singleShot(300, self._check_recovery)
        # Transcripts left on this laptop for 48 h go into Obsidian, then the local copy is deleted.
        self._expiring = False
        QTimer.singleShot(2000, self._expire_old)
        self.expire_timer = QTimer(self, interval=60 * 60 * 1000, timeout=self._expire_old)
        self.expire_timer.start()
        self._check_notes_setup()

    def _check_notes_setup(self):
        """Warn in the footer if notes can't be written (not signed in / no key)."""
        if self.s.notes_backend == "api":
            if not os.environ.get("ANTHROPIC_API_KEY"):
                self._footer("No API key: open Settings > Notes and pick your Claude subscription.", AMBER)
            return

        def work():
            st = claude_code.auth_status()
            if not st.get("loggedIn"):
                self.bridge.status.emit("Not signed in to Claude: open Settings > Notes > Sign in.")
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ helpers
    def _footer(self, text: str, color: str = MUTED):
        self.status.setStyleSheet(f"color: {color}; font-size: 9pt;")
        self.status.setText(text)

    def _hotkey_hint(self):
        self._footer(f"{self.s.hotkey}  ·  start / stop from any app")

    def _on_session_status(self, msg: str):
        if msg == "Listening":
            self._hotkey_hint()
        else:
            self._footer(msg)

    def _fill_classes(self, select: str = ""):
        cur = select or self.cls.currentText() or self.s.last_class
        self.cls.clear()
        self.cls.addItem(AUTO_CLASS)
        self.cls.insertSeparator(1)
        self.cls.addItems(self.s.classes)
        if cur == AUTO_CLASS or cur in self.s.classes:
            self.cls.setCurrentText(cur)
        else:
            self.cls.setCurrentIndex(2 if self.s.classes else 0)

    def new_class(self):
        d = NewClassDialog(self.s, self)
        if d.exec() and d.created_name:
            self._fill_classes(select=d.created_name)
            self._footer(f"Added {d.created_name} to your classes and your vault.", GREEN)

    def _register_hotkey(self):
        if self.hotkey:
            self.hotkey.stop()
        try:
            self.hotkey = winutils.GlobalHotkey(self.s.hotkey, self.bridge.hotkey.emit)
            if self.hotkey.start():
                self._hotkey_hint()
            else:
                self._footer(f"{self.s.hotkey} is taken by another app; pick another in Settings.", AMBER)
        except ValueError as e:
            self._footer(f"Bad hotkey: {e}", AMBER)

    def _update_state(self):
        rec = self.session is not None
        paused = rec and self.session.paused
        state = "pause" if paused else ("rec" if rec else "idle")
        self.rec_btn.state = state
        self.rec_btn.setToolTip("Stop and write notes" if rec else "Start recording")
        self.pause_btn.setVisible(rec)
        self.pause_btn.setText("Resume" if paused else "Pause")
        self.cls.setEnabled(not rec)
        self.add_cls.setEnabled(not rec)
        chip = {"idle": (MUTED, "Ready"), "rec": (RED, "● Live"), "pause": (AMBER, "Paused")}[state]
        self.live_chip.setText(chip[1])
        self.live_chip.setStyleSheet(f"color: {chip[0]}; font-size: 9pt; font-weight: 600;")
        self.act_toggle.setText("Stop recording" if rec else "Start recording")
        self.act_pause.setText("Resume" if paused else "Pause")
        self.act_pause.setEnabled(rec)
        self.tray.setIcon(self.icons[state])
        self.tray.setToolTip({"idle": "Lesson Recorder", "rec": f"Recording {self.cls.currentText()}",
                              "pause": "Recording paused"}[state])
        self.rec_btn.update()

    def _update_ui(self):
        s = self.session
        active = bool(s and not s.paused)
        lvl = s.level if active else 0.0
        if s:
            self.timer_lbl.setText(fmt_time(s.elapsed))
        self.timer_lbl.setStyleSheet(f"color: {TEXT if s else MUTED};")
        self.rec_btn.animate(lvl)
        self.bars.push(lvl, active)

    # ------------------------------------------------------------ actions
    def toggle_record(self):
        self.stop() if self.session else self.start()

    def start(self):
        if self.session:
            return
        cls = self.cls.currentText()
        self.s.last_class = cls
        self.s.save()
        self.view.clear_all()
        self.result.hide()
        b = self.bridge
        s = LessonSession(self.s, cls, on_text=b.seg_added.emit, on_update=b.seg_updated.emit,
                          on_status=b.status.emit)
        try:
            s.start()
        except Exception as e:
            QMessageBox.critical(self, "Microphone", f"Could not open the microphone:\n{e}")
            return
        self.session = s
        winutils.keep_awake(True)
        self.timer_lbl.setText("00:00:00")
        self._hotkey_hint()
        self._update_state()

    def toggle_pause(self):
        if not self.session:
            return
        self.session.resume() if self.session.paused else self.session.pause()
        self._update_state()

    def stop(self):
        s = self.session
        if not s:
            return
        s.stop()
        self.session = None
        winutils.keep_awake(False)
        self.timer_lbl.setText(fmt_time(s.elapsed))

        def prepare():
            s.wait_transcript()
            return s.transcript.labeled_text(), s.transcript.raw_text()

        job = Job(s.class_name, s.started, prepare, s.autosaver, self.bridge, self.s, s.vocabulary)
        self.jobs.add(job)
        self.result.working(f"{s.class_name}: writing notes", "Finishing the last sentence ...")
        job.run_async()
        self._update_state()

    def _on_job_done(self, job: Job, res: SaveResult):
        self.jobs.discard(job)
        where = res.class_name or job.class_name
        if res.new_class:
            where = f"New class created: {where}"
            self._fill_classes()
        elif job.class_name == AUTO_CLASS:
            where = f"Detected class: {where}"
        extra = f" · linked to {res.assignment}" if res.assignment else ""
        self.result.done(f"Saved · {res.topic}", f"{where}{extra}",
                         ("Open in Obsidian", lambda: QDesktopServices.openUrl(QUrl(res.uri))),
                         ("Show file", lambda: subprocess.Popen(["explorer", "/select,", str(res.path)])))
        self.tray.showMessage("Lesson notes saved", res.path.name, self.icons["idle"], 4000)

    def _on_job_failed(self, job: Job, msg: str):
        self.jobs.discard(job)

        def again(transcript_only: bool):
            nj = Job(job.class_name, job.started, job.prepare, job.autosaver, self.bridge, self.s,
                     job.vocabulary, transcript_only)
            nj.texts = job.texts
            self.jobs.add(nj)
            self.result.working(f"{job.class_name}: writing notes")
            nj.run_async()

        if job.texts and job.texts[0].strip():
            self.result.error("Couldn't write notes", f"{msg}\nYour transcript is safe in autosave.",
                              ("Retry", lambda: again(False)), ("Save transcript only", lambda: again(True)))
        else:
            self.result.error("Nothing to save", msg, None, None)
        self.tray.showMessage("Lesson Recorder", "Notes failed - transcript kept", self.icons["idle"], 4000)

    def _busy_autosaves(self) -> set:
        paths = {j.autosaver.path for j in list(self.jobs) if getattr(j, "autosaver", None)}
        if self.session and getattr(self.session, "autosaver", None):
            paths.add(self.session.autosaver.path)
        return paths

    def _expire_old(self):
        if self._expiring:
            return
        self._expiring = True
        skip = self._busy_autosaves()

        def save(o):
            cls = AUTO_CLASS if o.class_name in ("", "Unknown") else o.class_name
            return save_leftover(self.s, cls, o.text, o.started.date())

        def run():
            try:
                done = autosave.expire_old(save, skip=skip)
                if done:
                    self.bridge.leftovers_saved.emit([r for _, r in done])
            except Exception:
                logging.getLogger(__name__).exception("48-hour cleanup failed")
            finally:
                self._expiring = False

        threading.Thread(target=run, daemon=True, name="expire-old").start()

    def _on_leftovers_saved(self, results: list):
        self._fill_classes(self.cls.currentText())
        names = ", ".join(r.path.stem for r in results)
        self.tray.showMessage("Old transcripts moved to Obsidian",
                              f"{len(results)} saved and removed from this laptop: {names}",
                              self.icons["idle"], 6000)

    def _check_recovery(self):
        for o in autosave.find_orphans():
            if autosave.age_hours(o) >= autosave.MAX_AGE_HOURS:
                continue   # handled by _expire_old
            if not o.text.strip():
                o.path.unlink(missing_ok=True)
                continue
            r = QMessageBox.question(
                self, "Recover transcript",
                f"Found an unsaved transcript for {o.class_name} from {o.started:%a %b %d, %I:%M %p} "
                f"({len(o.text.split())} words).\n\nWrite study notes from it now?\n\n"
                f"If you choose No, it's saved to Obsidian automatically 48 hours after the "
                f"recording and then removed from this laptop.",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Discard)
            if r == QMessageBox.Yes:
                job = Job(o.class_name, o.started, None, _OrphanAutosaver(o.path), self.bridge, self.s)
                job.texts = (o.text, o.text)
                self.jobs.add(job)
                self.result.working(f"{o.class_name}: writing notes")
                job.run_async()
            elif r == QMessageBox.Discard:
                o.path.unlink(missing_ok=True)

    def open_settings(self):
        if SettingsDialog(self.s, self).exec():
            self._fill_classes()
            self._register_hotkey()
            self._check_notes_setup()

    def show_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, e):
        # Closing the window keeps the app in the tray (hotkey keeps working).
        e.ignore()
        self.hide()
        if not self._tray_hint_shown:
            self.tray.showMessage("Lesson Recorder", f"Still running in the tray. {self.s.hotkey} starts/stops.",
                                  self.icons["idle"], 2500)
            self._tray_hint_shown = True

    def quit(self):
        if self.session:
            QMessageBox.information(self, "Recording", "Stop the recording before quitting.")
            self.show_window()
            return
        if self.jobs and QMessageBox.question(
                self, "Notes in progress",
                "Notes are still being written. Quit anyway? (The transcript stays in autosave "
                "and you'll be offered recovery next time.)") != QMessageBox.Yes:
            return
        if self.hotkey:
            self.hotkey.stop()
        winutils.keep_awake(False)
        QApplication.quit()


def setup_logging() -> None:
    """Errors and milestones (never audio, never transcript text) go to
    %LOCALAPPDATA%\\LessonRecorder\\lesson_recorder.log for troubleshooting."""
    from logging.handlers import RotatingFileHandler

    APP_DIR.mkdir(parents=True, exist_ok=True)
    h = RotatingFileHandler(APP_DIR / "lesson_recorder.log", maxBytes=1_000_000, backupCount=2,
                            encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)
    for noisy in ("httpx", "httpx2", "anthropic", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    sys.excepthook = lambda *exc: logging.getLogger("crash").critical("uncaught", exc_info=exc)
    threading.excepthook = lambda a: logging.getLogger("crash").critical(
        "uncaught in thread %s", a.thread.name if a.thread else "?",
        exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    logging.getLogger(__name__).info("Lesson Recorder started")


def make_app(argv=None) -> QApplication:
    app = QApplication(argv or sys.argv)
    app.setApplicationName("Lesson Recorder")
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    from PySide6.QtGui import QPalette
    pal = QPalette()
    for role, col in ((QPalette.Window, BG), (QPalette.WindowText, TEXT), (QPalette.Base, CARD2),
                      (QPalette.AlternateBase, CARD), (QPalette.Text, TEXT), (QPalette.Button, CARD2),
                      (QPalette.ButtonText, TEXT), (QPalette.Highlight, "#2E3647"),
                      (QPalette.HighlightedText, TEXT), (QPalette.PlaceholderText, DIM),
                      (QPalette.ToolTipBase, CARD2), (QPalette.ToolTipText, TEXT)):
        pal.setColor(role, QColor(col))
    app.setPalette(pal)
    app.setStyleSheet(stylesheet())
    return app


def main() -> int:
    from .config import load_env

    if sys.platform == "win32":  # own taskbar icon instead of python's
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LessonRecorder.App")
        except Exception:
            pass
    load_env()
    setup_logging()
    app = make_app()
    w = MainWindow(Settings.load())
    w.show()
    if not w.s.vault_path or not Path(w.s.vault_path).is_dir():
        # First start: point the app at this person's own Obsidian vault.
        QMessageBox.information(w, "Lesson Recorder",
                                "Welcome! Pick your Obsidian vault folder in Settings so your notes go there.")
        w.open_settings()
    return app.exec()
