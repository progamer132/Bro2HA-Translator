"""
ui_components.py - Reusable widgets for the Bro2HA Translator window.

- DragArea:        header strip that drags the frameless window
- LevelMeter:      animated audio-level bars
- AppRow:          clickable row for one application (icon, name, status)
- HotkeyEdit:      button that records a key combination when clicked
- SettingsDialog:  grouped settings sheet (theme, text, recognition, translation, voice, hotkeys)
"""

import os
import sys
import math

from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QFileInfo, QSize, QRectF, QPointF
from PyQt6.QtGui import (
    QColor, QPainter, QBrush, QFont, QFontDatabase, QIcon, QKeySequence,
    QPen, QPainterPath, QPixmap,
)
from PyQt6.QtWidgets import (
    QWidget, QFrame, QHBoxLayout, QVBoxLayout, QLabel, QPushButton, QSlider,
    QDialog, QComboBox, QSpinBox, QFileIconProvider, QGridLayout, QLineEdit,
    QCheckBox, QScrollArea,
)

from config import THEMES, apply_theme

IS_MAC = sys.platform == "darwin"


# ---------------------------------------------------------------- helpers

def make_font(family_list: str, size: int, bold: bool = False) -> QFont:
    """Returns a QFont for the first family in a comma-separated list that is installed."""
    installed = set(QFontDatabase.families())
    chosen = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont).family()
    for name in [f.strip() for f in family_list.split(",") if f.strip()]:
        if name in installed:
            chosen = name
            break
    font = QFont(chosen, size)
    if bold:
        font.setWeight(QFont.Weight.DemiBold)
    return font


def app_icon_for_exe(exe_path: str) -> QIcon:
    """Uses Windows' own file icon for the executable (same icon as Explorer)."""
    if exe_path and os.path.exists(exe_path):
        try:
            return QFileIconProvider().icon(QFileInfo(exe_path))
        except Exception:
            pass
    return QIcon()


# Qt key -> keyboard-library key name, for keys whose names differ
_KEY_NAMES = {
    Qt.Key.Key_Space: "space", Qt.Key.Key_Return: "enter", Qt.Key.Key_Enter: "enter",
    Qt.Key.Key_Escape: "esc", Qt.Key.Key_Tab: "tab", Qt.Key.Key_Backspace: "backspace",
    Qt.Key.Key_Delete: "delete", Qt.Key.Key_Insert: "insert", Qt.Key.Key_Home: "home",
    Qt.Key.Key_End: "end", Qt.Key.Key_PageUp: "page up", Qt.Key.Key_PageDown: "page down",
    Qt.Key.Key_Left: "left", Qt.Key.Key_Right: "right", Qt.Key.Key_Up: "up", Qt.Key.Key_Down: "down",
}


def hotkey_text(key_name: str) -> str:
    """Human-readable form of 'ctrl+shift+x' -> 'Ctrl+Shift+X'."""
    return "+".join(p.strip().capitalize() if len(p) > 1 else p.upper() for p in key_name.split("+")) if key_name else "—"


# ---------------------------------------------------------------- widgets

class DragArea(QWidget):
    """Transparent strip that moves the top-level window when dragged."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._offset = None

    def mousePressEvent(self, event):
        win = self.window()
        if event.button() == Qt.MouseButton.LeftButton and not getattr(win, "is_locked", False):
            self._offset = event.globalPosition().toPoint() - win.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.window().move(event.globalPosition().toPoint() - self._offset)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._offset = None


class LevelMeter(QWidget):
    """Wide live level meter (14 bars). Call set_level(rms) from the capture thread's signal."""

    BARS = 14

    def __init__(self, accent="#7C9CFF", parent=None):
        super().__init__(parent)
        self._color = QColor(accent)
        self._target = 0.0
        self._value = 0.0
        self._phase = 0.0
        self.setFixedSize(150, 28)
        self.setToolTip("Live audio level")
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_accent(self, color: str):
        self._color = QColor(color)
        self.update()

    def set_level(self, rms: float):
        self._target = max(0.0, min(1.0, float(rms) * 14.0))

    def _tick(self):
        self._value = 0.6 * self._value + 0.4 * self._target
        self._target *= 0.85
        self._phase += 0.28
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        bar_w, gap = 3.0, 3.6
        total = self.BARS * bar_w + (self.BARS - 1) * gap
        x0 = (self.width() - total) / 2
        active = self._value > 0.03
        shape_color = QColor(self._color) if active else QColor(120, 126, 145, 120)
        p.setBrush(QBrush(shape_color))
        for i in range(self.BARS):
            # each bar has its own shape so the meter reads as a waveform, not a flat row
            shape = 0.35 + 0.65 * abs(math.sin(i * 0.8 + self._phase * 0.5))
            wobble = 0.6 + 0.4 * math.sin(self._phase + i * 1.1)
            h = 3.0 + self._value * 24.0 * shape * wobble if active else 3.0 + 2.0 * shape
            h = min(h, self.height())
            x = x0 + i * (bar_w + gap)
            y = (self.height() - h) / 2
            p.drawRoundedRect(QRectF(x, y, bar_w, h), 1.5, 1.5)
        p.end()


# ---------------------------------------------------------------- icons (drawn, not emoji)

def _draw_icon(p: QPainter, name: str, rect: QRectF, color: QColor):
    """Draws a 24x24 line icon scaled into rect."""
    p.save()
    p.translate(rect.x(), rect.y())
    s = rect.width() / 24.0
    p.scale(s, s)
    pen = QPen(color, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    if name == "source":
        # speaker with two sound waves: the audio source picker
        body = QPainterPath()
        body.moveTo(3, 9.5)
        body.lineTo(6.5, 9.5)
        body.lineTo(11.5, 5.5)
        body.lineTo(11.5, 18.5)
        body.lineTo(6.5, 14.5)
        body.lineTo(3, 14.5)
        body.closeSubpath()
        p.drawPath(body)
        p.drawArc(QRectF(12.5, 8.0, 5.0, 8.0), -70 * 16, 140 * 16)
        p.drawArc(QRectF(14.5, 5.0, 9.0, 14.0), -60 * 16, 120 * 16)
    elif name == "gear":
        # cog: ring with eight teeth
        p.drawEllipse(QPointF(12, 12), 6.2, 6.2)
        p.drawEllipse(QPointF(12, 12), 2.6, 2.6)
        for i in range(8):
            ang = math.radians(i * 45)
            x1, y1 = 12 + 6.2 * math.cos(ang), 12 + 6.2 * math.sin(ang)
            x2, y2 = 12 + 9.4 * math.cos(ang), 12 + 9.4 * math.sin(ang)
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    elif name == "mic":
        p.drawRoundedRect(QRectF(9, 3, 6, 11), 3, 3)
        p.drawArc(QRectF(6, 8, 12, 10), 180 * 16, 180 * 16)
        p.drawLine(QPointF(12, 18), QPointF(12, 21))
        p.drawLine(QPointF(9, 21), QPointF(15, 21))
    elif name == "pin":
        p.drawEllipse(QPointF(12, 8.5), 3.6, 3.6)
        p.drawLine(QPointF(12, 12.1), QPointF(12, 20.5))
        p.drawLine(QPointF(8.8, 12.1), QPointF(15.2, 12.1))
    elif name == "min":
        p.drawLine(QPointF(6, 12), QPointF(18, 12))
    elif name == "close":
        p.drawLine(QPointF(7, 7), QPointF(17, 17))
        p.drawLine(QPointF(17, 7), QPointF(7, 17))
    p.restore()


class IconButton(QPushButton):
    """Flat icon button with a soft hover / checked state. Icon colours follow the theme."""

    def __init__(self, icon: str, parent=None, checkable: bool = False, size: int = 34):
        super().__init__(parent)
        self._icon = icon
        self._muted = QColor("#8A90A3")
        self._accent = QColor("#60A5FA")
        self.setObjectName("iconBtnGlass")
        self.setCheckable(checkable)
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_colors(self, muted: str, accent: str):
        self._muted = QColor(muted)
        self._accent = QColor(accent)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        hover = self.underMouse()
        if self.isChecked() or hover:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 26 if self.isChecked() else 14))
            p.drawRoundedRect(r, 11, 11)
        if self.isChecked():
            color = self._accent
        elif hover:
            color = QColor(243, 245, 251)
        else:
            color = self._muted
        size = 18.0
        _draw_icon(p, self._icon, QRectF((self.width() - size) / 2, (self.height() - size) / 2, size, size), color)
        p.end()


class LogoButton(QPushButton):
    """The app logo. Shows a ring while the live transcript is the active page."""

    def __init__(self, image_path: str, parent=None):
        super().__init__(parent)
        self.setObjectName("logoBtn")
        self.setFixedSize(44, 44)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Live transcript")
        self._pix = QPixmap(image_path).scaled(
            36, 36, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self._active = False
        self._accent = QColor("#60A5FA")

    def set_active(self, active: bool):
        self._active = bool(active)
        self.update()

    def set_colors(self, muted: str, accent: str):
        self._accent = QColor(accent)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._active:
            p.setPen(QPen(self._accent, 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 14, 14)
        p.drawPixmap(4, 4, self._pix)
        p.end()


class AppRow(QFrame):
    """One selectable application. Emits clicked(payload) with the app dict."""

    clicked = pyqtSignal(object)

    def __init__(self, info: dict, parent=None):
        super().__init__(parent)
        self.info = info
        self.setObjectName("appRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(52)

        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 14, 8)
        row.setSpacing(12)

        icon_lbl = QLabel(self)
        icon_lbl.setFixedSize(30, 30)
        icon = app_icon_for_exe(info.get("exe", ""))
        if not icon.isNull():
            icon_lbl.setPixmap(icon.pixmap(QSize(28, 28)))
        else:
            icon_lbl.setText(info["name"][:1].upper())
            icon_lbl.setObjectName("appRowFallbackIcon")
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(icon_lbl)

        text_box = QVBoxLayout()
        text_box.setSpacing(1)
        name = QLabel(info["name"].removesuffix(".exe"), self)
        name.setObjectName("appRowName")
        name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        subtitle_text = info.get("title") or info.get("display", "")
        subtitle = QLabel(subtitle_text, self)
        subtitle.setObjectName("appRowSub")
        subtitle.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        subtitle.setMaximumWidth(520)
        text_box.addWidget(name)
        text_box.addWidget(subtitle)
        row.addLayout(text_box, 1)

        if info.get("active"):
            badge = QLabel("● Playing", self)
            badge.setObjectName("badgePlaying")
        elif info.get("has_audio"):
            badge = QLabel("Audio ready", self)
            badge.setObjectName("badgeMuted")
        else:
            badge = QLabel("Window", self)
            badge.setObjectName("badgeMuted")
        badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(badge)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.info)
        super().mouseReleaseEvent(event)


class HotkeyEdit(QPushButton):
    """Click, then press a combination (e.g. Ctrl+Shift+X). Esc cancels, Backspace clears.
    Emits changed(str) with keyboard-library syntax such as 'ctrl+shift+x'."""

    changed = pyqtSignal(str)

    def __init__(self, value: str, parent=None):
        super().__init__(parent)
        self.value = value or ""
        self._recording = False
        self.setObjectName("hotkeyEdit")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(170)
        self.clicked.connect(self._start)
        self._refresh()

    def _refresh(self):
        if self._recording:
            self.setText("Press keys… (Esc cancels)")
        else:
            self.setText(hotkey_text(self.value))
        self.setProperty("recording", self._recording)
        self.style().unpolish(self)
        self.style().polish(self)

    def _start(self):
        self._recording = True
        self._refresh()
        self.setFocus()

    def focusOutEvent(self, event):
        if self._recording:
            self._recording = False
            self._refresh()
        super().focusOutEvent(event)

    def keyPressEvent(self, event):
        if not self._recording:
            return super().keyPressEvent(event)
        key = event.key()
        if key in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta):
            return  # wait for the real key
        if key == Qt.Key.Key_Escape:
            self._recording = False
            self._refresh()
            return
        if key == Qt.Key.Key_Backspace:
            self._set("")
            return
        mods = event.modifiers()
        parts = []
        # On macOS Qt reports Command as Control and the Control key as Meta
        if IS_MAC and mods & Qt.KeyboardModifier.MetaModifier:
            parts.append("ctrl")
        if mods & Qt.KeyboardModifier.ControlModifier:
            parts.append("cmd" if IS_MAC else "ctrl")
        if mods & Qt.KeyboardModifier.AltModifier:
            parts.append("alt")
        if mods & Qt.KeyboardModifier.ShiftModifier:
            parts.append("shift")
        name = _KEY_NAMES.get(Qt.Key(key))
        if IS_MAC:
            # physical key code: independent of the keyboard layout
            from mac_system import KEY_NAMES
            name = KEY_NAMES.get(event.nativeVirtualKey())
        elif name is None:
            seq = QKeySequence(key).toString(QKeySequence.SequenceFormat.PortableText).lower()
            name = seq or ""
        if not name:
            return
        parts.append(name)
        self._set("+".join(parts))

    def _set(self, value: str):
        self._recording = False
        self.value = value
        self._refresh()
        self.changed.emit(value)


class _Chip(QPushButton):
    """Theme preset chip."""

    def __init__(self, name: str, parent=None):
        super().__init__(name, parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("themeChip")


class SettingsDialog(QDialog):
    """Settings sheet. Emits settingsChanged(dict) on every edit so the UI updates live."""

    settingsChanged = pyqtSignal(dict)

    MODELS = [
        ("auto", "Auto (best for this computer)"),
        ("small", "small - fastest, lowest quality"),
        ("medium", "medium - balanced"),
        ("large-v3-turbo", "large-v3-turbo - fast and accurate (GPU)"),
        ("large-v3", "large-v3 - most accurate (GPU, slower)"),
    ]
    BACKENDS = [
        ("google", "Google Translate (free, no key)"),
        ("deepl", "DeepL API"),
        ("openai", "OpenAI-compatible (OpenAI, OpenRouter, Groq, LM Studio, Ollama)"),
        ("anthropic", "Anthropic Claude API"),
    ]
    HOTKEYS = [
        ("voice_mic", "Translate my voice (toggle mic)"),
        ("clear_chat", "Clear chat"),
        ("stop", "Stop listening"),
        ("speak_last", "Read last translation aloud"),
        ("toggle_click_through", "Click-through on/off"),
    ]

    def __init__(self, settings: dict, voices=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setModal(True)
        self.setMinimumWidth(500)
        self.resize(520, 700)
        self.s = dict(settings)
        self.s["hotkeys"] = dict(settings.get("hotkeys", {}))
        self.s["api_keys"] = dict(settings.get("api_keys", {}))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget(scroll)
        scroll.setWidget(host)
        outer.addWidget(scroll)

        root = QVBoxLayout(host)
        root.setContentsMargins(22, 20, 22, 20)
        root.setSpacing(12)

        title = QLabel("Settings", host)
        title.setObjectName("dialogTitle")
        root.addWidget(title)

        self._build_theme(root, host)
        self._build_text(root, host)
        self._build_recognition(root, host)
        self._build_translation(root, host)
        self._build_voice(root, host, voices or [])
        self._build_hotkeys(root, host)
        self._build_transcript(root, host)
        root.addStretch(1)

    # -- sections
    def _section(self, text: str, parent) -> QLabel:
        lbl = QLabel(text.upper(), parent)
        lbl.setObjectName("sectionLabel")
        return lbl

    def _build_theme(self, root, host):
        root.addWidget(self._section("Theme", host))
        chips = QGridLayout()
        chips.setSpacing(8)
        self._chips = {}
        for i, name in enumerate(THEMES):
            chip = _Chip(name, host)
            chip.setChecked(name == self.s.get("theme"))
            chip.clicked.connect(lambda _=False, n=name: self._pick_theme(n))
            self._chips[name] = chip
            chips.addWidget(chip, i // 3, i % 3)
        root.addLayout(chips)

    def _build_text(self, root, host):
        root.addWidget(self._section("Text", host))
        self._slider_row(root, host, "Font size", 11, 26, int(self.s.get("font_size", 15)),
                         lambda v: f"{v} px", lambda v: self._set("font_size", v))
        self._slider_row(root, host, "Window opacity", 40, 100,
                         int(round(float(self.s.get("opacity", 0.96)) * 100)),
                         lambda v: f"{v}%", lambda v: self._set("opacity", round(v / 100.0, 2)))

    def _build_recognition(self, root, host):
        root.addWidget(self._section("Recognition", host))
        self.model_combo = self._combo_row(root, host, "Whisper model", self.MODELS,
                                           self.s.get("whisper_model", "auto"),
                                           lambda v: self._set("whisper_model", v))
        self.beam_combo = self._combo_row(root, host, "Decoding",
                                          [(1, "Fast (beam 1)"), (2, "Balanced (beam 2)"), (5, "Accurate (beam 5)")],
                                          int(self.s.get("beam_size", 2)),
                                          lambda v: self._set("beam_size", v))
        self._slider_row(root, host, "Sentence end pause", 3, 15,
                         int(round(float(self.s.get("silence_pause", 0.6)) * 10)),
                         lambda v: f"{v / 10:.1f} s", lambda v: self._set("silence_pause", round(v / 10, 1)))

    def _build_translation(self, root, host):
        root.addWidget(self._section("Translation engine", host))
        self.backend_combo = self._combo_row(root, host, "Service", self.BACKENDS,
                                             self.s.get("translator_backend", "google"),
                                             lambda v: self._set("translator_backend", v))
        self.backend_combo.setMinimumWidth(300)

        keys = self.s.get("api_keys", {})
        self._line_row(root, host, "DeepL key", keys.get("deepl", ""),
                       lambda v: self._set_nested("api_keys", "deepl", v), secret=True)
        self._line_row(root, host, "OpenAI-compatible key", keys.get("openai", ""),
                       lambda v: self._set_nested("api_keys", "openai", v), secret=True)
        self._line_row(root, host, "OpenAI-compatible URL", self.s.get("openai_base_url", ""),
                       lambda v: self._set("openai_base_url", v.strip()))
        self._line_row(root, host, "OpenAI-compatible model", self.s.get("openai_model", ""),
                       lambda v: self._set("openai_model", v.strip()))
        self._line_row(root, host, "Anthropic key", keys.get("anthropic", ""),
                       lambda v: self._set_nested("api_keys", "anthropic", v), secret=True)
        self._line_row(root, host, "Anthropic model", self.s.get("anthropic_model", ""),
                       lambda v: self._set("anthropic_model", v.strip()))

        hint = QLabel("Keys can also come from environment variables DEEPL_API_KEY, OPENAI_API_KEY, "
                      "ANTHROPIC_API_KEY. Without a key the app uses Google. Keys are stored in settings.json.",
                      host)
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        root.addWidget(hint)

    def _build_voice(self, root, host, voices):
        root.addWidget(self._section("Voice (text-to-speech)", host))
        tts_check = QCheckBox("Enable read-aloud", host)
        tts_check.setChecked(bool(self.s.get("tts_enabled", True)))
        tts_check.toggled.connect(lambda v: self._set("tts_enabled", bool(v)))
        root.addWidget(tts_check)

        mic_check = QCheckBox("Read my microphone translations aloud automatically", host)
        mic_check.setChecked(bool(self.s.get("tts_mic_auto", True)))
        mic_check.toggled.connect(lambda v: self._set("tts_mic_auto", bool(v)))
        root.addWidget(mic_check)

        options = [("auto", "Auto (voice for the target language)")] + [(n, n) for n, _lcid in voices]
        self.voice_combo = self._combo_row(root, host, "Voice", options,
                                           self.s.get("tts_voice", "auto"),
                                           lambda v: self._set("tts_voice", v))
        self.voice_combo.setMinimumWidth(300)
        self._slider_row(root, host, "Speed", -5, 5, int(self.s.get("tts_rate", 0)),
                         lambda v: f"{v:+d}", lambda v: self._set("tts_rate", int(v)))

        where = ("System Settings › Accessibility › Spoken Content › System Voice › Manage Voices." if IS_MAC
                 else "Windows Settings › Time & language › Speech.")
        hint = QLabel("More voices (Filipino, Ukrainian, ...) can be installed in " + where, host)
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        root.addWidget(hint)

    def _build_hotkeys(self, root, host):
        root.addWidget(self._section("Hotkeys (work in any app)", host))
        hk = self.s.get("hotkeys", {})
        self._hotkey_edits = {}
        for key, label in self.HOTKEYS:
            row = QHBoxLayout()
            row.addWidget(QLabel(label, host))
            row.addStretch(1)
            edit = HotkeyEdit(hk.get(key, ""), host)
            edit.changed.connect(lambda v, k=key: self._set_nested("hotkeys", k, v))
            self._hotkey_edits[key] = edit
            row.addWidget(edit)
            root.addLayout(row)
        self.hotkey_status = QLabel("", host)
        self.hotkey_status.setObjectName("muted")
        self.hotkey_status.setWordWrap(True)
        root.addWidget(self.hotkey_status)

    def _build_transcript(self, root, host):
        root.addWidget(self._section("Transcript", host))
        row = QHBoxLayout()
        row.addWidget(QLabel("Keep last N sentences (0 = keep all)", host))
        row.addStretch(1)
        spin = QSpinBox(host)
        spin.setRange(0, 500)
        spin.setValue(int(self.s.get("history_limit", 20)))
        spin.setFixedWidth(100)
        spin.valueChanged.connect(lambda v: self._set("history_limit", v))
        row.addWidget(spin)
        root.addLayout(row)

    # -- row builders
    def _slider_row(self, root, host, label, lo, hi, value, fmt, on_change):
        row = QHBoxLayout()
        row.addWidget(QLabel(label, host))
        row.addStretch(1)
        value_lbl = QLabel(fmt(value), host)
        value_lbl.setObjectName("muted")
        value_lbl.setFixedWidth(64)
        value_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        slider = QSlider(Qt.Orientation.Horizontal, host)
        slider.setRange(lo, hi)
        slider.setValue(value)
        slider.setFixedWidth(180)

        def handle(v):
            value_lbl.setText(fmt(v))
            on_change(v)

        slider.valueChanged.connect(handle)
        row.addWidget(slider)
        row.addWidget(value_lbl)
        root.addLayout(row)
        return slider

    def _combo_row(self, root, host, label, options, current, on_change):
        row = QHBoxLayout()
        row.addWidget(QLabel(label, host))
        row.addStretch(1)
        combo = QComboBox(host)
        combo.setMinimumWidth(270)
        for value, text in options:
            combo.addItem(text, value)
        idx = combo.findData(current)
        combo.setCurrentIndex(max(0, idx))
        combo.currentIndexChanged.connect(lambda _: on_change(combo.currentData()))
        row.addWidget(combo)
        root.addLayout(row)
        return combo

    def _line_row(self, root, host, label, value, on_change, secret=False):
        row = QHBoxLayout()
        row.addWidget(QLabel(label, host))
        row.addStretch(1)
        edit = QLineEdit(value, host)
        edit.setMinimumWidth(270)
        if secret:
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setPlaceholderText("paste key…")
        edit.textChanged.connect(on_change)
        row.addWidget(edit)
        root.addLayout(row)
        return edit

    # -- actions
    def _set(self, key, value):
        self.s[key] = value
        self.settingsChanged.emit({key: value})

    def _set_nested(self, parent_key, key, value):
        self.s.setdefault(parent_key, {})[key] = value
        self.settingsChanged.emit({parent_key: dict(self.s[parent_key])})

    def _pick_theme(self, name: str):
        for n, chip in self._chips.items():
            chip.setChecked(n == name)
        apply_theme(self.s, name)
        self.settingsChanged.emit({k: self.s[k] for k in THEMES[name]} | {"theme": name})

    def show_hotkey_error(self, text: str):
        self.hotkey_status.setText(text)
