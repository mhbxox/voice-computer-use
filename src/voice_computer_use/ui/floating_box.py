"""Skydive-style floating overlay (GTK3 + GtkLayerShell 0.1) for COSMIC/Wayland."""
from __future__ import annotations

import ctypes
import ctypes.util
import enum
import io
import json
import math
import os
import signal
import socket
import sys
import threading
import time
import wave
from collections import deque

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango

from voice_computer_use.config import settings as settings_mod
from voice_computer_use.voice.audio_capture import VADTracker
from voice_computer_use.voice.command_queue import CommandQueue

try:
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import GtkLayerShell

    HAVE_LAYER = True
except Exception:
    GtkLayerShell = None
    HAVE_LAYER = False

# ----------------------------- layout constants -----------------------------
PILL_W = 176
PILL_H = 36
REPLY_W = 300
SETTINGS_W = 360
ORB_D = 72                        # orb canvas/box size (visual core ~43px;
                                  # the rest is padding so swell/glow/rings
                                  # are not clipped by the square box)
ORB_R_FRAC = 0.30                 # core radius as a fraction of the canvas
ORB_OVERLAP = 26                  # orb box overlaps pill top edge by this much
TOP_OFFSET = ORB_D - ORB_OVERLAP  # 46px above pill top
TOP_MARGIN = 10
DRAG_THRESHOLD_PX = 4.0
COMMIT_FAILSAFE_MS = 50
ORB_TICK_MS = 50                  # 20fps orb animation (pre-baked frames)
HEARING_LEVELS = (0.15, 0.45, 0.75, 1.0)  # amplitude bins for "hearing you"

# Orb state names follow Softfall's state language (MIT, avifenesh/softfall:
# blue=listening, violet=thinking, cursor=acting, green=done, orange=waits).
# The morph-to-cursor "acting" form and this PIL/GTK rendering are our own
# adaptation; no code or assets were copied.
ORB_LISTENING = "listening"
ORB_HEARING = "hearing"
ORB_THINKING = "thinking"
ORB_ACTING = "acting"
ORB_DONE = "done"
ORB_WAITS = "waits"

CSS = b"""
window.skydive-window,
window.skydive-window > * {
  background-color: transparent;
  background-image: none;
  border: none;
  box-shadow: none;
}

box.pill {
  background-color: rgba(24, 25, 31, 0.88);
  background-image: none;
  border-radius: 999px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  padding: 2px 4px 2px 8px;
  min-height: 30px;
}

label.status {
  color: #f2f2f7;
  font-family: "Vazirmatn", "Vazir", "Noto Sans Arabic", "Ubuntu", sans-serif;
  font-size: 12px;
  font-weight: 600;
  padding: 0 2px;
}

entry.pill-entry {
  background-image: none;
  box-shadow: none;
  background-color: rgba(255, 255, 255, 0.09);
  border: 1px solid rgba(255, 255, 255, 0.16);
  border-radius: 999px;
  color: #ffffff;
  caret-color: #4db8f7;
  font-family: "Vazirmatn", "Vazir", "Noto Sans Arabic", "Ubuntu", sans-serif;
  font-size: 12px;
  padding: 1px 8px;
  margin: 0;
  min-height: 20px;
  min-width: 0;
}

entry.pill-entry:focus {
  border-color: rgba(77, 184, 247, 0.85);
  background-color: rgba(255, 255, 255, 0.13);
}

button.circ {
  min-width: 18px;
  min-height: 18px;
  padding: 0;
  margin: 0;
  border-radius: 999px;
  background-image: none;
  box-shadow: none;
  outline: none;
  background-color: rgba(255, 255, 255, 0.11);
  border: 1px solid rgba(255, 255, 255, 0.16);
  color: #f2f2f7;
  font-size: 13px;
  -gtk-icon-shadow: none;
}

button.circ:hover {
  background-color: rgba(255, 255, 255, 0.24);
}

button.circ.rec {
  background-color: #e5484d;
  border-color: #ff6b6f;
  color: #ffffff;
}

button.circ.stop {
  background-color: #f2f2f7;
  border-color: #ffffff;
  color: #15151a;
}

button.circ.stop:hover {
  background-color: #ffffff;
}

button.circ.kill {
  background-color: #e5484d;
  border-color: #ff8a8d;
  color: #ffffff;
  font-weight: 900;
  font-size: 12px;
}

button.circ.kill:hover {
  background-color: #ff6267;
}

button.brain {
  min-width: 12px;
  min-height: 18px;
  padding: 0 2px;
  margin: 0;
  border-radius: 999px;
  background-image: none;
  box-shadow: none;
  outline: none;
  background-color: rgba(124, 108, 255, 0.25);
  border: 1px solid rgba(160, 150, 255, 0.50);
  color: #dcd7ff;
  font-size: 9px;
  font-weight: 700;
}

button.brain:hover {
  background-color: rgba(124, 108, 255, 0.42);
}

button.brain.opencode {
  background-color: rgba(53, 174, 245, 0.24);
  border-color: rgba(53, 174, 245, 0.58);
  color: #c3e8ff;
}

button.brain.opencode:hover {
  background-color: rgba(53, 174, 245, 0.40);
}

button.close {
  min-width: 14px;
  min-height: 18px;
  padding: 0;
  margin: 0 0 0 1px;
  border-radius: 999px;
  background-image: none;
  box-shadow: none;
  outline: none;
  background-color: transparent;
  border: none;
  color: rgba(255, 255, 255, 0.58);
  font-size: 10px;
}

button.close:hover {
  color: #ffffff;
  background-color: rgba(255, 255, 255, 0.16);
}

box.reply {
  background-color: rgba(12, 13, 17, 0.94);
  background-image: none;
  border-radius: 16px;
  border: 1px solid rgba(255, 255, 255, 0.12);
  padding: 8px 12px;
}

label.reply-text {
  color: #f5f5f8;
  font-family: "Vazirmatn", "Vazir", "Noto Sans Arabic", "Ubuntu", sans-serif;
  font-size: 12px;
}

button.settings {
  min-width: 14px;
  min-height: 18px;
  padding: 0 2px;
  margin: 0;
  border-radius: 999px;
  background-image: none;
  box-shadow: none;
  outline: none;
  background-color: rgba(255, 255, 255, 0.08);
  border: 1px solid rgba(255, 255, 255, 0.12);
  color: #cfd2e3;
  font-size: 11px;
  font-weight: 700;
  transition: none;
}

button.settings:hover {
  background-color: rgba(77, 184, 247, 0.20);
  border-color: rgba(77, 184, 247, 0.45);
  color: #ffffff;
}

box.settings-panel {
  background-color: rgba(17, 18, 25, 0.985);
  background-image: none;
  border-radius: 20px;
  border: 1px solid rgba(255, 255, 255, 0.10);
  padding: 16px 16px 14px 16px;
}

label.settings-title {
  color: #f7f7fb;
  font-family: "Ubuntu", "Noto Sans", sans-serif;
  font-size: 16px;
  font-weight: 700;
}

label.settings-subtitle {
  color: #858ba6;
  font-family: "Ubuntu", "Noto Sans", sans-serif;
  font-size: 10.5px;
  font-weight: 500;
}

label.settings-label {
  color: #e2e4ef;
  font-family: "Ubuntu", "Noto Sans", sans-serif;
  font-size: 11.5px;
  font-weight: 500;
}

label.settings-section {
  color: #7d84a2;
  font-family: "Ubuntu", "Noto Sans", sans-serif;
  font-size: 9.5px;
  font-weight: 700;
  margin-top: 3px;
  margin-bottom: 1px;
}

label.settings-footnote {
  color: #6d738e;
  font-family: "Ubuntu", "Noto Sans", sans-serif;
  font-size: 9.5px;
  font-weight: 400;
}

box.settings-card {
  background-color: rgba(255, 255, 255, 0.038);
  background-image: none;
  border: 1px solid rgba(255, 255, 255, 0.065);
  border-radius: 14px;
  padding: 3px 12px 3px 12px;
}

box.settings-row {
  min-height: 35px;
}

separator.settings-sep {
  background-color: rgba(255, 255, 255, 0.055);
  background-image: none;
  min-height: 1px;
  margin: 0;
}

button.settings-done {
  min-height: 28px;
  min-width: 58px;
  padding: 0 13px;
  margin: 0;
  border-radius: 999px;
  background-image: none;
  background-color: rgba(255, 255, 255, 0.075);
  border: 1px solid rgba(255, 255, 255, 0.11);
  color: #e7e9f4;
  font-family: "Ubuntu", "Noto Sans", sans-serif;
  font-size: 11px;
  font-weight: 600;
  box-shadow: none;
  outline: none;
  text-shadow: none;
  -gtk-icon-shadow: none;
}

button.settings-done:hover {
  background-color: rgba(77, 184, 247, 0.20);
  border-color: rgba(77, 184, 247, 0.55);
  color: #ffffff;
}

button.settings-done:active {
  background-color: rgba(77, 184, 247, 0.34);
}

button.settings-action {
  min-height: 33px;
  padding: 0 12px;
  margin: 0;
  border-radius: 11px;
  background-image: none;
  background-color: rgba(255, 255, 255, 0.055);
  border: 1px solid rgba(255, 255, 255, 0.095);
  color: #d6d9e9;
  font-family: "Ubuntu", "Noto Sans", sans-serif;
  font-size: 11px;
  font-weight: 600;
  box-shadow: none;
  outline: none;
  text-shadow: none;
  -gtk-icon-shadow: none;
}

button.settings-action:hover {
  background-color: rgba(255, 255, 255, 0.105);
  border-color: rgba(255, 255, 255, 0.18);
  color: #ffffff;
}

button.settings-action.primary {
  background-color: rgba(77, 184, 247, 0.14);
  border-color: rgba(77, 184, 247, 0.42);
  color: #bfe6ff;
}

button.settings-action.primary:hover {
  background-color: rgba(77, 184, 247, 0.26);
  border-color: rgba(77, 184, 247, 0.68);
  color: #ffffff;
}

button.settings-action.danger {
  background-color: rgba(229, 72, 77, 0.085);
  border-color: rgba(229, 72, 77, 0.24);
  color: #eab5b9;
}

button.settings-action.danger:hover {
  background-color: rgba(229, 72, 77, 0.20);
  border-color: rgba(229, 72, 77, 0.52);
  color: #ffffff;
}

combobox {
  background-image: none;
  background-color: rgba(255, 255, 255, 0.075);
  color: #eef0f8;
  border: 1px solid rgba(255, 255, 255, 0.11);
  border-radius: 9px;
  min-height: 28px;
  min-width: 126px;
  padding: 0;
  font-family: "Ubuntu", "Noto Sans", sans-serif;
  font-size: 11px;
  box-shadow: none;
}

combobox:hover {
  background-color: rgba(255, 255, 255, 0.105);
  border-color: rgba(255, 255, 255, 0.19);
}

combobox button {
  background-image: none;
  background-color: transparent;
  color: #eef0f8;
  border: none;
  border-radius: 9px;
  min-height: 26px;
  min-width: 0;
  padding: 0 4px 0 10px;
  font-family: "Ubuntu", "Noto Sans", sans-serif;
  font-size: 11px;
  font-weight: 500;
  box-shadow: none;
  text-shadow: none;
  -gtk-icon-shadow: none;
}

combobox arrow {
  -gtk-icon-source: -gtk-icontheme("pan-down-symbolic");
  min-width: 12px;
  min-height: 12px;
  color: #a9afca;
}

combobox menu,
combobox .menu,
combobox popover {
  background-color: #171923;
  background-image: none;
  color: #eef0f8;
  border: 1px solid rgba(255, 255, 255, 0.13);
  border-radius: 10px;
  padding: 5px;
  box-shadow: none;
}

combobox menuitem {
  background-color: transparent;
  background-image: none;
  color: #e6e8f3;
  border: none;
  border-radius: 7px;
  min-height: 25px;
  padding: 4px 10px;
  font-family: "Ubuntu", "Noto Sans", sans-serif;
  font-size: 11px;
}

combobox menuitem:hover,
combobox menuitem:selected,
combobox menuitem:focus {
  background-color: rgba(77, 184, 247, 0.24);
  color: #ffffff;
}

combobox cellview {
  background-color: transparent;
  color: inherit;
}

switch {
  min-width: 38px;
  min-height: 22px;
  border-radius: 999px;
  background-image: none;
  background-color: rgba(255, 255, 255, 0.13);
  border: 1px solid rgba(255, 255, 255, 0.12);
  box-shadow: none;
  outline: none;
}

switch:checked {
  background-color: rgba(77, 184, 247, 0.88);
  border-color: rgba(124, 207, 255, 0.72);
}

switch slider {
  min-width: 18px;
  min-height: 18px;
  border-radius: 999px;
  background-image: none;
  background-color: #ffffff;
  border: none;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.45);
}
""".strip()


class DragState(enum.Enum):
    IDLE = "idle"
    PRESSED = "pressed"
    DRAGGING = "dragging"


class OrbState(enum.Enum):
    LISTENING = "listening"   # ready/idle: slow blue breathing
    HEARING = "hearing"       # recording: swells with real voice level
    THINKING = "thinking"     # STT/deciding: violet, fast churn + orbit dots
    ACTING = "acting"         # executing: orb morphs into an animated cursor
    DONE = "done"             # success flash (transient)
    WAITS = "waits"           # entry open / needs user: amber heartbeat


def _debug(msg: str) -> None:
    if os.environ.get("PANEL_DEBUG"):
        print(f"[panel] {msg}", file=sys.stderr, flush=True)


def _has_rtl(text: str) -> bool:
    for ch in text:
        o = ord(ch)
        if 0x0590 <= o <= 0x08FF or 0xFB50 <= o <= 0xFDFF or 0xFE70 <= o <= 0xFEFF:
            return True
    return False


def _first_strong_rtl(text: str) -> bool | None:
    for ch in text:
        o = ord(ch)
        if 0x0590 <= o <= 0x08FF or 0xFB50 <= o <= 0xFDFF or 0xFE70 <= o <= 0xFEFF:
            return True
        if ("A" <= ch <= "Z") or ("a" <= ch <= "z"):
            return False
    return None


def _bidi_label_text(text: str) -> str:
    if not text:
        return ""
    if _has_rtl(text) and not text.startswith("\u200f"):
        return "\u200f" + text
    return text


# ----------------------------- safe ctypes input-region (no gi._gi_cairo) ---
class _CairoRectInt(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
    ]


class _InputShapeHelper:
    """Sets GdkWindow input region without gi._gi_cairo using loaded C libs."""

    def __init__(self) -> None:
        self._ready = False
        try:
            self._cairo = ctypes.CDLL(ctypes.util.find_library("cairo") or "libcairo.so.2")
            self._gdk = ctypes.CDLL(ctypes.util.find_library("gdk-3") or "libgdk-3.so.0")
            self._gobj = ctypes.CDLL(ctypes.util.find_library("gobject-2.0") or "libgobject-2.0.so.0")

            self._cairo.cairo_region_create.restype = ctypes.c_void_p
            self._cairo.cairo_region_union_rectangle.argtypes = [ctypes.c_void_p, ctypes.POINTER(_CairoRectInt)]
            self._cairo.cairo_region_union_rectangle.restype = ctypes.c_int
            self._cairo.cairo_region_destroy.argtypes = [ctypes.c_void_p]

            self._gdk.gdk_window_get_type.restype = ctypes.c_size_t
            self._gdk.gdk_window_input_shape_combine_region.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
            ]
            self._gobj.g_type_check_instance_is_a.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
            self._gobj.g_type_check_instance_is_a.restype = ctypes.c_int
            self._gdk_win_gtype = self._gdk.gdk_window_get_type()
            self._ready = True
        except Exception as e:
            _debug(f"input_shape ctypes unavailable (falling back to full bbox): {e}")

    def _raw_gdk_window_ptr(self, gdk_win: Gdk.Window) -> int | None:
        offset = ctypes.sizeof(ctypes.c_void_p) * 2
        ptr = ctypes.c_void_p.from_address(id(gdk_win) + offset).value
        if not ptr:
            return None
        if not self._gobj.g_type_check_instance_is_a(ptr, self._gdk_win_gtype):
            return None
        return ptr

    def apply(self, gdk_win: Gdk.Window | None, rects: list[tuple[int, int, int, int]]) -> bool:
        if not self._ready or gdk_win is None or not rects:
            return False
        ptr = self._raw_gdk_window_ptr(gdk_win)
        if not ptr:
            return False
        region = self._cairo.cairo_region_create()
        if not region:
            return False
        try:
            for x, y, w, h in rects:
                if w > 0 and h > 0:
                    r = _CairoRectInt(int(x), int(y), int(w), int(h))
                    self._cairo.cairo_region_union_rectangle(region, ctypes.byref(r))
            self._gdk.gdk_window_input_shape_combine_region(ptr, region, 0, 0)
            return True
        finally:
            self._cairo.cairo_region_destroy(region)


_INPUT_SHAPE = _InputShapeHelper()


# ----------------------------- PIL -> GdkPixbuf helpers ---------------------
def _pil_to_pixbuf(img) -> GdkPixbuf.Pixbuf:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(buf.getvalue()))
    return GdkPixbuf.Pixbuf.new_from_stream(stream, None)


def _orb_image(diameter: int, state: str = ORB_LISTENING, phase: float = 0.0,
               level: float = 0.0, morph: float = 1.0, progress: float = 0.0):
    """Render one orb frame as a PIL RGBA image (supersampled 4x).

    ``phase`` drives the looping animation; ``level`` (0..1, real mic RMS)
    drives the hearing swell; ``morph`` (0..1) drives the orb->cursor morph
    of the acting state; ``progress`` (0..1) drives the done ring.
    """
    from PIL import Image, ImageDraw, ImageFilter

    s = 4
    w = diameter * s
    cx = cy = w / 2.0
    level = max(0.0, min(1.0, float(level)))

    if state == ORB_THINKING:
        base = (167, 139, 250, 255)
        glow_col = (139, 92, 246, 150)
        pulse = 0.88 * (1.0 + 0.02 * math.sin(phase))  # leave room for orbit dots
        deform, rot, wobble = 0.38, 1.0, 0.18 * math.sin(phase)
    elif state == ORB_DONE:
        base = (52, 211, 153, 255)
        glow_col = (52, 211, 153, 120)
        pulse = 0.88 * (1.0 + 0.07 * math.sin(progress * math.pi))  # room for ring
        deform, rot, wobble = 0.32, 0.2, 0.05 * math.sin(phase)
    elif state == ORB_WAITS:
        base = (245, 166, 35, 255)
        glow_col = (245, 158, 64, 135)
        beat = max(0.0, math.sin(phase)) ** 3 + 0.4 * max(0.0, math.sin(phase + 2.2)) ** 3
        pulse = 1.0 + 0.06 * beat
        deform, rot, wobble = 0.32, 0.1, 0.05 * math.sin(phase)
    elif state == ORB_HEARING:
        base = (64, 200, 255, 255)
        glow_col = (56, 189, 248, 175)
        pulse = 1.0 + 0.05 * math.sin(phase) + 0.13 * level
        deform = 0.30 + 0.22 * level
        rot, wobble = 0.6, 0.10 * math.sin(phase) * (0.5 + level)
    elif state == ORB_ACTING:
        base = (86, 182, 248, 255)
        glow_col = (77, 195, 255, 120)
        pulse = 1.0 - 0.22 * morph
        deform, rot, wobble = 0.32, 0.2, 0.05 * math.sin(phase)
    else:  # listening (ready): slow breathing
        base = (86, 182, 248, 255)
        glow_col = (77, 195, 255, 110)
        pulse = 1.0 + 0.045 * math.sin(phase)
        deform, rot, wobble = 0.32, 0.15, 0.05 * math.sin(phase)

    r = (w * ORB_R_FRAC) * pulse
    rim = (255, 255, 255, 235)
    hi_alpha = int(80 * (1.0 - 0.5 * morph)) if state == ORB_ACTING else 80

    def lobes(rr: float):
        out = []
        for i in range(7):
            a = math.pi * 2.0 / 7.0 * i + 0.35 + phase * rot + wobble
            lx = cx + math.cos(a) * rr * deform
            ly = cy + math.sin(a) * rr * deform
            lr = rr * 0.62
            out.append((lx - lr, ly - lr, lx + lr, ly + lr))
        out.append((cx - rr * 0.78, cy - rr * 0.78, cx + rr * 0.78, cy + rr * 0.78))
        return out

    glow = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow, "RGBA")
    for box in lobes(r + 2.5 * s):
        gd.ellipse(box, fill=glow_col)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=2.6 * s))

    fg = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    d = ImageDraw.Draw(fg, "RGBA")
    for box in lobes(r + 1.4 * s):
        d.ellipse(box, fill=rim)
    for box in lobes(r):
        d.ellipse(box, fill=base)
    # Soft specular highlight on its own blurred layer (a hard ellipse reads
    # as a grey moon spot at larger sizes).
    hi_layer = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hi_layer, "RGBA")
    hd.ellipse((cx - r * 0.52, cy - r * 0.60, cx + r * 0.02, cy - r * 0.20),
               fill=(255, 255, 255, hi_alpha))
    hi_layer = hi_layer.filter(ImageFilter.GaussianBlur(radius=1.3 * s))
    fg = Image.alpha_composite(fg, hi_layer)

    overlay = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay, "RGBA")

    if state == ORB_THINKING:
        for k in range(3):
            a = phase + k * 2.0 * math.pi / 3.0
            ox, oy = cx + math.cos(a) * r * 1.22, cy + math.sin(a) * r * 1.22
            orad = r * 0.11
            od.ellipse((ox - orad, oy - orad, ox + orad, oy + orad),
                       fill=(237, 233, 255, 240))

    if state == ORB_DONE:
        ring_r = r * (0.85 + 0.85 * progress)
        alpha = int(200 * (1.0 - progress))
        if alpha > 0:
            od.ellipse((cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r),
                       outline=(52, 211, 153, alpha), width=max(1, int(0.8 * s)))

    if state == ORB_ACTING:
        cycle = (phase / (2.0 * math.pi)) % 1.0
        ring_r = r * (0.55 + 0.75 * cycle)
        alpha = int(170 * (1.0 - cycle) * morph)
        if alpha > 0:
            od.ellipse((cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r),
                       outline=(186, 230, 255, alpha), width=max(1, int(0.5 * s)))
        # Cursor bobs in a small circular loop; it grows as morph progresses
        # while the orb shrinks behind it (ghost halo = orb identity).
        bx = math.sin(phase) * r * 0.16
        by = math.cos(phase) * r * 0.16
        scale = r * (0.50 + 0.55 * morph) * 1.15
        arrow = [
            (-0.16, -0.42), (0.42, 0.10), (0.06, 0.14), (0.24, 0.46),
            (0.08, 0.54), (-0.10, 0.20), (-0.30, 0.34),
        ]
        pts = [(cx + bx + x * scale, cy + by + y * scale) for x, y in arrow]
        od.polygon(pts, fill=(14, 26, 56, 255), outline=(255, 255, 255, 235))

    comp = Image.alpha_composite(glow, fg)
    comp = Image.alpha_composite(comp, overlay)
    return comp.resize((diameter, diameter), Image.LANCZOS)


def _orb_pixbuf(diameter: int, state: str = ORB_LISTENING, phase: float = 0.0,
                level: float = 0.0, morph: float = 1.0, progress: float = 0.0) -> GdkPixbuf.Pixbuf:
    return _pil_to_pixbuf(_orb_image(diameter, state, phase, level, morph, progress))


def _orb_sequence(kind: str, diameter: int) -> list[GdkPixbuf.Pixbuf]:
    """Pre-baked frame loop for one orb sequence kind.

    All state sequences are 36 frames for smooth 20fps playback at
    ORB_TICK_MS=50 (1.8s loop); per-frame phase steps stay small (10deg for
    single-cycle states) so motion reads as continuous rather than a
    slideshow of stills. The 6-frame acting_morph is only a transition.
    """
    # All state sequences are 36 frames (1.8s loop at 50ms/tick). Thinking
    # and acting run two phase cycles per loop to keep their faster tempo.
    if kind == ORB_LISTENING:
        return [_orb_pixbuf(diameter, ORB_LISTENING, phase=2 * math.pi * i / 36) for i in range(36)]
    if kind == ORB_THINKING:
        return [_orb_pixbuf(diameter, ORB_THINKING, phase=4 * math.pi * i / 36) for i in range(36)]
    if kind == ORB_WAITS:
        return [_orb_pixbuf(diameter, ORB_WAITS, phase=2 * math.pi * i / 36) for i in range(36)]
    if kind == ORB_DONE:
        return [_orb_pixbuf(diameter, ORB_DONE, phase=0.4, progress=min(1.0, i / 23))
                for i in range(36)]
    if kind == ORB_ACTING:
        return [_orb_pixbuf(diameter, ORB_ACTING, phase=4 * math.pi * i / 36, morph=1.0)
                for i in range(36)]
    if kind == "acting_morph":
        return [_orb_pixbuf(diameter, ORB_ACTING, phase=1.2 * i / 5, morph=i / 5) for i in range(6)]
    if kind.startswith("hearing"):
        binn = int(kind.split("_", 1)[1])
        level = HEARING_LEVELS[binn]
        # One gentle swell per 1.8s loop (36 frames @ 50ms), 10deg phase
        # steps — smooth, unlike the earlier 12-frame/150ms slideshow.
        return [_orb_pixbuf(diameter, ORB_HEARING, phase=2 * math.pi * i / 36, level=level)
                for i in range(36)]
    raise ValueError(f"unknown orb sequence {kind!r}")


def _dot_pixbuf(color=(77, 184, 247, 255), d: int = 8) -> GdkPixbuf.Pixbuf:
    from PIL import Image, ImageDraw

    s = 4
    img = Image.new("RGBA", (d * s, d * s), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((0, 0, d * s - 1, d * s - 1), fill=color)
    return _pil_to_pixbuf(img.resize((d, d), Image.LANCZOS))


def _square_pixbuf(d: int = 10, color=(21, 21, 26, 255)) -> GdkPixbuf.Pixbuf:
    from PIL import Image, ImageDraw

    s = 4
    img = Image.new("RGBA", (d * s, d * s), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle(
        (0, 0, d * s - 1, d * s - 1), radius=d * s * 0.24, fill=color
    )
    return _pil_to_pixbuf(img.resize((d, d), Image.LANCZOS))


def _mic_pixbuf(d: int = 14, color=(242, 242, 247, 255)) -> GdkPixbuf.Pixbuf:
    from PIL import Image, ImageDraw

    s = 4
    W = d * s
    img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img, "RGBA")
    cx = W / 2
    dr.rounded_rectangle([cx - 2.6 * s, 1.5 * s, cx + 2.6 * s, 8.2 * s], radius=2.6 * s, fill=color)
    dr.arc(
        [cx - 4.4 * s, 3.6 * s, cx + 4.4 * s, 10.2 * s],
        start=10, end=170, fill=color, width=int(1.3 * s),
    )
    dr.line([cx, 10.2 * s, cx, 12.6 * s], fill=color, width=int(1.3 * s))
    dr.line([cx - 2.6 * s, 12.6 * s, cx + 2.6 * s, 12.6 * s], fill=color, width=int(1.3 * s))
    return _pil_to_pixbuf(img.resize((d, d), Image.LANCZOS))


def _wave_pixbuf(levels, w: int = 20, h: int = 12) -> GdkPixbuf.Pixbuf:
    from PIL import Image, ImageDraw

    s = 2
    W, H = w * s, h * s
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    n = 10
    lv = list(levels)[-n:]
    pitch = W / n
    pad = max(1, int(0.5 * s))
    for i in range(n):
        v = lv[i] if i < len(lv) else 0.08
        bh = max(2.5 * s, v * (H - 2 * s))
        x0 = int(round(i * pitch)) + pad
        x1 = int(round((i + 1) * pitch)) - pad
        if x1 <= x0:
            x1 = x0 + 1
        y0 = int(round((H - bh) / 2))
        y1 = int(round((H + bh) / 2))
        radius = min(2, max(0, (x1 - x0) // 2), max(0, (y1 - y0) // 2))
        d.rounded_rectangle([x0, y0, x1, y1], radius=radius,
                            fill=(242, 242, 247, 235))
    return _pil_to_pixbuf(img.resize((w, h), Image.LANCZOS))


# ----------------------------- Main FloatingBox -----------------------------
class FloatingBox:
    def __init__(self, layer: bool = True, window: Gtk.Window | None = None):
        self._owns_window = window is None
        self.win = window if window is not None else Gtk.Window(title="Voice Computer-Use")
        self.win.get_style_context().add_class("skydive-window")

        screen = self.win.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None:
            self.win.set_visual(visual)
        self.win.set_app_paintable(False)
        self.win.set_decorated(False)
        self.win.set_resizable(False)
        self.win.set_direction(Gtk.TextDirection.LTR)

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        # ---- Layer-shell setup ----
        self.layer = False
        self._monitor: Gdk.Monitor | None = None
        self._moved_by_user = False
        self._cur_ml = 0
        self._cur_mt = TOP_MARGIN
        self._sync_on_commit = os.environ.get("PANEL_DRAG_SYNC", "1") != "0"

        if layer and HAVE_LAYER and GtkLayerShell is not None:
            try:
                GtkLayerShell.init_for_window(self.win)
                self._monitor = self._pick_initial_monitor()
                if self._monitor is not None:
                    try:
                        GtkLayerShell.set_monitor(self.win, self._monitor)
                    except Exception:
                        pass
                GtkLayerShell.set_layer(self.win, GtkLayerShell.Layer.OVERLAY)
                GtkLayerShell.set_anchor(self.win, GtkLayerShell.Edge.TOP, True)
                GtkLayerShell.set_anchor(self.win, GtkLayerShell.Edge.LEFT, True)
                GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.TOP, TOP_MARGIN)
                GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.LEFT, 0)
                try:
                    GtkLayerShell.set_keyboard_mode(
                        self.win, GtkLayerShell.KeyboardMode.ON_DEMAND
                    )
                except Exception:
                    pass
                self.layer = True
                try:
                    pos = settings_mod.get_path("ui.panel_pos") or {}
                    if isinstance(pos, dict) and "ml" in pos and "mt" in pos:
                        self._moved_by_user = True
                        self._cur_ml = max(0, int(pos["ml"]))
                        self._cur_mt = max(0, int(pos["mt"]))
                        GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.LEFT, self._cur_ml)
                        GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.TOP, self._cur_mt)
                except Exception:
                    pass
            except Exception as e:
                _debug(f"GtkLayerShell init failed: {e}")
                self.layer = False

        if not self.layer:
            self.win.set_keep_above(True)

        # ---- Orb animation state (pre-baked frame sequences, lazy per kind) ----
        self._orb_cache: dict[str, list] = {}
        self._orb_state = ORB_LISTENING
        self._orb_seq_kind = ORB_LISTENING
        self._orb_seq: list = []
        self._orb_seq_loop = True
        self._orb_seq_idx = 0
        self._orb_step = 0
        self._orb_hearing_bin = 1
        self._voice_level = 0.0        # smoothed mic RMS for the hearing swell
        self._load_orb_sequence(ORB_LISTENING)

        self._dot_idle_pb = _dot_pixbuf((77, 184, 247, 255), 8)
        self._dot_rec_pb = _dot_pixbuf((229, 72, 77, 255), 8)
        self._dot_busy_pb = _dot_pixbuf((45, 212, 191, 255), 8)

        # ---- Widget tree ----
        root = Gtk.Overlay()
        root.set_direction(Gtk.TextDirection.LTR)
        self.win.add(root)

        self.main_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.main_col.set_direction(Gtk.TextDirection.LTR)
        self.main_col.set_halign(Gtk.Align.CENTER)
        root.add(self.main_col)

        spacer = Gtk.Box()
        # main_col spacing (8px) sits between spacer and pill, so the spacer
        # itself must be TOP_OFFSET - 8 to put the pill exactly at y=TOP_OFFSET.
        spacer.set_size_request(1, max(0, TOP_OFFSET - 8))
        self.main_col.pack_start(spacer, False, False, 0)

        self.pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.pill.get_style_context().add_class("pill")
        self.pill.set_size_request(PILL_W, PILL_H)
        self.pill.set_halign(Gtk.Align.CENTER)
        self.pill.set_valign(Gtk.Align.CENTER)
        self.pill.set_direction(Gtk.TextDirection.LTR)
        self.main_col.pack_start(self.pill, False, False, 0)

        self.dot = Gtk.Image.new_from_pixbuf(self._dot_idle_pb)
        self.dot.set_valign(Gtk.Align.CENTER)
        self.pill.pack_start(self.dot, False, False, 0)

        self.stack = Gtk.Stack()
        self.stack.set_direction(Gtk.TextDirection.LTR)
        self.stack.set_hhomogeneous(False)
        self.stack.set_vhomogeneous(True)
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.stack.set_hexpand(True)
        self.stack.set_valign(Gtk.Align.CENTER)
        self.pill.pack_start(self.stack, True, True, 0)

        self.status = Gtk.Label(label=_bidi_label_text("Ready"))
        self.status.set_xalign(0.0)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        self.status.set_max_width_chars(14)
        self.status.get_style_context().add_class("status")
        self.stack.add_named(self.status, "status")

        self.entry = Gtk.Entry()
        self.entry.get_style_context().add_class("pill-entry")
        self.entry.set_width_chars(5)
        self.entry.set_placeholder_text("بنویس…")
        self.entry.set_alignment(1.0)
        self.entry.connect("changed", self._on_entry_changed)
        self.entry.connect("activate", self._on_entry_activate)
        self.entry.connect("key-press-event", self._on_entry_key_press)
        self.entry.connect("focus-out-event", self._on_entry_focus_out)
        self.stack.add_named(self.entry, "entry")
        self.stack.set_visible_child_name("status")

        self.wave = Gtk.Image()
        self.wave.set_size_request(20, 12)
        self.wave.set_valign(Gtk.Align.CENTER)
        self.wave.set_no_show_all(True)
        self.wave.set_visible(False)
        self.pill.pack_start(self.wave, False, False, 0)

        self.mic_btn = Gtk.Button()
        self.mic_btn.add(Gtk.Image.new_from_pixbuf(_mic_pixbuf(11)))
        self.mic_btn.set_tooltip_text("گوش دادن / توقف")
        self.mic_btn.set_valign(Gtk.Align.CENTER)
        self.mic_btn.get_style_context().add_class("circ")
        self.mic_btn.get_style_context().add_class("mic")
        self.mic_btn.set_focus_on_click(False)
        self.mic_btn.connect("clicked", lambda *_: self._toggle_recording())
        self.pill.pack_start(self.mic_btn, False, False, 0)

        self.stop_btn = Gtk.Button()
        self.stop_btn.add(Gtk.Image.new_from_pixbuf(_square_pixbuf(8, (21, 21, 26, 255))))
        self.stop_btn.set_tooltip_text("توقف")
        self.stop_btn.set_valign(Gtk.Align.CENTER)
        self.stop_btn.get_style_context().add_class("circ")
        self.stop_btn.get_style_context().add_class("stop")
        self.stop_btn.set_focus_on_click(False)
        self.stop_btn.set_no_show_all(True)
        self.stop_btn.set_visible(False)
        self.stop_btn.connect("clicked", lambda *_: self._on_stop_clicked())
        self.pill.pack_start(self.stop_btn, False, False, 0)

        self.kill_btn = Gtk.Button(label="!")
        self.kill_btn.set_tooltip_text("فورس کیل کامل پنل (SIGKILL)")
        self.kill_btn.set_valign(Gtk.Align.CENTER)
        self.kill_btn.get_style_context().add_class("circ")
        self.kill_btn.get_style_context().add_class("kill")
        self.kill_btn.set_focus_on_click(False)
        self.kill_btn.set_no_show_all(True)
        self.kill_btn.set_visible(False)
        self.kill_btn.connect("clicked", lambda *_: self._on_force_kill_clicked())
        self.pill.pack_start(self.kill_btn, False, False, 0)

        self.brain_btn = Gtk.Button(label="q")
        self.brain_btn.set_tooltip_text("مغز: کلیک برای تغییر")
        self.brain_btn.set_valign(Gtk.Align.CENTER)
        self.brain_btn.get_style_context().add_class("brain")
        self.brain_btn.set_focus_on_click(False)
        self.brain_btn.connect("clicked", self._cycle_brain)
        self.pill.pack_start(self.brain_btn, False, False, 0)

        self.settings_btn = Gtk.Button(label="⋯")
        self.settings_btn.set_tooltip_text("Settings")
        self.settings_btn.set_valign(Gtk.Align.CENTER)
        self.settings_btn.get_style_context().add_class("settings")
        self.settings_btn.set_focus_on_click(False)
        self.settings_btn.connect("clicked", lambda *_: self._toggle_settings())
        self.pill.pack_start(self.settings_btn, False, False, 0)

        self.close_btn = Gtk.Button(label="✕")
        self.close_btn.set_tooltip_text("بستن")
        self.close_btn.set_valign(Gtk.Align.CENTER)
        self.close_btn.get_style_context().add_class("close")
        self.close_btn.set_focus_on_click(False)
        self.close_btn.connect("clicked", lambda *_: self.win.destroy())
        self.pill.pack_start(self.close_btn, False, False, 0)

        self.settings_holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.settings_holder.set_direction(Gtk.TextDirection.LTR)
        self.settings_holder.set_halign(Gtk.Align.CENTER)
        self.settings_holder.set_no_show_all(True)
        self.settings_holder.set_visible(False)
        self._build_settings_panel()
        self.main_col.pack_start(self.settings_holder, False, False, 0)

        self.reply_holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.reply_holder.set_direction(Gtk.TextDirection.LTR)
        self.reply_holder.set_halign(Gtk.Align.CENTER)
        self.reply_holder.set_no_show_all(True)
        self.reply_holder.set_visible(False)
        self.main_col.pack_start(self.reply_holder, False, False, 0)

        self.reply_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.reply_box.get_style_context().add_class("reply")
        self.reply_box.set_size_request(REPLY_W, -1)
        self.reply_box.set_direction(Gtk.TextDirection.LTR)
        self.reply_holder.pack_start(self.reply_box, False, False, 0)

        self.reply = Gtk.Label(label="")
        self.reply.get_style_context().add_class("reply-text")
        self.reply.set_line_wrap(True)
        self.reply.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.reply.set_justify(Gtk.Justification.RIGHT)
        self.reply.set_xalign(1.0)
        self.reply.set_hexpand(True)
        self.reply.set_max_width_chars(34)
        self.reply_box.pack_start(self.reply, True, True, 0)

        self.orb_box = Gtk.Box()
        self.orb_box.set_halign(Gtk.Align.CENTER)
        self.orb_box.set_valign(Gtk.Align.START)
        self.orb_box.set_size_request(ORB_D, ORB_D)
        self.orb_img = Gtk.Image.new_from_pixbuf(self._orb_seq[0])
        self.orb_box.pack_start(self.orb_img, True, True, 0)
        root.add_overlay(self.orb_box)
        root.set_overlay_pass_through(self.orb_box, True)

        self._refresh_brain_chip()

        # ---- Runtime state ----
        self.recording = False
        self.busy = False
        self._frames = []
        self._levels = deque(maxlen=12)
        self._recording_id = 0
        self._queue_depth = 0
        self._tts_speaking = False
        self._tts_worker = None
        self._settings_open = False
        self._move_mode = False
        self._defer_session_close = False
        self._closing = False
        self._annotation_overlay = None
        self._annotations_active = False
        self._barge_threads: list = []
        self._last_voice_result: dict | None = None
        self._settings_suppress = False
        self._settings_mtime = settings_mod.settings_mtime()
        self._settings_tick = 0
        self._start_listening_requested = False
        cfg0 = settings_mod.load_settings()
        self._cmd_queue = CommandQueue(
            maxsize=int(cfg0.get("queue_max", 10) or 10),
            worker=self._queue_worker,
            on_change=self._on_queue_change,
        )
        self._refresh_settings_ui()

        # ---- Drag state machine ----
        self._drag_state = DragState.IDLE
        self._grab_xy: tuple[float, float] | None = None
        self._press_zone: str | None = None
        self._pending: tuple[float, float] | None = None
        self._awaiting_commit = False
        self._drag_tick_id: int | None = None
        self._after_paint_id: int | None = None
        self._after_paint_clock: Gdk.FrameClock | None = None
        self._commit_failsafe_id: int | None = None
        self._seat: Gdk.Seat | None = None
        self._grabbed = False
        self._last_alloc_size: tuple[int, int] = (0, 0)

        self.win.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.KEY_PRESS_MASK
        )
        self.win.connect("button-press-event", self._on_press)
        self.win.connect("key-press-event", self._on_window_key_press)
        self.win.connect("motion-notify-event", self._on_motion)
        self.win.connect("button-release-event", self._on_release)
        self.win.connect("grab-broken-event", self._on_grab_broken)
        self.win.connect("size-allocate", self._on_allocate)
        self.win.connect("map-event", self._on_map)

        if self._owns_window:
            self.win.connect("destroy", lambda *_: Gtk.main_quit())

        GLib.timeout_add(ORB_TICK_MS, self._tick)
        if self._owns_window:
            self.win.connect("destroy", self._cleanup_control)
        self._control_sock = None

    # -------------------------------------------------------------- geometry
    def _pick_initial_monitor(self) -> Gdk.Monitor | None:
        display = Gdk.Display.get_default()
        if display is None:
            return None
        mon = display.get_primary_monitor()
        if mon is None and display.get_n_monitors() > 0:
            mon = display.get_monitor(0)
        return mon

    def _monitor_size(self) -> tuple[int, int]:
        display = Gdk.Display.get_default()
        mon = self._monitor
        if mon is None and display is not None:
            win_gdk = self.win.get_window()
            if win_gdk is not None:
                try:
                    mon = display.get_monitor_at_window(win_gdk)
                except Exception:
                    mon = None
            if mon is None:
                mon = display.get_primary_monitor() or (
                    display.get_monitor(0) if display.get_n_monitors() > 0 else None
                )
        if mon is None:
            return 1536, 864
        g = mon.get_geometry()
        return int(g.width), int(g.height)

    def _update_input_region(self) -> None:
        if not self.layer:
            return
        win_gdk = self.win.get_window()
        if win_gdk is None:
            return
        rects: list[tuple[int, int, int, int]] = []
        for w in (self.orb_box, self.pill):
            if w.get_visible():
                a = w.get_allocation()
                if a.width > 0 and a.height > 0:
                    rects.append((a.x, a.y, a.width, a.height))
        if self.reply_holder.get_visible():
            a = self.reply_box.get_allocation()
            if a.width > 0 and a.height > 0:
                rects.append((a.x, a.y, a.width, a.height))
        if self.settings_holder.get_visible() and hasattr(self, "settings_box"):
            a = self.settings_box.get_allocation()
            if a.width > 0 and a.height > 0:
                rects.append((a.x, a.y, a.width, a.height))
        _INPUT_SHAPE.apply(win_gdk, rects)

    def _on_map(self, widget, event):
        self._update_input_region()
        return False

    def _on_allocate(self, widget, alloc):
        w, h = int(alloc.width), int(alloc.height)
        if w <= 0 or h <= 0:
            return
        size_changed = (w, h) != self._last_alloc_size
        self._last_alloc_size = (w, h)

        if self.layer and GtkLayerShell is not None:
            gw, gh = self._monitor_size()
            if not self._moved_by_user:
                target_ml = max(0, (gw - w) // 2)
                target_mt = max(0, min(TOP_MARGIN, max(0, gh - h)))
            else:
                target_ml = max(0, min(self._cur_ml, max(0, gw - w)))
                target_mt = max(0, min(self._cur_mt, max(0, gh - h)))

            if target_ml != self._cur_ml:
                self._cur_ml = target_ml
                GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.LEFT, target_ml)
            if target_mt != self._cur_mt:
                self._cur_mt = target_mt
                GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.TOP, target_mt)

            if size_changed:
                self._update_input_region()
                _debug(f"alloc=({w}x{h}) mon=({gw}x{gh}) margin=({self._cur_ml},{self._cur_mt})")

    # -------------------------------------------------------------- hit-test
    def _event_to_win_xy(self, event) -> tuple[float, float]:
        x, y = float(event.x), float(event.y)
        win_gdk = self.win.get_window()
        ev_win = getattr(event, "window", None)
        if win_gdk is None or ev_win is None or ev_win == win_gdk:
            return x, y
        cur = ev_win
        for _ in range(8):
            if cur is None or cur == win_gdk:
                break
            try:
                x, y = cur.coords_to_parent(x, y)
                cur = cur.get_parent()
            except Exception:
                break
        return float(x), float(y)

    @staticmethod
    def _point_in_widget(widget: Gtk.Widget, px: float, py: float) -> bool:
        if not widget.get_visible():
            return False
        a = widget.get_allocation()
        return (a.x <= px <= a.x + a.width) and (a.y <= py <= a.y + a.height)

    def _hit_interactive_child(self, px: float, py: float) -> bool:
        for w in (self.mic_btn, self.stop_btn, self.kill_btn, self.brain_btn, self.settings_btn, self.close_btn):
            if self._point_in_widget(w, px, py):
                return True
        if self.stack.get_visible_child_name() == "entry":
            if self._point_in_widget(self.entry, px, py):
                return True
        if self.settings_holder.get_visible() and hasattr(self, "settings_box"):
            if self._point_in_widget(self.settings_box, px, py):
                return True
        return False

    def _classify_zone(self, px: float, py: float) -> str | None:
        # Check the pill BEFORE the orb overlay: the orb's 72x72 overlay box
        # overlaps the left/top of the pill, and clicking the status label
        # there must open the inline text entry instead of being swallowed.
        if self._point_in_widget(self.pill, px, py):
            return "status" if self.stack.get_visible_child_name() == "status" else "pill"
        if self._point_in_widget(self.orb_box, px, py):
            return "orb"
        if self.reply_holder.get_visible() and self._point_in_widget(self.reply_box, px, py):
            return "reply"
        if self.settings_holder.get_visible() and hasattr(self, "settings_box"):
            if self._point_in_widget(self.settings_box, px, py):
                return "settings"
        return None

    # --------------------------------------------------------- Wayland drag
    def _on_press(self, widget, event):
        if getattr(event, "button", 1) != 1:
            return False
        ev_type = getattr(event, "type", Gdk.EventType.BUTTON_PRESS)
        if ev_type != Gdk.EventType.BUTTON_PRESS:
            return False
        if self._drag_state != DragState.IDLE:
            return True

        px, py = self._event_to_win_xy(event)
        if self._hit_interactive_child(px, py):
            return False

        zone = self._classify_zone(px, py)
        if zone is None:
            return False

        self._drag_state = DragState.PRESSED
        self._grab_xy = (px, py)
        self._press_zone = zone
        self._pending = None
        self._awaiting_commit = False
        _debug(f"press zone={zone} xy=({px:.1f},{py:.1f})")
        return True

    def _begin_drag(self, event) -> None:
        self._drag_state = DragState.DRAGGING
        self._moved_by_user = True
        win_gdk = self.win.get_window()
        display = Gdk.Display.get_default()

        if win_gdk is not None and display is not None:
            cursor = None
            try:
                cursor = Gdk.Cursor.new_from_name(display, "grabbing")
                win_gdk.set_cursor(cursor)
            except Exception:
                cursor = None
            try:
                seat = display.get_default_seat()
                if seat is not None:
                    st = seat.grab(
                        win_gdk,
                        Gdk.SeatCapabilities.POINTER,
                        False,
                        cursor,
                        event,
                        None,
                    )
                    self._seat = seat
                    self._grabbed = st == Gdk.GrabStatus.SUCCESS
                    _debug(f"seat.grab status={st}")
            except Exception as e:
                _debug(f"seat.grab fallback to implicit Wayland grab: {e}")
                self._grabbed = False

        fc = self.win.get_frame_clock()
        if fc is not None and self._after_paint_id is None:
            self._after_paint_clock = fc
            self._after_paint_id = fc.connect("after-paint", self._on_after_paint)

        if self._drag_tick_id is None:
            try:
                self._drag_tick_id = self.win.add_tick_callback(self._drag_frame)
            except Exception:
                self._drag_tick_id = None

    def _on_motion(self, widget, event):
        if self._drag_state == DragState.IDLE or self._grab_xy is None:
            return False

        px, py = self._event_to_win_xy(event)
        dx = px - self._grab_xy[0]
        dy = py - self._grab_xy[1]

        if self._drag_state == DragState.PRESSED:
            if math.hypot(dx, dy) < DRAG_THRESHOLD_PX:
                return True
            self._begin_drag(event)

        if not self.layer:
            return True

        if self._awaiting_commit:
            return True

        self._pending = (dx, dy)
        return True

    def _drag_frame(self, widget, frame_clock, user_data=None) -> bool:
        if self._drag_state != DragState.DRAGGING:
            self._drag_tick_id = None
            return False
        self._apply_pending()
        return True

    def _apply_pending(self) -> bool:
        if (
            not self.layer
            or GtkLayerShell is None
            or self._drag_state != DragState.DRAGGING
            or self._pending is None
            or self._awaiting_commit
        ):
            return False

        dx, dy = self._pending
        self._pending = None

        gw, gh = self._monitor_size()
        alloc = self.win.get_allocation()
        w = max(alloc.width, PILL_W)
        h = max(alloc.height, TOP_OFFSET + PILL_H)

        new_ml = max(0, min(int(round(self._cur_ml + dx)), max(0, gw - w)))
        new_mt = max(0, min(int(round(self._cur_mt + dy)), max(0, gh - h)))

        if new_ml == self._cur_ml and new_mt == self._cur_mt:
            return False

        if new_ml != self._cur_ml:
            self._cur_ml = new_ml
            GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.LEFT, new_ml)
        if new_mt != self._cur_mt:
            self._cur_mt = new_mt
            GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.TOP, new_mt)

        self._awaiting_commit = True
        self.win.queue_draw()

        if self._commit_failsafe_id is not None:
            GLib.source_remove(self._commit_failsafe_id)
        self._commit_failsafe_id = GLib.timeout_add(
            COMMIT_FAILSAFE_MS, self._on_commit_failsafe
        )
        _debug(f"commit margin=({self._cur_ml},{self._cur_mt}) delta=({dx:+.1f},{dy:+.1f})")
        return True

    def _on_after_paint(self, frame_clock) -> None:
        if not self._awaiting_commit:
            return
        if self._commit_failsafe_id is not None:
            GLib.source_remove(self._commit_failsafe_id)
            self._commit_failsafe_id = None
        if self.layer and self._sync_on_commit:
            display = Gdk.Display.get_default()
            if display is not None:
                try:
                    display.sync()
                except Exception:
                    pass
        GLib.idle_add(self._unlock_commit, priority=GLib.PRIORITY_LOW)

    def _on_commit_failsafe(self) -> bool:
        self._commit_failsafe_id = None
        if self._awaiting_commit:
            _debug("commit failsafe unlock")
            self._awaiting_commit = False
        return False

    def _unlock_commit(self) -> bool:
        self._awaiting_commit = False
        return False

    def _cleanup_drag(self) -> None:
        self._drag_state = DragState.IDLE
        self._grab_xy = None
        self._press_zone = None
        self._pending = None
        self._awaiting_commit = False

        if self._drag_tick_id is not None:
            try:
                self.win.remove_tick_callback(self._drag_tick_id)
            except Exception:
                pass
            self._drag_tick_id = None

        if self._after_paint_id is not None and self._after_paint_clock is not None:
            try:
                self._after_paint_clock.disconnect(self._after_paint_id)
            except Exception:
                pass
        self._after_paint_id = None
        self._after_paint_clock = None

        if self._commit_failsafe_id is not None:
            try:
                GLib.source_remove(self._commit_failsafe_id)
            except Exception:
                pass
            self._commit_failsafe_id = None

        if self._grabbed and self._seat is not None:
            try:
                self._seat.ungrab()
            except Exception:
                pass
        self._grabbed = False
        self._seat = None

        win_gdk = self.win.get_window()
        if win_gdk is not None:
            try:
                win_gdk.set_cursor(None)
            except Exception:
                pass

    def _on_release(self, widget, event):
        if self._drag_state == DragState.IDLE:
            return False
        was_click = self._drag_state == DragState.PRESSED
        zone = self._press_zone
        _debug(f"release state={self._drag_state} was_click={was_click} zone={zone}")
        if self._drag_state == DragState.DRAGGING and not self._awaiting_commit:
            self._apply_pending()
        moved = self._drag_state == DragState.DRAGGING
        self._cleanup_drag()
        if moved and self.layer and self._moved_by_user:
            self._save_panel_pos()
        if was_click and zone in ("status", "orb"):
            self._enter_typing()
        return True

    def _on_grab_broken(self, widget, event):
        if self._drag_state != DragState.IDLE:
            _debug("grab-broken -> cleanup")
            moved = self._drag_state == DragState.DRAGGING
            self._cleanup_drag()
            if moved and self.layer and self._moved_by_user:
                self._save_panel_pos()
        return False

    # ---------------------------------------------------- panel move (keyboard/voice)
    def _monitor_geom(self) -> tuple[int, int]:
        display = Gdk.Display.get_default()
        mon = self._monitor
        if mon is None and display is not None:
            mon = display.get_primary_monitor() or (
                display.get_monitor(0) if display.get_n_monitors() > 0 else None)
        if mon is None:
            return self._monitor_size()
        g = mon.get_geometry()
        return int(g.width), int(g.height)

    def _save_panel_pos(self) -> None:
        try:
            settings_mod.update_settings({"ui": {"panel_pos": {"ml": int(self._cur_ml),
                                                              "mt": int(self._cur_mt)}}})
        except Exception:
            pass

    def _move_panel_to(self, ml: int, mt: int, save: bool = True) -> bool:
        if not self.layer or GtkLayerShell is None:
            return False
        gw, gh = self._monitor_geom()
        w, h = self._last_alloc_size
        if w <= 0:
            a = self.win.get_allocation()
            w, h = max(PILL_W, a.width), max(PILL_H, a.height)
        ml = max(0, min(int(ml), max(0, gw - w)))
        mt = max(0, min(int(mt), max(0, gh - h)))
        self._moved_by_user = True
        self._cur_ml, self._cur_mt = ml, mt
        GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.LEFT, ml)
        GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.TOP, mt)
        if save:
            self._save_panel_pos()
        GLib.idle_add(lambda: (self._update_input_region(), False)[1])
        return True

    def _move_panel_by(self, dx: int, dy: int, save: bool = False) -> bool:
        return self._move_panel_to(self._cur_ml + int(dx), self._cur_mt + int(dy), save=save)

    def _move_panel_where(self, where: str) -> bool:
        if not self.layer or GtkLayerShell is None:
            return False
        gw, gh = self._monitor_geom()
        w, h = self._last_alloc_size
        if w <= 0:
            a = self.win.get_allocation()
            w, h = max(PILL_W, a.width), max(PILL_H, a.height)
        gap = 16
        where = (where or "center").lower()
        if where == "top-left":
            ml, mt = gap, gap
        elif where == "top-right":
            ml, mt = gw - w - gap, gap
        elif where == "bottom-left":
            ml, mt = gap, gh - h - gap
        elif where == "bottom-right":
            ml, mt = gw - w - gap, gh - h - gap
        elif where == "left":
            ml, mt = gap, (gh - h) // 2
        elif where == "right":
            ml, mt = gw - w - gap, (gh - h) // 2
        elif where == "top":
            ml, mt = (gw - w) // 2, gap
        elif where == "bottom":
            ml, mt = (gw - w) // 2, gh - h - gap
        else:
            ml, mt = (gw - w) // 2, min(TOP_MARGIN, max(0, gh - h))
        return self._move_panel_to(ml, mt, save=True)

    def _enter_move_mode(self) -> bool:
        if self._move_mode:
            return False
        self._move_mode = True
        if self.stack.get_visible_child_name() == "entry":
            self.stack.set_visible_child_name("status")
        if self.layer and GtkLayerShell is not None:
            try:
                GtkLayerShell.set_keyboard_mode(self.win, GtkLayerShell.KeyboardMode.EXCLUSIVE)
                if self._owns_window:
                    self.win.present()
            except Exception:
                pass
        self._set_orb_state(ORB_WAITS)
        self._set_status("Move: arrows/WASD · Enter/Esc done")
        return True

    def _exit_move_mode(self) -> bool:
        if not self._move_mode:
            return False
        self._move_mode = False
        if self.layer and GtkLayerShell is not None:
            try:
                GtkLayerShell.set_keyboard_mode(self.win, GtkLayerShell.KeyboardMode.ON_DEMAND)
            except Exception:
                pass
        self._save_panel_pos()
        if not self.recording and not self.busy:
            self._set_orb_state(ORB_LISTENING)
            self._set_status("Ready")
        return True

    def _toggle_move_mode(self) -> bool:
        if self._move_mode:
            self._exit_move_mode()
        else:
            self._enter_move_mode()
        return False

    def _on_window_key_press(self, widget, event) -> bool:
        if not self._move_mode:
            return False
        key = event.keyval
        if key in (Gdk.KEY_Escape, Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._exit_move_mode()
            return True
        step = 80 if (int(getattr(event, "state", 0)) & int(Gdk.ModifierType.SHIFT_MASK)) else 20
        dx = dy = 0
        if key in (Gdk.KEY_Left, Gdk.KEY_a, Gdk.KEY_A):
            dx = -step
        elif key in (Gdk.KEY_Right, Gdk.KEY_d, Gdk.KEY_D):
            dx = step
        elif key in (Gdk.KEY_Up, Gdk.KEY_w, Gdk.KEY_W):
            dy = -step
        elif key in (Gdk.KEY_Down, Gdk.KEY_s, Gdk.KEY_S):
            dy = step
        if dx or dy:
            self._move_panel_by(dx, dy, save=False)
        return True

    # ---------------------------------------------------- keyboard & focus
    def _release_keyboard_focus(self) -> None:
        if not self.layer or GtkLayerShell is None:
            return
        try:
            GtkLayerShell.set_keyboard_mode(self.win, GtkLayerShell.KeyboardMode.NONE)

            def _restore():
                if self.layer and GtkLayerShell is not None:
                    try:
                        GtkLayerShell.set_keyboard_mode(
                            self.win, GtkLayerShell.KeyboardMode.ON_DEMAND
                        )
                    except Exception:
                        pass
                return False

            GLib.timeout_add(30, _restore)
        except Exception:
            pass

    def _enter_typing(self) -> None:
        self.stack.set_visible_child_name("entry")
        if not self.recording and not self.busy:
            self._set_orb_state(ORB_WAITS)
        if self.layer and GtkLayerShell is not None:
            try:
                # Layer-shell ON_DEMAND does not reliably get keyboard focus
                # from a pointer click on COSMIC; request exclusive keyboard
                # while typing and release it on Escape/Enter/focus-out.
                GtkLayerShell.set_keyboard_mode(self.win, GtkLayerShell.KeyboardMode.EXCLUSIVE)
                if self._owns_window:
                    self.win.present()
            except Exception as e:
                _debug(f"enter_typing keyboard mode failed: {e}")
        ok = self.entry.grab_focus()
        _debug(f"enter_typing grab_focus={ok}")

    def _leave_typing(self, release_focus: bool = False) -> None:
        self.stack.set_visible_child_name("status")
        if not self.recording and not self.busy:
            self._set_orb_state(ORB_LISTENING)
        if release_focus:
            self._release_keyboard_focus()

    def _on_entry_changed(self, entry) -> None:
        _debug(f"entry changed text={entry.get_text()!r}")
        rtl = _first_strong_rtl(entry.get_text())
        if rtl is True or rtl is None:
            entry.set_alignment(1.0)
        else:
            entry.set_alignment(0.0)

    def _on_entry_key_press(self, entry, event):
        _debug(f"entry key {event.keyval}")
        if event.keyval == Gdk.KEY_Escape:
            entry.set_text("")
            self._leave_typing(release_focus=True)
            return True
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._on_entry_activate(entry)
            return True
        return False

    def _on_entry_focus_out(self, widget, event):
        if not self.entry.get_text().strip():
            self._leave_typing(release_focus=True)
        return False

    def _on_entry_activate(self, entry):
        text = entry.get_text().strip()
        _debug(f"entry activate text={text!r}")
        entry.set_text("")
        self._leave_typing(release_focus=True)
        self._submit(text)

    # ------------------------------------------------------------ settings UI
    def _build_settings_panel(self) -> None:
        from voice_computer_use.voice import model_policy
        self.settings_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.settings_box.set_size_request(SETTINGS_W, -1)
        self.settings_box.get_style_context().add_class("settings-panel")
        self.settings_holder.pack_start(self.settings_box, False, False, 0)

        # header
        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        tcol = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        title = Gtk.Label(label="Settings")
        title.get_style_context().add_class("settings-title")
        title.set_xalign(0.0)
        subtitle = Gtk.Label(label="Voice assistant & OpenCode")
        subtitle.get_style_context().add_class("settings-subtitle")
        subtitle.set_xalign(0.0)
        tcol.pack_start(title, False, False, 0)
        tcol.pack_start(subtitle, False, False, 0)
        tcol.set_hexpand(True)
        head.pack_start(tcol, True, True, 0)
        done_btn = Gtk.Button(label="Done")
        done_btn.get_style_context().add_class("settings-done")
        done_btn.set_focus_on_click(False)
        done_btn.set_valign(Gtk.Align.CENTER)
        done_btn.connect("clicked", lambda *_: self._toggle_settings(False))
        head.pack_end(done_btn, False, False, 0)
        self.settings_box.pack_start(head, False, False, 0)

        def mk_switch(path):
            sw = Gtk.Switch()
            sw.set_valign(Gtk.Align.CENTER)
            sw.set_halign(Gtk.Align.END)
            sw.set_hexpand(False)
            sw.connect("notify::active", lambda w, _p, p=path: self._on_setting_switch(p, w))
            return sw

        def mk_combo(items, cb_name):
            cb = Gtk.ComboBoxText()
            for item_id, item_label in items:
                cb.append(item_id, item_label)
            cb.set_size_request(140, -1)
            cb.set_valign(Gtk.Align.CENTER)
            cb.connect("changed", lambda c: self._on_setting_combo(cb_name, c))
            return cb

        def add_section(text):
            lbl = Gtk.Label(label=text)
            lbl.get_style_context().add_class("settings-section")
            lbl.set_xalign(0.0)
            self.settings_box.pack_start(lbl, False, False, 0)

        def add_card(rows):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            card.get_style_context().add_class("settings-card")
            for idx, (label_text, control, extra) in enumerate(rows):
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                row.get_style_context().add_class("settings-row")
                row.set_direction(Gtk.TextDirection.LTR)
                lbl = Gtk.Label(label=label_text)
                lbl.get_style_context().add_class("settings-label")
                lbl.set_xalign(0.0)
                lbl.set_hexpand(True)
                lbl.set_valign(Gtk.Align.CENTER)
                row.pack_start(lbl, True, True, 0)
                if extra is not None:
                    ctl = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    ctl.set_valign(Gtk.Align.CENTER)
                    # Keep all toggles aligned on the far right; selector sits before it.
                    ctl.pack_start(extra, False, False, 0)
                    ctl.pack_start(control, False, False, 0)
                    row.pack_end(ctl, False, False, 0)
                else:
                    row.pack_end(control, False, False, 0)
                card.pack_start(row, False, False, 0)
                if idx < len(rows) - 1:
                    sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
                    sep.get_style_context().add_class("settings-sep")
                    card.pack_start(sep, False, False, 0)
            self.settings_box.pack_start(card, False, False, 0)

        # Voice & modes
        add_section("VOICE & MODES")
        self.cb_wake_model = mk_combo(
            [(m, m.replace("_", " ")) for m in settings_mod.WAKE_MODELS], "wake_model")
        self.sw_wake = mk_switch("wake_word.enabled")
        self.sw_auto_end = mk_switch("auto_end.enabled")
        self.sw_continuous = mk_switch("continuous_listen")
        from voice_computer_use.voice import tts as tts_mod
        self.cb_tts_voice = mk_combo([(v, v) for v in tts_mod.voice_choices()], "tts_voice")
        self.sw_tts = mk_switch("tts.enabled")
        self.sw_mouse_kb = mk_switch("mouse_keyboard_voice.enabled")
        add_card([
            ("Wake word", self.sw_wake, self.cb_wake_model),
            ("Auto-end (VAD)", self.sw_auto_end, None),
            ("Continuous listening", self.sw_continuous, None),
            ("TTS voice", self.sw_tts, self.cb_tts_voice),
            ("Voice mouse / keyboard", self.sw_mouse_kb, None),
        ])

        # OpenCode
        add_section("OPENCODE")
        self.cb_model = mk_combo(
            [(key, model_policy.model_label(key)) for key in ("deepseek", "muse", "auto")], "model")
        self.cb_effort = mk_combo([(e, e) for e in model_policy.EFFORT_CHOICES], "effort")
        add_card([
            ("Default model", self.cb_model, None),
            ("Default effort", self.cb_effort, None),
        ])

        add_section("GAME ASSIST")
        self.sw_screen_help = mk_switch("game.screen_help_enabled")
        self.sw_game_control = mk_switch("game.assist_control_enabled")
        self.cb_game_model = mk_combo(
            [(key, model_policy.model_label(key)) for key in ("auto", "deepseek", "muse")],
            "game_model")
        self.cb_game_effort = mk_combo([(e, e) for e in model_policy.EFFORT_CHOICES], "game_effort")
        add_card([
            ("Screen help (vision)", self.sw_screen_help, None),
            ("Game mouse / keyboard", self.sw_game_control, None),
            ("Vision model", self.cb_game_model, None),
            ("Vision effort", self.cb_game_effort, None),
        ])

        # footer actions
        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        doc_btn = Gtk.Button(label="Run Doctor")
        doc_btn.get_style_context().add_class("settings-action")
        doc_btn.get_style_context().add_class("primary")
        doc_btn.set_focus_on_click(False)
        doc_btn.connect("clicked", lambda *_: self._run_doctor_from_panel())
        mem_btn = Gtk.Button(label="Clear memory")
        mem_btn.get_style_context().add_class("settings-action")
        mem_btn.get_style_context().add_class("danger")
        mem_btn.set_focus_on_click(False)
        mem_btn.connect("clicked", lambda *_: self._clear_memory_from_panel())
        kill_btn = Gtk.Button(label="Force Kill")
        kill_btn.get_style_context().add_class("settings-action")
        kill_btn.get_style_context().add_class("danger")
        kill_btn.set_focus_on_click(False)
        kill_btn.connect("clicked", lambda *_: self._on_force_kill_clicked())
        btns.pack_start(doc_btn, True, True, 0)
        btns.pack_start(mem_btn, True, True, 0)
        btns.pack_start(kill_btn, True, True, 0)
        self.settings_box.pack_start(btns, False, False, 0)

        footnote = Gtk.Label(label="Changes are saved automatically")
        footnote.get_style_context().add_class("settings-footnote")
        footnote.set_xalign(0.0)
        self.settings_box.pack_start(footnote, False, False, 0)

    def _refresh_settings_ui(self) -> None:
        try:
            cfg = settings_mod.load_settings()
            self._settings_suppress = True
            self.sw_wake.set_active(bool(cfg["wake_word"]["enabled"]))
            self.sw_auto_end.set_active(bool(cfg["auto_end"]["enabled"]))
            self.sw_continuous.set_active(bool(cfg.get("continuous_listen", True)))
            self.sw_tts.set_active(bool(cfg["tts"]["enabled"]))
            self.sw_mouse_kb.set_active(bool(cfg.get("mouse_keyboard_voice", {}).get("enabled", True)))
            gcfg = cfg.get("game", {})
            self.sw_screen_help.set_active(bool(gcfg.get("screen_help_enabled", True)))
            self.sw_game_control.set_active(bool(gcfg.get("assist_control_enabled", True)))
            self.cb_game_model.set_active_id(str(gcfg.get("model", "auto")))
            self.cb_game_effort.set_active_id(str(gcfg.get("effort", "auto")))
            wm = cfg["wake_word"].get("model", "hey_jarvis")
            if self.cb_wake_model.set_active_id(wm) is None:
                self.cb_wake_model.set_active_id("hey_jarvis")
            tv = cfg["tts"].get("voice", "auto")
            if self.cb_tts_voice.set_active_id(tv) is None:
                self.cb_tts_voice.set_active_id("auto")
            self.cb_model.set_active_id(cfg.get("opencode", {}).get("default_model", "deepseek"))
            self.cb_effort.set_active_id(cfg.get("opencode", {}).get("default_effort", "auto"))
        except Exception as e:
            _debug(f"settings refresh failed: {e}")
        finally:
            self._settings_suppress = False

    def _toggle_settings(self, force: bool | None = None) -> None:
        target = (not self._settings_open) if force is None else bool(force)
        self._settings_open = target
        if target:
            self._refresh_settings_ui()
            self._reveal(self.settings_holder)
            if not self.recording and not self.busy:
                self._set_orb_state(ORB_WAITS)
        else:
            self.settings_holder.set_visible(False)
            if not self.recording and not self.busy:
                self._set_orb_state(ORB_LISTENING)
        self.win.queue_resize()
        GLib.idle_add(lambda: (self._update_input_region(), False)[1])

    def _on_setting_switch(self, path: str, sw) -> None:
        if self._settings_suppress:
            return
        val = bool(sw.get_active())
        settings_mod.set_path(path, val)
        if path == "wake_word.enabled":
            try:
                from voice_computer_use.voice import wake_daemon
                wake_daemon.apply_enabled(val)
            except Exception:
                pass
        self._set_status("Settings updated")
        GLib.timeout_add(1200, self._restore_idle_status)

    def _on_setting_combo(self, which: str, combo) -> None:
        if self._settings_suppress:
            return
        val = combo.get_active_id()
        if not val:
            return
        try:
            if which == "wake_model":
                settings_mod.update_settings({"wake_word": {"model": val, "phrase": val.replace("_", " ")}})
                if settings_mod.get_path("wake_word.enabled", False):
                    from voice_computer_use.voice import wake_daemon
                    wake_daemon.apply_enabled(True)
            elif which == "tts_voice":
                settings_mod.update_settings({"tts": {"voice": val}})
            elif which == "model":
                from voice_computer_use.voice import model_policy
                model_policy.set_default_model(val)
            elif which == "effort":
                from voice_computer_use.voice import model_policy
                model_policy.set_default_effort(val)
            elif which == "game_model":
                settings_mod.update_settings({"game": {"model": val}})
            elif which == "game_effort":
                settings_mod.update_settings({"game": {"effort": val}})
            self._set_status("Settings updated")
            GLib.timeout_add(1200, self._restore_idle_status)
        except Exception as e:
            _debug(f"setting combo {which} failed: {e}")

    def _run_doctor_from_panel(self) -> None:
        self._set_status("Running doctor…")

        def work():
            try:
                from voice_computer_use.diagnostics.doctor import run_doctor, LATEST_PATH
                rep = run_doctor(save=True)
                sm = rep.get("summary", {})
                msg = f"Doctor: {sm.get('ok', 0)} ok, {sm.get('warn', 0)} warn, {sm.get('fail', 0)} fail — saved to {LATEST_PATH}"
            except Exception as e:
                msg = f"Doctor failed: {e}"
            def apply():
                self._show_reply(msg)
                if not self.recording and not self.busy:
                    self.status.set_text(_bidi_label_text("Ready"))
                return False
            GLib.idle_add(apply)
        threading.Thread(target=work, daemon=True).start()

    def _clear_memory_from_panel(self) -> None:
        try:
            from voice_computer_use.voice import memory
            memory.clear()
            self._show_reply("Conversation memory cleared.")
        except Exception:
            pass

    # --------------------------------------------------------------- state
    def _active(self) -> bool:
        return self.recording or self.busy

    def _sync_dot(self) -> None:
        if self.recording:
            self.dot.set_from_pixbuf(self._dot_rec_pb)
        elif self.busy:
            self.dot.set_from_pixbuf(self._dot_busy_pb)
        else:
            self.dot.set_from_pixbuf(self._dot_idle_pb)

    def _set_status(self, text: str) -> None:
        def apply():
            self.status.set_text(_bidi_label_text(text))
            self._sync_dot()
            return False

        GLib.idle_add(apply)

    # ---- brain (planner) chip: toggles local qwen <-> OpenCode model ----
    def _refresh_brain_chip(self) -> None:
        try:
            from voice_computer_use.voice import planner
            b = planner.get_backend()
            info = planner.backend_info()
            self.brain_btn.set_label("OC" if b == "opencode" else "q")
            ctx = self.brain_btn.get_style_context()
            if b == "opencode":
                ctx.add_class("opencode")
            else:
                ctx.remove_class("opencode")
            name = "OpenCode" if b == "opencode" else "لوکال qwen"
            self.brain_btn.set_tooltip_text(
                f"مغز: {name} ({info.get('model', '')}) — کلیک برای تغییر"
            )
        except Exception:
            pass

    def _cycle_brain(self, *_args) -> None:
        try:
            from voice_computer_use.voice import planner
            cur = planner.get_backend()
            nxt = "opencode" if cur == "local" else "local"
            planner.set_backend(nxt)
            self._refresh_brain_chip()
            label = "OpenCode" if nxt == "opencode" else "local qwen"
            self._set_status(f"Brain: {label}")
            GLib.timeout_add(1800, self._restore_idle_status)
        except Exception:
            self._set_status("Brain switch failed")

    def _restore_idle_status(self) -> bool:
        if not self.recording and not self.busy and self.stack.get_visible_child_name() == "status":
            self.status.set_text(_bidi_label_text("Ready"))
        return False

    def _reveal(self, widget: Gtk.Widget) -> None:
        """Show a no_show_all container together with its whole subtree."""
        widget.set_no_show_all(False)
        widget.show_all()
        widget.set_visible(True)

    def _show_reply(self, text: str) -> None:
        self.reply.set_text(_bidi_label_text(text))
        rtl = _first_strong_rtl(text)
        if rtl is False:
            self.reply.set_xalign(0.0)
            self.reply.set_justify(Gtk.Justification.LEFT)
        else:
            self.reply.set_xalign(1.0)
            self.reply.set_justify(Gtk.Justification.RIGHT)
        self._reveal(self.reply_holder)
        GLib.idle_add(lambda: (self._update_input_region(), False)[1])

    def _hide_reply(self) -> None:
        self.reply_holder.set_visible(False)
        GLib.idle_add(lambda: (self._update_input_region(), False)[1])

    def _submit(self, text: str) -> None:
        if not text:
            return
        if self.busy:
            try:
                from voice_computer_use.voice import orchestrator as _orch
                if _orch.interrupt_current():
                    self._set_status("Interrupting agent…")
            except Exception:
                pass
        if not self._cmd_queue.submit({"text": text}):
            self._show_reply("Command queue is full.")
            self._set_status("Queue full")
            return
        self.busy = True
        self._set_orb_state(ORB_THINKING)
        self._set_status(f"Queued: {text[:22]}")

    def _run_handle(self, text: str) -> dict:
        res = self._execute_text(text)
        self.busy = False
        return res

    def _execute_text(self, text: str) -> dict:
        def _progress(phase: str):
            if phase in (ORB_THINKING, ORB_ACTING):
                GLib.idle_add(lambda p=phase: (self._set_orb_state(p), False)[1])
            elif isinstance(phase, str) and phase:
                GLib.idle_add(lambda p=phase: (
                    self.status.set_text(_bidi_label_text(p[:34])), False)[1])

        res: dict = {}
        silent = False
        try:
            from voice_computer_use.voice.orchestrator import handle_text
            res = handle_text(text, execute=True, on_progress=_progress)
            silent = bool(res.get("silent") or res.get("intent") == "wake_ignored")
            reply = "" if silent else (res.get("reply") or str(res)[:300])
            ok = bool(res.get("ok"))
        except Exception as e:
            res = {"ok": False, "reply": f"Error: {e}", "intent": "error"}
            reply = res["reply"]
            ok = False
        if res.get("intent") == "queue_cancel":
            self._cancel_queue_and_speech()

        def apply():
            if silent:
                # Wake-only capture: no bubble, no TTS, no conversation entry.
                self.kill_btn.set_visible(False)
                if not self.recording:
                    self.stop_btn.set_visible(False)
                    self.status.set_text(_bidi_label_text("Ready"))
                    self._set_orb_state(ORB_WAITS)
                else:
                    self._set_orb_state(ORB_HEARING)
                self._sync_dot()
                self._refresh_brain_chip()
                self._update_input_region()
                return False
            self._show_reply(reply)
            self.kill_btn.set_visible(False)
            if not self.recording:
                self.stop_btn.set_visible(False)
                self.status.set_text(_bidi_label_text("Ready"))
            self._sync_dot()
            self._refresh_brain_chip()
            if self.recording:
                self._set_orb_state(ORB_HEARING)
            else:
                self._set_orb_state(ORB_DONE if ok else ORB_WAITS)
            self._update_input_region()
            if res.get("intent") in ("setting_update", "set_model_default"):
                self._refresh_settings_ui()
            return False

        GLib.idle_add(apply)
        if reply and not silent and settings_mod.get_path("tts.enabled", False):
            self._speak_reply(reply)
        return res

    def _barge_stop_apply(self) -> bool:
        self._cancel_queue_and_speech()
        self._set_orb_state(ORB_WAITS)
        self._set_status("Stopped.")
        return False

    def _barge_in_worker(self, wav_path: str) -> None:
        """Transcribe an utterance captured while a task is active.

        Stop/cancel utterances interrupt the active task immediately; explicit
        force-kill utterances hard-kill the assistant; anything else is queued
        as already-transcribed text behind the active task (FIFO).
        """
        text = ""
        try:
            from voice_computer_use.voice import stt
            r = stt.transcribe_wav(wav_path)
            text = (r.get("text") or "").strip()
            _debug(f"barge-in stt text={text!r} latency={r.get('latency_s')}")
        except Exception as e:
            _debug(f"barge-in stt error: {e}")
            return
        if not text:
            return
        try:
            from voice_computer_use.voice import wake_phrase
            if wake_phrase.is_wake_only(text):
                return
            matched, rem = wake_phrase.strip_wake_phrase(text)
            if matched and rem:
                text = rem
        except Exception:
            pass
        try:
            from voice_computer_use.voice import orchestrator as orch
            if orch.is_force_kill_text(text):
                _debug(f"barge-in force kill: {text!r}")
                GLib.idle_add(lambda: (self._on_force_kill_clicked(), False)[1])
                return
            if orch.is_barge_stop_text(text):
                _debug(f"barge-in stop: {text!r}")
                orch.cancel_current()
                GLib.idle_add(self._barge_stop_apply)
                return
        except Exception:
            pass
        try:
            if not self._cmd_queue.submit({"text": text}):
                GLib.idle_add(lambda: (self._show_reply("Command queue is full; ignored."), False)[1])
        except Exception:
            pass

    @staticmethod
    def _voice_cmd_key(text: str) -> str:
        raw = (text or "").lower().replace(".", " ").replace("!", " ").replace("؟", " ").replace("?", " ")
        toks = [t for t in raw.split() if t not in ("رو", "را", "و")]
        return " ".join(toks)

    def _should_skip_duplicate_voice(self, text: str) -> bool:
        last = self._last_voice_result
        if not isinstance(last, dict):
            return False
        if time.monotonic() - float(last.get("ts") or 0.0) > 8.0:
            return False
        return last.get("key") == self._voice_cmd_key(text)

    def _queue_worker(self, item) -> None:
        if not isinstance(item, dict):
            return
        from_voice = bool(item.get("wav") and not (item.get("text") or "").strip())
        text = (item.get("text") or "").strip()
        if not text and item.get("wav"):
            path = item["wav"]
            GLib.idle_add(lambda: (self.status.set_text(_bidi_label_text("Transcribing…")),
                                   self._sync_dot(), False)[-1])
            try:
                from voice_computer_use.voice import stt
                r = stt.transcribe_wav(path)
                text = (r.get("text") or "").strip()
                _debug(f"stt text={text!r} latency={r.get('latency_s')}")
            except Exception as e:
                _debug(f"stt error: {e}")
                text = ""
                GLib.idle_add(self._on_stt_error)
                return
            if not text:
                GLib.idle_add(self._on_no_transcript)
                return
            try:
                from voice_computer_use.voice import wake_phrase
                if wake_phrase.is_wake_only(text):
                    _debug(f"wake-only utterance ignored: {text!r}")
                    GLib.idle_add(self._on_wake_ignored)
                    return
                matched, rem = wake_phrase.strip_wake_phrase(text)
                if matched and rem:
                    text = rem
            except Exception:
                pass
        if not text:
            return
        if from_voice and self._should_skip_duplicate_voice(text):
            _debug(f"duplicate queued voice command ignored: {text!r}")
            return
        GLib.idle_add(lambda t=text: (
            self.status.set_text(_bidi_label_text(f"📝 {t[:38]}")),
            self._set_orb_state(ORB_THINKING),
            self._sync_dot(), False)[-1])
        res = self._execute_text(text)
        if from_voice and isinstance(res, dict) and res.get("intent") in ("app_close", "app_launch"):
            self._last_voice_result = {
                "key": self._voice_cmd_key(text),
                "ts": time.monotonic(),
                "intent": res.get("intent"),
                "ok": bool(res.get("ok")),
            }

    def _on_wake_ignored(self) -> bool:
        if not self.recording:
            self.stop_btn.set_visible(False)
            self.status.set_text(_bidi_label_text("Ready"))
            self._sync_dot()
            self._set_orb_state(ORB_WAITS)
        return False

    def _on_stt_error(self) -> bool:
        if not self.recording:
            self.stop_btn.set_visible(False)
            self.status.set_text(_bidi_label_text("STT error"))
            self._sync_dot()
            self._set_orb_state(ORB_WAITS)
        return False

    def _on_no_transcript(self) -> bool:
        if not self.recording:
            self.stop_btn.set_visible(False)
            self.status.set_text(_bidi_label_text("Heard nothing"))
            self._sync_dot()
            self._set_orb_state(ORB_WAITS)
        return False

    def _on_queue_change(self, depth: int, active: bool) -> None:
        GLib.idle_add(self._apply_queue_state, int(depth), bool(active))

    def _apply_queue_state(self, depth: int, active: bool) -> bool:
        self._queue_depth = depth
        self.busy = bool(active or depth > 0)
        self._sync_dot()
        if self.busy and not self.recording:
            self._reveal(self.stop_btn)
            self._reveal(self.kill_btn)
            self._set_orb_state(ORB_THINKING)
        elif not self.busy and not self.recording:
            self.stop_btn.set_visible(False)
            self.kill_btn.set_visible(False)
        return False

    def _cancel_queue_and_speech(self) -> None:
        removed = 0
        try:
            from voice_computer_use.voice import orchestrator as _orch
            _orch.cancel_current()
        except Exception:
            pass
        try:
            removed = self._cmd_queue.clear_pending()
        except Exception:
            pass
        try:
            if self._tts_worker is not None:
                self._tts_worker.stop()
        except Exception:
            pass

        def apply():
            self._set_status(f"Cancelled {removed} queued command(s).")
            return False
        GLib.idle_add(apply)

    def _on_stop_clicked(self) -> None:
        if self.recording:
            self._stop_recording()
        else:
            self._cancel_queue_and_speech()
            self.stop_btn.set_visible(False)
            self._set_orb_state(ORB_WAITS)
            self._set_status("Stopped.")

    # ------------------------------------------------------------ annotations
    def _get_annotation_overlay(self):
        if self._annotation_overlay is None:
            from voice_computer_use.ui.annotation_overlay import AnnotationOverlay
            self._annotation_overlay = AnnotationOverlay()
        return self._annotation_overlay

    def _apply_annotations(self, marks, duration_s: float = 8.0) -> bool:
        try:
            dur = max(0.5, min(60.0, float(duration_s)))
        except Exception:
            dur = 8.0
        try:
            ov = self._get_annotation_overlay()
            shown = bool(ov.show_marks(marks, duration_s=dur))
            self._annotations_active = shown
        except Exception as e:
            _debug(f"annotation overlay error: {e}")
            self._annotations_active = False
        return False

    def _clear_annotations(self) -> bool:
        try:
            if self._annotation_overlay is not None:
                self._annotation_overlay.clear()
        except Exception:
            pass
        self._annotations_active = False
        return False

    def _on_force_kill_clicked(self, *_args) -> None:
        """Hard-kill the whole assistant process tree immediately (SIGKILL)."""
        try:
            from voice_computer_use.voice import orchestrator as _orch
            _orch.force_kill_all()
        except Exception:
            pass
        try:
            if self._control_sock is not None:
                self._control_sock.close()
        except Exception:
            pass
        try:
            os.unlink(self._control_socket_path())
        except OSError:
            pass
        try:
            os.kill(os.getpid(), signal.SIGKILL)
        except Exception:
            os._exit(137)

    # --------------------------------------------------------------- voice
    def _wake_control(self, cmd: str, reason: str | None = None) -> None:
        try:
            from voice_computer_use.voice import wake_daemon
            payload = {"cmd": cmd}
            if reason:
                payload["reason"] = reason
            wake_daemon.wake_control(payload, timeout=0.15)
        except Exception:
            pass

    def _start_listening(self) -> None:
        if self.recording or self._tts_speaking:
            return
        cfg = settings_mod.load_settings()
        self._recording_id += 1
        rid = self._recording_id
        self._manual_stop = False
        self.recording = True
        self._frames = []
        self._levels.clear()
        self._voice_level = 0.0
        self._vad_tracker = None
        acfg = cfg.get("auto_end", {})
        auto_end_on = bool(acfg.get("enabled", True))
        if auto_end_on:
            try:
                self._vad_tracker = VADTracker(
                    silence_ms=int(acfg.get("silence_ms", 800)),
                    initial_silence_ms=int(acfg.get("initial_silence_ms", 6000)),
                    min_speech_ms=int(acfg.get("min_speech_ms", 250)),
                    max_duration_s=int(acfg.get("max_duration_s", 20)),
                    aggressiveness=int(acfg.get("aggressiveness", 2)),
                )
            except Exception:
                self._vad_tracker = None
        self._set_orb_state(ORB_HEARING)
        self.mic_btn.get_style_context().add_class("rec")
        self._reveal(self.wave)
        self.wave.set_from_pixbuf(_wave_pixbuf(self._levels))
        self._reveal(self.stop_btn)
        self._set_status("Listening…")
        self._wake_control("pause", "recording")
        threading.Thread(target=self._audio_loop, args=(rid, auto_end_on),
                         daemon=True, name="panel-audio").start()

    def _toggle_recording(self) -> None:
        if self.recording:
            self._stop_recording()
        else:
            if self._tts_speaking:
                return
            self._start_listening()

    def _stop_recording(self) -> None:
        if not self.recording:
            return
        self._manual_stop = True
        self.recording = False
        self.mic_btn.get_style_context().remove_class("rec")
        self.wave.set_visible(False)
        self.stop_btn.set_visible(False)
        self._set_orb_state(ORB_THINKING)
        self._set_status("Processing…")

    def _cancel_recording(self) -> None:
        self._recording_id += 1
        self.recording = False
        self._frames = []
        self.mic_btn.get_style_context().remove_class("rec")
        self.wave.set_visible(False)
        self.stop_btn.set_visible(False)
        self._wake_control("resume", "recording")

    def _audio_loop(self, rid: int, auto_end: bool) -> None:
        import numpy as np
        import sounddevice as sd

        stop_reason = None
        try:
            with sd.InputStream(samplerate=16000, channels=1, dtype="int16",
                                blocksize=320) as stream:
                while self.recording and self._recording_id == rid:
                    data, _ = stream.read(320)
                    if not self.recording or self._recording_id != rid:
                        break
                    arr = data.copy() if hasattr(data, "copy") else np.array(data, dtype="int16")
                    self._frames.append(arr)
                    rms = (float(np.sqrt(np.mean((arr.astype(np.float32) / 32768.0) ** 2)))
                           if len(arr) else 0.0)
                    self._levels.append(min(1.0, rms * 20.0))
                    if auto_end and self._vad_tracker is not None:
                        try:
                            info = self._vad_tracker.process_frame(arr)
                            if info.get("stop_reason"):
                                stop_reason = info["stop_reason"]
                                break
                        except Exception:
                            pass
        except Exception as e:
            _debug(f"audio loop error: {e}")
            if self._recording_id == rid:
                self.recording = False

                def on_err():
                    self.mic_btn.get_style_context().remove_class("rec")
                    self.wave.set_visible(False)
                    self.stop_btn.set_visible(False)
                    self.status.set_text(_bidi_label_text("Microphone error"))
                    self._sync_dot()
                    self._set_orb_state(ORB_WAITS)
                    return False

                GLib.idle_add(on_err)
                self._wake_control("resume", "recording")
            return
        if self._recording_id != rid:
            return
        if not self.recording and not self._manual_stop:
            return
        frames = list(self._frames)
        self.recording = False
        self._recording_id += 1
        reason = stop_reason or ("manual" if self._manual_stop else None)

        def ended_ui():
            self.mic_btn.get_style_context().remove_class("rec")
            self.wave.set_visible(False)
            self.stop_btn.set_visible(False)
            if reason == "initial_silence":
                self.status.set_text(_bidi_label_text("Heard nothing"))
                self._sync_dot()
                self._set_orb_state(ORB_WAITS)
            elif reason != "manual":
                self.status.set_text(_bidi_label_text("Processing…"))
                self._sync_dot()
                self._set_orb_state(ORB_THINKING)
            return False

        GLib.idle_add(ended_ui)
        if reason == "initial_silence":
            self._wake_control("resume", "recording")
            return
        self._finalize_frames(frames)

    def _finalize_frames(self, frames: list) -> None:
        import numpy as np
        try:
            total = sum(len(f) for f in frames)
            if not frames or total < 1600:
                self._wake_control("resume", "recording")
                GLib.idle_add(lambda: (self._on_no_transcript(), False)[1])
                return
            audio = np.concatenate(frames)
            os.makedirs("/tmp/opencode", exist_ok=True)
            path = f"/tmp/opencode/panel-voice-{int(time.time() * 1000)}.wav"
            with wave.open(path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(audio.tobytes())
            busy_now = bool(self.busy)
            try:
                busy_now = bool(busy_now or self._cmd_queue.active() or self._cmd_queue.depth() > 0)
            except Exception:
                pass
            barge_enabled = bool(settings_mod.get_path("barge_in", True))
            if barge_enabled and busy_now:
                t = threading.Thread(target=self._barge_in_worker, args=(path,),
                                     daemon=True, name="panel-barge-in")
                self._barge_threads = [th for th in self._barge_threads if th.is_alive()]
                self._barge_threads.append(t)
                t.start()
            elif not self._cmd_queue.submit({"wav": path}):
                self._wake_control("resume", "recording")
                GLib.idle_add(lambda: (self._show_reply("Command queue is full; audio dropped."), False)[1])
                return
            cfg = settings_mod.load_settings()
            if cfg.get("continuous_listen", True) and not cfg.get("tts", {}).get("enabled", False):
                GLib.idle_add(self._rearm_listening)
            else:
                self._wake_control("resume", "recording")
        except Exception as e:
            self._wake_control("resume", "recording")
            GLib.idle_add(lambda: (self._show_reply(f"Audio error: {e}"), False)[1])

    def _rearm_listening(self) -> bool:
        if self._tts_speaking:
            self._wake_control("resume", "recording")
            return False
        if not self.recording:
            self._start_listening()
        else:
            self._wake_control("resume", "recording")
        return False

    def _refresh_wave(self) -> bool:
        if self.recording:
            self.wave.set_from_pixbuf(_wave_pixbuf(self._levels))
            if self._levels:
                self._voice_level = 0.82 * self._voice_level + 0.18 * self._levels[-1]
        return False

    # --------------------------------------------------------------- TTS
    def _ensure_tts_worker(self):
        if self._tts_worker is None:
            from voice_computer_use.voice.tts import TTSWorker
            self._tts_worker = TTSWorker()
        return self._tts_worker

    def _speak_reply(self, text: str) -> None:
        try:
            if getattr(self, "_closing", False):
                return
            if not settings_mod.get_path("tts.enabled", False):
                return
            w = self._ensure_tts_worker()
            w.speak(text, on_start=self._tts_on_start, on_done=self._tts_on_done)
        except Exception as e:
            _debug(f"tts error: {e}")

    def _tts_on_start(self) -> None:
        GLib.idle_add(self._apply_tts_start)

    def _tts_on_done(self) -> None:
        GLib.idle_add(self._apply_tts_done)

    def _apply_tts_start(self) -> bool:
        self._tts_speaking = True
        self._wake_control("pause", "tts")
        if self.recording:
            self._cancel_recording()
        self._set_status("Speaking…")
        return False

    def _apply_tts_done(self) -> bool:
        self._tts_speaking = False
        self._wake_control("resume", "tts")
        cfg = settings_mod.load_settings()
        if cfg.get("continuous_listen", True) and not self.recording:
            self._start_listening()
        elif not self.busy and not self.recording:
            self._set_status("Ready")
        return False

    def _wake_trigger(self) -> bool:
        if self._tts_speaking:
            return False
        if not self.recording:
            self._start_listening()
        return False

    # ------------------------------------------------------------- orb state
    def _hearing_bin_for_level(self, level: float) -> int:
        if level < 0.12:
            return 0
        if level < 0.35:
            return 1
        if level < 0.65:
            return 2
        return 3

    def _orb_frames(self, kind: str) -> list:
        if kind not in self._orb_cache:
            self._orb_cache[kind] = _orb_sequence(kind, ORB_D)
        return self._orb_cache[kind]

    def _load_orb_sequence(self, kind: str, preserve_idx: bool = False) -> None:
        self._orb_seq_kind = kind
        self._orb_seq = self._orb_frames(kind)
        self._orb_seq_loop = kind not in (ORB_DONE, "acting_morph")
        self._orb_seq_idx = (self._orb_seq_idx % len(self._orb_seq)) if preserve_idx and self._orb_seq else 0
        self._orb_step = 0
        self._apply_orb_frame()

    def _apply_orb_frame(self) -> None:
        img = getattr(self, "orb_img", None)  # not built yet during __init__
        if img is not None and self._orb_seq:
            img.set_from_pixbuf(self._orb_seq[self._orb_seq_idx % len(self._orb_seq)])

    def _set_orb_state(self, state: str) -> None:
        self._orb_state = state
        if state == ORB_ACTING:
            self._load_orb_sequence("acting_morph")
        elif state == ORB_HEARING:
            self._orb_hearing_bin = self._hearing_bin_for_level(self._voice_level)
            self._load_orb_sequence(f"hearing_{self._orb_hearing_bin}")
        elif state == ORB_DONE:
            self._load_orb_sequence(ORB_DONE)
        else:
            self._load_orb_sequence(state)

    def _resolve_idle_orb(self) -> None:
        """Idle orb after a transient: waits while the entry is open, else listening."""
        if self.recording:
            self._set_orb_state(ORB_HEARING)
        elif self.busy:
            self._set_orb_state(ORB_THINKING)
        elif self.stack.get_visible_child_name() == "entry":
            self._set_orb_state(ORB_WAITS)
        else:
            self._set_orb_state(ORB_LISTENING)

    def _advance_orb_frame(self) -> None:
        if not self._orb_seq:
            return
        self._orb_seq_idx += 1
        if self._orb_seq_idx >= len(self._orb_seq):
            if self._orb_seq_loop:
                self._orb_seq_idx = 0
            elif self._orb_seq_kind == "acting_morph":
                self._load_orb_sequence(ORB_ACTING)
                return
            elif self._orb_seq_kind == ORB_DONE:
                self._resolve_idle_orb()
                return
            else:
                self._orb_seq_idx = 0
        self._apply_orb_frame()

    # ---------------------------------------------------------------- tick
    def _tick(self) -> bool:
        if self.recording:
            self._refresh_wave()
        if self._orb_state == ORB_HEARING and self._orb_seq_kind.startswith("hearing"):
            binn = self._hearing_bin_for_level(self._voice_level)
            if binn != self._orb_hearing_bin:
                self._orb_hearing_bin = binn
                self._load_orb_sequence(f"hearing_{binn}", preserve_idx=True)
        self._advance_orb_frame()
        self._settings_tick += 1
        if self._settings_tick >= 20:
            self._settings_tick = 0
            try:
                m = settings_mod.settings_mtime()
                if m != self._settings_mtime:
                    self._settings_mtime = m
                    self._refresh_settings_ui()
            except Exception:
                pass
        return True

    # ----------------------------------------------------------------- run
    # ---- local control socket (for global hotkey / external triggers) ----
    def _control_socket_path(self) -> str:
        return os.path.join(os.path.expanduser("~"), ".local", "state",
                            "voice-computer-use", "panel.sock")

    def _start_control_server(self) -> None:
        path = self._control_socket_path()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
        except OSError:
            pass
        for action in (os.unlink,):
            try:
                action(path)
            except OSError:
                pass
        try:
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(path)
            os.chmod(path, 0o600)
            srv.listen(8)
            self._control_sock = srv
        except Exception as e:
            _debug(f"control socket failed: {e}")
            return

        def loop():
            while True:
                try:
                    conn, _ = srv.accept()
                except OSError:
                    break
                try:
                    data = conn.recv(4096).decode(errors="ignore").strip()
                    kill_after_reply = False
                    if data.startswith("{"):
                        try:
                            req = json.loads(data)
                        except Exception:
                            req = {}
                        cmd = req.get("cmd")
                        if cmd == "wake_trigger":
                            GLib.idle_add(self._wake_trigger)
                            resp = {"ok": True, "state": "recording" if self.recording else (
                                "busy" if self.busy else "idle")}
                        elif cmd in ("start_listening", "listen"):
                            GLib.idle_add(self._start_listening)
                            resp = {"ok": True, "state": "recording"}
                        elif cmd in ("toggle", "record"):
                            GLib.idle_add(self._control_toggle)
                            resp = {"ok": True, "state": "toggled"}
                        elif cmd == "reload_config":
                            GLib.idle_add(self._reload_settings_now)
                            resp = {"ok": True}
                        elif cmd == "move_mode":
                            GLib.idle_add(self._toggle_move_mode)
                            resp = {"ok": True, "move_mode": not self._move_mode}
                        elif cmd == "move_panel":
                            where = str(req.get("where") or "center")
                            GLib.idle_add(lambda w=where: (self._move_panel_where(w), False)[1])
                            resp = {"ok": True, "where": where}
                        elif cmd in ("cancel", "stop"):
                            GLib.idle_add(self._cancel_queue_and_speech)
                            resp = {"ok": True, "stopping": True}
                        elif cmd == "close_panel":
                            GLib.idle_add(lambda: (self.win.destroy(), False)[1])
                            resp = {"ok": True, "closing": True}
                        elif cmd == "force_kill":
                            kill_after_reply = True
                            resp = {"ok": True, "force_kill": True}
                        elif cmd == "annotate":
                            marks = req.get("marks")
                            if marks is None:
                                resp = {"ok": False, "error": "missing marks"}
                            else:
                                try:
                                    dur = float(req.get("duration_s", 8.0))
                                except Exception:
                                    dur = 8.0
                                GLib.idle_add(lambda m=marks, d=dur: (self._apply_annotations(m, d), False)[1])
                                resp = {"ok": True, "queued": True,
                                        "marks": len(marks) if isinstance(marks, list) else 1}
                        elif cmd in ("clear_annotations", "clear_annotation"):
                            GLib.idle_add(self._clear_annotations)
                            resp = {"ok": True, "cleared": True}
                        elif cmd == "state":
                            st = "recording" if self.recording else ("busy" if self.busy else "idle")
                            try:
                                from voice_computer_use.voice import computer_agent as _ca
                                agent_session = _ca.current_session_id()
                            except Exception:
                                agent_session = None
                            resp = {"ok": True, "state": st, "recording": bool(self.recording),
                                    "busy": bool(self.busy), "queue": int(self._queue_depth),
                                    "tts_speaking": bool(self._tts_speaking),
                                    "move_mode": bool(self._move_mode),
                                    "annotations_active": bool(self._annotations_active),
                                    "pos": [int(self._cur_ml), int(self._cur_mt)],
                                    "agent_session": agent_session}
                        else:
                            resp = {"ok": False, "error": f"unknown cmd {cmd}"}
                        conn.sendall((json.dumps(resp) + "\n").encode())
                        if kill_after_reply:
                            time.sleep(0.05)
                            self._on_force_kill_clicked()
                    elif data == "toggle":
                        GLib.idle_add(self._control_toggle)
                        conn.sendall(b"ok\n")
                    elif data == "state":
                        st = "recording" if self.recording else ("busy" if self.busy else "idle")
                        conn.sendall((st + "\n").encode())
                    elif data == "doctor":
                        GLib.idle_add(self._run_doctor_from_panel)
                        conn.sendall(b"ok\n")
                    else:
                        conn.sendall(b"unknown\n")
                except Exception:
                    pass
                finally:
                    try:
                        conn.close()
                    except Exception:
                        pass

        threading.Thread(target=loop, daemon=True, name="panel-control").start()

    def _control_toggle(self) -> bool:
        if self.stack.get_visible_child_name() == "entry":
            self.stack.set_visible_child_name("status")
        self._toggle_recording()
        return False

    def _reload_settings_now(self) -> bool:
        try:
            settings_mod.load_settings(force=True)
            self._settings_mtime = settings_mod.settings_mtime()
            self._refresh_settings_ui()
            cfg = settings_mod.load_settings()
            if cfg.get("wake_word", {}).get("enabled"):
                from voice_computer_use.voice import wake_daemon
                wake_daemon.apply_enabled(True)
        except Exception:
            pass
        return False

    def _release_panel_instance_lock(self) -> None:
        if not self._owns_window:
            return
        fd_raw = os.environ.pop("VOICE_PANEL_LOCK_FD", None)
        if not fd_raw:
            return
        try:
            import fcntl
            fd = int(fd_raw)
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                os.close(fd)
            except Exception:
                pass
        except Exception:
            pass

    def _cleanup_control(self, *_args) -> None:
        self.recording = False
        self._closing = True
        # Release the launcher instance lock immediately on window close: a
        # background task may keep this process alive, but it must not block
        # reopening the panel window.
        self._release_panel_instance_lock()
        active = False
        try:
            active = bool(self._cmd_queue.active())
        except Exception:
            active = bool(self.busy)
        if active:
            # A task is still running: let it finish with its persistent OpenCode
            # session intact; only drop queued follow-ups and defer session deletion.
            self._defer_session_close = True
            try:
                self._cmd_queue.clear_pending()
            except Exception:
                pass
        else:
            try:
                from voice_computer_use.voice import orchestrator as _orch
                _orch.cancel_current()
            except Exception:
                pass
        try:
            self._recording_id += 1
            if self._tts_worker is not None:
                self._tts_worker.shutdown()
        except Exception:
            pass
        if not active:
            try:
                self._cmd_queue.stop()
            except Exception:
                pass
            try:
                from voice_computer_use.voice import computer_agent as _ca
                _ca.close_persistent_session(delete=True)
            except Exception:
                pass
        try:
            if self._annotation_overlay is not None:
                self._annotation_overlay.shutdown()
                self._annotation_overlay = None
                self._annotations_active = False
        except Exception:
            pass
        try:
            if self._control_sock is not None:
                self._control_sock.close()
                self._control_sock = None
        except Exception:
            pass
        try:
            os.unlink(self._control_socket_path())
        except OSError:
            pass

    def _finish_deferred_session_cleanup(self) -> None:
        """After the panel window closes, wait for an in-flight task, then delete its session."""
        if not getattr(self, "_defer_session_close", False):
            return
        self._defer_session_close = False
        try:
            while True:
                try:
                    if not self._cmd_queue.active():
                        break
                except Exception:
                    break
                time.sleep(0.1)
        finally:
            try:
                self._cmd_queue.stop()
            except Exception:
                pass
            try:
                from voice_computer_use.voice import computer_agent as _ca
                _ca.close_persistent_session(delete=True)
            except Exception:
                pass

    def run(self) -> None:
        self.win.show_all()
        self.wave.set_visible(False)
        self.stop_btn.set_visible(False)
        self.reply_holder.set_visible(False)
        self.settings_holder.set_visible(False)
        if self._owns_window:
            try:
                from voice_computer_use.voice import computer_agent as _ca
                sid = _ca.open_persistent_session()
                _debug(f"agent session opened: {sid}")
            except Exception as e:
                _debug(f"agent session open failed: {e}")
            self._start_control_server()
            try:
                cfg = settings_mod.load_settings(force=True)
                if cfg.get("wake_word", {}).get("enabled"):
                    from voice_computer_use.voice import wake_daemon
                    wake_daemon.apply_enabled(True)
            except Exception:
                pass
            if self._start_listening_requested or "--start-listening" in sys.argv:
                GLib.timeout_add(350, lambda: (self._start_listening(), False)[1])
        Gtk.main()
        self._finish_deferred_session_cleanup()


def preview(
    out_path: str,
    with_reply: bool = True,
    listening: bool = False,
    typing: bool = False,
    orb_state: str | None = None,
    show_settings: bool = False,
):
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    off = Gtk.OffscreenWindow()
    box = FloatingBox(layer=False, window=off)
    box.status.set_text(_bidi_label_text("Listening…" if listening else "Ready"))
    if typing:
        box.entry.set_text("create a file named report")
        box._on_entry_changed(box.entry)
    if with_reply and not listening:
        box._show_reply("Created file: ~/Documents/opencode/test.md")
    if listening:
        box.recording = True
        box._sync_dot()
        box.mic_btn.get_style_context().add_class("rec")
        box._levels.extend([0.15, 0.55, 0.9, 0.4, 0.75, 0.3, 0.95, 0.55, 0.25, 0.7, 0.45, 0.9])
        box.wave.set_from_pixbuf(_wave_pixbuf(box._levels))
        box.wave.set_no_show_all(False)
        box.wave.set_visible(True)
        box.stop_btn.set_no_show_all(False)
        box.stop_btn.set_visible(True)
        box._voice_level = 0.8
        box._set_orb_state(ORB_HEARING)
        box._orb_seq_idx = min(3, len(box._orb_seq) - 1)
        box._apply_orb_frame()
    elif orb_state:
        box._set_orb_state(orb_state)
        if orb_state == ORB_ACTING:
            box._load_orb_sequence(ORB_ACTING)  # skip the morph-in, show loop
        if orb_state == ORB_DONE:
            box._orb_seq_idx = len(box._orb_seq) // 2
        elif orb_state == ORB_ACTING:
            box._orb_seq_idx = len(box._orb_seq) // 2
        box._apply_orb_frame()

    off.show_all()
    box.wave.set_visible(listening)
    box.stop_btn.set_visible(listening)
    box.reply_holder.set_visible(with_reply and not listening and not show_settings)
    box.settings_holder.set_visible(False)
    if show_settings:
        box._toggle_settings(True)
        box.settings_holder.set_visible(True)
    if typing:
        box.stack.set_visible_child_name("entry")

    for _ in range(30):
        while Gtk.events_pending():
            Gtk.main_iteration()

    pb = off.get_pixbuf()
    pb.savev(out_path, "png", [], [])
    try:
        from PIL import Image

        fg = Image.open(out_path).convert("RGBA")
        bg = Image.new("RGBA", fg.size, (26, 26, 32, 255))
        comp = Image.alpha_composite(bg, fg)
        comp.save(out_path.replace(".png", "-on-dark.png"))
    except Exception:
        pass
    print("saved", out_path, pb.get_width(), pb.get_height())
    return pb


def orb_sheet(out_path: str, diameter: int = 96):
    """Contact sheet: 3 frames per orb state on the dark pill background."""
    from PIL import Image, ImageDraw, ImageFont

    rows = [
        (ORB_LISTENING, dict(phase=0.6)),
        (ORB_HEARING, dict(phase=1.1, level=0.8)),
        (ORB_THINKING, dict(phase=1.4)),
        (ORB_ACTING, dict(phase=2.2, morph=1.0)),
        (ORB_DONE, dict(phase=0.4, progress=0.45)),
        (ORB_WAITS, dict(phase=1.2)),
    ]
    sample_phases = (0.0, 2.1, 4.2)
    cell_w, cell_h, pad = diameter + 24, diameter + 44, 12
    sheet = Image.new("RGBA", (pad + 3 * cell_w + 2 * pad,
                               2 * pad + len(rows) * cell_h + (len(rows) - 1) * pad),
                      (26, 26, 32, 255))
    dr = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.load_default(size=15)
    except Exception:
        font = ImageFont.load_default()
    for ri, (state, kw) in enumerate(rows):
        for ci in range(3):
            kw2 = dict(kw)
            if "phase" in kw2:
                kw2["phase"] = kw["phase"] + sample_phases[ci]
            img = _orb_image(diameter, state, **kw2)
            x = pad + ci * (cell_w + pad)
            y = pad + ri * (cell_h + pad)
            dr.rounded_rectangle([x, y, x + cell_w, y + diameter + 28], radius=14,
                                 fill=(24, 25, 31, 255), outline=(255, 255, 255, 40), width=1)
            sheet.alpha_composite(img, (x + 12, y + 8))
            dr.text((x + 12, y + diameter + 12), f"{state} #{ci}", fill=(220, 220, 228, 255), font=font)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    sheet.save(out_path)
    print("saved", out_path, sheet.width, sheet.height)
    return sheet


def main() -> None:
    if "--orb-sheet" in sys.argv:
        i = sys.argv.index("--orb-sheet")
        out = sys.argv[i + 1] if i + 1 < len(sys.argv) else "/tmp/opencode/orb-sheet.png"
        orb_sheet(out)
        return
    if "--preview" in sys.argv:
        i = sys.argv.index("--preview")
        out = sys.argv[i + 1] if i + 1 < len(sys.argv) else "/tmp/opencode/panel-preview.png"
        orb_state = None
        if "--orb" in sys.argv:
            j = sys.argv.index("--orb")
            orb_state = sys.argv[j + 1] if j + 1 < len(sys.argv) else None
        preview(
            out,
            with_reply="--no-reply" not in sys.argv,
            listening="--listening" in sys.argv,
            typing="--typing" in sys.argv,
            orb_state=orb_state,
            show_settings="--settings-preview" in sys.argv,
        )
        return
    box = FloatingBox()
    box._start_listening_requested = "--start-listening" in sys.argv
    print(f"voice-panel ready (layer_shell={box.layer})", flush=True)
    box.run()


if __name__ == "__main__":
    main()
