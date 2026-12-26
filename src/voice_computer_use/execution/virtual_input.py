"""Shared evdev/uinput virtual mouse + keyboard helpers."""
from __future__ import annotations

import threading
import time

try:
    from evdev import UInput, ecodes as e
except Exception:  # pragma: no cover
    UInput = None
    e = None

_LOCK = threading.RLock()
_MOUSE = None
_KEYBOARD = None


def _require_uinput():
    if UInput is None:
        raise RuntimeError("evdev/uinput unavailable (install python3-evdev)")


class VirtualMouse:
    def __init__(self):
        _require_uinput()
        self.ui = UInput(
            {e.EV_REL: [e.REL_X, e.REL_Y], e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE]},
            name="voice-assistant-mouse", bustype=e.BUS_USB)
        time.sleep(0.35)

    def write(self, ev_type, code, value):
        with _LOCK:
            self.ui.write(ev_type, code, value)
            self.ui.syn()

    def button_down(self, button: str = "left"):
        code = {"left": e.BTN_LEFT, "right": e.BTN_RIGHT, "middle": e.BTN_MIDDLE}.get(
            (button or "left").lower(), e.BTN_LEFT)
        self.write(e.EV_KEY, code, 1)

    def button_up(self, button: str = "left"):
        code = {"left": e.BTN_LEFT, "right": e.BTN_RIGHT, "middle": e.BTN_MIDDLE}.get(
            (button or "left").lower(), e.BTN_LEFT)
        self.write(e.EV_KEY, code, 0)

    def click(self, button: str = "left", count: int = 1):
        for i in range(max(1, count)):
            self.button_down(button)
            time.sleep(0.04)
            self.button_up(button)
            if i + 1 < count:
                time.sleep(0.08)

    def move_relative(self, dx: float, dy: float, steps: int = 8):
        steps = max(1, int(steps))
        sx, sy = float(dx) / steps, float(dy) / steps
        with _LOCK:
            for _ in range(steps):
                self.ui.write(e.EV_REL, e.REL_X, int(round(sx)))
                self.ui.write(e.EV_REL, e.REL_Y, int(round(sy)))
                self.ui.syn()
                time.sleep(0.01)

    def close(self):
        try:
            self.ui.close()
        except Exception:
            pass


_KEY_ALIASES = {
    "ctrl": "LEFTCTRL", "control": "LEFTCTRL", "ctrl_l": "LEFTCTRL",
    "shift": "LEFTSHIFT", "shift_l": "LEFTSHIFT",
    "alt": "LEFTALT", "alt_l": "LEFTALT",
    "super": "LEFTMETA", "meta": "LEFTMETA", "win": "LEFTMETA", "logo": "LEFTMETA", "cmd": "LEFTMETA",
    "enter": "ENTER", "return": "ENTER", "esc": "ESC", "escape": "ESC",
    "space": "SPACE", "tab": "TAB", "backspace": "BACKSPACE", "bksp": "BACKSPACE",
    "delete": "DELETE", "del": "DELETE", "insert": "INSERT", "ins": "INSERT",
    "up": "UP", "down": "DOWN", "left": "LEFT", "right": "RIGHT",
    "home": "HOME", "end": "END", "pageup": "PAGEUP", "page_up": "PAGEUP",
    "pagedown": "PAGEDOWN", "page_down": "PAGEDOWN",
    "minus": "MINUS", "equal": "EQUAL", "equals": "EQUAL", "plus": "PLUS",
    "comma": "COMMA", "dot": "DOT", "period": "DOT", "slash": "SLASH",
    "semicolon": "SEMICOLON", "apostrophe": "APOSTROPHE", "grave": "GRAVE",
    "leftbrace": "LEFTBRACE", "rightbrace": "RIGHTBRACE",
    "backslash": "BACKSLASH", "print": "PRINT",
    "minus_sign": "MINUS",
}
for _i in range(1, 13):
    _KEY_ALIASES[f"f{_i}"] = f"F{_i}"


def key_code(name: str) -> int | None:
    if e is None:
        return None
    n = (name or "").strip().lower()
    if not n:
        return None
    if n in _KEY_ALIASES:
        return getattr(e, f"KEY_{_KEY_ALIASES[n]}", None)
    if len(n) == 1:
        if n.isalpha():
            return getattr(e, f"KEY_{n.upper()}", None)
        if n.isdigit():
            return getattr(e, f"KEY_{n}", None)
    return getattr(e, f"KEY_{n.upper()}", None)


def _all_key_codes() -> list[int]:
    if e is None:
        return []
    codes = set()
    for name in list(_KEY_ALIASES.keys()):
        c = key_code(name)
        if c is not None:
            codes.add(c)
    for ch in "abcdefghijklmnopqrstuvwxyz0123456789":
        c = key_code(ch)
        if c is not None:
            codes.add(c)
    return sorted(codes)


class VirtualKeyboard:
    def __init__(self):
        _require_uinput()
        self.ui = UInput({e.EV_KEY: _all_key_codes()}, name="voice-assistant-keyboard",
                         bustype=e.BUS_USB)
        time.sleep(0.35)

    def press(self, keys: list[str], hold_ms: int = 35):
        codes = []
        for k in keys:
            c = key_code(k)
            if c is None:
                raise ValueError(f"unknown key: {k}")
            codes.append(c)
        with _LOCK:
            for c in codes:
                self.ui.write(e.EV_KEY, c, 1)
                self.ui.syn()
                time.sleep(0.012)
            time.sleep(max(0.02, hold_ms / 1000.0))
            for c in reversed(codes):
                self.ui.write(e.EV_KEY, c, 0)
                self.ui.syn()
                time.sleep(0.012)

    def combo(self, combo: str):
        parts = [p.strip() for p in combo.replace(" ", "").split("+") if p.strip()]
        if not parts:
            raise ValueError("empty key combo")
        self.press(parts)

    def close(self):
        try:
            self.ui.close()
        except Exception:
            pass


def get_mouse() -> VirtualMouse:
    global _MOUSE
    with _LOCK:
        if _MOUSE is None:
            _MOUSE = VirtualMouse()
        return _MOUSE


def get_keyboard() -> VirtualKeyboard:
    global _KEYBOARD
    with _LOCK:
        if _KEYBOARD is None:
            _KEYBOARD = VirtualKeyboard()
        return _KEYBOARD


def _release_all_buttons():
    if _MOUSE is not None:
        try:
            _MOUSE.button_up("left")
        except Exception:
            pass
