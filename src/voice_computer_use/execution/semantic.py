"""Semantic execution via AT-SPI Action / EditableText / focus (no coordinates)."""
from __future__ import annotations

import hashlib

from voice_computer_use.observation import atspi_worker as W

CLICK_PREFS = ["click", "press", "activate", "toggle", "select", "jump"]


def _fingerprint_now(obj) -> str | None:
    try:
        return None  # fingerprint recomputed by caller from role/name; cheap re-check below
    except Exception:
        return None


def _do_click(handle: dict) -> dict:
    obj = W._resolve_obj(handle["app"], handle["window_index"], tuple(handle["path"]))
    if obj is None:
        return {"ok": False, "error_code": "OBJECT_GONE"}
    # re-validate: role + name must still match handle
    try:
        if (obj.get_role_name() or "") != handle["role"] or (obj.get_name() or "")[:160] != handle["name"][:160]:
            # password-text redaction: name mismatch expected there; only enforce for others
            if handle["role"] != "password text":
                return {"ok": False, "error_code": "STALE_REF"}
        obj.grab_focus()
    except Exception:
        pass
    try:
        n = obj.get_n_actions()
        names = [(obj.get_action_name(i) or "").lower() for i in range(n)]
    except Exception:
        names = []
    for pref in CLICK_PREFS:
        for i, nm in enumerate(names):
            if pref in nm:
                try:
                    obj.do_action(i)
                except Exception:
                    continue
                return {"ok": True, "method": "atspi_action", "action": names[i]}
    # Selection fallback (list/tree items whose parent implements Selection)
    try:
        parent = obj.get_parent()
        idx = obj.get_index_in_parent()
        if parent is not None and parent.select_child(idx):
            return {"ok": True, "method": "atspi_selection"}
    except Exception:
        pass
    b = handle.get("bounds")
    center = [b[0] + b[2] // 2, b[1] + b[3] // 2] if b else None
    return {"ok": False, "error_code": "NO_ACTION", "actions": names, "bounds_center": center}


def _do_type(handle: dict, text: str, clear_first: bool, submit: bool) -> dict:
    obj = W._resolve_obj(handle["app"], handle["window_index"], tuple(handle["path"]))
    if obj is None:
        return {"ok": False, "error_code": "OBJECT_GONE"}
    try:
        obj.grab_focus()
    except Exception:
        pass
    # Semantic text insertion (independent of keyboard layout)
    if clear_first:
        try:
            if obj.set_text_contents(text):
                return {"ok": True, "method": "atspi_set_text_contents", "chars": len(text)}
        except Exception:
            pass
        try:
            obj.set_text_contents(text)
            return {"ok": True, "method": "atspi_set_text_contents", "chars": len(text)}
        except Exception:
            pass
    try:
        cur = obj.get_text(0, -1) or ""
        off = len(cur)
        r = obj.insert_text(off, text, len(text))
        return {"ok": True, "method": "atspi_insert_text", "chars": len(text), "result": bool(r)}
    except Exception as e:
        return {"ok": False, "error_code": "NO_EDITABLE_TEXT", "detail": str(e)[:200]}


def click(snapshot_id: str, ref: str) -> dict:
    h = W.get_handle(snapshot_id, ref)
    if not h:
        return {"ok": False, "error_code": "STALE_SNAPSHOT_OR_REF", "snapshot_id": snapshot_id, "ref": ref}
    return W.run_atspi(lambda: _do_click(h))


def type_text(snapshot_id: str, ref: str, text: str, clear_first: bool = False) -> dict:
    h = W.get_handle(snapshot_id, ref)
    if not h:
        return {"ok": False, "error_code": "STALE_SNAPSHOT_OR_REF", "snapshot_id": snapshot_id, "ref": ref}
    return W.run_atspi(lambda: _do_type(h, text, clear_first, False))
