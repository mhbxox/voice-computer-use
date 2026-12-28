"""Click-through GTK3 layer-shell annotation overlay for Screen Help.

Draws agent-provided marks (circle / arrow / highlight / label) full-screen
for a few seconds. Pure helpers (:func:`normalize_marks`,
:func:`parse_annotations_json`) are testable without a display; the GUI
class degrades to a no-op (``show_marks`` returns ``False``) when GTK or a
display is unavailable.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import json
import math
import re

# --------------------------------------------------------------------------
# Guarded GTK imports (module must import headless)
# --------------------------------------------------------------------------
try:
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk, Pango

    HAVE_GTK = True
except Exception:  # pragma: no cover - depends on environment
    Gdk = GLib = Gtk = Pango = None  # type: ignore[assignment]
    HAVE_GTK = False

try:
    import gi as _gi

    _gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import GtkLayerShell

    HAVE_LAYER = True
except Exception:
    GtkLayerShell = None  # type: ignore[assignment]
    HAVE_LAYER = False

try:
    import gi as _gi2

    _gi2.require_version("PangoCairo", "1.0")
    from gi.repository import PangoCairo

    HAVE_PANGO_CAIRO = True
except Exception:
    PangoCairo = None  # type: ignore[assignment]
    HAVE_PANGO_CAIRO = False


ALLOWED_MARK_TYPES = {"circle", "arrow", "highlight", "label"}
_MAX_LABEL_CHARS = 80
_MIN_CIRCLE_R = 4

_CSS = b"""
window.annotation-overlay-window,
window.annotation-overlay-window > * {
  background-color: transparent;
  background-image: none;
  border: none;
  box-shadow: none;
}
"""


# --------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------
def _finite_number(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
    elif isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            num = float(s)
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(num):
        return None
    return num


def _clamp_coord(value, limit: int) -> int | None:
    num = _finite_number(value)
    if num is None:
        return None
    return max(0, min(limit - 1, int(round(num))))


def _clamp_radius(value, width: int, height: int) -> int | None:
    num = _finite_number(value)
    if num is None:
        return None
    hi = min(width, height)
    if hi <= 0:
        return None
    lo = min(_MIN_CIRCLE_R, hi)
    return max(lo, min(hi, int(round(num))))


def _extract_raw_list(raw) -> list | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
        except Exception:
            return None
        return _extract_raw_list(parsed)
    if isinstance(raw, dict):
        marks = raw.get("marks")
        if isinstance(marks, list):
            return marks
        # A single mark dict.
        if raw.get("type") is not None or raw.get("kind") is not None:
            return [raw]
        return None
    if isinstance(raw, (list, tuple)):
        return list(raw)
    return None


def normalize_marks(raw, width: int, height: int, *, max_marks: int = 12) -> list[dict]:
    """Validate/clamp agent marks to logical screen [0..width-1]x[0..height-1].

    Accepts a list of dicts, ``{"marks": [...]}``, or a JSON string of
    either. Unknown types, non-finite/missing coordinates and empty labels
    are rejected; extra keys are stripped; count is capped at ``max_marks``.
    """
    try:
        width = int(width)
        height = int(height)
    except Exception:
        return []
    if width <= 0 or height <= 0:
        return []
    try:
        max_marks = int(max_marks)
    except Exception:
        max_marks = 12
    if max_marks <= 0:
        return []

    items = _extract_raw_list(raw)
    if items is None:
        return []

    out: list[dict] = []
    for item in items:
        if len(out) >= max_marks:
            break
        if not isinstance(item, dict):
            continue
        mtype = item.get("type", item.get("kind"))
        if not isinstance(mtype, str):
            continue
        mtype = mtype.strip().lower()
        if mtype not in ALLOWED_MARK_TYPES:
            continue

        if mtype == "circle":
            x = _clamp_coord(item.get("x"), width)
            y = _clamp_coord(item.get("y"), height)
            r_raw = item.get("r", item.get("radius"))
            r = _clamp_radius(r_raw, width, height)
            if x is None or y is None or r is None:
                continue
            out.append({"type": "circle", "x": x, "y": y, "r": r})
        elif mtype in ("arrow", "highlight"):
            x1 = _clamp_coord(item.get("x1"), width)
            y1 = _clamp_coord(item.get("y1"), height)
            x2 = _clamp_coord(item.get("x2"), width)
            y2 = _clamp_coord(item.get("y2"), height)
            if None in (x1, y1, x2, y2):
                continue
            if mtype == "highlight":
                x1, x2 = min(x1, x2), max(x1, x2)
                y1, y2 = min(y1, y2), max(y1, y2)
            out.append({"type": mtype, "x1": x1, "y1": y1, "x2": x2, "y2": y2})
        elif mtype == "label":
            x = _clamp_coord(item.get("x"), width)
            y = _clamp_coord(item.get("y"), height)
            text = item.get("text")
            if x is None or y is None or not isinstance(text, str):
                continue
            text = text.strip()[:_MAX_LABEL_CHARS]
            if not text:
                continue
            out.append({"type": "label", "x": x, "y": y, "text": text})
    return out


_FENCE_RE = re.compile(r"```(?:json)?[ \t]*\r?\n?(.*?)```", re.IGNORECASE | re.DOTALL)


def _parse_annotation_dict(parsed):
    if isinstance(parsed, dict):
        if "marks" not in parsed and "reply" not in parsed:
            return None
        reply = parsed.get("reply", "")
        if not isinstance(reply, str):
            reply = "" if reply is None else str(reply)
        marks = parsed.get("marks", [])
        if not isinstance(marks, list):
            return (reply, [])
        return (reply, list(marks))
    if isinstance(parsed, list):
        return ("", list(parsed))
    return None


def parse_annotations_json(text: str) -> tuple[str, list[dict]] | None:
    """Parse ``{"reply": ..., "marks": [...]}`` JSON (code fences allowed).

    Returns ``(reply, marks)`` (marks unnormalized — no screen size known
    here), or ``None`` for plain text / invalid JSON.
    """
    if not isinstance(text, str) or not text.strip():
        return None

    candidates: list[str] = []
    for m in _FENCE_RE.finditer(text):
        candidates.append(m.group(1).strip())
    candidates.append(text.strip())

    for cand in candidates:
        if not cand:
            continue
        result = _parse_annotation_dict(_try_json(cand))
        if result is not None:
            return result

    # Prose wrapping a JSON object: try first-{ .. last-} slice.
    start = text.find("{")
    end = text.rfind("}")
    if 0 <= start < end:
        result = _parse_annotation_dict(_try_json(text[start : end + 1]))
        if result is not None:
            return result
    return None


def _try_json(text: str):
    try:
        return json.loads(text)
    except Exception:
        return None


def scale_marks_to_logical(raw, src_w: int, src_h: int,
                           dst_w: int, dst_h: int) -> list[dict]:
    """Convert model marks from screenshot pixels to logical screen coordinates.

    Returns normalized marks clamped to ``dst_w`` x ``dst_h``; invalid input
    yields an empty list.  Coordinates and radii are scaled linearly.
    """
    try:
        src_w, src_h = int(src_w), int(src_h)
        dst_w, dst_h = int(dst_w), int(dst_h)
    except Exception:
        return []
    if src_w <= 0 or src_h <= 0 or dst_w <= 0 or dst_h <= 0:
        return []
    items = _extract_raw_list(raw)
    if items is None:
        return []
    sx = dst_w / float(src_w)
    sy = dst_h / float(src_h)
    sr = (sx + sy) / 2.0
    scaled: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        mtype = item.get("type", item.get("kind"))
        if not isinstance(mtype, str):
            continue
        mtype = mtype.strip().lower()
        if mtype == "circle":
            out = {"type": "circle"}
            for k in ("x", "y", "r", "radius"):
                if k in item:
                    try:
                        val = float(item[k])
                    except Exception:
                        val = None
                    if val is not None and math.isfinite(val):
                        out["r" if k == "radius" else k] = val * (sr if k in ("r", "radius") else sx if k == "x" else sy)
            scaled.append(out)
        elif mtype in ("arrow", "highlight"):
            out = {"type": mtype}
            for k, mul in (("x1", sx), ("y1", sy), ("x2", sx), ("y2", sy)):
                if k in item:
                    try:
                        val = float(item[k])
                    except Exception:
                        val = None
                    if val is not None and math.isfinite(val):
                        out[k] = val * mul
            scaled.append(out)
        elif mtype == "label":
            out = {"type": "label"}
            for k, mul in (("x", sx), ("y", sy)):
                if k in item:
                    try:
                        val = float(item[k])
                    except Exception:
                        val = None
                    if val is not None and math.isfinite(val):
                        out[k] = val * mul
            if isinstance(item.get("text"), str):
                out["text"] = item["text"]
            scaled.append(out)
    return normalize_marks(scaled, dst_w, dst_h)


# --------------------------------------------------------------------------
# Empty input region via ctypes (mirrors floating_box._InputShapeHelper,
# but supports an EMPTY region for full click-through)
# --------------------------------------------------------------------------
class _CairoRectInt(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
    ]


class _EmptyInputShapeHelper:
    def __init__(self) -> None:
        self._ready = False
        try:
            self._cairo = ctypes.CDLL(
                ctypes.util.find_library("cairo") or "libcairo.so.2"
            )
            self._gdk = ctypes.CDLL(
                ctypes.util.find_library("gdk-3") or "libgdk-3.so.0"
            )
            self._gobj = ctypes.CDLL(
                ctypes.util.find_library("gobject-2.0") or "libgobject-2.0.so.0"
            )
            self._cairo.cairo_region_create.restype = ctypes.c_void_p
            self._cairo.cairo_region_destroy.argtypes = [ctypes.c_void_p]
            self._gdk.gdk_window_get_type.restype = ctypes.c_size_t
            self._gdk.gdk_window_input_shape_combine_region.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_int,
            ]
            self._gobj.g_type_check_instance_is_a.argtypes = [
                ctypes.c_void_p,
                ctypes.c_size_t,
            ]
            self._gobj.g_type_check_instance_is_a.restype = ctypes.c_int
            self._gdk_win_gtype = self._gdk.gdk_window_get_type()
            self._ready = True
        except Exception:
            self._ready = False

    def _raw_ptr(self, gdk_win) -> int | None:
        offset = ctypes.sizeof(ctypes.c_void_p) * 2
        ptr = ctypes.c_void_p.from_address(id(gdk_win) + offset).value
        if not ptr:
            return None
        if not self._gobj.g_type_check_instance_is_a(ptr, self._gdk_win_gtype):
            return None
        return ptr

    def apply_empty(self, gdk_win) -> bool:
        if not self._ready or gdk_win is None:
            return False
        ptr = self._raw_ptr(gdk_win)
        if not ptr:
            return False
        region = self._cairo.cairo_region_create()  # empty region
        if not region:
            return False
        try:
            self._gdk.gdk_window_input_shape_combine_region(ptr, region, 0, 0)
            return True
        finally:
            self._cairo.cairo_region_destroy(region)


_INPUT_SHAPE = _EmptyInputShapeHelper()


# --------------------------------------------------------------------------
# Overlay window
# --------------------------------------------------------------------------
_COLORS = [
    (0.15, 0.85, 1.0),   # bright cyan
    (1.0, 0.72, 0.10),   # amber
    (1.0, 0.35, 0.85),   # magenta
    (0.35, 1.0, 0.55),   # green
]


class AnnotationOverlay:
    """Fullscreen, click-through drawing overlay. Window built lazily."""

    def __init__(self, layer: bool = True, monitor_provider=None, monitor=None):
        # monitor_provider: callable() -> Gdk.Monitor | (w, h) | None,
        # a Gdk.Monitor, or None (primary monitor).
        self._want_layer = bool(layer)
        self._monitor_provider = monitor_provider if monitor_provider is not None else monitor
        self._monitor = None
        self._marks: list[dict] = []
        self._timer_id = None
        self._visible = False
        self._size: tuple[int, int] | None = None
        self._css_applied = False

        self.win = None
        self.window = None
        self._area = None
        self.area = None
        self._is_layer = False

    # -- environment / monitor ------------------------------------------------
    def _display(self):
        if not HAVE_GTK or Gdk is None:
            return None
        try:
            return Gdk.Display.get_default()
        except Exception:
            return None

    def _pick_monitor(self):
        # Explicit provider first.
        prov = self._monitor_provider
        mon = None
        size_from_provider = None
        try:
            result = prov() if callable(prov) else prov
        except Exception:
            result = None
        if result is not None:
            if isinstance(result, (tuple, list)) and len(result) >= 2:
                try:
                    size_from_provider = (int(result[0]), int(result[1]))
                except Exception:
                    size_from_provider = None
            else:
                mon = result
        if mon is not None:
            return mon, size_from_provider
        display = self._display()
        if display is None:
            return None, size_from_provider
        try:
            mon = display.get_primary_monitor()
            if mon is None and display.get_n_monitors() > 0:
                mon = display.get_monitor(0)
        except Exception:
            mon = None
        return mon, size_from_provider

    def _monitor_size(self) -> tuple[int, int]:
        mon, prov_size = self._pick_monitor()
        if mon is not None:
            try:
                g = mon.get_geometry()
                if g.width > 0 and g.height > 0:
                    return int(g.width), int(g.height)
            except Exception:
                pass
        if prov_size and prov_size[0] > 0 and prov_size[1] > 0:
            return prov_size
        display = self._display()
        if display is not None:
            try:
                mon2 = display.get_primary_monitor()
                if mon2 is not None:
                    g = mon2.get_geometry()
                    if g.width > 0 and g.height > 0:
                        return int(g.width), int(g.height)
            except Exception:
                pass
        return (1920, 1080)

    # -- window construction ----------------------------------------------------
    def _ensure_window(self) -> bool:
        if self.win is not None:
            return True
        if not HAVE_GTK or Gtk is None:
            return False
        display = self._display()
        if display is None:
            return False
        try:
            self._create_window(display)
            return self.win is not None
        except Exception:
            self.win = None
            self.window = None
            self._area = None
            self.area = None
            return False

    def _create_window(self, display) -> None:
        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        win.set_title("Voice Computer-Use Annotations")
        win.get_style_context().add_class("annotation-overlay-window")
        try:
            screen = win.get_screen()
            visual = screen.get_rgba_visual() if screen is not None else None
            if visual is not None:
                win.set_visual(visual)
        except Exception:
            pass
        win.set_app_paintable(True)
        win.set_decorated(False)
        win.set_resizable(True)
        try:
            win.set_skip_taskbar_hint(True)
            win.set_skip_pager_hint(True)
        except Exception:
            pass
        for setter, args in (
            ("set_accept_focus", (False,)),
            ("set_focus_on_map", (False,)),
            ("set_focus_on_modal", (False,)),
        ):
            try:
                getattr(win, setter)(*args)
            except Exception:
                pass
        try:
            win.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        except Exception:
            pass

        if not self._css_applied:
            try:
                screen = win.get_screen()
                if screen is not None:
                    provider = Gtk.CssProvider()
                    provider.load_from_data(_CSS)
                    Gtk.StyleContext.add_provider_for_screen(
                        screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
                    )
                    self._css_applied = True
            except Exception:
                pass

        # Layer-shell setup (best effort).
        self._is_layer = False
        monitors = self._pick_monitor()
        self._monitor = monitors[0]
        if self._want_layer and HAVE_LAYER and GtkLayerShell is not None:
            try:
                GtkLayerShell.init_for_window(win)
                if self._monitor is not None:
                    try:
                        GtkLayerShell.set_monitor(win, self._monitor)
                    except Exception:
                        pass
                GtkLayerShell.set_layer(win, GtkLayerShell.Layer.OVERLAY)
                for edge in (
                    GtkLayerShell.Edge.TOP,
                    GtkLayerShell.Edge.BOTTOM,
                    GtkLayerShell.Edge.LEFT,
                    GtkLayerShell.Edge.RIGHT,
                ):
                    GtkLayerShell.set_anchor(win, edge, True)
                try:
                    GtkLayerShell.set_keyboard_mode(
                        win, GtkLayerShell.KeyboardMode.NONE
                    )
                except Exception:
                    pass
                try:
                    GtkLayerShell.set_exclusive_zone(win, -1)
                except Exception:
                    pass
                self._is_layer = True
            except Exception:
                self._is_layer = False
        if not self._is_layer:
            try:
                win.set_keep_above(True)
            except Exception:
                pass

        area = Gtk.DrawingArea()
        area.set_app_paintable(True)
        area.set_hexpand(True)
        area.set_vexpand(True)
        area.connect("draw", self._on_draw)
        win.add(area)
        win.connect("map-event", self._on_map_event)
        try:
            win.connect("realize", lambda *_: self._set_empty_input_region(win))
        except Exception:
            pass

        self.win = win
        self.window = win
        self._area = area
        self.area = area

    def _on_map_event(self, widget, event=None):
        self._set_empty_input_region(widget)
        return False

    def _set_empty_input_region(self, window) -> bool:
        """Make *window* fully click-through (empty input shape). Best effort."""
        if window is None or not HAVE_GTK:
            return False
        try:
            gdk_win = None
            if hasattr(window, "get_window"):
                gdk_win = window.get_window()
            else:
                gdk_win = window  # assume a Gdk.Window
            if gdk_win is None:
                return False
            return bool(_INPUT_SHAPE.apply_empty(gdk_win))
        except Exception:
            return False

    # -- public API -------------------------------------------------------------
    def show_marks(
        self,
        marks: list[dict],
        width: int | None = None,
        height: int | None = None,
        duration_s: float = 8.0,
    ) -> bool:
        if width is None or height is None:
            mw, mh = self._monitor_size()
            if width is None:
                width = mw
            if height is None:
                height = mh
        try:
            width = int(width)
            height = int(height)
        except Exception:
            return False
        if width <= 0 or height <= 0:
            return False

        normalized = normalize_marks(marks, width, height)
        self._marks = normalized
        self._size = (width, height)
        if not normalized:
            self.clear()
            return False

        if not self._ensure_window():
            self._marks = []
            return False

        try:
            win = self.win
            # Keep layer-shell monitor current if provider changed.
            if self._is_layer and GtkLayerShell is not None:
                mon, _ = self._pick_monitor()
                if mon is not None and mon is not self._monitor:
                    self._monitor = mon
                    try:
                        GtkLayerShell.set_monitor(win, mon)
                    except Exception:
                        pass
            try:
                win.set_default_size(width, height)
            except Exception:
                pass
            if self._area is not None:
                try:
                    self._area.set_size_request(width, height)
                except Exception:
                    pass
            if not self._is_layer:
                try:
                    win.fullscreen()
                except Exception:
                    pass
            win.show_all()
            self._visible = True
            self._set_empty_input_region(win)
            # Map may happen after show; also apply soon after.
            try:
                GLib.idle_add(self._apply_input_region_idle)
            except Exception:
                pass
            if self._area is not None:
                self._area.queue_draw()
        except Exception:
            return False

        self._cancel_timer()
        try:
            dur = float(duration_s)
        except Exception:
            dur = 8.0
        if dur > 0:
            try:
                self._timer_id = GLib.timeout_add(int(dur * 1000), self._on_timeout)
            except Exception:
                self._timer_id = None
        return True

    def _apply_input_region_idle(self) -> bool:
        if self.win is not None:
            self._set_empty_input_region(self.win)
        return False

    def _on_timeout(self) -> bool:
        self._timer_id = None
        self.clear()
        return False

    def _cancel_timer(self) -> None:
        if self._timer_id is not None:
            try:
                GLib.source_remove(self._timer_id)
            except Exception:
                pass
            self._timer_id = None

    def clear(self) -> None:
        self._cancel_timer()
        self._marks = []
        self._visible = False
        if self.win is not None:
            try:
                self.win.hide()
            except Exception:
                pass
        if self._area is not None:
            try:
                self._area.queue_draw()
            except Exception:
                pass

    def shutdown(self) -> None:
        self.clear()
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
        self.win = None
        self.window = None
        self._area = None
        self.area = None
        self._is_layer = False
        self._monitor = None

    def is_active(self) -> bool:
        if not self._marks:
            return False
        if self._visible:
            return True
        if self.win is not None:
            try:
                return bool(self.win.get_visible())
            except Exception:
                return False
        return False

    # -- drawing ------------------------------------------------------------------
    def _on_draw(self, area, cr) -> bool:
        try:
            self._draw(cr)
        except Exception:
            pass
        return False

    def _draw(self, cr, width: int | None = None, height: int | None = None) -> None:
        # Transparent background.
        try:
            cr.set_operator(1)  # cairo.OPERATOR_CLEAR == 1
            cr.paint()
            cr.set_operator(0)  # cairo.OPERATOR_SOURCE == 0
        except Exception:
            pass
        if not self._marks:
            return
        for idx, mark in enumerate(self._marks):
            color = _COLORS[idx % len(_COLORS)]
            mtype = mark.get("type")
            if mtype == "circle":
                self._draw_circle(cr, mark, color)
            elif mtype == "arrow":
                self._draw_arrow(cr, mark, color)
            elif mtype == "highlight":
                self._draw_highlight(cr, mark, color)
            elif mtype == "label":
                self._draw_label(cr, mark, color)

    @staticmethod
    def _rounded_rect(cr, x, y, w, h, r) -> None:
        r = max(0.0, min(float(r), min(w, h) / 2.0))
        cr.move_to(x + r, y)
        cr.line_to(x + w - r, y)
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.line_to(x + w, y + h - r)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.line_to(x + r, y + h)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.line_to(x, y + r)
        cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
        cr.close_path()

    def _draw_circle(self, cr, mark, color) -> None:
        x, y, r = float(mark["x"]), float(mark["y"]), float(mark["r"])
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.set_source_rgba(color[0], color[1], color[2], 0.12)
        cr.fill_preserve()
        cr.set_source_rgba(color[0], color[1], color[2], 0.95)
        cr.set_line_width(3.0)
        cr.stroke()

    def _draw_arrow(self, cr, mark, color) -> None:
        x1, y1 = float(mark["x1"]), float(mark["y1"])
        x2, y2 = float(mark["x2"]), float(mark["y2"])
        cr.set_source_rgba(color[0], color[1], color[2], 0.95)
        cr.set_line_width(3.0)
        cr.move_to(x1, y1)
        cr.line_to(x2, y2)
        cr.stroke()
        angle = math.atan2(y2 - y1, x2 - x1)
        head = 14.0
        spread = 0.42
        for a in (angle + math.pi - spread, angle + math.pi + spread):
            cr.move_to(x2, y2)
            cr.line_to(x2 + head * math.cos(a), y2 + head * math.sin(a))
            cr.stroke()

    def _draw_highlight(self, cr, mark, color) -> None:
        x1, y1 = float(mark["x1"]), float(mark["y1"])
        x2, y2 = float(mark["x2"]), float(mark["y2"])
        w, h = max(1.0, x2 - x1), max(1.0, y2 - y1)
        self._rounded_rect(cr, x1, y1, w, h, 8.0)
        cr.set_source_rgba(color[0], color[1], color[2], 0.22)
        cr.fill_preserve()
        cr.set_source_rgba(color[0], color[1], color[2], 0.9)
        cr.set_line_width(2.0)
        cr.stroke()

    def _draw_label(self, cr, mark, color) -> None:
        text = str(mark.get("text", ""))
        if not text:
            return
        x, y = float(mark["x"]), float(mark["y"])
        pad_x, pad_y = 8.0, 5.0
        tw = th = None
        layout = None
        if HAVE_PANGO_CAIRO and Pango is not None:
            try:
                layout = PangoCairo.create_layout(cr)
                font = Pango.FontDescription.new()
                font.set_family("Sans")
                font.set_size(12 * Pango.SCALE)
                layout.set_font_description(font)
                layout.set_text(text, -1)
                tw, th = layout.get_pixel_size()
                tw, th = float(tw), float(th)
            except Exception:
                layout = None
        if layout is None:
            cr.select_font_face("Sans", 0, 0)  # NORMAL, NORMAL
            cr.set_font_size(13.0)
            try:
                ext = cr.text_extents(text)
                tw, th = float(ext.width), float(ext.height)
            except Exception:
                tw, th = len(text) * 7.0, 13.0
        bg_w, bg_h = tw + 2 * pad_x, th + 2 * pad_y
        # Clamp background inside the (logical) surface if known.
        bx, by = x, y
        if self._size:
            sw, sh = self._size
            bx = max(0.0, min(bx, max(0.0, sw - bg_w)))
            by = max(0.0, min(by, max(0.0, sh - bg_h)))
        self._rounded_rect(cr, bx, by, bg_w, bg_h, 6.0)
        cr.set_source_rgba(0.05, 0.06, 0.09, 0.88)
        cr.fill_preserve()
        cr.set_source_rgba(color[0], color[1], color[2], 0.9)
        cr.set_line_width(1.5)
        cr.stroke()
        cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)
        if layout is not None and HAVE_PANGO_CAIRO:
            try:
                cr.move_to(bx + pad_x, by + pad_y)
                PangoCairo.show_layout(cr, layout)
                return
            except Exception:
                pass
        try:
            cr.move_to(bx + pad_x, by + pad_y + th)
            cr.show_text(text)
        except Exception:
            pass


__all__ = [
    "ALLOWED_MARK_TYPES",
    "AnnotationOverlay",
    "HAVE_GTK",
    "HAVE_LAYER",
    "normalize_marks",
    "parse_annotations_json",
]
