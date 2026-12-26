"""Snap COSMIC windows to screen halves using real pointer drag.

COSMIC's toplevel-management protocol has no snap request, but dragging a
window's titlebar to the screen edge snaps it to that half.  We position the
cursor precisely with the persistent portal daemon (`NotifyPointerMotionAbsolute`)
and hold/release the left button with a tiny evdev/uinput virtual mouse.
"""
from __future__ import annotations

import asyncio
import time

def _get_mouse():
    from voice_computer_use.execution.virtual_input import get_mouse
    return get_mouse()


def _release_uinput_buttons() -> None:
    try:
        from voice_computer_use.execution.virtual_input import _release_all_buttons
        _release_all_buttons()
    except Exception:
        pass


def _screen_logical_size() -> tuple[int, int]:
    try:
        import gi
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk
        d = Gdk.Display.get_default()
        if d is not None and d.get_n_monitors() > 0:
            g = d.get_monitor(0).get_geometry()
            if g.width > 0 and g.height > 0:
                return int(g.width), int(g.height)
    except Exception:
        pass
    return 1536, 864


async def _snap_async(queries: list[str], side: str) -> dict:
    from voice_computer_use.execution import cosmic_windows as cw
    from voice_computer_use.execution.portal_client import DaemonPortalProxy

    side = (side or "").lower().strip()
    if side not in ("left", "right"):
        return {"ok": False, "error_code": "INVALID_SNAP_SIDE", "side": side}
    if not queries:
        act = cw.active_window()
        if not act:
            return {"ok": False, "error_code": "NO_ACTIVE_WINDOW"}
        queries = [act.get("app_id") or ""]

    win = cw.get_window(queries)
    if not win:
        return {"ok": False, "error_code": "WINDOW_NOT_FOUND"}

    # Bring the window to the front so our click hits its titlebar, and put it
    # in a normal (non-minimized, non-maximized, non-fullscreen) state.
    states = win.get("states") or []
    if "minimized" in states or "activated" not in states:
        cw.manage_window(queries, "activate")
        time.sleep(0.18)
    if "fullscreen" in states:
        cw.manage_window(queries, "unfullscreen")
        time.sleep(0.25)
    if "maximized" in states:
        cw.manage_window(queries, "unmaximize")
        time.sleep(0.25)

    win = cw.get_window(queries) or win
    geom = win.get("geometry")
    if not geom or len(geom) != 4:
        for _ in range(5):
            await asyncio.sleep(0.12)
            win = cw.get_window(queries) or win
            geom = win.get("geometry")
            if geom and len(geom) == 4:
                break
    if not geom or len(geom) != 4:
        return {"ok": False, "error_code": "NO_WINDOW_GEOMETRY", "window": win}
    x, y, w, h = geom

    # Titlebar centre (logical coords from cosmic protocol)
    off = min(16.0, max(4.0, h / 6.0))
    start_lx, start_ly = x + w / 2.0, y + off

    # Portal daemon exposes physical stream pixels; convert logical -> physical.
    p = DaemonPortalProxy()
    status = await p.ensure_cast_session(timeout=6)
    streams = status.get("streams") or []
    if streams and streams[0].get("size"):
        phys_w = float(streams[0]["size"][0])
        phys_h = float(streams[0]["size"][1])
    else:
        phys_w, phys_h = 1920.0, 1080.0
    lw, lh = _screen_logical_size()
    scale_x, scale_y = phys_w / float(lw), phys_h / float(lh)
    sx, sy = start_lx * scale_x, start_ly * scale_y

    if side == "left":
        tx, ty = 2.0, phys_h * 0.5
    else:
        tx, ty = phys_w - 2.0, phys_h * 0.5

    mouse = _get_mouse()
    await p.move_abs(sx, sy)
    await asyncio.sleep(0.16)
    mouse.button_down("left")
    try:
        await asyncio.sleep(0.12)
        steps = 12
        for i in range(1, steps + 1):
            t = i / steps
            await p.move_abs(sx + (tx - sx) * t, sy + (ty - sy) * t)
            await asyncio.sleep(0.03)
        await asyncio.sleep(0.25)  # let snap preview settle at edge
    finally:
        _release_uinput_buttons()
    await asyncio.sleep(0.35)

    after = cw.get_window(queries) or {}
    return {"ok": True, "side": side, "app_id": win.get("app_id", ""),
            "title": win.get("title", ""), "identifier": win.get("identifier", ""),
            "geometry_before": list(geom),
            "geometry": after.get("geometry"), "states": after.get("states", [])}


def snap_window(queries: list[str], side: str) -> dict:
    try:
        return asyncio.run(_snap_async(queries, side))
    except Exception as e:
        try:
            _release_uinput_buttons()
        except Exception:
            pass
        return {"ok": False, "error_code": "SNAP_FAILED", "detail": str(e)[:200]}
