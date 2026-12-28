"""Voice Computer-Use MCP server (Phase 1): observation + direct bridges.

stdout is reserved for MCP JSON-RPC; all logging goes to stderr/files.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

from mcp.server.fastmcp import FastMCP

from voice_computer_use.observation import atspi_worker
from voice_computer_use.security import policy as pol

mcp = FastMCP("voice-computer-use")


def _gate(tool: str, detail: dict) -> dict | None:
    if pol.kill_active():
        pol.audit(tool, "denied_kill_switch", detail)
        return {"ok": False, "error_code": "KILL_SWITCH_ACTIVE"}
    return None


@mcp.tool()
def desktop_status() -> dict:
    """Server/policy/backend status."""
    p = pol.load_policy()
    return {"ok": True, "kill_switch_active": pol.kill_active(),
            "allowed_apps": p.get("allow", []), "hard_deny": p.get("hard_deny", [])}


@mcp.tool()
def desktop_list_windows() -> dict:
    """List AT-SPI apps/windows with policy flags."""
    g = _gate("desktop_list_windows", {})
    if g: return g
    p = pol.load_policy()
    try:
        apps = atspi_worker.list_apps()
    except Exception as e:
        return {"ok": False, "error_code": "ATSPI_ERROR", "detail": str(e)[:200]}
    pol.audit("desktop_list_windows", "allowed", {"apps": len(apps)})
    for a in apps:
        a["allowed_by_policy"] = pol.app_allowed(a["app"], p)
    return {"ok": True, "apps": apps}


@mcp.tool()
def ui_snapshot(app: str, interactive_only: bool = False, max_nodes: int = 200) -> dict:
    """Pruned AT-SPI snapshot with refs for an app (substring match)."""
    p = pol.load_policy()
    if not pol.app_allowed(app, p):
        pol.audit("ui_snapshot", "denied_policy", {"app": app})
        return {"ok": False, "error_code": "POLICY_DENIED", "app": app}
    g = _gate("ui_snapshot", {"app": app})
    if g: return g
    snap = atspi_worker.snapshot(app, interactive_only=interactive_only, max_nodes=max_nodes)
    pol.audit("ui_snapshot", "allowed" if snap.get("ok") else "error", {"app": app, "nodes": snap.get("node_count")})
    snap.pop("kept", None)
    return snap


@mcp.tool()
def ui_resolve_deterministic(snapshot_id: str, query: str, role_hint: str | None = None) -> dict:
    """Layer-0 deterministic name/role resolver over a snapshot (no model)."""
    return atspi_worker.resolve(snapshot_id, query, role_hint)


def _slug(title: str) -> str:
    t = re.sub(r"[^\w\- ]", "", title).strip()
    return re.sub(r"\s+", " ", t) or "untitled"


@mcp.tool()
def obsidian_create_note(vault_path: str, folder: str, title: str, content_md: str,
                         open_in_app: bool = True) -> dict:
    """Create a markdown note directly in an Obsidian vault and open it via obsidian:// URI."""
    p = pol.load_policy()
    g = _gate("obsidian_create_note", {"title": title})
    if g: return g
    vault = Path(vault_path).expanduser()
    dest_dir = (vault / folder).resolve()
    if not pol.write_path_allowed(dest_dir, p) and vault.name not in pol.load_policy().get("allowed_write_roots", []):
        # vault may live outside Documents/opencode; require explicit write root OR vault under home Documents
        home_docs = Path.home() / "Documents"
        if home_docs not in dest_dir.parents and dest_dir != home_docs:
            pol.audit("obsidian_create_note", "denied_policy", {"path": str(dest_dir)})
            return {"ok": False, "error_code": "POLICY_DENIED", "path": str(dest_dir)}
    dest_dir.mkdir(parents=True, exist_ok=True)
    fname = _slug(title) + ".md"
    dest = dest_dir / fname
    if dest.exists():
        return {"ok": False, "error_code": "ALREADY_EXISTS", "path": str(dest)}
    dest.write_text(f"# {title}\n\n{content_md}\n", encoding="utf-8")
    opened = False
    if open_in_app:
        rel = str(dest.relative_to(vault)).removesuffix(".md")
        uri = f"obsidian://open?vault={quote(vault.name)}&file={quote(rel)}"
        try:
            subprocess.Popen(["xdg-open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            opened = True
        except OSError:
            pass
    pol.audit("obsidian_create_note", "allowed", {"path": str(dest)})
    return {"ok": True, "file_path": str(dest), "opened": opened}


@mcp.tool()
def fs_write_file(path: str, content: str, overwrite: bool = False) -> dict:
    """Write a text file under allowed roots (~/Documents/opencode by default)."""
    p = pol.load_policy()
    g = _gate("fs_write_file", {"path": path})
    if g: return g
    dest = Path(path).expanduser()
    if not pol.write_path_allowed(dest, p):
        pol.audit("fs_write_file", "denied_policy", {"path": str(dest)})
        return {"ok": False, "error_code": "POLICY_DENIED", "path": str(dest)}
    if dest.exists() and not overwrite:
        return {"ok": False, "error_code": "ALREADY_EXISTS", "path": str(dest)}
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content, encoding="utf-8")
    pol.audit("fs_write_file", "allowed", {"path": str(dest), "bytes": len(content.encode())})
    return {"ok": True, "file_path": str(dest), "bytes_written": len(content.encode())}


@mcp.tool()
def opencode_send_prompt(prompt: str, model: str | None = None, effort: str | None = None,
                         workdir: str | None = None, timeout_seconds: int = 600) -> dict:
    """Send a prompt via OpenCode CLI (no GUI clicking). model='provider/model', effort='high' etc."""
    g = _gate("opencode_send_prompt", {"model": model})
    if g: return g
    if model and model not in ("opencode-go/deepseek-v4.1-flash", "opencode-go/muse-ember-1.1"):
        return {"ok": False, "error_code": "MODEL_NOT_ALLOWED", "model": model}
    cmd = ["opencode", "run"]
    if model:
        m = f"{model}#{effort}" if effort else model
        cmd += ["--model", m]
    cmd.append(prompt)
    try:
        r = subprocess.run(cmd, cwd=workdir or None, capture_output=True, text=True,
                           timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error_code": "TIMEOUT"}
    out = (r.stdout or "").strip()
    pol.audit("opencode_send_prompt", "allowed" if r.returncode == 0 else "error",
              {"model": model, "effort": effort, "rc": r.returncode})
    return {"ok": r.returncode == 0, "returncode": r.returncode,
            "response_preview": out[:2000], "stderr_tail": (r.stderr or "")[-500:]}


@mcp.tool()
def app_launch_or_focus(desktop_id: str) -> dict:
    """Focus an existing window of the app if open, otherwise launch it."""
    g = _gate("app_launch_or_focus", {"desktop_id": desktop_id})
    if g: return g
    from voice_computer_use.execution import bridges
    r = bridges.launch_app(desktop_id)
    pol.audit("app_launch_or_focus", "allowed" if r.get("ok") else "error",
              {"desktop_id": desktop_id, "activated": r.get("activated", False)})
    return r


@mcp.tool()
def app_close(desktop_id: str) -> dict:
    """Close existing window(s) of an app by .desktop id via COSMIC compositor."""
    g = _gate("app_close", {"desktop_id": desktop_id})
    if g: return g
    from voice_computer_use.execution import bridges
    r = bridges.close_app(desktop_id)
    pol.audit("app_close", "allowed" if r.get("ok") else "error",
              {"desktop_id": desktop_id, "closed": r.get("closed", 0)})
    return r


@mcp.tool()
def window_manage(desktop_id: str, action: str) -> dict:
    """Manage a window: action=maximize|minimize|restore|fullscreen|unmaximize|unfullscreen.
    Pass an empty desktop_id to act on the currently active window."""
    g = _gate("window_manage", {"desktop_id": desktop_id, "action": action})
    if g: return g
    from voice_computer_use.execution import bridges
    r = bridges.manage_app(desktop_id or None, action)
    pol.audit("window_manage", "allowed" if r.get("ok") else "error",
              {"desktop_id": desktop_id, "action": action})
    return r


@mcp.tool()
def window_snap(desktop_id: str, side: str) -> dict:
    """Snap a window to half screen: side=left|right. Empty desktop_id = active window."""
    g = _gate("window_snap", {"desktop_id": desktop_id, "side": side})
    if g: return g
    from voice_computer_use.execution import bridges
    r = bridges.snap_app(desktop_id or None, side)
    pol.audit("window_snap", "allowed" if r.get("ok") else "error",
              {"desktop_id": desktop_id, "side": side})
    return r


@mcp.tool()
def ui_click(snapshot_id: str, ref: str) -> dict:
    """Semantic click via AT-SPI Action (no coordinates). Falls back to NO_ACTION if unsupported."""
    from voice_computer_use.execution import semantic
    g = _gate("ui_click", {"ref": ref})
    if g: return g
    r = semantic.click(snapshot_id, ref)
    pol.audit("ui_click", "allowed" if r.get("ok") else "error", {"ref": ref, "method": r.get("method")})
    return r


@mcp.tool()
def ui_type(snapshot_id: str, ref: str, text: str, clear_first: bool = False) -> dict:
    """Semantic typing via AT-SPI EditableText (keyboard-layout independent)."""
    from voice_computer_use.execution import semantic
    g = _gate("ui_type", {"ref": ref, "chars": len(text)})
    if g: return g
    r = semantic.type_text(snapshot_id, ref, text, clear_first=clear_first)
    pol.audit("ui_type", "allowed" if r.get("ok") else "error", {"ref": ref, "method": r.get("method"), "chars": len(text)})
    return r


@mcp.tool()
def micro_select_ref(intent: str, candidates: list[dict]) -> dict:
    """Micro-agent (Minico via llama-server + GBNF) picks a ref from candidates [{ref,role,name}]."""
    from voice_computer_use.execution import micro
    g = _gate("micro_select_ref", {"intent": intent[:80]})
    if g: return g
    r = micro.select_ref(intent, candidates)
    pol.audit("micro_select_ref", "allowed" if r.get("ok") else "error", {"intent": intent[:80], "result": r.get("selected_ref") or r.get("error_code")})
    return r


KEYSYMS = {
    "return": 0xFF0D, "enter": 0xFF0D, "escape": 0xFF1B, "esc": 0xFF1B,
    "tab": 0xFF09, "space": 0x20, "backspace": 0xFF08, "delete": 0xFFFF,
    "ctrl": 0xFFE3, "control": 0xFFE3, "alt": 0xFFE9, "shift": 0xFFE1, "super": 0xFFEB,
    "ctrl_l": 0xFFE3, "alt_l": 0xFFE9, "shift_l": 0xFFE1,
    "left": 0xFF51, "up": 0xFF52, "right": 0xFF53, "down": 0xFF54,
    "home": 0xFF50, "end": 0xFF57, "page_up": 0xFF55, "page_down": 0xFF56,
    "f1": 0xFFBE, "f2": 0xFFBF, "f3": 0xFFC0, "f4": 0xFFC1, "f5": 0xFFC2,
    "f6": 0xFFC3, "f7": 0xFFC4, "f8": 0xFFC5, "f9": 0xFFC6, "f10": 0xFFC7,
    "f11": 0xFFC8, "f12": 0xFFC9,
}
PORTAL_BUTTONS = {"left": 272, "right": 273, "middle": 274}


def _keysyms(keys: list[str]) -> list[int] | None:
    out = []
    for k in keys:
        kl = k.lower()
        if kl in KEYSYMS:
            out.append(KEYSYMS[kl])
        elif len(k) == 1:
            out.append(ord(k))
        else:
            return None
    return out

_portal = None


def _get_portal():
    global _portal
    if _portal is None:
        from voice_computer_use.execution.portal_client import get_portal_proxy
        _portal = get_portal_proxy()
    return _portal


@mcp.tool()
def portal_pair() -> dict:
    """Pair RemoteDesktop portal session (shows COSMIC consent dialog first time)."""
    import asyncio
    g = _gate("portal_pair", {})
    if g: return g
    try:
        r = asyncio.run(_get_portal().pair(timeout=180))
        pol.audit("portal_pair", "allowed", {"devices": r.get("devices")})
        return {"ok": True, **r}
    except Exception as e:
        pol.audit("portal_pair", "error", {"detail": str(e)[:200]})
        return {"ok": False, "error_code": "PORTAL_PAIR_FAILED", "detail": str(e)[:300]}


@mcp.tool()
def portal_pair_cast() -> dict:
    """Pair a combined RemoteDesktop + ScreenCast portal session (asks the user
    once in a COSMIC consent dialog; later sessions restore via token)."""
    import asyncio
    g = _gate("portal_pair_cast", {})
    if g: return g
    try:
        r = asyncio.run(_get_portal().ensure_cast_session(timeout=240))
        pol.audit("portal_pair_cast", "allowed",
                  {"stream_id": r.get("stream_id"), "logical_size": r.get("logical_size")})
        return {"ok": True, **r}
    except Exception as e:
        pol.audit("portal_pair_cast", "error", {"detail": str(e)[:200]})
        return {"ok": False, "error_code": "PORTAL_PAIR_FAILED", "detail": str(e)[:300]}


@mcp.tool()
def portal_status() -> dict:
    """Report portal daemon/session status (stream id, logical size)."""
    import asyncio
    from voice_computer_use.execution.portal_client import get_portal_proxy
    from voice_computer_use.execution import portal_input
    st = portal_input.PortalRemote().load_saved_cast()
    daemon = (portal_input.STATE_DIR / "portal.sock").exists()
    out = {"ok": True, "daemon_running": daemon, "saved_state": st}
    if daemon:
        try:
            out.update(asyncio.run(get_portal_proxy().ensure_cast_session(timeout=5)))
            out["ok"] = True
        except Exception as e:
            out["daemon_error"] = str(e)[:200]
    return out


@mcp.tool()
def desktop_move(x: float, y: float) -> dict:
    """Move the pointer to absolute logical coordinates (needs cast session)."""
    import asyncio
    g = _gate("desktop_move", {"x": x, "y": y})
    if g: return g
    try:
        asyncio.run(_get_portal().move_abs(float(x), float(y)))
        pol.audit("desktop_move", "allowed", {"x": x, "y": y})
        return {"ok": True, "x": x, "y": y}
    except Exception as e:
        pol.audit("desktop_move", "error", {"detail": str(e)[:200]})
        return {"ok": False, "error_code": "PORTAL_INPUT_FAILED", "detail": str(e)[:300]}


@mcp.tool()
def desktop_click_at(x: float, y: float, button: str = "left") -> dict:
    """Click at absolute logical coordinates via RemoteDesktop portal."""
    import asyncio
    g = _gate("desktop_click_at", {"x": x, "y": y})
    if g: return g
    btn = PORTAL_BUTTONS.get(button.lower(), 272)
    try:
        asyncio.run(_get_portal().click_abs(float(x), float(y), btn))
        pol.audit("desktop_click_at", "allowed", {"x": x, "y": y, "button": button})
        return {"ok": True, "x": x, "y": y, "button": button}
    except Exception as e:
        pol.audit("desktop_click_at", "error", {"detail": str(e)[:200]})
        return {"ok": False, "error_code": "PORTAL_INPUT_FAILED", "detail": str(e)[:300]}


@mcp.tool()
def desktop_scroll(dx: float, dy: float) -> dict:
    """Smooth-scroll via portal (positive dy scrolls down)."""
    import asyncio
    g = _gate("desktop_scroll", {"dx": dx, "dy": dy})
    if g: return g
    try:
        asyncio.run(_get_portal().scroll(float(dx), float(dy)))
        pol.audit("desktop_scroll", "allowed", {"dx": dx, "dy": dy})
        return {"ok": True, "dx": dx, "dy": dy}
    except Exception as e:
        pol.audit("desktop_scroll", "error", {"detail": str(e)[:200]})
        return {"ok": False, "error_code": "PORTAL_INPUT_FAILED", "detail": str(e)[:300]}


@mcp.tool()
def desktop_press_keys(keys: list[str]) -> dict:
    """Press a key combo via portal, e.g. ['ctrl','k'] or ['Return']."""
    import asyncio
    g = _gate("desktop_press_keys", {"keys": keys})
    if g: return g
    syms = _keysyms(keys)
    if not syms:
        return {"ok": False, "error_code": "UNKNOWN_KEY", "keys": keys}
    try:
        asyncio.run(_get_portal().tap_key(syms))
        pol.audit("desktop_press_keys", "allowed", {"keys": keys})
        return {"ok": True, "keys_sent": keys}
    except Exception as e:
        pol.audit("desktop_press_keys", "error", {"keys": keys, "detail": str(e)[:200]})
        return {"ok": False, "error_code": "PORTAL_INPUT_FAILED", "detail": str(e)[:300]}


@mcp.tool()
def desktop_paste_text(text: str) -> dict:
    """Type arbitrary unicode/Persian text via clipboard + Ctrl+V through portal."""
    import asyncio
    g = _gate("desktop_paste_text", {"chars": len(text)})
    if g: return g
    try:
        asyncio.run(_get_portal().paste_text(text))
        pol.audit("desktop_paste_text", "allowed", {"chars": len(text)})
        return {"ok": True, "chars": len(text)}
    except Exception as e:
        pol.audit("desktop_paste_text", "error", {"detail": str(e)[:200]})
        return {"ok": False, "error_code": "PORTAL_INPUT_FAILED", "detail": str(e)[:300]}


@mcp.tool()
def ui_hotkey(keys: list[str]) -> dict:
    """Send a hotkey combo via RemoteDesktop portal, e.g. ['ctrl','k']. Focus must be on target app."""
    import asyncio
    g = _gate("ui_hotkey", {"keys": keys})
    if g: return g
    syms = _keysyms(keys)
    if not syms:
        return {"ok": False, "error_code": "UNKNOWN_KEY", "keys": keys}
    async def _send():
        p = _get_portal()
        await p.ensure_cast_session(timeout=240)
        await p.hotkey(syms)
        return True
    try:
        asyncio.run(_send())
        pol.audit("ui_hotkey", "allowed", {"keys": keys})
        return {"ok": True, "keys_sent": keys}
    except Exception as e:
        pol.audit("ui_hotkey", "error", {"keys": keys, "detail": str(e)[:200]})
        return {"ok": False, "error_code": "PORTAL_INPUT_FAILED", "detail": str(e)[:300]}


@mcp.tool()
def ui_paste_text(text: str) -> dict:
    """Paste text via clipboard + Ctrl+V through portal (best for Persian/Unicode)."""
    import asyncio
    g = _gate("ui_paste_text", {"chars": len(text)})
    if g: return g
    saved = ""
    try:
        saved = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        pass
    async def _send():
        p = _get_portal()
        await p.ensure_cast_session(timeout=240)
        subprocess.run(["wl-copy", text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        await asyncio.sleep(0.2)
        await p.hotkey([0xFFE3, 0x76])
    try:
        asyncio.run(_send())
        if saved:
            subprocess.run(["wl-copy", saved], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        pol.audit("ui_paste_text", "allowed", {"chars": len(text)})
        return {"ok": True, "chars": len(text)}
    except Exception as e:
        if saved:
            subprocess.run(["wl-copy", saved], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        pol.audit("ui_paste_text", "error", {"detail": str(e)[:200]})
        return {"ok": False, "error_code": "PORTAL_INPUT_FAILED", "detail": str(e)[:300]}


@mcp.tool()
def desktop_screenshot() -> dict:
    """Screenshot via portal (COSMIC may show a confirmation dialog). Returns local path."""
    import asyncio
    g = _gate("desktop_screenshot", {})
    if g: return g
    async def _shot():
        return await _get_portal().screenshot(timeout=90)
    try:
        uri = asyncio.run(_shot())
        pol.audit("desktop_screenshot", "allowed", {"uri": uri})
        return {"ok": True, "uri": uri}
    except Exception as e:
        pol.audit("desktop_screenshot", "error", {"detail": str(e)[:200]})
        return {"ok": False, "error_code": "SCREENSHOT_FAILED", "detail": str(e)[:300]}


@mcp.tool()
def desktop_doctor() -> dict:
    """Run full health check (portal, AT-SPI, mic, models, libs) and return single JSON report."""
    from voice_computer_use.diagnostics.doctor import run_doctor
    g = _gate("desktop_doctor", {})
    if g: return g
    rep = run_doctor(save=True)
    pol.audit("desktop_doctor", "allowed" if rep.get("ok") else "error",
              {"summary": rep.get("summary")})
    return rep


@mcp.tool()
def desktop_mouse_click(button: str = "left", clicks: int = 1,
                        x: float | None = None, y: float | None = None) -> dict:
    """Click with uinput mouse at current cursor or logical (x,y)."""
    from voice_computer_use.execution import voice_input
    g = _gate("desktop_mouse_click", {"button": button, "clicks": clicks})
    if g: return g
    r = voice_input.click(button, clicks, x, y)
    pol.audit("desktop_mouse_click", "allowed" if r.get("ok") else "error",
              {"button": button, "clicks": clicks, "x": x, "y": y})
    return r


@mcp.tool()
def desktop_mouse_move(where: str = "center", x: float | None = None,
                       y: float | None = None) -> dict:
    """Move pointer to logical coords or a named position (center, top left, ...)."""
    from voice_computer_use.execution import voice_input
    g = _gate("desktop_mouse_move", {"where": where})
    if g: return g
    r = voice_input.move(where if x is None or y is None else None, x, y)
    pol.audit("desktop_mouse_move", "allowed" if r.get("ok") else "error", {"where": where})
    return r


@mcp.tool()
def desktop_mouse_scroll_direction(direction: str = "down", amount: int = 1) -> dict:
    """Scroll via portal in a direction (up/down/left/right)."""
    from voice_computer_use.execution import voice_input
    g = _gate("desktop_mouse_scroll_direction", {"direction": direction, "amount": amount})
    if g: return g
    d = direction.lower()
    dx = {"left": -4.0, "right": 4.0}.get(d, 0.0) * max(1, min(10, int(amount)))
    dy = {"up": -4.0, "down": 4.0}.get(d, 0.0) * max(1, min(10, int(amount)))
    r = voice_input.scroll(dx, dy)
    pol.audit("desktop_mouse_scroll_direction", "allowed" if r.get("ok") else "error",
              {"direction": direction})
    return r


@mcp.tool()
def desktop_key_type(text: str) -> dict:
    """Type arbitrary text with Unicode keysyms via portal."""
    from voice_computer_use.execution import voice_input
    g = _gate("desktop_key_type", {"chars": len(text)})
    if g: return g
    r = voice_input.type_text(text)
    pol.audit("desktop_key_type", "allowed" if r.get("ok") else "error", {"chars": len(text)})
    return r


@mcp.tool()
def desktop_key_press(key: str) -> dict:
    """Press a single key or combo (e.g. enter, ctrl+c) using uinput virtual keyboard."""
    from voice_computer_use.execution import voice_input
    g = _gate("desktop_key_press", {"key": key})
    if g: return g
    r = voice_input.press_keys(key)
    pol.audit("desktop_key_press", "allowed" if r.get("ok") else "error", {"key": key})
    return r


PANEL_POSITIONS = {"top-left", "top-right", "bottom-left", "bottom-right",
                   "left", "right", "top", "bottom", "center"}


def _panel_socket_path() -> Path:
    env = os.environ.get("VOICE_PANEL_SOCKET")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".local" / "state" / "voice-computer-use" / "panel.sock"


def _panel_rpc(payload: dict, timeout: float = 1.2) -> dict | None:
    """Send one JSON command to the panel control socket; None if unreachable."""
    import json as _json
    import socket as _socket
    try:
        with _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(_panel_socket_path()))
            sock.sendall((_json.dumps(payload) + "\n").encode())
            chunks = []
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
                if len(b"".join(chunks)) >= 65536:
                    break
            raw = b"".join(chunks).decode(errors="ignore").strip()
            if raw.startswith("{"):
                parsed = _json.loads(raw)
                return parsed if isinstance(parsed, dict) else {"ok": True, "raw": parsed}
            return {"ok": True, "raw": raw}
    except Exception:
        return None


def _panel_unavailable() -> dict:
    return {"ok": False, "error_code": "PANEL_NOT_RUNNING"}


@mcp.tool()
def screen_help(question: str) -> dict:
    """Read-only vision guide: answer a question about the current screen."""
    g = _gate("screen_help", {"question_chars": len(question)})
    if g: return g
    from voice_computer_use.execution.screen_capture import capture_screenshot
    cap = capture_screenshot()
    if not cap.get("ok"):
        pol.audit("screen_help", "error", {"error_code": cap.get("error_code")})
        return cap
    image_path = cap.get("path") or cap.get("uri") or ""
    width = int(cap.get("width") or 0)
    height = int(cap.get("height") or 0)
    session_id = None
    title = None
    try:
        from voice_computer_use.voice import computer_agent as _ca
        session_id = _ca.get_or_create_session_id()
        title = _ca.SESSION_TITLE
    except Exception:
        pass
    from voice_computer_use.voice import vision
    try:
        r = vision.analyze_screen(
            question, image_path, mode="guide", image_size=(width, height),
            session_id=session_id, title=title)
    except Exception as e:
        pol.audit("screen_help", "error", {"question_chars": len(question),
                                           "detail": str(e)[:200]})
        return {"ok": False, "error_code": "VISION_FAILED", "detail": str(e)[:300],
                "reply": "", "model": None, "screenshot": cap}
    reply = r.get("text") or r.get("reply") or ""
    pol.audit("screen_help", "allowed" if r.get("ok") else "error",
              {"question_chars": len(question), "reply_chars": len(reply),
               "model": r.get("model"), "error_code": r.get("error_code")})
    out = {"ok": bool(r.get("ok")), "reply": reply, "model": r.get("model"),
           "screenshot": cap}
    if not r.get("ok"):
        out["error_code"] = r.get("error_code") or "VISION_FAILED"
        if r.get("detail"):
            out["detail"] = r.get("detail")
    return out


@mcp.tool()
def computer_agent_task(task: str, max_steps: int | None = None) -> dict:
    """Run a free-form Skydive-style computer-use task via the computer agent."""
    g = _gate("computer_agent_task", {"task_chars": len(task), "max_steps": max_steps})
    if g: return g
    import inspect
    from voice_computer_use.voice import computer_agent
    kwargs: dict = {}
    if max_steps is not None:
        try:
            if "max_steps" in inspect.signature(computer_agent.run_computer_agent).parameters:
                kwargs["max_steps"] = max_steps
        except (TypeError, ValueError):
            pass
    try:
        r = computer_agent.run_computer_agent(task, **kwargs)
    except Exception as e:
        pol.audit("computer_agent_task", "error",
                  {"task_chars": len(task), "detail": str(e)[:200]})
        return {"ok": False, "error_code": "AGENT_FAILED", "detail": str(e)[:300],
                "reply": ""}
    if not isinstance(r, dict):
        r = {"ok": False, "error_code": "AGENT_FAILED", "reply": str(r or "")}
    reply = r.get("reply") or r.get("text") or ""
    pol.audit("computer_agent_task", "allowed" if r.get("ok") else "error",
              {"task_chars": len(task), "reply_chars": len(str(reply)),
               "max_steps": max_steps, "error_code": r.get("error_code")})
    return r


@mcp.tool()
def panel_state() -> dict:
    """Return the floating panel's state via its control socket."""
    g = _gate("panel_state", {})
    if g: return g
    r = _panel_rpc({"cmd": "state"})
    if r is None:
        pol.audit("panel_state", "error", {"error_code": "PANEL_NOT_RUNNING"})
        return _panel_unavailable()
    pol.audit("panel_state", "allowed" if r.get("ok") else "error",
              {"state": r.get("state")})
    return r


@mcp.tool()
def panel_move(where: str) -> dict:
    """Move the floating panel to a named position (e.g. top-right, center)."""
    g = _gate("panel_move", {"where": where})
    if g: return g
    pos = (where or "").lower()
    if pos not in PANEL_POSITIONS:
        pol.audit("panel_move", "denied_invalid_position", {"where": where})
        return {"ok": False, "error_code": "INVALID_POSITION", "where": where,
                "allowed": sorted(PANEL_POSITIONS)}
    r = _panel_rpc({"cmd": "move_panel", "where": pos})
    if r is None:
        pol.audit("panel_move", "error", {"where": pos, "error_code": "PANEL_NOT_RUNNING"})
        return _panel_unavailable()
    pol.audit("panel_move", "allowed" if r.get("ok") else "error", {"where": pos})
    return r


@mcp.tool()
def panel_close() -> dict:
    """Close the floating panel via its control socket."""
    g = _gate("panel_close", {})
    if g: return g
    r = _panel_rpc({"cmd": "close_panel"})
    if r is None:
        pol.audit("panel_close", "error", {"error_code": "PANEL_NOT_RUNNING"})
        return _panel_unavailable()
    pol.audit("panel_close", "allowed" if r.get("ok") else "error", {})
    return r


@mcp.tool()
def panel_force_kill() -> dict:
    """Force-kill the floating panel/assistant via its control socket."""
    g = _gate("panel_force_kill", {})
    if g: return g
    r = _panel_rpc({"cmd": "force_kill"})
    if r is None:
        pol.audit("panel_force_kill", "error", {"error_code": "PANEL_NOT_RUNNING"})
        return _panel_unavailable()
    pol.audit("panel_force_kill", "allowed" if r.get("ok") else "error", {})
    return r


@mcp.tool()
def agent_session_info() -> dict:
    """Sanitized persistent computer-agent session info (no secrets)."""
    g = _gate("agent_session_info", {})
    if g: return g
    from voice_computer_use.voice import computer_agent as _ca
    info: dict = {"ok": True, "session_id": None, "title": getattr(_ca, "SESSION_TITLE", None),
                  "state_file": {"exists": False, "path": None, "pid": None,
                                 "has_session_id": False}}
    try:
        info["session_id"] = _ca.current_session_id()
    except Exception:
        pass
    try:
        import json as _json
        path = _ca._session_state_path()
        sf = {"exists": path.exists(), "path": str(path), "pid": None,
              "has_session_id": False}
        if sf["exists"]:
            try:
                data = _json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    pid = data.get("pid")
                    sf["pid"] = int(pid) if pid is not None else None
                    sf["has_session_id"] = bool(data.get("session_id"))
            except Exception:
                pass
        info["state_file"] = sf
    except Exception:
        pass
    pol.audit("agent_session_info", "allowed",
              {"has_session_id": bool(info.get("session_id")),
               "state_exists": info["state_file"]["exists"]})
    return info


@mcp.tool()
def stop_current_task() -> dict:
    """Cancel the currently running long-running task (agent/vision)."""
    from voice_computer_use.voice import orchestrator
    try:
        orchestrator.cancel_current()
        cancelled = True
    except Exception as e:
        pol.audit("stop_current_task", "error", {"detail": str(e)[:200]})
        return {"ok": False, "error_code": "CANCEL_FAILED", "detail": str(e)[:300],
                "cancelled": False}
    pol.audit("stop_current_task", "allowed", {"cancelled": cancelled})
    return {"ok": True, "cancelled": cancelled}


def main() -> None:
    print("voice-computer-use MCP server starting (stdio)", file=sys.stderr)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
