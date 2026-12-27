"""Screenshot helpers for Screen Help / Game Assist (portal Screenshot + PIL)."""
from __future__ import annotations

import asyncio
import os
import shutil
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

DEFAULT_SCREENSHOT_PATH = Path("/tmp/opencode/screen-latest.png")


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
        return {"ok": True, "path": str(dest_path),
                "width": int(size[0]) if size else 0,
                "height": int(size[1]) if size else 0,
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
