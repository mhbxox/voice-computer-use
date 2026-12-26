"""AT-SPI observation: snapshot extraction (worker thread) + pruning + ref registry."""
from __future__ import annotations

import hashlib
import itertools
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from typing import Any

INTERACTIVE = {
    "push button", "toggle button", "check box", "radio button", "link",
    "entry", "password text", "combo box", "combo-button", "menu item",
    "page tab", "list item", "tree item", "slider", "spin button",
    "table cell", "menu", "text view",
}
TEXTY = {"heading", "alert", "dialog", "status bar", "label", "text", "document", "document-web"}

_counter = itertools.count(1)
_snapshots: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="atspi")


def _node_dict(obj, path: tuple[int, ...], depth: int, budget: list[int]) -> dict[str, Any] | None:
    if budget[0] <= 0 or depth > 14:
        return None
    budget[0] -= 1
    try:
        role = obj.get_role_name() or ""
    except Exception:
        role = ""
    try:
        name = obj.get_name() or ""
    except Exception:
        name = ""
    if role == "password text":
        name = "[REDACTED]"
    states = []
    try:
        import gi as _gi2
        _gi2.require_version("Atspi", "2.0")
        from gi.repository import Atspi as _A2
        ss = obj.get_state_set()
        for st_name in ("FOCUSED", "VISIBLE", "SHOWING", "SELECTED", "EXPANDED",
                        "SENSITIVE", "ENABLED", "ACTIVE", "DEFUNCT"):
            st = getattr(_A2.StateType, st_name, None)
            if st is not None and ss.contains(st):
                states.append(st_name.lower())
    except Exception:
        pass
    actions = []
    try:
        for i in range(obj.get_n_actions()):
            actions.append(obj.get_action_name(i) or "")
    except Exception:
        pass
    bounds = None
    try:
        import gi as _gi
        _gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi as _A
        r = obj.get_extents(_A.CoordType.SCREEN)
        if r.width > 0 and r.height > 0:
            bounds = [int(r.x), int(r.y), int(r.width), int(r.height)]
    except Exception:
        pass
    children = []
    try:
        n = obj.get_child_count()
    except Exception:
        n = 0
    for i in range(n):
        try:
            child = obj.get_child_at_index(i)
        except Exception:
            continue
        if child is not None:
            c = _node_dict(child, path + (i,), depth + 1, budget)
            if c:
                children.append(c)
    return {"role": role, "name": name[:160], "states": states, "actions": actions,
            "bounds": bounds, "path": path, "depth": depth, "children": children}


def _extract(app_substr: str) -> dict | None:
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    desktop = Atspi.get_desktop(0)
    best: dict | None = None
    best_score = -1
    for ai in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(ai)
        if app_substr.lower() not in (app.get_name() or "").lower():
            continue
        wins = []
        total = 0
        for wi in range(app.get_child_count()):
            w = app.get_child_at_index(wi)
            budget = [6000]
            tree = _node_dict(w, (), 0, budget)
            used = 6000 - budget[0]
            total += used
            wins.append({"title": (w.get_name() or "")[:120], "role": (w.get_role_name() or ""),
                         "nodes": used, "tree": tree})
        score = total + len(wins) * 10
        if score > best_score:
            best_score = score
            best = {"app": app.get_name() or "", "windows": wins}
    return best


def list_apps_raw() -> list[dict]:
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    desktop = Atspi.get_desktop(0)
    out = []
    for ai in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(ai)
        wins = []
        for wi in range(app.get_child_count()):
            w = app.get_child_at_index(wi)
            try:
                wins.append({"window_id": f"{ai}:{wi}", "title": w.get_name() or "",
                             "role": w.get_role_name() or ""})
            except Exception:
                pass
        out.append({"app": app.get_name() or "", "windows": wins})
    return out


def list_apps(timeout: float = 5.0) -> list[dict]:
    fut = _executor.submit(list_apps_raw)
    return fut.result(timeout=timeout)


def prune(tree: dict | None, interactive_only: bool = False, max_nodes: int = 200,
          max_depth: int = 10) -> tuple[list[dict], list[str]]:
    """Pure function over extracted node dicts. Returns kept nodes (with refs) + render lines."""
    kept: list[dict] = []
    lines: list[str] = []

    def walk(node: dict, parent_role: str = "") -> None:
        if len(kept) >= max_nodes or node["depth"] > max_depth:
            return
        role, name = node["role"], node["name"]
        role_l = role.lower()
        is_inter = role_l in INTERACTIVE
        is_texty = role_l in TEXTY and name
        keep = (is_inter and name != "[REDACTED]") if interactive_only else (is_inter or is_texty)
        if role_l == "password text":
            keep = True  # shown redacted, never editable target
        if keep:
            if role_l == "password text":
                name = "[REDACTED]"
            ref = f"e{len(kept) + 1}"
            fp = hashlib.sha256(f"{role}|{name}|{parent_role}|{node['path'][-1] if node['path'] else 0}".encode()).hexdigest()[:12]
            entry = {"ref": ref, "role": role, "name": name, "actions": node["actions"],
                     "states": node["states"], "path": node["path"], "fingerprint": fp,
                     "bounds": node.get("bounds"), "depth": node["depth"]}
            kept.append(entry)
            act = f" [actions: {','.join(node['actions'][:3])}]" if node["actions"] else ""
            lines.append(f"{'  ' * min(node['depth'], 6)}[{ref}] {role} {name!r}{act}")
        for ch in node.get("children", []):
            walk(ch, role)

    if tree:
        walk(tree)
    return kept, lines


def snapshot(app_substr: str, interactive_only: bool = False, max_nodes: int = 200,
             max_depth: int = 10, timeout: float = 8.0) -> dict:
    fut = _executor.submit(_extract, app_substr)
    try:
        raw = fut.result(timeout=timeout)
    except TimeoutError:
        return {"ok": False, "error_code": "ATSPI_TIMEOUT", "app": app_substr}
    if raw is None:
        return {"ok": False, "error_code": "APP_NOT_FOUND", "app": app_substr}
    win_idx = 0
    win = {"title": "", "tree": None}
    if raw["windows"]:
        win_idx = max(range(len(raw["windows"])), key=lambda i: raw["windows"][i].get("nodes", 0))
        win = raw["windows"][win_idx]
    kept, lines = prune(win.get("tree"), interactive_only, max_nodes, max_depth)
    sid = f"s{next(_counter):04d}"
    _snapshots[sid] = {"kept": kept, "app": raw["app"], "title": win.get("title", ""), "window_index": win_idx}
    while len(_snapshots) > 5:
        _snapshots.popitem(last=False)
    return {
        "ok": True, "snapshot_id": sid, "app": raw["app"], "window_title": win.get("title", ""),
        "node_count": len(kept), "truncated": len(kept) >= max_nodes,
        "tree_text": "\n".join(lines),
        "valid_refs": [k["ref"] for k in kept],
        "kept": kept,
    }


def run_atspi(fn, timeout: float = 8.0):
    """Run an AT-SPI callable in the dedicated worker thread."""
    return _executor.submit(fn).result(timeout=timeout)


def get_handle(sid: str, ref: str) -> dict | None:
    snap = _snapshots.get(sid)
    if not snap:
        return None
    for k in snap["kept"]:
        if k["ref"] == ref:
            return {"app": snap["app"], "window_index": snap["window_index"],
                    "path": k["path"], "fingerprint": k["fingerprint"], "bounds": k.get("bounds"),
                    "role": k["role"], "name": k["name"], "actions": k["actions"]}
    return None


def _resolve_obj(app_name: str, window_index: int, path: tuple[int, ...]):
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    desktop = Atspi.get_desktop(0)
    for ai in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(ai)
        if (app.get_name() or "") != app_name:
            continue
        obj = app.get_child_at_index(window_index)
        for idx in path:
            obj = obj.get_child_at_index(idx)
        return obj
    return None


def resolve(sid: str, query: str, role_hint: str | None = None) -> dict:
    snap = _snapshots.get(sid)
    if not snap:
        return {"ok": False, "error_code": "STALE_SNAPSHOT"}
    q = query.lower()
    best, best_score = None, -1.0
    for k in snap["kept"]:
        if role_hint and role_hint.lower() not in k["role"].lower():
            continue
        nm = k["name"].lower()
        if nm == q:
            score = 1.0
        elif q in nm or nm in q:
            score = 0.8
        else:
            continue
        if score > best_score:
            best, best_score = k, score
    if best is None:
        return {"ok": False, "error_code": "NOT_FOUND", "snapshot_id": sid}
    return {"ok": True, "matched": True, "ref": best["ref"], "role": best["role"],
            "name": best["name"], "confidence": best_score,
            "candidates": [k["ref"] for k in snap["kept"] if q in k["name"].lower()][:8]}


def press_chat_in_telegram(chat_substr: str, timeout: float = 8.0) -> dict:
    """Find a Telegram chat row by name in the AT-SPI tree and invoke its Press action."""
    def work():
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi
        desktop = Atspi.get_desktop(0)
        cands = []
        for ai in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(ai)
            if "telegram" not in (app.get_name() or "").lower():
                continue
            stack = [app.get_child_at_index(i) for i in range(app.get_child_count())]
            while stack:
                o = stack.pop()
                try:
                    role = (o.get_role_name() or "").lower()
                    nm = o.get_name() or ""
                    if role == "list item" and chat_substr.lower() in nm.lower():
                        n = o.get_n_actions()
                        actions = []
                        for i in range(n):
                            try:
                                actions.append(o.get_action_name(i) or "")
                            except Exception:
                                pass
                        cands.append((len(nm), nm, o, actions))
                    for i in range(o.get_child_count()):
                        stack.append(o.get_child_at_index(i))
                except Exception:
                    pass
        if not cands:
            return {"ok": False, "error_code": "CHAT_NOT_FOUND", "query": chat_substr}

        def rank(nm: str) -> tuple[int, int]:
            parts = nm.split(", ")
            if len(parts) > 1 and parts[0].strip() in ("Group", "Private", "Channel", "Bot"):
                base = parts[1].strip()
            else:
                base = parts[0].strip()
            q = chat_substr.strip().lower()
            b = base.lower()
            if b == q:
                return (0, len(nm))
            if b.startswith(q):
                return (1, len(nm))
            return (2, len(nm))

        # chat rows are short; message rows contain long text
        cands.sort(key=lambda c: rank(c[1]))
        for _len, nm, obj, actions in cands:
            for i, act in enumerate(actions):
                al = act.lower()
                if "press" in al or "click" in al or "activate" in al:
                    try:
                        obj.do_action(i)
                        return {"ok": True, "name": nm[:90], "action": act}
                    except Exception as e:
                        return {"ok": False, "error_code": "ACTION_FAILED", "detail": str(e)[:150]}
        return {"ok": False, "error_code": "NO_PRESS_ACTION", "candidates": [c[1][:60] for c in cands[:5]]}

    return run_atspi(work, timeout=timeout)
