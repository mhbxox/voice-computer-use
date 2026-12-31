"""Tool catalogue + executor for the LLM-native brain.

Importing this module has no side effects: every heavy capability is
imported lazily inside its handler so tests can monkeypatch the real
modules (e.g. ``voice_computer_use.execution.bridges.launch_app``).
"""
from __future__ import annotations

import os
import time

APP_CATALOGUE: list[dict] = [
    {"name": "telegram", "label": "Telegram", "desktop_id": "org.telegram.desktop.desktop",
     "aliases": ["تلگرام", "telegram", "tg"]},
    {"name": "brave", "label": "Brave", "desktop_id": "com.brave.Browser.desktop",
     "aliases": ["بریو", "مرورگر", "brave", "browser"]},
    {"name": "obsidian", "label": "Obsidian", "desktop_id": "md.obsidian.Obsidian.desktop",
     "aliases": ["ابسیدین", "obsidian"]},
    {"name": "opencode", "label": "OpenCode", "desktop_id": "ai.opencode.desktop.desktop",
     "aliases": ["اوپن کد", "opencode"]},
    {"name": "vscode", "label": "VS Code", "desktop_id": "com.microsoft.VSCode.desktop",
     "aliases": ["وی اس کد", "vscode"]},
]

_LAST_ATSPI: dict = {}


def _norm(value) -> str:
    return str(value or "").strip().lower()


def resolve_app(app: str) -> dict | None:
    """Exact (case-insensitive, trimmed) match on name/label/desktop_id/alias."""
    if app is None:
        return None
    needle = _norm(app)
    if not needle:
        return None
    for entry in APP_CATALOGUE:
        candidates = [entry.get("name"), entry.get("label"), entry.get("desktop_id")]
        candidates.extend(entry.get("aliases") or [])
        for cand in candidates:
            if cand is not None and _norm(cand) == needle:
                return entry
    return None


def _unknown_app(app) -> dict:
    return {"ok": False, "error_code": "UNKNOWN_APP", "detail": f"unknown app: {app!r}",
            "available": [e["name"] for e in APP_CATALOGUE]}


def _panel_rpc(payload: dict, timeout: float = 1.2) -> dict:
    """Send one JSON line to the panel socket and read one JSON line back."""
    import json
    import socket

    sock_path = os.environ.get("VOICE_PANEL_SOCKET", "").strip() or os.path.join(
        os.path.expanduser("~"), ".local", "state", "voice-computer-use", "panel.sock")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(sock_path)
            sock.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            data = b""
            while b"\n" not in data:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
        text = data.decode("utf-8", errors="ignore").strip()
        if not text:
            return {"ok": False, "error_code": "PANEL_NOT_RUNNING"}
        first = text.splitlines()[0].strip()
        if first.startswith("{"):
            parsed = json.loads(first)
            return parsed if isinstance(parsed, dict) else {"ok": True, "result": parsed}
        return {"ok": True, "raw": first}
    except Exception:
        return {"ok": False, "error_code": "PANEL_NOT_RUNNING"}


# ---------------------------------------------------------------- handlers

def _h_launch_app(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import bridges
    entry = resolve_app(args.get("app"))
    if entry is None:
        return _unknown_app(args.get("app"))
    return bridges.launch_app(entry["desktop_id"])


def _h_close_app(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import bridges
    entry = resolve_app(args.get("app"))
    if entry is None:
        return _unknown_app(args.get("app"))
    return bridges.close_app(entry["desktop_id"])


def _h_list_windows(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import bridges
    return {"ok": True, "windows": bridges.list_windows(), "active": bridges.active_window()}


def _h_focus_window(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import bridges
    if args.get("app"):
        entry = resolve_app(args.get("app"))
        if entry is None:
            return _unknown_app(args.get("app"))
        return bridges.activate_app_window(entry["desktop_id"])
    if args.get("title_contains"):
        from voice_computer_use.execution.cosmic_windows import activate_window
        return activate_window([args.get("title_contains")])
    return {"ok": False, "error_code": "MISSING_ARGUMENT",
            "detail": "focus_window requires app or title_contains"}


def _desktop_id_for(args):
    """(desktop_id_or_None, error_or_None) for an optional app arg."""
    app = args.get("app")
    if not app:
        return None, None
    entry = resolve_app(app)
    if entry is None:
        return None, _unknown_app(app)
    return entry["desktop_id"], None


def _h_window_control(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import bridges
    action = str(args.get("action") or "").strip().lower()
    if action not in ("maximize", "minimize", "restore", "fullscreen"):
        return {"ok": False, "error_code": "INVALID_ACTION", "detail": f"invalid action: {action!r}"}
    desktop_id, err = _desktop_id_for(args)
    if err:
        return err
    return bridges.manage_app(desktop_id or None, action)


def _h_window_snap(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import bridges
    side = str(args.get("side") or "").strip().lower()
    if side not in ("left", "right"):
        return {"ok": False, "error_code": "INVALID_SIDE", "detail": f"invalid side: {side!r}"}
    desktop_id, err = _desktop_id_for(args)
    if err:
        return err
    return bridges.snap_app(desktop_id or None, side)


def _snap_one(app, side):
    from voice_computer_use.execution import bridges
    if not app:
        return None
    entry = resolve_app(app)
    if entry is None:
        return _unknown_app(app)
    result = bridges.snap_app(entry["desktop_id"], side)
    return result if isinstance(result, dict) else {"ok": False, "detail": str(result)}


def _h_window_split(args, cancel_event=None, progress=None):
    results = {}
    ok = True
    left = _snap_one(args.get("left_app"), "left")
    if left is not None:
        results["left"] = left
        ok = ok and bool(left.get("ok"))
    right = _snap_one(args.get("right_app"), "right")
    if right is not None:
        results["right"] = right
        ok = ok and bool(right.get("ok"))
    return {"ok": ok, **results}


def _h_open_url(args, cancel_event=None, progress=None):
    from urllib.parse import urlparse
    from voice_computer_use.execution import bridges
    url = str(args.get("url") or "").strip()
    if urlparse(url).scheme.lower() not in ("http", "https"):
        return {"ok": False, "error_code": "INVALID_URL", "detail": f"invalid url: {url!r}"}
    return bridges.open_url(url)


def _h_web_search(args, cancel_event=None, progress=None):
    from urllib.parse import quote_plus
    from voice_computer_use.execution import bridges
    url = "https://www.google.com/search?q=" + quote_plus(str(args.get("query") or ""))
    return bridges.open_url(url)


def _h_telegram_search(args, cancel_event=None, progress=None):
    import asyncio
    import threading
    from voice_computer_use.voice.orchestrator import telegram_search

    async def _run():
        return await telegram_search(args.get("chat_name"), args.get("word"))

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        result = asyncio.run(_run())
        return result if isinstance(result, dict) else {"ok": True, "result": result}
    box: dict = {}

    def _worker():
        try:
            box["result"] = asyncio.run(_run())
        except BaseException as exc:  # noqa: BLE001 - surfaced below
            box["error"] = exc

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    result = box.get("result")
    return result if isinstance(result, dict) else {"ok": True, "result": result}


def _h_obsidian_note(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import bridges
    vault = bridges.find_obsidian_vault()
    if not vault:
        return {"ok": False, "error_code": "OBSIDIAN_VAULT_NOT_FOUND"}
    return bridges.create_obsidian_note(vault, args.get("folder") or "", args.get("title"), args.get("content"))


def _h_write_file(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import bridges
    return bridges.write_file(args.get("path"), args.get("content"), bool(args.get("overwrite")))


def _h_opencode_prompt(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import bridges
    try:
        timeout_s = int(args.get("timeout_seconds") or args.get("timeout_s") or 120)
    except Exception:
        timeout_s = 120
    timeout_s = max(5, min(300, timeout_s))
    try:
        return bridges.send_opencode_prompt(args.get("prompt"), model=args.get("model"),
                                            effort=args.get("effort"),
                                            timeout_seconds=timeout_s,
                                            cancel_event=cancel_event)
    except TypeError:
        # tolerate older/test doubles with the pre-cancel signature
        return bridges.send_opencode_prompt(args.get("prompt"), model=args.get("model"),
                                            effort=args.get("effort"))


def _h_mouse_move(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import voice_input
    return voice_input.move(where=args.get("where"), x=args.get("x"), y=args.get("y"))


def _h_mouse_click(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import voice_input
    return voice_input.click(args.get("button") or "left", args.get("clicks") or 1,
                             args.get("x"), args.get("y"))


def _h_mouse_drag(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import voice_input
    return voice_input.drag(args.get("x1"), args.get("y1"), args.get("x2"), args.get("y2"),
                            args.get("button") or "left")


def _h_scroll(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import voice_input
    try:
        amount = 3 if args.get("amount") is None else int(args.get("amount"))
    except Exception:
        amount = 3
    amount = max(1, min(20, amount))
    direction = str(args.get("direction") or "down").strip().lower()
    dx = dy = 0.0
    if direction in ("up", "بالا"):
        dy = -float(amount)
    elif direction in ("left", "چپ"):
        dx = -float(amount)
    elif direction in ("right", "راست"):
        dx = float(amount)
    else:  # down / پایین / default
        direction = "down"
        dy = float(amount)
    result = voice_input.scroll(dx, dy)
    if isinstance(result, dict) and "direction" not in result:
        result = {**result, "direction": direction}
    return result


def _h_type_text(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import voice_input
    return voice_input.type_text(args.get("text"))


def _guarded_keys(combo):
    from voice_computer_use.security import agent_guard
    if agent_guard.is_dangerous_key(combo):
        return {"ok": False, "error_code": "ACTION_BLOCKED", "detail": "dangerous key blocked"}
    return None


def _h_press_key(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import voice_input
    blocked = _guarded_keys(args.get("key"))
    if blocked:
        return blocked
    return voice_input.press_keys(args.get("key"))


def _h_hotkey(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import voice_input
    blocked = _guarded_keys(args.get("keys"))
    if blocked:
        return blocked
    return voice_input.press_keys(args.get("keys"))


def _h_wait(args, cancel_event=None, progress=None):
    try:
        seconds = float(args.get("seconds") or 0)
    except Exception:
        seconds = 0.0
    seconds = max(0.0, min(5.0, seconds))
    deadline = time.monotonic() + seconds
    while True:
        if cancel_event is not None and cancel_event.is_set():
            return {"ok": False, "error_code": "CANCELLED"}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.1, remaining))
    return {"ok": True, "waited_s": round(seconds, 3)}


def _h_capture_screen(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import screen_capture
    cap = screen_capture.capture_screenshot()
    if not isinstance(cap, dict):
        return {"ok": False, "error_code": "SCREENSHOT_FAILED", "detail": str(cap)}
    out = {"ok": bool(cap.get("ok")), "path": cap.get("path"),
           "width": cap.get("width"), "height": cap.get("height")}
    if not cap.get("ok"):
        if cap.get("error_code"):
            out["error_code"] = cap.get("error_code")
        if cap.get("detail"):
            out["detail"] = cap.get("detail")
    return out


def _h_observe_screen(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import screen_capture
    cap = screen_capture.capture_screenshot()
    if not isinstance(cap, dict) or not cap.get("ok"):
        if isinstance(cap, dict):
            out = {"ok": False}
            if cap.get("error_code"):
                out["error_code"] = cap.get("error_code")
            if cap.get("detail"):
                out["detail"] = cap.get("detail")
            return out
        return {"ok": False, "error_code": "SCREENSHOT_FAILED", "detail": str(cap)}
    from voice_computer_use.voice import vision
    try:
        width = int(cap.get("width") or 0)
        height = int(cap.get("height") or 0)
    except Exception:
        width, height = 0, 0
    # Real cancellation + the brain's own session: Stop must interrupt this
    # vision call too, and it must not grow the visual agent's session.
    extra: dict = {}
    if cancel_event is not None:
        extra["cancel_event"] = cancel_event
    try:
        from voice_computer_use.voice import computer_agent as _ca
        extra["session_id"] = _ca.get_or_create_brain_session_id()
        extra["title"] = getattr(_ca, "BRAIN_SESSION_TITLE", _ca.SESSION_TITLE)
    except Exception:
        pass
    try:
        r = vision.analyze_screen(args.get("question"), cap.get("path"),
                                  mode="guide", image_size=(width, height), **extra)
    except TypeError:
        r = vision.analyze_screen(args.get("question"), cap.get("path"),
                                  mode="guide", image_size=(width, height))
    if not isinstance(r, dict):
        return {"ok": False, "error_code": "VISION_FAILED", "detail": str(r)}
    out = {"ok": bool(r.get("ok")), "reply": r.get("reply") or r.get("text") or ""}
    if r.get("error_code"):
        out["error_code"] = r.get("error_code")
    if r.get("detail"):
        out["detail"] = r.get("detail")
    return out


def _h_screen_agent(args, cancel_event=None, progress=None):
    from voice_computer_use.voice import computer_agent
    r = computer_agent.run_computer_agent(
        args.get("task"), progress=progress, cancel_event=cancel_event,
        max_steps=args.get("max_steps"))
    if not isinstance(r, dict):
        return {"ok": False, "error_code": "AGENT_FAILED", "detail": str(r),
                "reply": "", "asked": False, "done": False, "steps": 0}
    steps = r.get("steps")
    if steps is None:
        actions = r.get("actions")
        steps = len(actions) if isinstance(actions, list) else 0
    out = {"ok": bool(r.get("ok")), "reply": r.get("reply") or r.get("text") or "",
           "asked": bool(r.get("asked")), "done": bool(r.get("done")),
           "steps": steps}
    if r.get("error_code"):
        out["error_code"] = r.get("error_code")
    if r.get("detail"):
        out["detail"] = r.get("detail")
    return out


def _h_atspi_snapshot(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import atspi_bridge, bridges
    query = args.get("app")
    if not query:
        active = bridges.active_window() or {}
        query = active.get("app_id") or active.get("app") or active.get("title") or ""
    snap = atspi_bridge.snapshot(query)
    if not isinstance(snap, dict):
        return {"ok": False, "error_code": "ATSPI_UNAVAILABLE", "detail": str(snap)}
    _LAST_ATSPI.clear()
    _LAST_ATSPI.update({"snap": snap, "app_query": query,
                        "window_title": snap.get("window_title", ""),
                        "window_index": snap.get("window_index", 0)})
    if not snap.get("ok"):
        out = {"ok": False, "app": query, "window_title": snap.get("window_title", ""),
               "nodes": [], "text": snap.get("text", "")}
        if snap.get("error_code"):
            out["error_code"] = snap.get("error_code")
        if snap.get("detail"):
            out["detail"] = snap.get("detail")
        return out
    nodes = []
    for n in snap.get("nodes") or []:
        if isinstance(n, dict):
            nodes.append({"ref": n.get("ref"), "role": n.get("role"), "name": n.get("name"),
                          "actions": n.get("actions"), "bounds": n.get("bounds")})
    return {"ok": True, "app": snap.get("app", query),
            "window_title": snap.get("window_title", ""), "nodes": nodes,
            "text": snap.get("text", "")}


def _lookup_ref(ref):
    snap = _LAST_ATSPI.get("snap") or {}
    for node in snap.get("nodes") or []:
        if isinstance(node, dict) and str(node.get("ref")) == str(ref):
            return node, snap
    return None, snap


def _node_kwargs(node, snap):
    return {
        "app_query": _LAST_ATSPI.get("app_query", ""),
        "window_title": _LAST_ATSPI.get("window_title", snap.get("window_title", "")),
        "window_index": node.get("window_index", snap.get("window_index", 0)),
        "path": node.get("path") or [],
        "role": node.get("role") or "",
        "name": node.get("name") or "",
    }


def _h_click_ref(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import atspi_bridge
    node, snap = _lookup_ref(args.get("ref"))
    if node is None:
        return {"ok": False, "error_code": "STALE_REF",
                "detail": f"unknown or stale ref: {args.get('ref')!r}"}
    return atspi_bridge.click_ref(**_node_kwargs(node, snap))


def _h_type_ref(args, cancel_event=None, progress=None):
    from voice_computer_use.execution import atspi_bridge
    node, snap = _lookup_ref(args.get("ref"))
    if node is None:
        return {"ok": False, "error_code": "STALE_REF",
                "detail": f"unknown or stale ref: {args.get('ref')!r}"}
    return atspi_bridge.type_ref(**_node_kwargs(node, snap), text=args.get("text"),
                                 clear_first=bool(args.get("clear_first")))


def _h_annotate(args, cancel_event=None, progress=None):
    return _panel_rpc({"cmd": "annotate", "marks": args.get("marks"),
                       "duration_s": args.get("duration_s") or 8})


def _h_clear_annotations(args, cancel_event=None, progress=None):
    return _panel_rpc({"cmd": "clear_annotations"})


def _h_memory_read(args, cancel_event=None, progress=None):
    from voice_computer_use.voice import memory_store
    key = args.get("key")
    if key:
        return {"ok": True, "key": key, "value": memory_store.get(key)}
    return {"ok": True, "entries": memory_store.read_all()}


def _h_memory_write(args, cancel_event=None, progress=None):
    from voice_computer_use.voice import memory_store
    return memory_store.remember(args.get("key"), args.get("value"), source="brain")


def _h_memory_forget(args, cancel_event=None, progress=None):
    from voice_computer_use.voice import memory_store
    key = args.get("key")
    if key in ("*", "__all__"):
        return memory_store.clear()
    return memory_store.forget(key)


def _task_dict(task, fmt=None):
    if task is None:
        return None
    if isinstance(task, dict):
        out = dict(task)
    elif isinstance(task, str):
        out = {"text": task}
    elif hasattr(task, "to_dict") and callable(task.to_dict):
        try:
            out = dict(task.to_dict())
        except Exception:
            out = {"text": str(task)}
    elif hasattr(task, "__dict__"):
        out = {k: v for k, v in vars(task).items() if not k.startswith("_")}
        if not out:
            out = {"text": str(task)}
    else:
        out = {"text": str(task)}
    if fmt is not None:
        try:
            text = fmt(task)
            if isinstance(text, str) and text:
                out.setdefault("text", text)
        except Exception:
            pass
    return out


def _h_task_status(args, cancel_event=None, progress=None):
    from voice_computer_use.voice import task_manager
    manager = task_manager.manager
    fmt = getattr(manager, "format_for_prompt", None)
    active = manager.active() if hasattr(manager, "active") else None
    last = manager.last() if hasattr(manager, "last") else None
    formatted = None
    if fmt is not None:
        for candidate in (active, last):
            if candidate is not None:
                try:
                    formatted = fmt(candidate)
                    break
                except Exception:
                    formatted = None
    out = {"ok": True, "active": _task_dict(active, fmt), "last": _task_dict(last, fmt)}
    if formatted:
        out["text"] = formatted
    return out


# ---------------------------------------------------------------- catalogue

def _spec(description, required, properties):
    return {"description": description,
            "parameters": {"required": list(required), "properties": dict(properties)}}


TOOLS: dict[str, dict] = {
    "launch_app": _spec("Launch (or activate) an app by canonical name", ["app"],
                        {"app": "string: canonical app name (see app catalogue)"}),
    "close_app": _spec("Close an app's window(s)", ["app"],
                       {"app": "string: canonical app name"}),
    "list_windows": _spec("List open windows and the active window", [], {}),
    "focus_window": _spec("Focus a window by app or title substring", [],
                          {"app": "string: canonical app name",
                           "title_contains": "string: substring of window title"}),
    "window_control": _spec("Maximize/minimize/restore/fullscreen a window", ["action"],
                            {"action": "string: maximize|minimize|restore|fullscreen",
                             "app": "string: optional canonical app name (default active)"}),
    "window_snap": _spec("Snap a window to left or right half", ["side"],
                         {"side": "string: left|right",
                          "app": "string: optional canonical app name (default active)"}),
    "window_split": _spec("Snap two apps to left and right halves", [],
                          {"left_app": "string: optional canonical app name",
                           "right_app": "string: optional canonical app name"}),
    "open_url": _spec("Open a URL in the default browser", ["url"],
                      {"url": "string: http(s) URL"}),
    "web_search": _spec("Search the web (Google) for a query", ["query"],
                        {"query": "string: search query"}),
    "telegram_search": _spec("Search messages/word within a Telegram chat", ["chat_name", "word"],
                             {"chat_name": "string: Telegram chat name",
                              "word": "string: word/phrase to search"}),
    "obsidian_note": _spec("Create a note in the Obsidian vault", ["title", "content"],
                           {"title": "string: note title", "content": "string: markdown body",
                            "folder": "string: optional vault subfolder"}),
    "write_file": _spec("Write text to a file", ["path", "content"],
                        {"path": "string: destination path", "content": "string: file content",
                         "overwrite": "boolean: overwrite if exists (default false)"}),
    "opencode_prompt": _spec("Send a prompt to OpenCode CLI", ["prompt"],
                             {"prompt": "string: prompt text",
                              "model": "string: optional model id", "effort": "string: optional effort"}),
    "mouse_move": _spec("Move the mouse to a named position or coordinates", [],
                        {"x": "number: optional x", "y": "number: optional y",
                         "where": "string: named position e.g. center/top-left"}),
    "mouse_click": _spec("Click the mouse, optionally at coordinates", [],
                         {"x": "number: optional x", "y": "number: optional y",
                          "button": "string: left|right|middle", "clicks": "integer: click count"}),
    "mouse_drag": _spec("Drag the mouse from (x1,y1) to (x2,y2)", ["x1", "y1", "x2", "y2"],
                        {"x1": "number", "y1": "number", "x2": "number", "y2": "number",
                         "button": "string: left|right|middle"}),
    "scroll": _spec("Scroll at the mouse position", [],
                    {"direction": "string: up|down|left|right",
                     "amount": "integer: scroll amount (default 3, clamped 1..20)"}),
    "type_text": _spec("Type text at the cursor", ["text"], {"text": "string: text to type"}),
    "press_key": _spec("Press a single key", ["key"], {"key": "string: key name"}),
    "hotkey": _spec("Press a key combination e.g. ctrl+c", ["keys"],
                    {"keys": "string: '+'-joined combo"}),
    "wait": _spec("Wait a few seconds (max 5)", ["seconds"], {"seconds": "number: 0..5"}),
    "capture_screen": _spec("Capture a screenshot", [], {}),
    "observe_screen": _spec("Capture the screen and ask vision about it", ["question"],
                            {"question": "string: question about the screen"}),
    "screen_agent": _spec("Run the vision computer-use agent on a task", ["task"],
                          {"task": "string: task description",
                           "max_steps": "integer: optional step limit"}),
    "atspi_snapshot": _spec("Snapshot accessible UI elements of an app (refs for click_ref/type_ref)", [],
                            {"app": "string: optional app name/query (default active window)"}),
    "click_ref": _spec("Click an element from the last atspi_snapshot by ref", ["ref"],
                       {"ref": "string: element ref e.g. e3"}),
    "type_ref": _spec("Type into an element from the last atspi_snapshot by ref", ["ref", "text"],
                      {"ref": "string: element ref", "text": "string: text to type",
                       "clear_first": "boolean: clear existing text first"}),
    "annotate": _spec("Show numbered annotation marks on screen", ["marks"],
                      {"marks": "list: annotation marks", "duration_s": "number: seconds to show (default 8)"}),
    "clear_annotations": _spec("Clear on-screen annotations", [], {}),
    "memory_read": _spec("Read long-term memory (one key or all entries)", [],
                         {"key": "string: optional memory key"}),
    "memory_write": _spec("Store a long-term memory entry", ["key", "value"],
                          {"key": "string: memory key", "value": "string: memory value"}),
    "memory_forget": _spec("Forget a memory key ('*' or '__all__' clears all)", ["key"],
                           {"key": "string: memory key"}),
    "task_status": _spec("Report active/last background task status", [], {}),
}

_HANDLERS = {
    "launch_app": _h_launch_app,
    "close_app": _h_close_app,
    "list_windows": _h_list_windows,
    "focus_window": _h_focus_window,
    "window_control": _h_window_control,
    "window_snap": _h_window_snap,
    "window_split": _h_window_split,
    "open_url": _h_open_url,
    "web_search": _h_web_search,
    "telegram_search": _h_telegram_search,
    "obsidian_note": _h_obsidian_note,
    "write_file": _h_write_file,
    "opencode_prompt": _h_opencode_prompt,
    "mouse_move": _h_mouse_move,
    "mouse_click": _h_mouse_click,
    "mouse_drag": _h_mouse_drag,
    "scroll": _h_scroll,
    "type_text": _h_type_text,
    "press_key": _h_press_key,
    "hotkey": _h_hotkey,
    "wait": _h_wait,
    "capture_screen": _h_capture_screen,
    "observe_screen": _h_observe_screen,
    "screen_agent": _h_screen_agent,
    "atspi_snapshot": _h_atspi_snapshot,
    "click_ref": _h_click_ref,
    "type_ref": _h_type_ref,
    "annotate": _h_annotate,
    "clear_annotations": _h_clear_annotations,
    "memory_read": _h_memory_read,
    "memory_write": _h_memory_write,
    "memory_forget": _h_memory_forget,
    "task_status": _h_task_status,
}


def catalogue_for_prompt() -> list[dict]:
    return [
        {"name": name, "description": spec["description"],
         "required": list(spec["parameters"]["required"])}
        for name, spec in TOOLS.items()
    ]


def _truncate(value, limit: int = 2000):
    if isinstance(value, str):
        return value[:limit]
    if isinstance(value, dict):
        return {str(k): _truncate(v, limit) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_truncate(v, limit) for v in value]
    if isinstance(value, (set, frozenset)):
        return [_truncate(v, limit) for v in value]
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="ignore")[:limit]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    # Path and anything else JSON-unfriendly.
    return _truncate(str(value), limit)


def _cancelled(cancel_event) -> bool:
    return cancel_event is not None and hasattr(cancel_event, "is_set") and cancel_event.is_set()


def _audit_tool(name: str, args: dict | None, ok: bool, error_code: str | None = None) -> None:
    """Audit every brain tool call (tool name + outcome only — never argument
    values, which may contain text the user did not intend to log)."""
    try:
        from voice_computer_use.security import policy
        detail = {"tool": name, "ok": bool(ok),
                  "args": sorted((args or {}).keys())}
        if error_code:
            detail["error_code"] = error_code
        policy.audit("tool", "allowed" if ok else "denied", detail)
    except Exception:
        pass


def execute_tool(name: str, args: dict | None = None, *, cancel_event=None, progress=None) -> dict:
    """Run a tool by name. NEVER raises; always returns an observation dict."""
    tool_name = name if isinstance(name, str) else str(name)
    try:
        if tool_name not in TOOLS:
            _audit_tool(tool_name, args if isinstance(args, dict) else {}, False, "UNKNOWN_TOOL")
            return {"ok": False, "tool": tool_name, "error_code": "UNKNOWN_TOOL",
                    "detail": f"unknown tool: {tool_name!r}"}
        call_args = args if isinstance(args, dict) else {}
        required = TOOLS[tool_name]["parameters"]["required"]
        missing = [key for key in required if key not in call_args or call_args.get(key) is None]
        if missing:
            _audit_tool(tool_name, call_args, False, "MISSING_ARGUMENT")
            return {"ok": False, "tool": tool_name, "error_code": "MISSING_ARGUMENT",
                    "detail": f"missing required argument(s): {', '.join(missing)}",
                    "missing": missing}
        try:
            from voice_computer_use.security import policy
            if policy.kill_active():
                _audit_tool(tool_name, call_args, False, "KILL_SWITCH_ACTIVE")
                return {"ok": False, "tool": tool_name, "error_code": "KILL_SWITCH_ACTIVE"}
        except Exception:
            pass
        if _cancelled(cancel_event):
            _audit_tool(tool_name, call_args, False, "CANCELLED")
            return {"ok": False, "tool": tool_name, "error_code": "CANCELLED"}
        handler = _HANDLERS[tool_name]
        result = handler(call_args, cancel_event=cancel_event, progress=progress)
        if not isinstance(result, dict):
            result = {"ok": True, "result": result}
        out = dict(result)
        out["ok"] = bool(out.get("ok", True))
        out["tool"] = tool_name
        _audit_tool(tool_name, call_args, out["ok"], out.get("error_code"))
        return _truncate(out)
    except Exception as exc:  # noqa: BLE001 - executor must never raise
        _audit_tool(tool_name, args if isinstance(args, dict) else {}, False, "TOOL_FAILED")
        return {"ok": False, "tool": tool_name, "error_code": "TOOL_FAILED",
                "detail": f"{type(exc).__name__}: {exc}"[:2000]}
