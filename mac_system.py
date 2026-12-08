"""
mac_system.py - Global hotkeys and window behaviour on macOS.

Hotkeys use Carbon's RegisterEventHotKey: no Accessibility permission and no root needed,
and they follow physical keys, so they work with any keyboard layout.
Exposes add_hotkey / remove_hotkey like the 'keyboard' package.
"""

import ctypes
from ctypes import c_int32, c_uint32, c_void_p

import objc
from AppKit import (NSWindowCollectionBehaviorCanJoinAllSpaces,
                    NSWindowCollectionBehaviorFullScreenAuxiliary)

# Virtual key codes (kVK_*)
KEY_CODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11,
    "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21,
    "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31,
    "u": 32, "[": 33, "i": 34, "p": 35, "enter": 36, "l": 37, "j": 38, "'": 39, "k": 40,
    ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "tab": 48, "space": 49,
    "`": 50, "backspace": 51, "esc": 53, "f5": 96, "f6": 97, "f7": 98, "f3": 99, "f8": 100,
    "f9": 101, "f11": 103, "f10": 109, "f12": 111, "home": 115, "page up": 116, "delete": 117,
    "f4": 118, "end": 119, "f2": 120, "page down": 121, "f1": 122, "left": 123, "right": 124,
    "down": 125, "up": 126,
}
KEY_NAMES = {code: name for name, code in KEY_CODES.items()}
MODIFIERS = {"cmd": 0x100, "shift": 0x200, "alt": 0x800, "ctrl": 0x1000}


class _HotKeyID(ctypes.Structure):
    _fields_ = [("signature", c_uint32), ("id", c_uint32)]


class _EventType(ctypes.Structure):
    _fields_ = [("cls", c_uint32), ("kind", c_uint32)]


_HANDLER = ctypes.CFUNCTYPE(c_int32, c_void_p, c_void_p, c_void_p)
_carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
_carbon.GetApplicationEventTarget.restype = c_void_p
_carbon.InstallEventHandler.argtypes = [c_void_p, _HANDLER, ctypes.c_ulong, c_void_p, c_void_p, c_void_p]
_carbon.RegisterEventHotKey.argtypes = [c_uint32, c_uint32, _HotKeyID, c_void_p, c_uint32, c_void_p]
_carbon.UnregisterEventHotKey.argtypes = [c_void_p]
_carbon.GetEventParameter.argtypes = [c_void_p, c_uint32, c_uint32, c_void_p, ctypes.c_ulong,
                                      c_void_p, c_void_p]


def _fourcc(text):
    return int.from_bytes(text.encode("ascii"), "big")


_callbacks = {}   # id -> callback
_refs = {}        # id -> EventHotKeyRef
_next_id = 0
_handler = None


@_HANDLER
def _on_hotkey(_call_ref, event, _data):
    hk = _HotKeyID()
    _carbon.GetEventParameter(event, _fourcc("----"), _fourcc("hkid"), None,
                              ctypes.sizeof(hk), None, ctypes.byref(hk))
    callback = _callbacks.get(hk.id)
    if callback:
        callback()
    return 0


def add_hotkey(combo, callback):
    global _next_id, _handler
    *mods, key = [p.strip().lower() for p in combo.split("+")]
    code = KEY_CODES[key]
    mask = 0
    for m in mods:
        mask |= MODIFIERS[m]
    target = _carbon.GetApplicationEventTarget()
    if _handler is None:
        spec = _EventType(_fourcc("keyb"), 5)  # kEventHotKeyPressed
        _handler = c_void_p()
        _carbon.InstallEventHandler(target, _on_hotkey, 1, ctypes.byref(spec), None, ctypes.byref(_handler))
    _next_id += 1
    ref = c_void_p()
    status = _carbon.RegisterEventHotKey(code, mask, _HotKeyID(_fourcc("B2HA"), _next_id),
                                         target, 0, ctypes.byref(ref))
    if status != 0:
        raise OSError(f"macOS refused the shortcut (code {status})")
    _callbacks[_next_id] = callback
    _refs[_next_id] = ref
    return _next_id


def remove_hotkey(handle):
    _callbacks.pop(handle, None)
    ref = _refs.pop(handle, None)
    if ref:
        _carbon.UnregisterEventHotKey(ref)


def _ns_window(widget):
    return objc.objc_object(c_void_p=int(widget.winId())).window()


def set_click_through(widget, locked):
    _ns_window(widget).setIgnoresMouseEvents_(locked)


def float_over_fullscreen(widget):
    window = _ns_window(widget)
    window.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                  | NSWindowCollectionBehaviorFullScreenAuxiliary)
    window.setHidesOnDeactivate_(False)
