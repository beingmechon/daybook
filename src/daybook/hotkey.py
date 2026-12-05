"""A system-wide hotkey, via Carbon's RegisterEventHotKey.

Why Carbon, in 2026: it is still the only way to claim a global hotkey
without asking the user for Accessibility permission, and it *consumes* the
keystroke so the frontmost app never sees it.
``NSEvent.addGlobalMonitorForEventsMatchingMask`` needs Input Monitoring
permission and cannot swallow the event, which makes it the wrong tool for a
capture shortcut.

There is no pyobjc wrapper for this corner of Carbon, so it is reached
through ctypes. Two things are load-bearing:

* the C callback and the hotkey reference are kept in module-level lists, so
  the garbage collector cannot free a function pointer the OS still holds;
* ``install`` must run on the main thread, after NSApplication exists.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import sys
from collections.abc import Callable

# Carbon virtual key codes (kVK_ANSI_*). Only what a default shortcut needs;
# extend as required.
KEY_CODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8,
    "v": 9, "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26,
    "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38,
    "k": 40, "n": 45, "m": 46, "space": 49,
}

# Carbon modifier masks.
CMD = 0x0100
SHIFT = 0x0200
OPTION = 0x0800
CONTROL = 0x1000

MODIFIERS = {
    "cmd": CMD, "command": CMD, "⌘": CMD,
    "shift": SHIFT, "⇧": SHIFT,
    "alt": OPTION, "opt": OPTION, "option": OPTION, "⌥": OPTION,
    "ctrl": CONTROL, "control": CONTROL, "⌃": CONTROL,
}

_EVENT_CLASS_KEYBOARD = 0x6B657962  # 'keyb'
_EVENT_HOTKEY_PRESSED = 5

DEFAULT_SHORTCUT = "cmd+shift+d"


class HotkeyError(RuntimeError):
    """The shortcut could not be parsed or registered."""


class _EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


class _EventHotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


_HANDLER = ctypes.CFUNCTYPE(
    ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
)

# Anything the OS keeps a pointer to has to outlive this function's frame.
_keepalive: list[object] = []


def parse(shortcut: str) -> tuple[int, int]:
    """Turn "cmd+shift+d" into (key code, modifier mask)."""
    parts = [p.strip().lower() for p in shortcut.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise HotkeyError("empty shortcut")

    *modifier_names, key = parts
    mask = 0
    for name in modifier_names:
        if name not in MODIFIERS:
            raise HotkeyError(f"unknown modifier: {name}")
        mask |= MODIFIERS[name]
    if key not in KEY_CODES:
        raise HotkeyError(f"unsupported key: {key}")
    if not mask:
        raise HotkeyError("a global shortcut needs at least one modifier")
    return KEY_CODES[key], mask


def describe(shortcut: str) -> str:
    """Render a shortcut the way a Mac menu would."""
    glyphs = {"ctrl": "⌃", "control": "⌃", "alt": "⌥",
              "opt": "⌥", "option": "⌥", "shift": "⇧",
              "cmd": "⌘", "command": "⌘"}
    parts = [p.strip().lower() for p in shortcut.split("+") if p.strip()]
    if not parts:
        return shortcut
    *mods, key = parts
    # Menu order is control, option, shift, command.
    order = ["ctrl", "control", "alt", "opt", "option", "shift", "cmd", "command"]
    mods.sort(key=lambda m: order.index(m) if m in order else 99)
    return "".join(glyphs.get(m, m) for m in mods) + key.upper()


def install(shortcut: str, callback: Callable[[], None]) -> bool:
    """Register ``shortcut`` globally. Returns False if it could not be taken.

    A False here is normal, not exceptional: another app may already own the
    combination. The caller should say so and carry on.
    """
    if sys.platform != "darwin":
        return False

    key_code, modifiers = parse(shortcut)

    path = ctypes.util.find_library("Carbon")
    if path is None:
        return False
    carbon = ctypes.CDLL(path)

    carbon.GetApplicationEventTarget.restype = ctypes.c_void_p
    carbon.RegisterEventHotKey.argtypes = [
        ctypes.c_uint32, ctypes.c_uint32, _EventHotKeyID,
        ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p),
    ]
    carbon.RegisterEventHotKey.restype = ctypes.c_int32
    carbon.InstallEventHandler.argtypes = [
        ctypes.c_void_p, _HANDLER, ctypes.c_uint32,
        ctypes.POINTER(_EventTypeSpec), ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    carbon.InstallEventHandler.restype = ctypes.c_int32

    def _on_hotkey(_call_ref, _event, _user_data) -> int:
        try:
            callback()
        except Exception:  # noqa: BLE001 - never let an exception cross into C
            import traceback

            traceback.print_exc()
        return 0  # noErr: the event is consumed

    handler = _HANDLER(_on_hotkey)
    target = carbon.GetApplicationEventTarget()

    spec = _EventTypeSpec(_EVENT_CLASS_KEYBOARD, _EVENT_HOTKEY_PRESSED)
    handler_ref = ctypes.c_void_p()
    if carbon.InstallEventHandler(
        target, handler, 1, ctypes.byref(spec), None, ctypes.byref(handler_ref)
    ) != 0:
        return False

    hotkey_id = _EventHotKeyID(0x44424B31, 1)  # 'DBK1'
    hotkey_ref = ctypes.c_void_p()
    if carbon.RegisterEventHotKey(
        key_code, modifiers, hotkey_id, target, 0, ctypes.byref(hotkey_ref)
    ) != 0:
        return False

    _keepalive.extend([carbon, handler, handler_ref, hotkey_ref])
    return True
