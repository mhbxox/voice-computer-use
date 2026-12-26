"""COSMIC window control via zcosmic_toplevel_info_v1 + zcosmic_toplevel_manager_v1.

Lets us reliably activate (raise/focus, even across workspaces/minimized),
close existing windows, maximize/minimize/fullscreen and inspect state/geometry.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from pywayland.client import Display

from voice_computer_use.execution.protocols.wayland import WlOutput, WlSeat
from voice_computer_use.execution.protocols.ext_foreign_toplevel_list_v1 import (
    ExtForeignToplevelListV1,
)
from voice_computer_use.execution.protocols.cosmic_toplevel_info_unstable_v1 import (
    ZcosmicToplevelInfoV1,
)
from voice_computer_use.execution.protocols.cosmic_toplevel_management_unstable_v1 import (
    ZcosmicToplevelManagerV1,
)

_STATE_NAMES = {0: "maximized", 1: "minimized", 2: "activated", 3: "fullscreen", 4: "sticky"}


@dataclass
class WinInfo:
    app_id: str
    title: str
    identifier: str
    foreign_handle: object
    cosmic_handle: object = None
    states: list[str] = field(default_factory=list)
    geometry: list[int] | None = None


class _Session:
    def __init__(self):
        self.display = Display()
        self.display.connect()
        self.registry = self.display.get_registry()
        self.globals: dict[str, tuple[int, int]] = {}
        self.ext_list = None
        self.info = None
        self.manager = None
        self.seat = None
        self.output = None
        self.windows: list[WinInfo] = []

        self.registry.dispatcher["global"] = self._on_global
        self.display.roundtrip()
        self._bind_globals()
        self.display.roundtrip()
        self.display.roundtrip()

    def _on_global(self, registry, name: int, interface: str, version: int):
        self.globals[interface] = (name, version)

    def _bind_globals(self):
        def bind(iface_name, cls, max_ver):
            if iface_name not in self.globals:
                return None
            name, ver = self.globals[iface_name]
            return self.registry.bind(name, cls, min(ver, max_ver))

        self.ext_list = bind("ext_foreign_toplevel_list_v1", ExtForeignToplevelListV1, 1)
        self.info = bind("zcosmic_toplevel_info_v1", ZcosmicToplevelInfoV1, 3)
        self.manager = bind("zcosmic_toplevel_manager_v1", ZcosmicToplevelManagerV1, 4)
        self.seat = bind("wl_seat", WlSeat, 7)
        self.output = bind("wl_output", WlOutput, 4)

        if self.ext_list is not None:
            self.ext_list.dispatcher["toplevel"] = self._on_toplevel
            self.ext_list.dispatcher["finished"] = lambda *_a: None

    def on_toplevel(self, handle):
        if len(self.windows) >= 200:
            return
        win = WinInfo(app_id="", title="", identifier="", foreign_handle=handle)
        self.windows.append(win)

        def set_attr(attr, value):
            setattr(win, attr, value or "")

        handle.dispatcher["app_id"] = lambda _h, v: set_attr("app_id", v)
        handle.dispatcher["title"] = lambda _h, v: set_attr("title", v)
        handle.dispatcher["identifier"] = lambda _h, v: set_attr("identifier", v)
        handle.dispatcher["done"] = lambda *_a: None
        handle.dispatcher["closed"] = lambda *_a: None

    def close(self):
        try:
            self.display.disconnect()
        except Exception:
            pass
        # Break Python reference cycles / callbacks after the display is gone so
        # garbage collection does not touch freed wl_proxy objects.
        proxies = [self.ext_list, self.info, self.manager, self.seat, self.output, self.registry]
        proxies += [w.foreign_handle for w in self.windows]
        proxies += [w.cosmic_handle for w in self.windows if w.cosmic_handle is not None]
        for obj in proxies:
            if obj is None:
                continue
            try:
                disp = getattr(obj, "dispatcher", None)
                callbacks = getattr(disp, "_callback", None)
                if callbacks is not None:
                    for i in range(len(callbacks)):
                        callbacks[i] = None
            except Exception:
                pass
            # Break pywayland's ffi.new_handle cycle; otherwise cyclic GC over
            # proxies from a disconnected display segfaults.
            try:
                obj._display = None
            except Exception:
                pass
            try:
                obj._handle = None
            except Exception:
                pass
        for w in self.windows:
            w.foreign_handle = None
            w.cosmic_handle = None
        self.windows.clear()
        self.ext_list = self.info = self.manager = self.seat = self.output = None
        try:
            self.display._display = None
        except Exception:
            pass
        self.registry = None


def _Session_on_toplevel(self, _list, handle):  # bound in __init__ via alias below
    self.on_toplevel(handle)


# bind callback with the expected (list, handle) signature
_Session._on_toplevel = _Session_on_toplevel


def _matches(win: WinInfo, queries: list[str]) -> bool:
    if not queries:
        return False
    blob = f"{win.app_id} {win.title} {win.identifier}".lower()
    return any(q and q.lower() in blob for q in queries)


def _attach_cosmic_handle(s: _Session, win: WinInfo):
    if win.cosmic_handle is not None:
        return win.cosmic_handle
    if s.info is None or win.foreign_handle is None:
        return None
    try:
        ch = s.info.get_cosmic_toplevel(win.foreign_handle)
    except Exception:
        return None
    win.cosmic_handle = ch

    def on_state(_h, states):
        try:
            if isinstance(states, (bytes, bytearray)):
                nums = [int.from_bytes(states[i:i + 4], "little")
                        for i in range(0, len(states) - 3, 4)]
            else:
                nums = [int(x) for x in (states or [])]
            win.states = [_STATE_NAMES.get(x, str(x)) for x in nums]
        except Exception:
            pass

    def on_geometry(_h, _output, x, y, w, h):
        try:
            win.geometry = [int(x), int(y), int(w), int(h)]
        except Exception:
            pass

    try:
        ch.dispatcher["state"] = on_state
    except Exception:
        pass
    try:
        ch.dispatcher["geometry"] = on_geometry
    except Exception:
        pass
    return ch


def _cosmic_handle(s: _Session, win: WinInfo):
    return _attach_cosmic_handle(s, win)


def _pump(s: _Session, rounds: int = 10, delay: float = 0.02) -> None:
    import time
    for _ in range(rounds):
        try:
            s.display.roundtrip()
        except Exception:
            pass
        time.sleep(delay)


def _prepare(s: _Session, wins: list[WinInfo]) -> None:
    import time
    created = False
    for win in wins:
        if win.cosmic_handle is None and _attach_cosmic_handle(s, win) is not None:
            created = True
    if created:
        # cosmic-comp sends initial handle state/geometry asynchronously (~0.1-0.3s)
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            try:
                s.display.roundtrip()
            except Exception:
                break
            if all(w.geometry is not None for w in wins):
                break
            time.sleep(0.02)


def _win_dict(win: WinInfo) -> dict:
    out = {"app_id": win.app_id, "title": win.title, "identifier": win.identifier,
           "states": list(win.states)}
    if win.geometry is not None:
        out["geometry"] = list(win.geometry)
    return out


def list_windows() -> list[dict]:
    s = _Session()
    try:
        _prepare(s, s.windows)
        return [_win_dict(w) for w in s.windows if w.app_id or w.title]
    finally:
        s.close()


def _sorted_matches(matches: list[WinInfo], queries: list[str]) -> list[WinInfo]:
    qs = [q.lower() for q in queries if q]
    return sorted(matches, key=lambda w: (0 if w.app_id.lower() in qs else 1,
                                           0 if any(q in w.title.lower() for q in qs) else 1))


def _active_window(s: _Session) -> WinInfo | None:
    _prepare(s, s.windows)
    active = [w for w in s.windows if "activated" in w.states]
    if not active:
        return None
    return _sorted_matches(active, [w.app_id for w in active])[0]


def activate_window(queries: list[str]) -> dict:
    """Activate (raise/focus/unminimize/switch workspace) the first matching window."""
    s = _Session()
    try:
        if s.info is None or s.manager is None or s.seat is None:
            return {"ok": False, "error_code": "COSMIC_PROTOCOL_UNAVAILABLE"}
        matches = [w for w in s.windows if _matches(w, queries)]
        if not matches:
            return {"ok": False, "error_code": "WINDOW_NOT_FOUND",
                    "windows": [(w.app_id, w.title[:60]) for w in s.windows]}
        win = _sorted_matches(matches, queries)[0]
        ch = _cosmic_handle(s, win)
        if ch is None:
            return {"ok": False, "error_code": "COSMIC_HANDLE_FAILED"}
        s.manager.activate(ch, s.seat)
        s.display.roundtrip()
        return {"ok": True, "app_id": win.app_id, "title": win.title,
                "identifier": win.identifier, "matched": len(matches)}
    finally:
        s.close()


def get_window(queries: list[str]) -> dict | None:
    """Return info+geometry for the best matching window (or active if empty)."""
    s = _Session()
    try:
        if not queries:
            act = _active_window(s)
            return _win_dict(act) if act is not None else None
        matches = [w for w in s.windows if _matches(w, queries)]
        if not matches:
            return None
        win = _sorted_matches(matches, queries)[0]
        _prepare(s, [win])
        return _win_dict(win)
    finally:
        s.close()


def active_window() -> dict | None:
    s = _Session()
    try:
        act = _active_window(s)
        return _win_dict(act) if act is not None else None
    finally:
        s.close()


def close_windows(queries: list[str], all_matches: bool = True) -> dict:
    """Request the compositor to close matching window(s)."""
    s = _Session()
    try:
        if s.info is None or s.manager is None:
            return {"ok": False, "error_code": "COSMIC_PROTOCOL_UNAVAILABLE"}
        matches = [w for w in s.windows if _matches(w, queries)]
        if not matches:
            return {"ok": False, "error_code": "WINDOW_NOT_FOUND", "closed": 0}
        closes = []
        for win in (matches if all_matches else matches[:1]):
            ch = _cosmic_handle(s, win)
            if ch is not None:
                s.manager.close(ch)
                closes.append({"app_id": win.app_id, "title": win.title})
        s.display.roundtrip()
        return {"ok": bool(closes), "closed": len(closes), "windows": closes}
    finally:
        s.close()


def manage_window(queries: list[str], action: str, all_matches: bool = False) -> dict:
    """Perform a window-manager action on matching window(s), or the active
    window when queries is empty.

    Actions: maximize, unmaximize, toggle_maximize, minimize, unminimize,
    fullscreen, unfullscreen, activate, close.
    """
    s = _Session()
    try:
        if s.info is None or s.manager is None:
            return {"ok": False, "error_code": "COSMIC_PROTOCOL_UNAVAILABLE"}
        if queries:
            matches = [w for w in s.windows if _matches(w, queries)]
            if not matches:
                return {"ok": False, "error_code": "WINDOW_NOT_FOUND"}
            targets = matches if all_matches else _sorted_matches(matches, queries)[:1]
        else:
            act = _active_window(s)
            if act is None:
                return {"ok": False, "error_code": "NO_ACTIVE_WINDOW"}
            targets = [act]

        _prepare(s, targets)  # receive initial state before toggle decisions
        done = []
        for win in targets:
            ch = _cosmic_handle(s, win)
            if ch is None:
                continue
            try:
                if action == "maximize":
                    s.manager.set_maximized(ch)
                elif action == "unmaximize":
                    s.manager.unset_maximized(ch)
                elif action == "toggle_maximize":
                    if "maximized" in win.states:
                        s.manager.unset_maximized(ch)
                    else:
                        s.manager.set_maximized(ch)
                elif action == "minimize":
                    s.manager.set_minimized(ch)
                elif action == "unminimize":
                    s.manager.unset_minimized(ch)
                elif action == "fullscreen":
                    s.manager.set_fullscreen(ch, None)
                elif action == "unfullscreen":
                    s.manager.unset_fullscreen(ch)
                elif action == "restore":
                    if "fullscreen" in win.states:
                        s.manager.unset_fullscreen(ch)
                    if "minimized" in win.states:
                        s.manager.activate(ch, s.seat) if s.seat is not None else s.manager.unset_minimized(ch)
                    if "maximized" in win.states:
                        s.manager.unset_maximized(ch)
                elif action == "activate":
                    if s.seat is None:
                        return {"ok": False, "error_code": "COSMIC_PROTOCOL_UNAVAILABLE"}
                    s.manager.activate(ch, s.seat)
                elif action == "close":
                    s.manager.close(ch)
                else:
                    return {"ok": False, "error_code": "UNKNOWN_WINDOW_ACTION", "action": action}
                done.append(_win_dict(win))
            except Exception as e:
                return {"ok": False, "error_code": "WINDOW_ACTION_FAILED",
                        "action": action, "detail": str(e)[:200]}
        _pump(s, rounds=8, delay=0.02)
        windows = [_win_dict(w) for w in targets]
        return {"ok": bool(windows), "action": action, "count": len(windows),
                "windows": windows, "app_id": windows[0]["app_id"] if windows else "",
                "title": windows[0]["title"] if windows else "",
                "identifier": windows[0].get("identifier", "") if windows else ""}
    finally:
        s.close()
