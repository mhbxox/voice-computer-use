"""Direct voice mouse/keyboard input actions (portal + uinput virtual devices)."""
from __future__ import annotations

import asyncio
import time

from voice_computer_use.execution.portal_client import DaemonPortalProxy
from voice_computer_use.execution.virtual_input import get_keyboard, get_mouse

BUTTON_IDS = {"left": 272, "right": 273, "middle": 274}


def _logical_screen_size() -> tuple[int, int]:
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


async def _portal_geometry():
    p = DaemonPortalProxy()
    st = await p.ensure_cast_session(timeout=5)
    streams = st.get("streams") or []
    if streams and streams[0].get("size"):
        pw, ph = float(streams[0]["size"][0]), float(streams[0]["size"][1])
    else:
        pw, ph = 1920.0, 1080.0
    lw, lh = _logical_screen_size()
    return p, pw / lw, ph / lh, lw, lh, pw, ph


async def _click_async(button: str = "left", clicks: int = 1,
                       x: float | None = None, y: float | None = None) -> dict:
    p, sx_scale, sy_scale, *_ = await _portal_geometry()
    if x is not None and y is not None:
        await p.move_abs(float(x) * sx_scale, float(y) * sy_scale)
        await asyncio.sleep(0.05)
    mouse = get_mouse()
    mouse.click(button, max(1, int(clicks)))
    return {"ok": True, "action": "click", "button": button, "clicks": int(clicks),
            "x": x, "y": y}


def click(button: str = "left", clicks: int = 1,
          x: float | None = None, y: float | None = None) -> dict:
    try:
        return asyncio.run(_click_async(button, clicks, x, y))
    except Exception as e:
        return {"ok": False, "error_code": "MOUSE_CLICK_FAILED", "detail": str(e)[:200]}


async def _scroll_async(dx: float, dy: float) -> dict:
    p, *_ = await _portal_geometry()
    await p.scroll(float(dx), float(dy))
    return {"ok": True, "action": "scroll", "dx": dx, "dy": dy}


def scroll(dx: float = 0.0, dy: float = 0.0) -> dict:
    try:
        return asyncio.run(_scroll_async(dx, dy))
    except Exception as e:
        return {"ok": False, "error_code": "MOUSE_SCROLL_FAILED", "detail": str(e)[:200]}


def _where_logical(where: str, lw: int, lh: int) -> tuple[float, float]:
    w = (where or "center").lower().strip()
    if w in ("center", "middle", "وسط", "مرکز"):
        return lw / 2, lh / 2
    if w in ("top left", "top-left", "بالا چپ", "چپ بالا"):
        return 5, 5
    if w in ("top right", "top-right", "بالا راست", "راست بالا"):
        return lw - 5, 5
    if w in ("bottom left", "bottom-left", "پایین چپ", "چپ پایین"):
        return 5, lh - 5
    if w in ("bottom right", "bottom-right", "پایین راست", "راست پایین"):
        return lw - 5, lh - 5
    if w in ("left", "چپ"):
        return 5, lh / 2
    if w in ("right", "راست"):
        return lw - 5, lh / 2
    if w in ("top", "بالا"):
        return lw / 2, 5
    if w in ("bottom", "پایین"):
        return lw / 2, lh - 5
    raise ValueError(f"unknown position: {where}")


async def _move_async(where: str | None = None, x: float | None = None,
                      y: float | None = None) -> dict:
    p, sx, sy, lw, lh, pw, ph = await _portal_geometry()
    if x is not None and y is not None:
        lx, ly = float(x), float(y)
    else:
        lx, ly = _where_logical(where or "center", lw, lh)
    lx = max(0.0, min(float(lw) - 1, lx))
    ly = max(0.0, min(float(lh) - 1, ly))
    await p.move_abs(lx * sx, ly * sy)
    return {"ok": True, "action": "move", "x": lx, "y": ly,
            "where": where or f"{int(lx)},{int(ly)}"}


def move(where: str | None = None, x: float | None = None, y: float | None = None) -> dict:
    try:
        return asyncio.run(_move_async(where, x, y))
    except Exception as e:
        return {"ok": False, "error_code": "MOUSE_MOVE_FAILED", "detail": str(e)[:200]}


def move_relative(direction: str, distance: float = 120.0) -> dict:
    try:
        d = (direction or "").lower().strip()
        dist = max(1.0, min(2000.0, float(distance)))
        dx = dy = 0.0
        if d in ("left", "چپ"):
            dx = -dist
        elif d in ("right", "راست"):
            dx = dist
        elif d in ("up", "بالا"):
            dy = -dist
        elif d in ("down", "پایین"):
            dy = dist
        else:
            return {"ok": False, "error_code": "INVALID_DIRECTION"}
        get_mouse().move_relative(dx, dy)
        return {"ok": True, "action": "move_relative", "direction": direction, "distance": dist}
    except Exception as e:
        return {"ok": False, "error_code": "MOUSE_MOVE_FAILED", "detail": str(e)[:200]}


async def _drag_async(x1: float, y1: float, x2: float, y2: float,
                      button: str = "left", duration: float = 0.4) -> dict:
    p, sx, sy, lw, lh, pw, ph = await _portal_geometry()
    lx1 = max(0.0, min(float(lw) - 1, float(x1)))
    ly1 = max(0.0, min(float(lh) - 1, float(y1)))
    lx2 = max(0.0, min(float(lw) - 1, float(x2)))
    ly2 = max(0.0, min(float(lh) - 1, float(y2)))
    mouse = get_mouse()
    await p.move_abs(lx1 * sx, ly1 * sy)
    await asyncio.sleep(0.05)
    mouse.button_down(button)
    try:
        dur = max(0.12, min(3.0, float(duration or 0.4)))
        steps = max(4, min(30, int(dur / 0.03)))
        for i in range(1, steps + 1):
            t = i / steps
            px = (lx1 + (lx2 - lx1) * t) * sx
            py = (ly1 + (ly2 - ly1) * t) * sy
            await p.move_abs(px, py)
            await asyncio.sleep(dur / steps)
    finally:
        mouse.button_up(button)
    return {"ok": True, "action": "drag", "x1": lx1, "y1": ly1,
            "x2": lx2, "y2": ly2, "button": button}


def drag(x1: float, y1: float, x2: float, y2: float,
         button: str = "left", duration: float = 0.4) -> dict:
    try:
        return asyncio.run(_drag_async(x1, y1, x2, y2, button, duration))
    except Exception as e:
        return {"ok": False, "error_code": "MOUSE_DRAG_FAILED", "detail": str(e)[:200]}


async def _type_async(text: str) -> dict:
    p, *_ = await _portal_geometry()
    await p.type_unicode(text)
    return {"ok": True, "action": "type", "chars": len(text)}


def type_text(text: str) -> dict:
    try:
        return asyncio.run(_type_async(text))
    except Exception as e:
        return {"ok": False, "error_code": "KEY_TYPE_FAILED", "detail": str(e)[:200]}


def press_keys(combo: str) -> dict:
    try:
        kb = get_keyboard()
        if "+" in combo:
            kb.combo(combo)
        else:
            kb.press([combo])
        return {"ok": True, "action": "keys", "combo": combo}
    except Exception as e:
        return {"ok": False, "error_code": "KEY_PRESS_FAILED", "detail": str(e)[:200]}
