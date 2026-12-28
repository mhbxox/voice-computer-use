"""Screen-change detection helpers adapted from Freefall.

Source: https://github.com/walidboulanouar/freefall
        (src/freefall/capture/gate.py)
Copyright (c) 2026 Freefall contributors
Licensed under the MIT License; see THIRD_PARTY_NOTICES.md.

The change check is three-tier, cheapest first:
1. Same size and identical gray bytes -> no change.
2. Mean absolute difference of a small grayscale thumbnail reaching the
   threshold -> changed (broad change such as a dialog or new page).
3. Largest local cell difference above LOCAL_PER_THRESHOLD * threshold ->
   changed unless the moved area fits a text caret blink (<= CARET_W x
   CARET_H), so a typed character or checkbox is noticed while a blinking
   cursor is ignored.

Unlike Freefall's stateful ChangeGate, this module stores a compact plain
state dict per screenshot so it fits the poll/compare flow here.
"""
from __future__ import annotations

from PIL import Image, ImageChops, ImageStat

# Same constants as Freefall's capture/gate.py.
THUMB = (96, 60)
CELL = 4
LOCAL_PER_THRESHOLD = 4.0
CARET_W = 4
CARET_H = 48
DEFAULT_THRESHOLD = 1.5


def fit_size(width: int, height: int, max_edge: int) -> tuple[int, int]:
    """Size with the long edge capped at max_edge, aspect kept, never upscaled."""
    if width <= 0 or height <= 0 or max_edge <= 0:
        raise ValueError("fit_size dimensions and max_edge must be positive")
    long_edge = max(width, height)
    if long_edge <= max_edge:
        return width, height
    scale = max_edge / long_edge
    return max(1, round(width * scale)), max(1, round(height * scale))


def downscale(img: Image.Image, max_edge: int) -> Image.Image:
    size = fit_size(img.width, img.height, max_edge)
    if size == img.size:
        return img
    return img.resize(size, Image.Resampling.BILINEAR)


def thumbnail(gray: Image.Image) -> Image.Image:
    return gray.resize(THUMB, Image.Resampling.BILINEAR)


def diff_score(a: Image.Image | None, b: Image.Image) -> float:
    """Mean absolute difference of two gray thumbnails, 0..255. None -> 255."""
    if a is None:
        return 255.0
    return float(ImageStat.Stat(ImageChops.difference(a, b)).mean[0])


def moved_rect(a: Image.Image, b: Image.Image, level: float) -> list[int] | None:
    """[x, y, w, h] around pixels of gray b that differ from gray a by more
    than level, in their own pixels; None when none does."""
    box = ImageChops.difference(a, b).point(lambda v: 255 if v > level else 0).getbbox()
    return None if box is None else [box[0], box[1], box[2] - box[0], box[3] - box[1]]


def state_from_image(img: Image.Image) -> dict:
    """Compact state dict for one screenshot (size, thumb bytes, gray bytes)."""
    gray = img.convert("L")
    return {
        "size": [int(gray.width), int(gray.height)],
        "thumb": thumbnail(gray).tobytes(),
        "gray": gray.tobytes(),
    }


def state_from_path(path) -> dict | None:
    try:
        with Image.open(path) as im:
            return state_from_image(im)
    except Exception:
        return None


def _valid_state(state) -> bool:
    if not isinstance(state, dict):
        return False
    size = state.get("size")
    if not (isinstance(size, (list, tuple)) and len(size) == 2):
        return False
    w, h = int(size[0]), int(size[1])
    if w <= 0 or h <= 0:
        return False
    gray = state.get("gray")
    thumb = state.get("thumb")
    return (isinstance(gray, (bytes, bytearray)) and len(gray) == w * h
            and isinstance(thumb, (bytes, bytearray)) and len(thumb) == THUMB[0] * THUMB[1])


def changed_between(prev, cur, threshold: float = DEFAULT_THRESHOLD) -> bool:
    """True if the screen moved between two :func:`state_from_image` states.

    Missing/invalid states and a size change always count as changed. A
    tiny caret-shaped local change is ignored (Freefall's caret rule).
    """
    if not _valid_state(prev) or not _valid_state(cur):
        return True
    if [int(prev["size"][0]), int(prev["size"][1])] != [int(cur["size"][0]), int(cur["size"][1])]:
        return True
    if bytes(prev["gray"]) == bytes(cur["gray"]):
        return False
    try:
        threshold = float(threshold)
    except Exception:
        threshold = DEFAULT_THRESHOLD
    if threshold <= 0:
        return True
    a_gray = Image.frombytes("L", tuple(int(v) for v in prev["size"]), bytes(prev["gray"]))
    b_gray = Image.frombytes("L", tuple(int(v) for v in cur["size"]), bytes(cur["gray"]))
    a_thumb = Image.frombytes("L", THUMB, bytes(prev["thumb"]))
    b_thumb = Image.frombytes("L", THUMB, bytes(cur["thumb"]))
    if diff_score(a_thumb, b_thumb) >= threshold:
        return True
    local = LOCAL_PER_THRESHOLD * threshold
    try:
        cells_a = a_gray.reduce(CELL)
        cells_b = b_gray.reduce(CELL)
        extrema = ImageChops.difference(cells_a, cells_b).getextrema()
        max_local = extrema[1] if isinstance(extrema, tuple) else extrema
        if max_local is not None and max_local > local:
            rect = moved_rect(a_gray, b_gray, local)
            caret = rect is not None and rect[2] <= CARET_W and rect[3] <= CARET_H
            return not caret
    except Exception:
        return True
    return False
