"""Screenshot helpers for Screen Help / Game Assist (portal Screenshot + PIL)."""
from __future__ import annotations

import asyncio
import os
import shutil
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

from voice_computer_use.config import settings as settings_mod

DEFAULT_SCREENSHOT_PATH = Path("/tmp/opencode/screen-latest.png")


def _logical_screen_size() -> tuple[int, int]:
    try:
        from voice_computer_use.execution.voice_input import _logical_screen_size as lss
        return lss()
    except Exception:
        return 1536, 864


def _geom_rect(w: dict, sx: float, sy: float) -> tuple[int, int, int, int] | None:
    g = w.get("geometry")
    if not isinstance(g, (list, tuple)) or len(g) < 4:
        return None
    try:
        x, y, ww, hh = float(g[0]), float(g[1]), float(g[2]), float(g[3])
    except Exception:
        return None
    if ww <= 0 or hh <= 0:
        return None
    return int(round(x * sx)), int(round(y * sy)), int(round(ww * sx)), int(round(hh * sy))


def process_screenshot_image(path: str | Path, width: int, height: int, *,
                             settings: dict | None = None,
                             active: dict | None = None,
                             windows: list[dict] | None = None) -> dict:
    """Apply privacy protections (protected apps / private mode) and downscale.

    Returns {ok, path, width, height, ...} or {ok: False, error_code}. Deletes the
    image on SCREEN_PROTECTED so sensitive pixels are never left on disk.
    """
    from PIL import Image, ImageDraw
    from voice_computer_use.security import agent_guard as guard

    path_p = Path(path)
    cfg = settings if settings is not None else settings_mod.load_settings()
    acfg = cfg.get("agent", {}) or {}
    if active is None:
        try:
            from voice_computer_use.execution import bridges
            active = bridges.active_window()
        except Exception:
            active = None
    if windows is None:
        try:
            from voice_computer_use.execution import bridges
            windows = bridges.list_windows()
        except Exception:
            windows = []
    if guard.is_protected_active(active, cfg):
        try:
            path_p.unlink()
        except Exception:
            pass
        return {"ok": False, "error_code": "SCREEN_PROTECTED",
                "detail": "active window is a protected password manager"}
    protected = guard.find_protected_windows(windows or [], cfg)
    private_mode = str(acfg.get("private_mode", "off") or "off").lower()
    try:
        max_width = int(acfg.get("max_image_width", 0) or 0)
    except Exception:
        max_width = 0
    needs_mask = bool(protected) or private_mode in ("active_app", "active-app", "app")
    needs_resize = bool(max_width and width and width > max_width)
    active_geom = None
    if private_mode in ("active_app", "active-app", "app"):
        candidates = []
        if isinstance(active, dict):
            candidates.append(active)
        if isinstance(windows, list) and active and active.get("identifier"):
            candidates += [w for w in windows if isinstance(w, dict)
                           and w.get("identifier") == active.get("identifier")]
        for c in candidates:
            if isinstance(c.get("geometry"), (list, tuple)) and len(c["geometry"]) >= 4:
                active_geom = c["geometry"]
                break
        if active_geom is None:
            try:
                path_p.unlink()
            except Exception:
                pass
            return {"ok": False, "error_code": "SCREEN_PRIVATE_FAILED",
                    "detail": "active window geometry unavailable"}
    if needs_mask or needs_resize:
        try:
            with Image.open(path_p) as src:
                im = src.convert("RGB")
            if im.size != (int(width or im.width), int(height or im.height)):
                width, height = im.size
            lw, lh = _logical_screen_size()
            sx = im.width / float(lw or 1)
            sy = im.height / float(lh or 1)
            draw = ImageDraw.Draw(im)
            if active_geom is not None:
                r = _geom_rect({"geometry": active_geom}, sx, sy)
                if r is None:
                    try:
                        path_p.unlink()
                    except Exception:
                        pass
                    return {"ok": False, "error_code": "SCREEN_PRIVATE_FAILED",
                            "detail": "invalid active window geometry"}
                x, y, ww, hh = r
                box = (max(0, x), max(0, y), min(im.width, x + ww), min(im.height, y + hh))
                cropped = im.crop(box)
                im = Image.new("RGB", (im.width, im.height), (0, 0, 0))
                im.paste(cropped, (box[0], box[1]))
                draw = ImageDraw.Draw(im)
            for w in protected:
                r = _geom_rect(w, sx, sy)
                if r:
                    x, y, ww, hh = r
                    draw.rectangle([x, y, x + ww, y + hh], fill=(0, 0, 0))
            if needs_resize:
                nw = max(64, min(im.width, max_width))
                nh = max(1, int(round(im.height * nw / float(im.width))))
                im = im.resize((nw, nh), Image.LANCZOS)
            im.save(path_p, format="PNG")
            width, height = im.size
        except Exception as e:
            return {"ok": False, "error_code": "SCREEN_PROCESS_FAILED",
                    "detail": f"{type(e).__name__}: {e}"[:200]}
    return {"ok": True, "path": str(path_p), "width": int(width), "height": int(height),
            "protected_masked": len(protected),
            "private_mode": private_mode if active_geom is not None else "off",
            "resized": bool(needs_resize)}


def capture_screenshot(dest: str | Path | None = None, timeout: float = 30.0) -> dict:
    """Capture the full screen through the persistent portal daemon.

    Returns {ok, path, width, height} or {ok: False, error_code, detail}.
    """
    from voice_computer_use.execution.portal_client import DaemonPortalProxy

    dest_path = Path(dest) if dest else DEFAULT_SCREENSHOT_PATH
    try:
        async def _shot():
            p = DaemonPortalProxy()
            await p.ensure_cast_session(timeout=5)
            return await p.screenshot(timeout=timeout)

        uri = asyncio.run(_shot())
    except Exception as e:
        return {"ok": False, "error_code": "SCREENSHOT_FAILED",
                "detail": f"{type(e).__name__}: {e}"[:240]}
    try:
        parsed = urlparse(uri)
        src = Path(unquote(parsed.path)) if parsed.scheme == "file" else Path(uri)
        # file:////tmp/x -> //tmp/x, Path handles it; normalise
        src_str = str(src)
        while src_str.startswith("//"):
            src_str = src_str[1:]
        src = Path(src_str)
        if not src.exists():
            return {"ok": False, "error_code": "SCREENSHOT_MISSING", "uri": uri}
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        if src.resolve() != dest_path.resolve():
            shutil.copyfile(src, dest_path)
            try:
                # remove portal temp screenshot after copying (stays in /tmp only)
                if str(src).startswith("/tmp/screenshot-"):
                    src.unlink()
            except Exception:
                pass
        size = None
        try:
            from PIL import Image
            with Image.open(dest_path) as im:
                size = im.size
        except Exception:
            pass
        width = int(size[0]) if size else 0
        height = int(size[1]) if size else 0
        if width and height:
            processed = process_screenshot_image(dest_path, width, height)
            if not processed.get("ok"):
                try:
                    dest_path.unlink()
                except Exception:
                    pass
                return processed
            width, height = processed["width"], processed["height"]
            return {"ok": True, "path": processed["path"], "width": width, "height": height,
                    "uri": uri, "ts": time.time(),
                    "protected_masked": processed.get("protected_masked", 0),
                    "private_mode": processed.get("private_mode", "off"),
                    "resized": processed.get("resized", False)}
        return {"ok": True, "path": str(dest_path), "width": width, "height": height,
                "uri": uri, "ts": time.time()}
    except Exception as e:
        return {"ok": False, "error_code": "SCREENSHOT_COPY_FAILED",
                "detail": f"{type(e).__name__}: {e}"[:240], "uri": uri}


def screenshot_to_logical(x: float, y: float, img_w: int, img_h: int) -> tuple[float, float]:
    """Convert screenshot pixel coords (physical) to COSMIC logical coords."""
    from voice_computer_use.execution.voice_input import _logical_screen_size
    lw, lh = _logical_screen_size()
    if not img_w or not img_h:
        return float(x), float(y)
    lx = float(x) * float(lw) / float(img_w)
    ly = float(y) * float(lh) / float(img_h)
    return max(0.0, min(lw - 1.0, lx)), max(0.0, min(lh - 1.0, ly))


def image_signature(path: str | Path) -> dict | None:
    """Compact grayscale state for screen-change detection (Freefall-style gate)."""
    try:
        from voice_computer_use.execution import screen_diff
        return screen_diff.state_from_path(path)
    except Exception:
        return None


def signatures_differ(a: dict | None, b: dict | None,
                      threshold: float = 1.5) -> bool:
    """True if two screenshot signatures differ meaningfully.

    Uses Freefall's thumbnail + local-cell + caret-blink rules (adapted under
    MIT; see THIRD_PARTY_NOTICES.md), so small UI reactions (a typed character,
    a checkbox) count while a blinking caret does not.
    """
    if a is None or b is None:
        return True
    try:
        from voice_computer_use.execution import screen_diff
        return bool(screen_diff.changed_between(a, b, threshold=threshold))
    except Exception:
        return True


def poll_for_screen_change(before_sig: dict | None, *, initial_cap: dict | None = None,
                           dest: str | Path | None = None, timeout: float = 1.5,
                           poll_s: float = 0.25, cancel_event=None,
                           threshold: float = 1.5) -> dict:
    """Wait up to ``timeout`` seconds for the screen to change after actions.

    ``initial_cap`` is the screenshot capture already taken for the next step.
    Returns ``{ok, changed, waited_s, cancelled, cap, sig}``; ``changed`` is
    None when signatures are unavailable (e.g. headless/test fake captures).
    """
    t0 = time.monotonic()
    cap = initial_cap
    if before_sig is None or not isinstance(cap, dict) or not cap.get("ok", False):
        return {"ok": True, "changed": None, "waited_s": 0.0, "cancelled": False,
                "cap": cap, "sig": None}
    sig = image_signature(cap.get("path") or "")
    if sig is None:
        return {"ok": True, "changed": None, "waited_s": 0.0, "cancelled": False,
                "cap": cap, "sig": None}
    if signatures_differ(before_sig, sig, threshold):
        return {"ok": True, "changed": True, "waited_s": 0.0, "cancelled": False,
                "cap": cap, "sig": sig}
    try:
        timeout = max(0.0, float(timeout))
    except Exception:
        timeout = 1.5
    try:
        poll_s = max(0.02, float(poll_s))
    except Exception:
        poll_s = 0.25
    deadline = t0 + timeout
    changed = False
    cancelled = False
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        wait = min(poll_s, max(0.0, remaining))
        if cancel_event is not None:
            if cancel_event.wait(wait):
                cancelled = True
                break
        else:
            time.sleep(wait)
        if time.monotonic() >= deadline and timeout <= 0:
            break
        new_cap = capture_screenshot(dest=dest)
        if not new_cap.get("ok"):
            break
        cap = new_cap
        sig = image_signature(cap.get("path") or "")
        if sig is None:
            break
        if signatures_differ(before_sig, sig, threshold):
            changed = True
            break
    return {"ok": True, "changed": changed, "waited_s": round(time.monotonic() - t0, 3),
            "cancelled": cancelled, "cap": cap, "sig": sig}
