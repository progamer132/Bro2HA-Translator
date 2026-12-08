"""
app.py - Bro2HA Translator: live speech translation for one application or the whole PC.

Layout
  Header : brand, status, language pair, device badge, level meter, pin / settings / window controls
  Body   : "Choose source" page (computer sound or a single app) or the live transcript table
  Footer : status line and resize grip

Pipeline (unchanged in principle)
  capture thread (WASAPI loopback or per-process ProcTap) -> VAD -> audio queue
  -> TranscriberWorker (faster-whisper on CUDA, CPU fallback) -> Google translate -> UI
"""

import cuda_setup  # noqa: F401  (must be imported before ctranslate2 / faster-whisper)

import os
import sys
import queue
import ctypes

import ctranslate2

from PyQt6.QtCore import Qt, pyqtSignal, QObject, QTimer, QSize, QRectF
from PyQt6.QtGui import QColor, QPainter, QPen, QPainterPath, QFont, QBrush, QRadialGradient
from PyQt6.QtWidgets import (
    QApplication, QWidget, QFrame, QHBoxLayout, QVBoxLayout, QLabel, QPushButton,
    QComboBox, QScrollArea, QStackedWidget, QLineEdit, QSizeGrip,
)

from config import load_settings, save_settings, BASE_DIR
from ui_components import (
    DragArea, LevelMeter, AppRow, SettingsDialog, make_font, IconButton, LogoButton,
)
IS_MAC = sys.platform == "darwin"
if IS_MAC:
    import mac_system
    import mac_system as keyboard
    from mac_audio import (get_wasapi_loopback_devices, get_default_input_device, WASAPILoopbackCapture,
                           get_active_audio_apps, ProcessLoopbackCapture)
else:
    import keyboard
    from loopback_capture import get_wasapi_loopback_devices, get_default_input_device, WASAPILoopbackCapture
    from app_audio_capture import get_active_audio_apps, ProcessLoopbackCapture
from transcriber import TranscriberWorker
from translators import make_translator
import tts

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000

SRC_LANGUAGES = [
    ("Auto-detect", "auto"), ("Russian", "ru"), ("Ukrainian", "uk"), ("English", "en"),
    ("Spanish", "es"), ("French", "fr"), ("German", "de"), ("Polish", "pl"),
    ("Filipino (Tagalog)", "tl"),
    ("Portuguese (Brazil)", "pt"),
    ("Japanese", "ja"), ("Chinese", "zh"),
]
TGT_LANGUAGES = [
    ("English", "en"), ("Russian", "ru"), ("Ukrainian", "uk"), ("Spanish", "es"),
    ("French", "fr"), ("German", "de"), ("Polish", "pl"), ("Chinese", "zh"),
    ("Filipino (Tagalog)", "tl"),
    ("Portuguese (Brazil)", "pt"),
]
LANG_NAMES = {code: name for name, code in SRC_LANGUAGES + TGT_LANGUAGES}

# Error messages from capture threads that mean "go back to the source picker"
CAPTURE_ERROR_PREFIXES = ("Failed", "proc-tap not available", "No apps", "Error")


# ---------------------------------------------------------------- style

def build_stylesheet(s: dict) -> str:
    base = int(s.get("font_size", 15))
    small = max(10, base - 3)
    tiny = max(9, base - 4)
    bg, card, border = s["bg_color"], s["card_color"], s["border_color"]
    text, muted, accent, trans = s["text_color"], s["muted_color"], s["accent_color"], s["trans_color"]
    return f"""
    QWidget#root {{ background: transparent; }}
    QWidget {{ color: {text}; }}
    QLabel {{ background: transparent; }}
    QToolTip {{ background: {card}; color: {text}; border: 1px solid {border}; padding: 5px; border-radius: 6px; }}

    QLabel#brand {{ font-size: {base + 2}px; font-weight: 700; }}
    QLabel#muted, QLabel#subtitle {{ color: {muted}; font-size: {small}px; }}
    QLabel#heading {{ font-size: {base + 9}px; font-weight: 650; }}
    QLabel#sectionLabel {{ color: {muted}; font-size: {tiny}px; font-weight: 650; letter-spacing: 1px; }}
    QLabel#dialogTitle {{ font-size: {base + 5}px; font-weight: 650; }}
    QLabel#colTitle {{ color: {muted}; font-size: {tiny}px; font-weight: 650; letter-spacing: 1px; }}
    QLabel#colTitleTrans {{ color: {trans}; font-size: {tiny}px; font-weight: 650; letter-spacing: 1px; }}
    QLabel#status {{ color: {muted}; font-size: {small}px; }}
    QLabel#status[state="live"] {{ color: #34D399; font-weight: 600; }}
    QLabel#status[state="busy"] {{ color: {accent}; }}
    QLabel#status[state="error"] {{ color: #FF6B63; }}
    QLabel#badgeGpu {{ color: #34D399; background: rgba(52,211,153,0.12); border-radius: 8px; padding: 2px 8px; font-size: {tiny}px; font-weight: 650; }}
    QLabel#badgeCpu {{ color: #FBBF24; background: rgba(251,191,36,0.12); border-radius: 8px; padding: 2px 8px; font-size: {tiny}px; font-weight: 650; }}
    QLabel#pill {{ color: {muted}; background: rgba(255,255,255,0.06); border-radius: 9px; padding: 2px 9px; font-size: {tiny}px; }}

    QFrame#body {{ background: {card}; border: 1px solid {border}; border-radius: 16px; }}
    QFrame#card {{ background: rgba(255,255,255,0.03); border: 1px solid {border}; border-radius: 14px; }}
    QFrame#divider {{ background: {border}; border: none; max-width: 1px; min-width: 1px; }}
    QFrame#row {{ background: transparent; border: none; }}
    QFrame#rowSep {{ background: {border}; border: none; max-height: 1px; min-height: 1px; }}

    QLabel#orig {{ color: {text}; font-size: {base}px; }}
    QLabel#trans {{ color: {trans}; font-size: {base}px; font-weight: 500; }}
    QLabel#orig[draft="true"], QLabel#trans[draft="true"], QLabel#trans[placeholder="true"] {{ color: {muted}; font-style: italic; }}
    QLabel#emptyTitle {{ font-size: {base + 3}px; font-weight: 600; }}

    QPushButton {{ background: transparent; border: none; color: {text}; font-size: {small}px; }}
    QPushButton#ghost {{
        border: 1px solid {border}; border-radius: 15px; padding: 6px 14px; color: {text};
    }}
    QPushButton#ghost:hover {{ border-color: {accent}; color: {accent}; }}
    QPushButton#primary {{
        background: {accent}; color: {bg}; border-radius: 15px; padding: 9px 18px; font-weight: 650;
    }}
    QPushButton#primary:hover {{ background: {text}; }}
    QPushButton#danger {{
        background: rgba(255,95,87,0.14); color: #FF6B63; border: 1px solid rgba(255,95,87,0.35);
        border-radius: 15px; padding: 5px 13px; font-weight: 600;
    }}
    QPushButton#danger:hover {{ background: rgba(255,95,87,0.26); }}
    QPushButton#iconBtn {{ color: {muted}; border-radius: 10px; padding: 0px; min-width: 30px; min-height: 30px; max-width: 30px; max-height: 30px; font-size: {base}px; }}
    QPushButton#iconBtn:hover {{ background: rgba(255,255,255,0.08); color: {text}; }}
    QPushButton#iconBtn:checked {{ background: rgba(255,255,255,0.10); color: {accent}; }}
    QPushButton#copyBtn {{ color: {muted}; border: 1px solid {border}; border-radius: 12px; padding: 3px 10px; font-size: {tiny}px; }}
    QPushButton#copyBtn:hover {{ color: {text}; border-color: {accent}; }}

    QPushButton#sourceCard {{
        background: rgba(255,255,255,0.04); border: 1px solid {border}; border-radius: 14px;
        padding: 18px; text-align: left; font-size: {base}px;
    }}
    QPushButton#sourceCard:hover {{ border-color: {accent}; background: rgba(255,255,255,0.06); }}

    QPushButton#themeChip {{
        background: rgba(255,255,255,0.04); border: 1px solid {border}; border-radius: 10px;
        padding: 10px; color: {text}; font-size: {small}px;
    }}
    QPushButton#themeChip:hover {{ border-color: {accent}; }}
    QPushButton#themeChip:checked {{ border: 2px solid {accent}; background: rgba(255,255,255,0.08); }}

    QComboBox {{
        background: rgba(255,255,255,0.05); border: 1px solid {border}; border-radius: 10px;
        padding: 5px 30px 5px 12px; min-width: 120px; font-size: {small}px;
    }}
    QComboBox:hover {{ border-color: {accent}; }}
    QComboBox::drop-down {{ border: none; width: 24px; }}
    QComboBox QAbstractItemView {{
        background: {card}; border: 1px solid {border}; selection-background-color: {accent};
        selection-color: {bg}; outline: none; padding: 4px;
    }}

    QLineEdit#search {{
        background: rgba(255,255,255,0.05); border: 1px solid {border}; border-radius: 10px;
        padding: 7px 12px; font-size: {small}px;
    }}
    QLineEdit#search:focus {{ border-color: {accent}; }}

    QFrame#appRow {{ background: transparent; border: 1px solid transparent; border-radius: 10px; }}
    QFrame#appRow:hover {{ background: rgba(255,255,255,0.05); border-color: {border}; }}
    QLabel#appRowName {{ font-size: {small}px; font-weight: 600; }}
    QLabel#appRowSub {{ color: {muted}; font-size: {tiny}px; }}
    QLabel#appRowFallbackIcon {{ background: rgba(255,255,255,0.08); border-radius: 8px; font-weight: 650; }}
    QLabel#badgePlaying {{ color: #34D399; background: rgba(52,211,153,0.12); border-radius: 9px; padding: 3px 9px; font-size: {tiny}px; font-weight: 600; }}
    QLabel#badgeMuted {{ color: {muted}; background: rgba(255,255,255,0.05); border-radius: 9px; padding: 3px 9px; font-size: {tiny}px; }}

    QScrollArea {{ background: transparent; border: none; }}
    QWidget#rowsHost {{ background: transparent; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; margin: 4px 2px 4px 2px; }}
    QScrollBar::handle:vertical {{ background: rgba(255,255,255,0.14); border-radius: 4px; min-height: 36px; }}
    QScrollBar::handle:vertical:hover {{ background: rgba(255,255,255,0.26); }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}

    QSlider::groove:horizontal {{ height: 4px; background: {border}; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
    QSlider::handle:horizontal {{ background: {text}; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}

    QSpinBox {{
        background: rgba(255,255,255,0.05); border: 1px solid {border}; border-radius: 10px;
        padding: 5px 10px; font-size: {small}px;
    }}
    QLineEdit {{
        background: rgba(255,255,255,0.05); border: 1px solid {border}; border-radius: 10px;
        padding: 5px 10px; font-size: {small}px;
    }}
    QLineEdit:focus {{ border-color: {accent}; }}
    QPushButton#hotkeyEdit {{
        background: rgba(255,255,255,0.05); border: 1px solid {border}; border-radius: 10px;
        padding: 5px 12px; color: {text}; font-size: {small}px; font-weight: 600; min-width: 150px;
    }}
    QPushButton#hotkeyEdit:hover {{ border-color: {accent}; }}
    QPushButton#hotkeyEdit[recording="true"] {{ border: 1px solid {accent}; color: {accent}; background: rgba(255,255,255,0.09); }}
    QCheckBox {{ spacing: 9px; font-size: {small}px; }}
    QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 5px; border: 1px solid {border}; background: rgba(255,255,255,0.05); }}
    QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
    QDialog {{ background: {card}; }}
    QFrame#rail {{ background: rgba(255,255,255,0.025); border: 1px solid {border}; border-radius: 20px; }}
    QLabel#logo {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #3B82F6, stop:1 #8B5CF6); color: #FFFFFF; border-radius: 12px; font-size: 17px; font-weight: 700; }}
    QPushButton#railBtn {{ background: transparent; border: 1px solid transparent; border-radius: 12px; color: {muted}; font-size: 16px; min-width: 40px; max-width: 40px; min-height: 40px; max-height: 40px; padding: 0px; }}
    QPushButton#railBtn:hover {{ background: rgba(255,255,255,0.06); color: {text}; }}
    QPushButton#railBtn:checked {{ background: rgba(255,255,255,0.10); color: {text}; border: 1px solid rgba(255,255,255,0.14); }}
    QFrame#body {{ background: rgba(255,255,255,0.02); border: 1px solid {border}; border-radius: 20px; }}
    QFrame#row {{ background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.07); border-radius: 14px; }}
    QFrame#appRow {{ border-radius: 14px; }}
    QPushButton#iconBtn {{ border-radius: 12px; }}
    """


def pick_font(family_list: str, size: int) -> QFont:
    return make_font(family_list, size)


# ---------------------------------------------------------------- bridge

class AppBridge(QObject):
    """Thread-safe signals: worker threads emit, the GUI thread receives."""
    orig_signal = pyqtSignal(int, str, bool)
    trans_signal = pyqtSignal(int, str, bool)
    status_signal = pyqtSignal(str)
    level_signal = pyqtSignal(float)
    device_signal = pyqtSignal(str)
    toggle_lock_signal = pyqtSignal()
    action_signal = pyqtSignal(str)


# ---------------------------------------------------------------- transcript

class TranscriptView(QWidget):
    """
    Bilingual transcript: one row per sentence, original on the left, translation on the right,
    with a speaker button on finished translations. Old sentences are removed once more than
    `limit` rows exist (rolling window). The view follows new text while the user is at the bottom.
    """

    speak_requested = pyqtSignal(str)

    def __init__(self, limit: int, parent=None):
        super().__init__(parent)
        self.limit = int(limit)
        self.rows = {}          # sid -> row dict
        self.floor = 0          # sentence ids <= floor were cleared or trimmed; ignored from now on
        self.max_sid = 0
        self.follow = True      # True while the user sits at the bottom

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.host = QWidget(self.scroll)
        self.host.setObjectName("rowsHost")
        self.host_layout = QVBoxLayout(self.host)
        self.host_layout.setContentsMargins(16, 14, 16, 14)
        self.host_layout.setSpacing(12)
        self.host_layout.addStretch(1)
        self.scroll.setWidget(self.host)
        outer.addWidget(self.scroll)

        sb = self.scroll.verticalScrollBar()
        sb.valueChanged.connect(self._on_scroll)
        sb.rangeChanged.connect(self._on_range)

        self.empty_hint = QLabel("Speech will appear here", self.host)
        self.empty_hint.setObjectName("muted")
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.host_layout.insertWidget(0, self.empty_hint)

    # -- auto-scroll: keep the newest text in view unless the user scrolled up
    def _on_scroll(self, value: int):
        sb = self.scroll.verticalScrollBar()
        self.follow = value >= sb.maximum() - 6

    def _on_range(self, _lo: int, hi: int):
        if self.follow:
            self.scroll.verticalScrollBar().setValue(hi)

    # -- row construction
    def _make_label(self, object_name: str) -> QLabel:
        lbl = QLabel(self.host)
        lbl.setObjectName(object_name)
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return lbl

    def _new_row(self, sid: int) -> dict:
        self.empty_hint.hide()
        widget = QFrame(self.host)
        widget.setObjectName("row")
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(14, 10, 12, 10)
        layout.setSpacing(14)

        orig = self._make_label("orig")
        trans = self._make_label("trans")
        trans.setText("…")
        trans.setProperty("placeholder", True)

        sep = QFrame(widget)
        sep.setObjectName("divider")
        sep.setFixedWidth(1)

        speak = QPushButton("🔊", widget)
        speak.setObjectName("iconBtn")
        speak.setToolTip("Read this translation aloud")
        speak.setCursor(Qt.CursorShape.PointingHandCursor)
        speak.hide()

        layout.addWidget(orig, 1)
        layout.addWidget(sep)
        layout.addWidget(trans, 1)
        layout.addWidget(speak, 0, Qt.AlignmentFlag.AlignTop)

        # insert before the trailing stretch
        self.host_layout.insertWidget(self.host_layout.count() - 1, widget)
        row = {"widget": widget, "orig": orig, "trans": trans, "speak": speak,
               "orig_final": False, "trans_final": False, "orig_text": "", "trans_text": ""}
        speak.clicked.connect(lambda _=False, r=row: self.speak_requested.emit(r["trans_text"]))
        self.rows[sid] = row
        return row

    @staticmethod
    def _set_text(label: QLabel, text: str, draft: bool, placeholder: bool = False):
        label.setText(text)
        label.setProperty("draft", draft)
        label.setProperty("placeholder", placeholder)
        label.style().unpolish(label)
        label.style().polish(label)

    # -- public API
    def is_empty(self) -> bool:
        return not self.rows

    def upsert(self, kind: str, sid: int, text: str, is_final: bool):
        if not text or sid <= self.floor:
            return
        row = self.rows.get(sid)
        if row is None:
            row = self._new_row(sid)
            self.max_sid = max(self.max_sid, sid)

        if kind == "orig":
            if row["orig_final"]:
                return
            row["orig_text"] = text
            self._set_text(row["orig"], text, draft=not is_final)
            row["orig_final"] = is_final
        else:
            if row["trans_final"]:
                return
            row["trans_text"] = text
            self._set_text(row["trans"], text, draft=not is_final)
            row["trans_final"] = is_final
            row["speak"].setVisible(is_final)

        self._trim()

    def set_limit(self, limit: int):
        self.limit = int(limit)
        self._trim()

    def _trim(self):
        if self.limit <= 0:
            return
        while len(self.rows) > self.limit:
            sid = next(iter(self.rows))
            if not self.rows[sid]["orig_final"]:
                break  # never delete the sentence that is still being spoken
            self._remove_row(sid)

    def _remove_row(self, sid: int):
        row = self.rows.pop(sid)
        self.host_layout.removeWidget(row["widget"])
        row["widget"].deleteLater()
        self.floor = max(self.floor, sid)

    def clear(self):
        for sid in list(self.rows):
            self._remove_row(sid)
        self.floor = max(self.floor, self.max_sid)
        self.follow = True
        self.empty_hint.show()

    def copy_text(self, kind: str) -> str:
        key = "orig_text" if kind == "orig" else "trans_text"
        return "\n".join(r[key] for r in self.rows.values() if r[key]).strip()

    def last_translation(self) -> str:
        for sid in reversed(list(self.rows)):
            if self.rows[sid]["trans_final"] and self.rows[sid]["trans_text"]:
                return self.rows[sid]["trans_text"]
        return ""


# ---------------------------------------------------------------- main window

class Bro2HAWindow(QWidget):
    RESIZE_MIN = QSize(760, 440)

    def __init__(self):
        super().__init__()
        self.settings = load_settings()
        self.is_locked = False
        self.capture_thread = None
        self.transcriber_thread = None
        self.active_source = None
        self.device_label = "CPU"
        self.audio_queue = queue.Queue(maxsize=40)
        self.capture_is_mic = False
        self.speaker = tts.Speaker()
        self._hotkey_handles = []
        self._hotkey_error = ""
        self._sync_speaker()

        self.bridge = AppBridge()

        self.setObjectName("root")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("Bro2HA Translator")
        self.setMinimumSize(self.RESIZE_MIN)
        self.resize(int(self.settings.get("window_width", 1120)), int(self.settings.get("window_height", 640)))

        self._build_ui()
        self.transcript.speak_requested.connect(self._speak_now)
        self.bridge.orig_signal.connect(lambda s, t, f: self.transcript.upsert("orig", s, t, f))
        self.bridge.trans_signal.connect(self._on_trans)
        self.bridge.status_signal.connect(self._on_status)
        self.bridge.level_signal.connect(self.level_meter.set_level)
        self.bridge.device_signal.connect(self._set_device)
        self.bridge.toggle_lock_signal.connect(self._toggle_click_through)
        self.bridge.action_signal.connect(self._on_action)
        self._apply_style()
        self.setWindowOpacity(float(self.settings.get("opacity", 0.96)))
        if self.settings.get("always_on_top", False):
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
            self.pin_btn.setChecked(True)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(5000)
        self._refresh_timer.timeout.connect(self._refresh_apps_if_changed)

        self._bind_hotkeys()

        self._show_picker()
        self._set_status("Choose a sound source to start", "idle")
        self._set_device("CUDA" if self._cuda_available() else "CPU")

    # ------------------------------------------------------------ UI build
    @staticmethod
    def _cuda_available() -> bool:
        try:
            return ctranslate2.get_cuda_device_count() > 0
        except Exception:
            return False

    def _build_ui(self):
        outer = QHBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(8)
        outer.addWidget(self._build_rail())
        root = QVBoxLayout()
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        outer.addLayout(root, 1)

        # -- header
        self.header = DragArea(self)
        self.header.setFixedHeight(60)
        h = QHBoxLayout(self.header)
        h.setContentsMargins(14, 6, 10, 6)
        h.setSpacing(10)

        self.brand_dot = QLabel("●", self.header)
        self.brand_dot.setStyleSheet(f"color: {self.settings['accent_color']}; font-size: 14px;")
        self.brand = QLabel("Bro2HA Translator", self.header)
        self.brand.setObjectName("brand")
        h.addWidget(self.brand_dot)
        h.addWidget(self.brand)
        h.addSpacing(14)

        self.src_combo = QComboBox(self.header)
        for name, code in SRC_LANGUAGES:
            self.src_combo.addItem(name, code)
        self._select_data(self.src_combo, self.settings.get("src_lang", "auto"))
        self.src_combo.currentIndexChanged.connect(self._on_language_changed)
        h.addWidget(self.src_combo)

        arrow = QLabel("→", self.header)
        arrow.setObjectName("muted")
        h.addWidget(arrow)

        self.tgt_combo = QComboBox(self.header)
        for name, code in TGT_LANGUAGES:
            self.tgt_combo.addItem(name, code)
        self._select_data(self.tgt_combo, self.settings.get("tgt_lang", "en"))
        self.tgt_combo.currentIndexChanged.connect(self._on_language_changed)
        h.addWidget(self.tgt_combo)

        if IS_MAC:
            # the system font is wider than Segoe UI: give the pickers room, drop the repeated brand
            self.brand.hide()
            self.brand_dot.hide()
            self.src_combo.setFixedWidth(190)
            self.tgt_combo.setFixedWidth(190)

        h.addStretch(1)

        self.status_lbl = QLabel("", self.header)
        self.status_lbl.setObjectName("status")
        h.addWidget(self.status_lbl)

        self.stop_btn = QPushButton("Stop", self.header)
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.clicked.connect(self._stop_and_go_idle)
        self.stop_btn.hide()
        h.addWidget(self.stop_btn)


        self.level_meter = LevelMeter(self.settings["accent_color"], self.header)
        h.addWidget(self.level_meter)

        self.mic_btn = IconButton("mic", self.header, checkable=True)
        self.mic_btn.setToolTip("Translate my voice (microphone)")
        self.mic_btn.clicked.connect(self._toggle_mic)
        h.addWidget(self.mic_btn)

        self.pin_btn = IconButton("pin", self.header, checkable=True)
        self.pin_btn.setToolTip("Always on top")
        self.pin_btn.clicked.connect(self._toggle_always_on_top)
        h.addWidget(self.pin_btn)

        self.min_btn = IconButton("min", self.header)
        self.min_btn.setToolTip("Minimize")
        self.min_btn.clicked.connect(self.showMinimized)
        h.addWidget(self.min_btn)

        self.close_btn = IconButton("close", self.header)
        self.close_btn.setToolTip("Close")
        self.close_btn.clicked.connect(self.close)
        h.addWidget(self.close_btn)

        root.addWidget(self.header)

        # -- body card
        self.body = QFrame(self)
        self.body.setObjectName("body")
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(14, 14, 14, 14)
        body_layout.setSpacing(0)

        self.stack = QStackedWidget(self.body)
        body_layout.addWidget(self.stack)
        root.addWidget(self.body, 1)

        self.picker_page = self._build_picker_page()
        self.live_page = self._build_live_page()
        self.stack.addWidget(self.picker_page)
        self.stack.addWidget(self.live_page)

        # -- footer
        footer = QHBoxLayout()
        footer.setContentsMargins(10, 6, 0, 0)
        self.footer_lbl = QLabel("", self)
        self.footer_lbl.setObjectName("muted")
        footer.addWidget(self.footer_lbl)
        footer.addStretch(1)
        grip = QSizeGrip(self)
        footer.addWidget(grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        root.addLayout(footer)

    def _build_rail(self) -> QWidget:
        rail = QFrame(self)
        rail.setObjectName("rail")
        rail.setFixedWidth(68)
        v = QVBoxLayout(rail)
        v.setContentsMargins(0, 16, 0, 16)
        v.setSpacing(12)
        v.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.rail_logo = LogoButton(os.path.join(BASE_DIR, "icon.png"), rail)
        self.rail_logo.clicked.connect(self._go_live)
        v.addWidget(self.rail_logo)
        v.addSpacing(10)
        self.rail_apps = IconButton("source", rail, checkable=True, size=40)
        self.rail_apps.setToolTip("Choose a sound source")
        self.rail_apps.clicked.connect(self._show_picker)
        v.addWidget(self.rail_apps)
        v.addStretch(1)
        self.rail_settings = IconButton("gear", rail, size=40)
        self.rail_settings.setToolTip("Settings")
        self.rail_settings.clicked.connect(self._open_settings)
        v.addWidget(self.rail_settings)
        return rail

    def _go_live(self):
        if self.transcript_active():
            self._show_live()
        else:
            self._show_picker()

    def transcript_active(self) -> bool:
        return self.capture_thread is not None or not self.transcript.is_empty()

    def _build_picker_page(self) -> QWidget:
        page = QWidget(self.stack)
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)

        # Left: whole computer
        left = QFrame(page)
        left.setObjectName("card")
        left.setFixedWidth(300)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(20, 20, 20, 20)
        lv.setSpacing(10)
        title = QLabel("Everything on this Mac" if IS_MAC else "Everything on this PC", left)
        title.setObjectName("emptyTitle")
        lv.addWidget(title)
        desc = QLabel("Translates all sound that plays through your speakers or headphones "
                      "(system audio). Apps are not separated.", left)
        desc.setObjectName("subtitle")
        desc.setWordWrap(True)
        lv.addWidget(desc)
        lv.addStretch(1)
        self.btn_desktop = QPushButton("Listen to computer sound", left)
        self.btn_desktop.setObjectName("primary")
        self.btn_desktop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_desktop.clicked.connect(self._start_desktop_loopback)
        lv.addWidget(self.btn_desktop)
        self.btn_mic = QPushButton("🎙  Translate my voice", left)
        self.btn_mic.setObjectName("ghost")
        self.btn_mic.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mic.setToolTip("Speech from your microphone, translated live")
        self.btn_mic.clicked.connect(self._start_mic)
        lv.addWidget(self.btn_mic)
        row.addWidget(left)

        # Right: one application
        right = QFrame(page)
        right.setObjectName("card")
        rv = QVBoxLayout(right)
        rv.setContentsMargins(20, 18, 16, 16)
        rv.setSpacing(10)

        head = QHBoxLayout()
        ttl = QVBoxLayout()
        ttl.setSpacing(2)
        t1 = QLabel("One application", right)
        t1.setObjectName("emptyTitle")
        t2 = QLabel("Only that app's audio is translated. Everything else is ignored.", right)
        t2.setObjectName("subtitle")
        ttl.addWidget(t1)
        ttl.addWidget(t2)
        head.addLayout(ttl, 1)
        self.btn_refresh = QPushButton("⟳  Refresh", right)
        self.btn_refresh.setObjectName("ghost")
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh.clicked.connect(lambda: self._populate_apps(force=True))
        head.addWidget(self.btn_refresh, 0, Qt.AlignmentFlag.AlignTop)
        rv.addLayout(head)

        self.search = QLineEdit(right)
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search apps…")
        self.search.textChanged.connect(self._filter_apps)
        rv.addWidget(self.search)

        self.apps_scroll = QScrollArea(right)
        self.apps_scroll.setWidgetResizable(True)
        self.apps_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.apps_host = QWidget(self.apps_scroll)
        self.apps_host.setObjectName("rowsHost")
        self.apps_layout = QVBoxLayout(self.apps_host)
        self.apps_layout.setContentsMargins(0, 0, 4, 0)
        self.apps_layout.setSpacing(4)
        self.apps_layout.addStretch(1)
        self.apps_scroll.setWidget(self.apps_host)
        rv.addWidget(self.apps_scroll, 1)

        self.apps_empty = QLabel("", right)
        self.apps_empty.setObjectName("muted")
        self.apps_empty.setWordWrap(True)
        self.apps_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        rv.addWidget(self.apps_empty)

        row.addWidget(right, 1)
        self._app_signature = None
        return page

    def _build_live_page(self) -> QWidget:
        page = QWidget(self.stack)
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)

        # Column headers
        head = QHBoxLayout()
        head.setContentsMargins(16, 0, 16, 0)
        head.setSpacing(18)
        self.col_orig = QLabel("ORIGINAL", page)
        self.col_orig.setObjectName("colTitle")
        self.col_trans = QLabel("TRANSLATION", page)
        self.col_trans.setObjectName("colTitleTrans")
        head.addWidget(self.col_orig, 1)
        head.addSpacing(1)
        head.addWidget(self.col_trans, 1)
        v.addLayout(head)

        self.transcript = TranscriptView(int(self.settings.get("history_limit", 20)), page)
        v.addWidget(self.transcript, 1)

        bar = QHBoxLayout()
        bar.setContentsMargins(12, 0, 12, 0)
        bar.setSpacing(8)
        self.limit_lbl = QLabel("", page)
        self.limit_lbl.setObjectName("pill")
        bar.addWidget(self.limit_lbl)
        bar.addStretch(1)

        self.copy_orig_btn = QPushButton("Copy original", page)
        self.copy_orig_btn.setObjectName("copyBtn")
        self.copy_orig_btn.clicked.connect(lambda: self._copy("orig", self.copy_orig_btn))
        bar.addWidget(self.copy_orig_btn)

        self.copy_trans_btn = QPushButton("Copy translation", page)
        self.copy_trans_btn.setObjectName("copyBtn")
        self.copy_trans_btn.clicked.connect(lambda: self._copy("trans", self.copy_trans_btn))
        bar.addWidget(self.copy_trans_btn)

        self.clear_btn = QPushButton("Clear chat", page)
        self.clear_btn.setObjectName("ghost")
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.clicked.connect(self._clear_chat)
        bar.addWidget(self.clear_btn)
        v.addLayout(bar)
        self._update_limit_label()
        return page

    # ------------------------------------------------------------ styling
    def _apply_style(self):
        self.setStyleSheet(build_stylesheet(self.settings))
        self.setFont(pick_font(self.settings.get("font_family", ""), int(self.settings.get("font_size", 15))))
        self.brand_dot.setStyleSheet(f"color: {self.settings['accent_color']}; font-size: 14px;")
        self.level_meter.set_accent(self.settings["accent_color"])
        for btn in self.findChildren(IconButton):
            btn.set_colors(self.settings["muted_color"], self.settings["accent_color"])
        self.rail_logo.set_colors(self.settings["muted_color"], self.settings["accent_color"])
        self._refresh_device_badge()
        self._update_limit_label()

    def _update_limit_label(self):
        n = int(self.settings.get("history_limit", 20))
        self.limit_lbl.setText(f"Keeps last {n} sentences" if n > 0 else "Keeps all sentences")

    def _set_status(self, text: str, state: str = "idle"):
        self.status_lbl.setText(text)
        self.status_lbl.setProperty("state", state)
        self.status_lbl.style().unpolish(self.status_lbl)
        self.status_lbl.style().polish(self.status_lbl)

    def _set_device(self, dev: str):
        self.device_label = "GPU" if "CUDA" in (dev or "").upper() else "CPU"
        self._refresh_device_badge()

    def _refresh_device_badge(self):
        self.footer_lbl.setText(f"Recognition: {self.device_label} · model "
                                f"{self._effective_model_label()} · pause {self.settings.get('silence_pause', 0.6):.1f}s")

    def _effective_model_label(self) -> str:
        m = self.settings.get("whisper_model", "auto")
        if m != "auto":
            return m
        if self.transcriber_thread is not None and getattr(self.transcriber_thread, "loaded_model_name", None):
            return self.transcriber_thread.loaded_model_name
        return "large-v3-turbo" if self._cuda_available() else "small"

    @staticmethod
    def _select_data(combo: QComboBox, code: str):
        idx = combo.findData(code)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    # ------------------------------------------------------------ pages
    def _show_picker(self):
        self.stack.setCurrentWidget(self.picker_page)
        self.rail_apps.setChecked(True)
        self.rail_logo.set_active(False)
        self.stop_btn.hide()
        self._populate_apps(force=True)
        self._refresh_timer.start()

    def _show_live(self):
        self._refresh_timer.stop()
        self.stack.setCurrentWidget(self.live_page)
        self.rail_logo.set_active(True)
        self.rail_apps.setChecked(False)
        self.stop_btn.show()
        self._update_column_titles()

    def _update_column_titles(self):
        self.col_orig.setText(f"ORIGINAL · {self.src_combo.currentText().upper()}")
        self.col_trans.setText(f"TRANSLATION · {self.tgt_combo.currentText().upper()}")

    def _populate_apps(self, force: bool = False):
        apps = get_active_audio_apps()
        signature = tuple((a["name"], tuple(a["pids"]), a["active"]) for a in apps)
        if not force and signature == self._app_signature:
            return
        self._app_signature = signature

        while self.apps_layout.count() > 1:
            item = self.apps_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        for info in apps:
            row = AppRow(info, self.apps_host)
            row.clicked.connect(self._start_app_capture)
            self.apps_layout.insertWidget(self.apps_layout.count() - 1, row)

        self._filter_apps(self.search.text())

    def _refresh_apps_if_changed(self):
        if self.stack.currentWidget() is self.picker_page:
            self._populate_apps(force=False)

    def _filter_apps(self, text: str):
        q = (text or "").strip().lower()
        total = visible = 0
        for i in range(self.apps_layout.count()):
            w = self.apps_layout.itemAt(i).widget()
            if isinstance(w, AppRow):
                total += 1
                hay = f"{w.info['name']} {w.info.get('title', '')}".lower()
                show = (not q) or (q in hay)
                w.setVisible(show)
                visible += int(show)
        if total == 0:
            self.apps_empty.setText("No apps found. Start the app you want to translate, then press Refresh.")
        elif visible == 0:
            self.apps_empty.setText("No apps match your search.")
        else:
            self.apps_empty.setText("")
        self.apps_empty.setVisible(bool(self.apps_empty.text()))

    # ------------------------------------------------------------ capture
    RESTART_KEYS = ("whisper_model", "beam_size", "translator_backend", "api_keys",
                    "openai_base_url", "openai_model", "anthropic_model")

    # ------------------------------------------------------------ transcriber
    def _ensure_transcriber(self):
        src = self.src_combo.currentData() or "auto"
        tgt = self.tgt_combo.currentData() or "en"
        if self.transcriber_thread is None or not self.transcriber_thread.is_alive():
            self.transcriber_thread = TranscriberWorker(
                audio_queue=self.audio_queue,
                orig_callback=lambda sid, t, f: self.bridge.orig_signal.emit(sid, t, f),
                trans_callback=lambda sid, t, f: self.bridge.trans_signal.emit(sid, t, f),
                status_callback=lambda s: self.bridge.status_signal.emit(s),
                device_callback=lambda d: self.bridge.device_signal.emit(d),
                source_lang=src,
                target_lang=tgt,
                model_name=self.settings.get("whisper_model", "auto"),
                beam_size=int(self.settings.get("beam_size", 2)),
                translator=make_translator(self.settings),
            )
            self.transcriber_thread.start()
        else:
            self.transcriber_thread.set_languages(src, tgt)

    def _stop_transcriber(self):
        t = self.transcriber_thread
        if t is None:
            return
        t.stop()
        try:
            self.audio_queue.put(None, timeout=1)
        except queue.Full:
            pass
        t.join(timeout=8)
        self.transcriber_thread = None

    # ------------------------------------------------------------ capture
    def _stop_capture(self):
        if self.capture_thread:
            self.capture_thread.stop()
            self.capture_thread = None
        self.active_source = None
        self.capture_is_mic = False
        self.mic_btn.setChecked(False)

    def _stop_and_go_idle(self):
        self._stop_capture()
        self._set_status("Stopped. Choose a sound source", "idle")
        self.level_meter.set_level(0.0)
        self._show_picker()

    def _start_app_capture(self, info: dict):
        self._stop_capture()
        self._ensure_transcriber()
        self.active_source = info["name"].removesuffix(".exe")
        self.capture_thread = ProcessLoopbackCapture(
            selected_pids=info["pids"],
            audio_queue=self.audio_queue,
            status_callback=lambda s: self.bridge.status_signal.emit(s),
            level_callback=lambda rms: self.bridge.level_signal.emit(rms),
            silence_pause=float(self.settings.get("silence_pause", 0.6)),
        )
        self.capture_thread.start()
        self._begin_live(f"Listening · {self.active_source}")

    def _start_desktop_loopback(self):
        self._stop_capture()
        devices, default_dev = get_wasapi_loopback_devices()
        dev = default_dev or (devices[0] if devices else None)
        if not dev:
            self._set_status("No output device found", "error")
            return
        self._ensure_transcriber()
        self.active_source = "Computer sound"
        self.capture_thread = WASAPILoopbackCapture(
            device_info=dev,
            audio_queue=self.audio_queue,
            status_callback=lambda s: self.bridge.status_signal.emit(s),
            level_callback=lambda rms: self.bridge.level_signal.emit(rms),
            silence_pause=float(self.settings.get("silence_pause", 0.6)),
        )
        self.capture_thread.start()
        self._begin_live("Listening · Computer sound")

    def _start_mic(self):
        self._stop_capture()
        try:
            dev = get_default_input_device()
        except Exception as e:
            self._set_status(f"No microphone found: {e}", "error")
            self.mic_btn.setChecked(False)
            return
        self._ensure_transcriber()
        self.active_source = "My voice"
        self.capture_is_mic = True
        self.capture_thread = WASAPILoopbackCapture(
            device_info=dev,
            audio_queue=self.audio_queue,
            status_callback=lambda s: self.bridge.status_signal.emit(s),
            level_callback=lambda rms: self.bridge.level_signal.emit(rms),
            silence_pause=float(self.settings.get("silence_pause", 0.6)),
        )
        self.capture_thread.start()
        self.mic_btn.setChecked(True)
        self._begin_live("🎙 Translating my voice")

    def _toggle_mic(self):
        if self.capture_thread is not None and self.capture_is_mic:
            self._stop_and_go_idle()
        else:
            self._start_mic()

    def _begin_live(self, status: str):
        self._show_live()
        self._set_status("Live", "live")

    def _on_status(self, msg: str):
        if msg.startswith(CAPTURE_ERROR_PREFIXES):
            self._stop_capture()
            self._set_status(msg, "error")
            self._show_picker()
        elif msg.startswith("Loading") or msg.startswith("Model ready"):
            if self.capture_thread is not None:
                self.footer_lbl.setText(msg)
            else:
                self._set_status(msg, "busy")
        elif msg.startswith("Load error"):
            self._set_status(msg, "error")

    def _on_trans(self, sid: int, text: str, is_final: bool):
        self.transcript.upsert("trans", sid, text, is_final)
        if is_final and self.capture_is_mic and self.settings.get("tts_mic_auto", True):
            self._speak(text)

    # ------------------------------------------------------------ transcript actions
    def _clear_chat(self):
        self.transcript.clear()

    def _copy(self, kind: str, btn: QPushButton):
        text = self.transcript.copy_text(kind)
        QApplication.clipboard().setText(text)
        original = btn.text()
        btn.setText("Copied ✓")
        QTimer.singleShot(1200, lambda: btn.setText(original))

    # ------------------------------------------------------------ speech
    def _sync_speaker(self):
        self.speaker.enabled = bool(self.settings.get("tts_enabled", True))
        self.speaker.voice_name = self.settings.get("tts_voice", "auto")
        self.speaker.rate = int(self.settings.get("tts_rate", 0))

    def _speak(self, text: str, lang: str = None):
        """Queues text for reading aloud, after anything already being spoken."""
        self.speaker.speak(text, lang or self.tgt_combo.currentData() or "en")

    def _speak_now(self, text: str):
        """Cancels current speech and reads this message immediately (row buttons)."""
        self.speaker.stop()
        self._speak(text)

    def _speak_last(self):
        text = self.transcript.last_translation()
        if text:
            self._speak_now(text)

    # ------------------------------------------------------------ hotkeys
    def _bind_hotkeys(self):
        for handle in self._hotkey_handles:
            try:
                keyboard.remove_hotkey(handle)
            except Exception:
                pass
        self._hotkey_handles = []
        errors = []
        for action, combo in (self.settings.get("hotkeys") or {}).items():
            if not combo:
                continue
            try:
                handle = keyboard.add_hotkey(combo, lambda a=action: self.bridge.action_signal.emit(a))
                self._hotkey_handles.append(handle)
            except Exception as e:
                errors.append(f"{action} ({combo}): {e}")
        self._hotkey_error = "; ".join(errors)
        if errors:
            print(f"[Hotkey] {self._hotkey_error}")

    def _on_action(self, name: str):
        if name == "toggle_click_through":
            self._toggle_click_through()
        elif name == "clear_chat":
            self._clear_chat()
        elif name == "stop":
            if self.capture_thread is not None:
                self._stop_and_go_idle()
        elif name == "voice_mic":
            self._toggle_mic()
        elif name == "speak_last":
            self._speak_last()

    # ------------------------------------------------------------ languages
    def _on_language_changed(self):
        src = self.src_combo.currentData() or "auto"
        tgt = self.tgt_combo.currentData() or "en"
        self.settings["src_lang"] = src
        self.settings["tgt_lang"] = tgt
        save_settings(self.settings)
        self._update_column_titles()
        if self.transcriber_thread and self.transcriber_thread.is_alive():
            self.transcriber_thread.set_languages(src, tgt)

    # ------------------------------------------------------------ settings
    def _open_settings(self):
        try:
            voices = tts.list_voices()
        except Exception:
            voices = []
        dialog = SettingsDialog(self.settings, voices=voices, parent=self)

        def on_change(changes: dict):
            self._apply_settings(changes)
            dialog.show_hotkey_error(f"Not registered: {self._hotkey_error}" if self._hotkey_error
                                     else "All hotkeys are active.")

        dialog.settingsChanged.connect(on_change)
        dialog.show_hotkey_error(f"Not registered: {self._hotkey_error}" if self._hotkey_error
                                 else "All hotkeys are active.")
        dialog.exec()

    def _apply_settings(self, changes: dict):
        self.settings.update(changes)
        save_settings(self.settings)

        if "opacity" in changes:
            self.setWindowOpacity(float(changes["opacity"]))
        if "history_limit" in changes:
            self.transcript.set_limit(int(changes["history_limit"]))
        if "hotkeys" in changes:
            self._bind_hotkeys()
        if any(k in changes for k in ("tts_enabled", "tts_voice", "tts_rate")):
            self._sync_speaker()
        self._apply_style()

        if any(k in changes for k in self.RESTART_KEYS) and self.transcriber_thread is not None:
            listening = self.capture_thread is not None
            self._stop_transcriber()
            if listening:
                self._ensure_transcriber()

    def _toggle_always_on_top(self):
        on = self.pin_btn.isChecked()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        self.settings["always_on_top"] = on
        save_settings(self.settings)
        self.show()

    # ------------------------------------------------------------ click-through
    def _set_click_through(self, locked: bool):
        self.is_locked = locked
        try:
            if IS_MAC:
                mac_system.set_click_through(self, locked)
                return
            hwnd = int(self.winId())
            ex = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if locked:
                ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_TRANSPARENT | WS_EX_LAYERED)
            else:
                ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex & ~WS_EX_TRANSPARENT)
        except Exception as e:
            print(f"[ClickThrough] Error: {e}")

    def _toggle_click_through(self):
        self._set_click_through(not self.is_locked)

    # ------------------------------------------------------------ window
    def showEvent(self, event):
        super().showEvent(event)
        # Qt recreates the native window when flags change, so re-apply every time
        if IS_MAC:
            mac_system.float_over_fullscreen(self)
            mac_system.set_click_through(self, self.is_locked)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, 22, 22)
        p.fillPath(path, QColor(self.settings["bg_color"]))
        p.save()
        p.setClipPath(path)
        w, h = rect.width(), rect.height()
        self._glow(p, rect, w * 1.0, -h * 0.15, max(w, h) * 0.55, QColor(249, 115, 22, 70))
        self._glow(p, rect, -w * 0.1, h * 1.1, max(w, h) * 0.6, QColor(59, 130, 246, 70))
        p.restore()
        p.setPen(QPen(QColor(self.settings["border_color"]), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.end()

    @staticmethod
    def _glow(p, rect, cx, cy, radius, color):
        grad = QRadialGradient(rect.x() + cx, rect.y() + cy, radius)
        clear = QColor(color)
        clear.setAlpha(0)
        grad.setColorAt(0.0, color)
        grad.setColorAt(1.0, clear)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(grad))
        p.drawRect(rect)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.settings["window_width"] = self.width()
        self.settings["window_height"] = self.height()

    def closeEvent(self, event):
        self._refresh_timer.stop()
        self._stop_capture()
        self._stop_transcriber()
        for handle in self._hotkey_handles:
            try:
                keyboard.remove_hotkey(handle)
            except Exception:
                pass
        self.speaker.shutdown()
        save_settings(self.settings)
        super().closeEvent(event)


# ---------------------------------------------------------------- entry

def main():
    try:
        # Own taskbar identity, so Windows shows our icon instead of Python's
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Bro2HA.Translator")
    except Exception:
        pass
    app = QApplication(sys.argv)
    if IS_MAC:
        app.setStyle("Fusion")  # the native style ignores parts of the stylesheet
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark)  # all themes are dark
    from PyQt6.QtGui import QIcon
    app.setWindowIcon(QIcon(os.path.join(BASE_DIR, "icon.ico")))
    app.setApplicationName("Bro2HA Translator")
    window = Bro2HAWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
