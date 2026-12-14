"""Windows helpers: keep-awake and a system-wide hotkey (pure ctypes, ARM64-safe)."""
from __future__ import annotations

import ctypes
import sys
import threading
from ctypes import wintypes
from typing import Callable

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012

_MODS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT,
         "win": MOD_WIN, "meta": MOD_WIN}
_NAMED_KEYS = {**{f"f{i}": 0x6F + i for i in range(1, 25)},
               "space": 0x20, "enter": 0x0D, "home": 0x24, "end": 0x23, "insert": 0x2D,
               "delete": 0x2E, "pause": 0x13, "pgup": 0x21, "pgdown": 0x22}


def parse_hotkey(spec: str) -> tuple[int, int]:
    """'Ctrl+Alt+R' -> (modifier flags, virtual-key code)."""
    parts = [p.strip().lower() for p in spec.replace("-", "+").split("+") if p.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    mods, key = 0, parts[-1]
    for p in parts[:-1]:
        if p not in _MODS:
            raise ValueError(f"unknown modifier: {p}")
        mods |= _MODS[p]
    if len(key) == 1 and key.isalnum():
        vk = ord(key.upper())
    elif key in _NAMED_KEYS:
        vk = _NAMED_KEYS[key]
    else:
        raise ValueError(f"unknown key: {key}")
    if mods == 0:
        raise ValueError("hotkey needs at least one modifier (Ctrl/Alt/Shift/Win)")
    return mods, vk


def keep_awake(on: bool) -> None:
    """Stop Windows from idle-sleeping while recording (call from the GUI thread)."""
    if sys.platform != "win32":
        return
    flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0)
    ctypes.windll.kernel32.SetThreadExecutionState(flags)


class GlobalHotkey:
    """RegisterHotKey on a background thread with its own message loop."""

    def __init__(self, spec: str, callback: Callable[[], None]):
        self.mods, self.vk = parse_hotkey(spec)
        self.callback = callback
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._ready = threading.Event()
        self.ok = False

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        self._thread = threading.Thread(target=self._run, daemon=True, name="hotkey")
        self._thread.start()
        self._ready.wait(2)
        return self.ok

    def _run(self) -> None:
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self._tid = kernel32.GetCurrentThreadId()
        self.ok = bool(user32.RegisterHotKey(None, 1, self.mods | MOD_NOREPEAT, self.vk))
        self._ready.set()
        if not self.ok:
            return
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    try:
                        self.callback()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, 1)

    def stop(self) -> None:
        if self._tid:
            ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        if self._thread:
            self._thread.join(1)
