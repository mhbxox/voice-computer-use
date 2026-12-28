"""Crash-isolated AT-SPI bridge.

All real libatspi access happens in a short-lived child process spawned
as ``python -m voice_computer_use.execution.atspi_bridge``.  Importing
this module in the parent process has no GI/Atspi dependency or side
effects, so a missing/broken accessibility bus can at worst kill the
child (SIGTRAP etc.), which the parent maps to ``ATSPI_UNAVAILABLE``.
"""
from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

INTERACTIVE = {
    "push button", "toggle button", "check box", "radio button", "link",
    "entry", "password text", "combo box", "combo-button", "menu item",
    "page tab", "list item", "tree item", "slider", "spin button",
    "table cell", "menu", "text view", "toggle-button",
}
TEXTY = {"heading", "alert", "dialog", "status bar", "label", "text",
         "document", "document-web", "static"}
CLICK_PREFS = ["click", "press", "activate", "toggle", "select", "jump"]
REDACTED = "[REDACTED]"


def _is_password(role: str) -> bool:
    return role.strip().lower() == "password text" or "password" in role.strip().lower()


def _clean_name(role: str, name: str) -> str:
    if _is_password(role):
        return REDACTED
    return (name or "").replace("\r", " ").replace("\n", " ")[:120]


def _clean_bounds(b: Any) -> list[int] | None:
    if isinstance(b, (list, tuple)) and len(b) == 4:
        try:
            return [int(v) for v in b]
        except Exception:
            return None
    return None


def _clean_path(p: Any) -> list[int]:
    if isinstance(p, (list, tuple)):
        out = []
        for v in p:
            try:
                out.append(int(v))
            except Exception:
                pass
        return out
    return []


def format_snapshot_for_prompt(snap: dict, max_chars: int = 3500) -> str:
    """Compact one-line-per-node rendering suitable for an LLM prompt."""
    if not isinstance(snap, dict) or not snap.get("ok"):
        return ""
    if max_chars is None or max_chars <= 0:
        return ""
    nodes = snap.get("nodes") or []
    if not isinstance(nodes, list) or not nodes:
        return ""
    lines: list[str] = []
    for i, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        ref = str(node.get("ref") or f"e{i + 1}")
        role = str(node.get("role") or "")
        if _is_password(role):
            name = REDACTED
        else:
            name = str(node.get("name") or "").replace("\r", " ").replace("\n", " ")[:120]
        line = f'[{ref}] {role} "{name}"' if name else f"[{ref}] {role}"
        actions = node.get("actions") or []
        if isinstance(actions, list) and actions:
            act = ",".join(str(a) for a in actions[:3])
            line += f" [actions: {act}]"
        bounds = _clean_bounds(node.get("bounds"))
        if bounds is not None:
            line += f" @ ({bounds[0]},{bounds[1]},{bounds[2]},{bounds[3]})"
        lines.append(line)
    text = "\n".join(lines)
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    # Prefer ending on a line boundary; never split a surrogate/escape oddly.
    nl = cut.rfind("\n")
    if nl > max_chars // 2:
        cut = cut[:nl]
    return cut[:max_chars]


# ---------------------------------------------------------------------------
# Parent side: spawn child, parse its single JSON line, normalise results.
# ---------------------------------------------------------------------------

def run_child(payload: dict, timeout: float = 3.0) -> dict:
    """Run the child process and return its parsed JSON result.

    Monkeypatchable in tests.  Never raises for child failures: timeouts,
    signal deaths, spawn errors and malformed output all become error
    dicts.
    """
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "voice_computer_use.execution.atspi_bridge"],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        return {"ok": False, "error_code": "ATSPI_TIMEOUT",
                "detail": f"child timed out after {timeout}s"}
    except OSError as e:
        return {"ok": False, "error_code": "ATSPI_UNAVAILABLE", "detail": str(e)[:500]}
    out = (proc.stdout or "").strip()
    lines = [ln for ln in out.splitlines() if ln.strip()]
    parsed: Any = None
    if lines:
        try:
            parsed = json.loads(lines[-1])
        except Exception:
            parsed = None
    if isinstance(parsed, dict):
        return parsed
    if proc.returncode and proc.returncode < 0:
        detail = f"child killed by signal {-proc.returncode}"
    elif proc.returncode:
        detail = (proc.stderr or "").strip().splitlines()[-1] if (proc.stderr or "").strip() else \
            f"child exited with code {proc.returncode}"
    else:
        detail = "child produced no valid JSON"
    return {"ok": False, "error_code": "ATSPI_UNAVAILABLE", "detail": detail[:500]}


def _error(raw: Any, default_code: str) -> dict:
    if not isinstance(raw, dict):
        return {"ok": False, "error_code": "ATSPI_UNAVAILABLE",
                "detail": "child returned no usable result"}
    code = str(raw.get("error_code") or default_code)
    detail = str(raw.get("detail") or raw.get("error") or "")[:500]
    out = {"ok": False, "error_code": code}
    if detail:
        out["detail"] = detail
    # Preserve useful extras (e.g. actions on NO_ACTION) without noise.
    for k in ("method", "actions"):
        if k in raw:
            out[k] = raw[k]
    return out


def _norm_node(node: Any, idx: int, default_window_index: int) -> dict | None:
    if not isinstance(node, dict):
        return None
    role = str(node.get("role") or "")
    name = _clean_name(role, str(node.get("name") or ""))
    actions = node.get("actions") or []
    if not isinstance(actions, list):
        actions = [actions]
    try:
        window_index = int(node.get("window_index", default_window_index))
    except Exception:
        window_index = default_window_index
    return {
        "ref": str(node.get("ref") or f"e{idx + 1}"),
        "role": role,
        "name": name,
        "actions": [str(a) for a in actions[:3]],
        "bounds": _clean_bounds(node.get("bounds")),
        "path": _clean_path(node.get("path")),
        "window_index": window_index,
    }


def snapshot(app_query: str, *, interactive_only: bool = True, max_nodes: int = 60,
             timeout: float = 3.0) -> dict:
    payload = {"op": "snapshot", "app_query": str(app_query),
               "interactive_only": bool(interactive_only),
               "max_nodes": int(max_nodes)}
    raw = run_child(payload, timeout=timeout)
    if not isinstance(raw, dict) or not raw.get("ok"):
        if isinstance(raw, dict) and raw.get("error_code") in (
                "ATSPI_UNAVAILABLE", "ATSPI_TIMEOUT", "APP_NOT_FOUND"):
            return _error(raw, "ATSPI_UNAVAILABLE")
        return _error(raw, "ATSPI_UNAVAILABLE")
    try:
        default_wi = int(raw.get("window_index", 0))
    except Exception:
        default_wi = 0
    nodes = []
    for i, n in enumerate(raw.get("nodes") or []):
        cleaned = _norm_node(n, len(nodes), default_wi)
        if cleaned is not None:
            nodes.append(cleaned)
    out = {
        "ok": True,
        "app": str(raw.get("app") or ""),
        "window_title": str(raw.get("window_title") or ""),
        "window_index": default_wi,
        "nodes": nodes,
    }
    text = raw.get("text")
    out["text"] = str(text) if isinstance(text, str) and text else \
        format_snapshot_for_prompt({**out, "ok": True})
    return out


def click_ref(app_query: str, window_title: str, window_index: int, path: list[int],
              role: str, name: str, *, timeout: float = 3.0) -> dict:
    payload = {"op": "click", "app_query": str(app_query),
               "window_title": str(window_title), "window_index": int(window_index),
               "path": _clean_path(path), "role": str(role), "name": str(name)}
    raw = run_child(payload, timeout=timeout)
    if isinstance(raw, dict) and raw.get("ok"):
        return {"ok": True, "method": str(raw.get("method") or "atspi_action")}
    return _error(raw, "NO_ACTION")


def type_ref(app_query: str, window_title: str, window_index: int, path: list[int],
             role: str, name: str, text: str, *, clear_first: bool = False,
             timeout: float = 3.0) -> dict:
    payload = {"op": "type", "app_query": str(app_query),
               "window_title": str(window_title), "window_index": int(window_index),
               "path": _clean_path(path), "role": str(role), "name": str(name),
               "text": str(text), "clear_first": bool(clear_first)}
    raw = run_child(payload, timeout=timeout)
    if isinstance(raw, dict) and raw.get("ok"):
        out = {"ok": True, "method": str(raw.get("method") or "atspi_insert_text")}
        if "chars" in raw:
            out["chars"] = raw["chars"]
        return out
    return _error(raw, "NO_ACTION")


# ---------------------------------------------------------------------------
# Child side: the ONLY code that touches gi/Atspi.  Imported lazily inside
# functions so the parent/tests never depend on GI.
# ---------------------------------------------------------------------------

def _atspi():
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi
    return Atspi


def _safe(obj, method, *args, default=None):
    try:
        return getattr(obj, method)(*args)
    except Exception:
        return default


def _child_collect(win, Atspi, *, interactive_only, max_nodes, max_depth=12,
                   visited_cap=8000):
    nodes: list[dict] = []
    visited = [0]

    def walk(obj, path, depth):
        if obj is None or visited[0] >= visited_cap or len(nodes) >= max_nodes or depth > max_depth:
            return
        visited[0] += 1
        role = _safe(obj, "get_role_name", default="") or ""
        raw_name = _safe(obj, "get_name", default="") or ""
        name = _clean_name(str(role), str(raw_name))
        role_l = str(role).strip().lower()
        is_inter = role_l in INTERACTIVE
        is_texty = role_l in TEXTY and bool(name)
        keep = is_inter if interactive_only else (is_inter or is_texty)
        if keep:
            actions = []
            try:
                for i in range(min(obj.get_n_actions(), 3)):
                    actions.append(str(obj.get_action_name(i) or ""))
            except Exception:
                pass
            bounds = None
            try:
                r = obj.get_extents(Atspi.CoordType.SCREEN)
                if r.width > 0 and r.height > 0:
                    bounds = [int(r.x), int(r.y), int(r.width), int(r.height)]
            except Exception:
                pass
            nodes.append({"ref": f"e{len(nodes) + 1}", "role": str(role),
                          "name": name, "actions": actions, "bounds": bounds,
                          "path": list(path)})
        try:
            n = obj.get_child_count()
        except Exception:
            n = 0
        for i in range(n or 0):
            if visited[0] >= visited_cap or len(nodes) >= max_nodes:
                break
            walk(_safe(obj, "get_child_at_index", i), path + (i,), depth + 1)

    walk(win, (), 0)
    return nodes


def _query_matches_app(q: str, app_name: str) -> bool:
    if not q:
        return False
    name_l = (app_name or "").lower()
    if not name_l:
        return False
    if q in name_l or name_l in q:
        return True
    import re as _re
    tokens = [t for t in _re.split(r"[.\s_\-/]+", q)
              if len(t) >= 3 and t not in ("com", "org", "io", "ai", "net", "md",
                                           "desktop", "app", "application")]
    return any(t in name_l for t in tokens)


def _child_find_apps(Atspi, app_query, window_title=""):
    """Return [(app_obj, app_name, [(win_obj, wi, title), ...]), ...] candidates."""
    desktop = Atspi.get_desktop(0)
    q = str(app_query or "").strip().lower()
    by_name, by_title = [], []
    for ai in range(desktop.get_child_count() or 0):
        app = _safe(desktop, "get_child_at_index", ai)
        if app is None:
            continue
        app_name = str(_safe(app, "get_name", default="") or "")
        wins = []
        for wi in range(_safe(app, "get_child_count", default=0) or 0):
            w = _safe(app, "get_child_at_index", wi)
            if w is not None:
                wins.append((w, wi, str(_safe(w, "get_name", default="") or "")))
        entry = (app, app_name, wins)
        if _query_matches_app(q, app_name):
            by_name.append(entry)
        elif q and any(q in t.lower() or t.lower() in q for _, _, t in wins if t):
            by_title.append(entry)
        elif window_title and any(str(window_title).lower() == t.lower() for _, _, t in wins):
            by_title.append(entry)
    return by_name or by_title


def _child_snapshot(payload: dict) -> dict:
    Atspi = _atspi()
    app_query = str(payload.get("app_query") or "")
    interactive_only = bool(payload.get("interactive_only", True))
    try:
        max_nodes = max(1, int(payload.get("max_nodes", 60)))
    except Exception:
        max_nodes = 60
    candidates = _child_find_apps(Atspi, app_query)
    if not candidates:
        return {"ok": False, "error_code": "APP_NOT_FOUND",
                "detail": f"no app matching {app_query!r}"}
    best = None  # (node_count, app_name, title, wi, nodes)
    for app, app_name, wins in candidates[:3]:
        for win, wi, title in wins[:5]:
            nodes = _child_collect(win, Atspi, interactive_only=interactive_only,
                                   max_nodes=max_nodes)
            if best is None or len(nodes) > len(best[4]):
                best = (len(nodes), app_name, title, wi, nodes)
        if best is not None and best[0] >= max_nodes:
            break
    if best is None:
        return {"ok": False, "error_code": "APP_NOT_FOUND",
                "detail": f"no window for {app_query!r}"}
    _, app_name, title, wi, nodes = best
    for n in nodes:
        n["window_index"] = wi
    snap = {"ok": True, "app": app_name, "window_title": title[:120],
            "window_index": wi, "nodes": nodes}
    snap["text"] = format_snapshot_for_prompt(snap)
    return snap


def _child_resolve(payload: dict):
    """Return (obj, error_dict).  Re-validates role/name by path."""
    Atspi = _atspi()
    candidates = _child_find_apps(Atspi, str(payload.get("app_query") or ""),
                                   str(payload.get("window_title") or ""))
    if not candidates:
        return None, {"ok": False, "error_code": "OBJECT_GONE",
                      "detail": "app not found"}
    app, app_name, wins = candidates[0]
    if not wins:
        return None, {"ok": False, "error_code": "OBJECT_GONE", "detail": "no window"}
    win_title = str(payload.get("window_title") or "")
    try:
        wi = int(payload.get("window_index", 0))
    except Exception:
        wi = 0
    chosen = None
    for w, idx, title in wins:
        if win_title and title.lower() == win_title.lower():
            chosen = (w, idx, title)
            break
    if chosen is None:
        for w, idx, title in wins:
            if idx == wi:
                chosen = (w, idx, title)
                break
    if chosen is None:
        chosen = wins[0]
    obj = chosen[0]
    for idx in _clean_path(payload.get("path")):
        obj = _safe(obj, "get_child_at_index", idx) if obj is not None else None
        if obj is None:
            return None, {"ok": False, "error_code": "OBJECT_GONE",
                          "detail": f"path index {idx} missing"}
    expected_role = str(payload.get("role") or "")
    actual_role = str(_safe(obj, "get_role_name", default="") or "")
    if expected_role and actual_role.strip().lower() != expected_role.strip().lower():
        return None, {"ok": False, "error_code": "STALE_REF",
                      "detail": f"role {actual_role!r} != {expected_role!r}"}
    expected_name = str(payload.get("name") or "")
    if expected_name and expected_name != REDACTED and not _is_password(actual_role):
        actual_name = str(_safe(obj, "get_name", default="") or "")
        if actual_name[:120] != expected_name[:120]:
            return None, {"ok": False, "error_code": "STALE_REF",
                          "detail": "name changed since snapshot"}
    return obj, None


def _child_click(payload: dict) -> dict:
    obj, err = _child_resolve(payload)
    if err:
        return err
    _safe(obj, "grab_focus")
    names = []
    try:
        names = [str(obj.get_action_name(i) or "") for i in range(obj.get_n_actions())]
    except Exception:
        pass
    for pref in CLICK_PREFS:
        for i, nm in enumerate(names):
            if pref in nm.lower():
                try:
                    obj.do_action(i)
                except Exception:
                    continue
                return {"ok": True, "method": f"atspi_action:{nm or pref}", "action": nm}
    try:
        parent = obj.get_parent()
        idx = obj.get_index_in_parent()
        if parent is not None and parent.select_child(idx):
            return {"ok": True, "method": "atspi_selection"}
    except Exception:
        pass
    return {"ok": False, "error_code": "NO_ACTION",
            "detail": "no clickable action", "actions": names[:3]}


def _child_type(payload: dict) -> dict:
    obj, err = _child_resolve(payload)
    if err:
        return err
    text = str(payload.get("text") or "")
    _safe(obj, "grab_focus")
    if payload.get("clear_first"):
        try:
            obj.set_text_contents(text)
            return {"ok": True, "method": "atspi_set_text_contents", "chars": len(text)}
        except Exception:
            pass
    try:
        cur = obj.get_text(0, -1) or ""
        obj.insert_text(len(cur), text, len(text))
        return {"ok": True, "method": "atspi_insert_text", "chars": len(text)}
    except Exception as e:
        return {"ok": False, "error_code": "NO_EDITABLE_TEXT", "detail": str(e)[:300]}


def _child_dispatch(payload: Any) -> dict:
    if not isinstance(payload, dict):
        return {"ok": False, "error_code": "ATSPI_UNAVAILABLE", "detail": "payload must be an object"}
    op = payload.get("op") or payload.get("operation")
    try:
        if op == "snapshot":
            return _child_snapshot(payload)
        if op == "click":
            return _child_click(payload)
        if op == "type":
            return _child_type(payload)
        return {"ok": False, "error_code": "ATSPI_UNAVAILABLE", "detail": f"unknown op {op!r}"}
    except Exception as e:
        # Never crash the child with a traceback on stdout.
        code = "ATSPI_UNAVAILABLE"
        return {"ok": False, "error_code": code, "detail": f"{type(e).__name__}: {e}"[:500]}


def _main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--help" in argv or "-h" in argv:
        print("atspi_bridge child: read one JSON payload {op: snapshot|click|type, ...} "
              "on stdin, print one JSON line on stdout.")
        return 0
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception as e:
        print(json.dumps({"ok": False, "error_code": "ATSPI_UNAVAILABLE",
                          "detail": f"bad stdin JSON: {e}"[:500]}))
        return 0
    print(json.dumps(_child_dispatch(payload)))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
