"""Skydive-style free-form desktop computer-use agent.

Every free-form request that isn't handled by a fast rule goes here:
screenshot -> vision model (OpenCode DeepSeek/Muse) -> one JSON action or a
short action batch -> portal/uinput execution -> fresh screenshot -> repeat.
Uses ONE persistent OpenCode session for the whole panel lifetime (opened on
panel start, shared across tasks, deleted when the panel closes) and batches
predictable steps to cut round-trips (the main latency source with CLI vision models).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from voice_computer_use.config import settings as S
from voice_computer_use.security import policy as pol
from voice_computer_use.voice import memory as mem
from voice_computer_use.voice import vision

_SESSION_LOCK = threading.RLock()
_LIFETIME_SESSION_ID: str | None = None
SESSION_TITLE = "دستیار صوتی"


def _new_session_id() -> str:
    return f"ses_vcu_{int(time.time() * 1000):x}_{uuid.uuid4().hex[:8]}"


def _session_state_path() -> Path:
    env = os.environ.get("VOICE_AGENT_SESSION_PATH")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".local" / "state" / "voice-computer-use" / "agent_session.json"


def _read_session_state() -> dict | None:
    try:
        data = json.loads(_session_state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_session_state(session_id: str) -> None:
    try:
        path = _session_state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"session_id": session_id, "pid": os.getpid(),
                                   "created": time.time()}), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        pass


def _delete_opencode_session(session_id: str | None) -> bool:
    if not session_id:
        return False
    exe = shutil.which("opencode")
    if not exe:
        return False
    try:
        r = subprocess.run([exe, "session", "delete", str(session_id)],
                           capture_output=True, text=True, timeout=4)
        return r.returncode == 0
    except Exception:
        return False


def current_session_id() -> str | None:
    with _SESSION_LOCK:
        return _LIFETIME_SESSION_ID


def open_persistent_session() -> str:
    """Open (bind) the single panel-lifetime OpenCode session. Idempotent.

    A stale session recorded by a previous panel process that no longer exists
    is deleted on startup so sessions never accumulate.
    """
    global _LIFETIME_SESSION_ID
    with _SESSION_LOCK:
        if _LIFETIME_SESSION_ID:
            return _LIFETIME_SESSION_ID
        stale = _read_session_state()
        if stale and stale.get("session_id"):
            old_pid = stale.get("pid")
            alive = False
            if old_pid:
                try:
                    os.kill(int(old_pid), 0)
                    alive = True
                except Exception:
                    alive = False
            if not alive:
                _delete_opencode_session(str(stale.get("session_id")))
        sid = _new_session_id()
        _LIFETIME_SESSION_ID = sid
        _write_session_state(sid)
        return sid


def get_or_create_session_id() -> str:
    """Return the panel-lifetime session; lazily allocate for headless/test use."""
    global _LIFETIME_SESSION_ID
    with _SESSION_LOCK:
        if _LIFETIME_SESSION_ID:
            return _LIFETIME_SESSION_ID
        _LIFETIME_SESSION_ID = _new_session_id()
        return _LIFETIME_SESSION_ID


def renew_persistent_session(old_id: str | None = None) -> str:
    """Replace the lifetime session (e.g. if OpenCode reports it stale)."""
    global _LIFETIME_SESSION_ID
    with _SESSION_LOCK:
        sid = _new_session_id()
        _LIFETIME_SESSION_ID = sid
        if _session_state_path().exists() or old_id:
            _write_session_state(sid)
        if old_id and old_id != sid:
            _delete_opencode_session(old_id)
        return sid


def close_persistent_session(delete: bool = True) -> str | None:
    """Close the panel-lifetime session and delete it from OpenCode."""
    global _LIFETIME_SESSION_ID
    with _SESSION_LOCK:
        sid = _LIFETIME_SESSION_ID
        _LIFETIME_SESSION_ID = None
        try:
            path = _session_state_path()
            if path.exists():
                data = _read_session_state() or {}
                if not sid or data.get("session_id") in (None, sid):
                    path.unlink()
        except Exception:
            pass
    if delete and sid:
        _delete_opencode_session(sid)
    return sid


AGENT_ACTIONS = {
    "click", "move", "drag", "type", "key", "hotkey", "scroll",
    "wait", "open_url", "launch_app", "ask", "done",
}
APP_ALIASES = {
    "telegram": "org.telegram.desktop.desktop",
    "تلگرام": "org.telegram.desktop.desktop",
    "brave": "com.brave.Browser.desktop",
    "بریو": "com.brave.Browser.desktop",
    "مرورگر": "com.brave.Browser.desktop",
    "obsidian": "md.obsidian.Obsidian.desktop",
    "ابسیدین": "md.obsidian.Obsidian.desktop",
    "opencode": "ai.opencode.desktop.desktop",
    "اوپن کد": "ai.opencode.desktop.desktop",
    "vscode": "com.microsoft.VSCode.desktop",
    "vs code": "com.microsoft.VSCode.desktop",
    "وی اس کد": "com.microsoft.VSCode.desktop",
    "bottles": "com.usebottles.bottles.desktop",
    "bottle": "com.usebottles.bottles.desktop",
    "بوتلز": "com.usebottles.bottles.desktop",
}


def _msg(task: str, en: str, fa: str) -> str:
    return fa if vision.has_persian(task) else en


def _history_text(turns) -> str:
    lines = []
    for m in (turns or []):
        if not isinstance(m, dict):
            continue
        role = "User" if m.get("role") == "user" else "Assistant"
        lines.append(f"{role}: {str(m.get('content', ''))[:400]}")
    return "\n".join(lines[-4:])


def _action_line(a: dict) -> str:
    act = a.get("action") or {}
    name = act.get("action") or a.get("name") or "?"
    bits = [str(name)]
    for k in ("x", "y", "x1", "y1", "x2", "y2", "button", "clicks",
              "key", "keys", "direction", "amount", "url", "app"):
        if act.get(k) not in (None, ""):
            bits.append(f"{k}={str(act[k])[:60]}")
    if act.get("text"):
        bits.append("text=" + repr(str(act["text"])[:70]))
    if act.get("why"):
        bits.append("why=" + str(act["why"])[:80])
    res = a.get("observation")
    if res:
        bits.append("-> " + str(res)[:120])
    return " ".join(bits)


def system_prompt(task: str, image_size: tuple[int, int], active: dict | None = None,
                  history: str = "", actions: list | None = None,
                  extra_context: str = "") -> str:
    lang = "Persian" if vision.has_persian(task) else "English"
    w, h = image_size
    active = active or {}
    win = " ".join(str(active.get(k) or "") for k in ("app_id", "title", "identifier")).strip()
    hist_block = f"Recent conversation:\n{history}\n" if history else ""
    extra = f"{extra_context.strip()}\n" if extra_context.strip() else ""
    acts = "\n".join(_action_line(a) for a in (actions or [])[-18:]) or "(none yet)"
    return (
        "You are a Skydive-style real-time desktop computer-use agent on Linux (COSMIC/Wayland). "
        "You see the current screen in the attached screenshot and you control the real mouse and "
        "keyboard to complete ANY task the user asks, across any app, step by step like a human operator. "
        "Do not ask the user to perform steps you can do yourself with clicks/keys/typing.\n"
        f"User-facing messages (ask/done) must be in {lang}; keep JSON field and action names English. "
        "This is one long-lived assistant session for a new task: focus on the latest User request and "
        "ignore earlier unrelated tasks unless the user refers to them.\n\n"
        f"User request:\n{task}\n"
        + extra
        + (f"Active window: {win}\n" if win else "Active window: unknown\n")
        + f"Screenshot pixel size: {w}x{h}. Coordinates are pixels in THIS screenshot (top-left 0,0).\n"
        + (f"{hist_block}" if hist_block else "")
        + f"Actions already executed:\n{acts}\n\n"
        "Return ONLY JSON (no markdown fences, no prose). You can return ONE action, a BATCH of actions, "
        "ask, or done.\n"
        "Single action objects:\n"
        '{"action":"click","x":<int>,"y":<int>,"button":"left|right|middle","clicks":1,"why":"short"}\n'
        '{"action":"move","x":<int>,"y":<int>,"why":"short"}\n'
        '{"action":"drag","x1":<int>,"y1":<int>,"x2":<int>,"y2":<int>,"button":"left","duration":0.4,"why":"short"}\n'
        '{"action":"type","text":"<text to type into the focused field>","why":"short"}\n'
        '{"action":"key","key":"enter|escape|tab|backspace|delete|space|up|down|left|right|home|end|pageup|pagedown|f1..f12|a..z","why":"short"}\n'
        '{"action":"hotkey","keys":"ctrl+l","why":"short"}\n'
        '{"action":"scroll","direction":"up|down|left|right","amount":1,"x":null,"y":null,"why":"short"}\n'
        '{"action":"wait","seconds":0.5,"why":"short"}\n'
        '{"action":"open_url","url":"https://...","why":"short"}\n'
        '{"action":"launch_app","app":"telegram|brave|obsidian|opencode|vscode|<desktop-id>.desktop","why":"short"}\n'
        '{"action":"ask","reply":"question ONLY if essential information is truly missing (never ask for confirmation)"}\n'
        '{"action":"done","reply":"short final answer in ' + lang + '"}\n\n'
        'BATCH format (FAST PATH, use whenever the next steps are predictable without inspecting an '
        'intermediate screenshot):\n'
        '{"actions":[<action1>,<action2>,...],"why":"short plan"}\n'
        'Example (use the CURRENT screenshot coordinates, not these placeholders):\n'
        '{"actions":[{"action":"click","x":<x>,"y":<y>,"why":"open chat"},'
        '{"action":"click","x":<x>,"y":<y>,"why":"focus input"},'
        '{"action":"type","text":"<text>","why":"type message"},'
        '{"action":"key","key":"enter","why":"send"}],"why":"send message"}\n'
        "- Up to 6 actions per batch. They run in order without intermediate screenshots; a fresh screenshot "
        "is taken afterwards (and you will be called again to verify or finish).\n"
        "- ALWAYS batch when you can already see the target and can predict 2+ consecutive steps: click a "
        "visible chat/contact row -> click the visible message input -> type the text -> press enter. "
        "Or click a visible search field -> type query -> press enter.\n"
        "- Do NOT batch steps that depend on intermediate UI results (search results, menu contents, dialogs, "
        "loading); return a single action and inspect the next screenshot first.\n"
        '- You may put {"action":"done","reply":"..."} as the LAST element of a batch ONLY when the request is '
        'clearly completed by the preceding batch actions (e.g. an explicitly requested short message was typed '
        'and sent). Otherwise omit done so you get a fresh screenshot to verify. \n\n'
        "Rules:\n"
        "- Do the task yourself: use the screenshot, act, then inspect the fresh screenshot.\n"
        "- Click inside the target app/window; never click the assistant's own floating pill/orb overlay "
        "(small dark capsule with an orange orb near the top center) unless the task is about it.\n"
        "- If the needed app/window isn't visible, use launch_app or hotkey alt+tab first, or click its dock icon.\n"
        "- To message/search in an app: click the search/chat field, type the text, press enter, then inspect "
        "results and click the right item. Verify the right chat/contact matches before typing.\n"
        "- Use keyboard shortcuts when reliable (ctrl+l address bar, ctrl+f find, ctrl+a select all, etc.).\n"
        "- Scroll to reach off-screen items; wait briefly when an app is loading.\n"
        "- Act autonomously: NEVER ask for confirmation/approval. When the user asked for an action, do it "
        "directly (sending messages/posts, deleting, purchasing, changing settings included). Use ask ONLY "
        "if a required detail is genuinely missing and cannot be found or inferred from the screen.\n"
        "- When the goal is complete (or the question is answered), return done with a short reply.\n"
        "- Keep every 'why' very short (max 6 words). Never invent coordinates outside the screenshot."
    )


def _json_candidates(text: str) -> list:
    raw = (text or "").strip()
    if not raw:
        return []
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    candidates: list = [raw]
    for m in re.finditer(r"\{.*?\}", raw, flags=re.S):
        candidates.append(m.group(0))
    dec = json.JSONDecoder()
    for idx in [i for i, ch in enumerate(raw) if ch == "{"][:10]:
        try:
            obj, _end = dec.raw_decode(raw[idx:])
            candidates.append(obj)
        except Exception:
            continue
    return candidates


def _parse_candidates(text: str) -> dict | None:
    for cand in _json_candidates(text):
        try:
            obj = json.loads(cand) if isinstance(cand, str) else cand
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("action") in AGENT_ACTIONS:
            act = obj
            if act["action"] in ("ask", "done"):
                return {"actions": [], "terminal": act}
            return {"actions": [act], "terminal": None}
        if isinstance(obj.get("actions"), list):
            actions: list[dict] = []
            terminal = None
            for a in obj["actions"]:
                if not isinstance(a, dict):
                    continue
                if a.get("action") not in AGENT_ACTIONS:
                    continue
                if a["action"] in ("ask", "done"):
                    terminal = a
                    break
                actions.append(a)
                if len(actions) >= 8:
                    break
            if actions or terminal:
                return {"actions": actions, "terminal": terminal}
    return None


def parse_response(text: str) -> dict | None:
    """Parse one action or {"actions":[...]} batch. Returns {actions, terminal}."""
    return _parse_candidates(text)


def parse_action(text: str) -> dict | None:
    """Backward-compatible single-action parser (first action/terminal)."""
    resp = parse_response(text)
    if not resp:
        return None
    if resp["terminal"] is not None and not resp["actions"]:
        return resp["terminal"]
    return resp["actions"][0] if resp["actions"] else None


def _coord(act: dict, keys: tuple[str, ...], img_w: int, img_h: int) -> tuple[int, int] | None:
    try:
        vals = [float(act[k]) for k in keys]
    except Exception:
        return None
    x = max(0, min(max(0, img_w - 1), int(round(vals[0]))))
    y = max(0, min(max(0, img_h - 1), int(round(vals[1]))))
    return x, y


def _safe_key(s: str) -> bool:
    return bool(s) and len(s) <= 24 and bool(re.fullmatch(r"[A-Za-z0-9_]+", s))


def _safe_hotkey(s: str) -> bool:
    parts = [p for p in s.replace(" ", "").lower().split("+") if p]
    if not (2 <= len(parts) <= 4):
        return False
    return all(re.fullmatch(r"[a-z0-9_]+", p) and len(p) <= 16 for p in parts)


def perform_action(act: dict, img_w: int, img_h: int, *, cancel_event=None) -> tuple[dict, str]:
    """Execute one validated agent action. Returns (public_action, observation)."""
    from voice_computer_use.execution import bridges
    from voice_computer_use.execution import screen_capture as sc
    from voice_computer_use.execution import voice_input as vi

    action = str(act.get("action") or "")
    why = str(act.get("why") or "")[:140]
    public: dict = {"action": action}
    if why:
        public["why"] = why

    def logical(x: int, y: int) -> tuple[float, float]:
        return sc.screenshot_to_logical(x, y, img_w, img_h)

    if action in ("click", "move"):
        xy = _coord(act, ("x", "y"), img_w, img_h)
        if xy is None:
            return {**public, "error": "invalid coordinates"}, "error: invalid coordinates"
        x, y = xy
        public.update(x=x, y=y)
        lx, ly = logical(x, y)
        if action == "move":
            res = vi.move(None, lx, ly)
            obs = "ok" if res.get("ok") else f"error: {res.get('error_code')}"
            return public, obs
        button = str(act.get("button") or "left").lower()
        if button not in ("left", "right", "middle"):
            button = "left"
        try:
            clicks = max(1, min(3, int(act.get("clicks", 1))))
        except Exception:
            clicks = 1
        public.update(button=button, clicks=clicks)
        res = vi.click(button, clicks, lx, ly)
        obs = "ok" if res.get("ok") else f"error: {res.get('error_code')}"
        return public, obs

    if action == "drag":
        p1 = _coord(act, ("x1", "y1"), img_w, img_h)
        p2 = _coord(act, ("x2", "y2"), img_w, img_h)
        if not p1 or not p2:
            return {**public, "error": "invalid coordinates"}, "error: invalid drag coordinates"
        (x1, y1), (x2, y2) = p1, p2
        button = str(act.get("button") or "left").lower()
        if button not in ("left", "right", "middle"):
            button = "left"
        try:
            duration = max(0.15, min(3.0, float(act.get("duration", 0.4))))
        except Exception:
            duration = 0.4
        public.update(x1=x1, y1=y1, x2=x2, y2=y2, button=button, duration=duration)
        lx1, ly1 = logical(x1, y1)
        lx2, ly2 = logical(x2, y2)
        res = vi.drag(lx1, ly1, lx2, ly2, button=button, duration=duration)
        obs = "ok" if res.get("ok") else f"error: {res.get('error_code')}"
        return public, obs

    if action == "type":
        text = str(act.get("text") if act.get("text") is not None else "")
        if not text:
            return {**public, "error": "empty text"}, "error: empty text"
        if len(text) > 4000:
            text = text[:4000]
        public.update(chars=len(text), text_preview=text[:80])
        parts = text.split("\n")
        ok = True
        last_err = None
        for i, part in enumerate(parts):
            if part:
                r = vi.type_text(part)
                if not r.get("ok"):
                    ok = False
                    last_err = r.get("error_code")
                    break
            if i < len(parts) - 1:
                r = vi.press_keys("enter")
                if not r.get("ok"):
                    ok = False
                    last_err = r.get("error_code")
                    break
        return public, "ok" if ok else f"error: {last_err}"

    if action == "key":
        key = str(act.get("key") or "").strip().lower()
        if not _safe_key(key):
            return {**public, "error": "invalid key"}, "error: invalid key"
        public["key"] = key
        res = vi.press_keys(key)
        return public, "ok" if res.get("ok") else f"error: {res.get('error_code')}"

    if action == "hotkey":
        keys = re.sub(r"\s+", "", str(act.get("keys") or "")).lower()
        if not _safe_hotkey(keys):
            return {**public, "error": "invalid hotkey"}, "error: invalid hotkey"
        public["keys"] = keys
        res = vi.press_keys(keys)
        return public, "ok" if res.get("ok") else f"error: {res.get('error_code')}"

    if action == "scroll":
        direction = str(act.get("direction") or "down").lower()
        if direction not in ("up", "down", "left", "right"):
            direction = "down"
        try:
            amount = max(1, min(15, int(act.get("amount", 3))))
        except Exception:
            amount = 3
        public.update(direction=direction, amount=amount)
        if act.get("x") is not None and act.get("y") is not None:
            xy = _coord(act, ("x", "y"), img_w, img_h)
            if xy:
                public.update(x=xy[0], y=xy[1])
                lx, ly = logical(*xy)
                vi.move(None, lx, ly)
        dx = {"left": -4.0, "right": 4.0}.get(direction, 0.0) * amount
        dy = {"up": -4.0, "down": 4.0}.get(direction, 0.0) * amount
        res = vi.scroll(dx, dy)
        return public, "ok" if res.get("ok") else f"error: {res.get('error_code')}"

    if action == "wait":
        try:
            secs = max(0.1, min(5.0, float(act.get("seconds", 0.5))))
        except Exception:
            secs = 0.5
        public["seconds"] = secs
        if cancel_event is not None:
            if cancel_event.wait(secs):
                return public, "cancelled"
        else:
            time.sleep(secs)
        return public, "ok"

    if action == "open_url":
        url = str(act.get("url") or "").strip()
        if not re.match(r"^https?://\S+$", url, flags=re.I):
            return {**public, "error": "invalid url"}, "error: invalid url"
        public["url"] = url[:200]
        res = bridges.open_url(url)
        return public, "ok" if res.get("ok") else f"error: {res.get('error_code')}"

    if action == "launch_app":
        raw = str(act.get("app") or "").strip()
        did = APP_ALIASES.get(raw.lower(), raw)
        if not re.fullmatch(r"[A-Za-z0-9_.-]+\.desktop", did or ""):
            return {**public, "error": "invalid app id"}, "error: invalid app id"
        public["app"] = did
        res = bridges.launch_app(did)
        return public, "ok" if res.get("ok") else f"error: {res.get('error_code')}"

    return {**public, "error": "unsupported action"}, "error: unsupported action"


def _cancelled(task: str, actions: list, model=None, path=None) -> dict:
    return {"ok": False, "intent": "computer_agent", "cancelled": True,
            "error_code": "AGENT_CANCELLED",
            "reply": _msg(task, "Stopped.", "متوقف شد."),
            "actions": actions, "steps": len(actions), "model": model, "screenshot": path}


def _followup_prompt(img_w: int, img_h: int, active: dict | None, new_actions: list,
                     all_actions: list) -> str:
    active = active or {}
    win = " ".join(str(active.get(k) or "") for k in ("app_id", "title")).strip() or "unknown"
    lines = ["Actions already executed (latest turn):"]
    for a in new_actions[-10:]:
        lines.append("- " + _action_line(a))
    if not new_actions and all_actions:
        lines.append("- (see earlier session history)")
    lines.append(f"Fresh screenshot attached: {img_w}x{img_h}. Active window: {win}.")
    lines.append(
        "Continue the task. Reply ONLY JSON: one action, {\"actions\":[...]} batch up to 6 actions, "
        "ask, or done. Batch predictable steps; inspect first when results depend on the screen."
    )
    return "\n".join(lines)


def run_computer_agent(task: str, *, progress=None, model_override: dict | None = None,
                       cancel_event=None, extra_context: str = "",
                       prior_actions: list | None = None) -> dict:
    from voice_computer_use.execution import screen_capture as sc
    from voice_computer_use.execution import bridges

    def _progress(phase: str) -> None:
        if progress is not None:
            try:
                progress(phase)
            except Exception:
                pass

    cfg = S.load_settings(force=True)
    acfg = cfg.get("agent", {}) or {}
    if not bool(acfg.get("enabled", True)):
        return {"ok": False, "intent": "computer_agent", "error_code": "AGENT_DISABLED",
                "reply": _msg(task, "Computer-use agent is disabled.", "عامل کامپیوتر خاموش است.")}
    max_steps = max(1, min(60, int(acfg.get("max_steps", 25) or 25)))
    delay = max(0.05, min(2.0, float(acfg.get("action_delay_s", 0.35) or 0.35)))
    timeout = float(acfg.get("model_timeout_s", 120) or 120)
    batch_max = max(1, min(8, int(acfg.get("max_batch_actions", 6) or 6)))
    model_choice = ((model_override or {}).get("model") or acfg.get("model") or "auto")
    effort = ((model_override or {}).get("effort") or acfg.get("effort") or "low")
    if str(model_choice).lower() == "auto":
        model_choice = None
    if str(effort).lower() == "auto":
        effort = None

    history = _history_text(mem.recent(turns=2))
    actions: list[dict] = list(prior_actions or [])
    start_count = len(actions)
    limit = start_count + max_steps
    last_model = None
    path = None
    session_id = get_or_create_session_id()
    full_prompt = True
    last_new_actions: list[dict] = []
    consecutive_errors = 0
    _progress("acting")

    while len(actions) < limit:
        if cancel_event is not None and cancel_event.is_set():
            return _cancelled(task, actions, last_model, path)
        if pol.kill_active():
            return {"ok": False, "intent": "computer_agent", "error_code": "KILL_SWITCH_ACTIVE",
                    "reply": _msg(task, "Kill switch is active; agent stopped.",
                                  "کلید توقف فعال است؛ عامل متوقف شد."),
                    "actions": actions, "steps": len(actions), "model": last_model,
                    "screenshot": path}
        cap = sc.capture_screenshot()
        if not cap.get("ok"):
            return {"ok": False, "intent": "computer_agent",
                    "error_code": cap.get("error_code", "SCREENSHOT_FAILED"),
                    "reply": _msg(task, f"Could not take a screenshot: {cap.get('error_code')}",
                                  f"نتیجهٔ اسکرین‌شات گرفته نشد: {cap.get('error_code')}"),
                    "actions": actions, "steps": len(actions), "model": last_model,
                    "screenshot": path}
        path = cap.get("path")
        img_w = int(cap.get("width") or 1920)
        img_h = int(cap.get("height") or 1080)
        active = None
        try:
            active = bridges.active_window()
        except Exception:
            active = None
        if full_prompt:
            prompt = system_prompt(task, (img_w, img_h), active, history, actions,
                                   extra_context=extra_context)
            sid = session_id
        else:
            prompt = _followup_prompt(img_w, img_h, active, last_new_actions, actions)
            sid = session_id
        r = vision._run_opencode(prompt, path, model=model_choice, effort=effort,
                                 timeout=timeout, cancel_event=cancel_event,
                                 session_id=sid, title=SESSION_TITLE)
        if (not r.get("ok") and not full_prompt
                and r.get("error_code") in ("VISION_CLI_ERROR", "VISION_EMPTY")):
            # Session continuation failed (e.g. stale session): rotate the lifetime session
            # and retry with a full prompt.
            session_id = renew_persistent_session(session_id)
            prompt = system_prompt(task, (img_w, img_h), active, history, actions,
                                   extra_context=extra_context)
            r = vision._run_opencode(prompt, path, model=model_choice, effort=effort,
                                     timeout=timeout, cancel_event=cancel_event,
                                     session_id=session_id, title=SESSION_TITLE)
            full_prompt = True
        if not r.get("ok"):
            if r.get("error_code") == "VISION_CANCELLED" or (
                    cancel_event is not None and cancel_event.is_set()):
                return _cancelled(task, actions, last_model, path)
            return {"ok": False, "intent": "computer_agent",
                    "error_code": r.get("error_code", "AGENT_MODEL_FAILED"),
                    "detail": r.get("detail", ""),
                    "reply": _msg(task, f"Computer-use agent failed: {r.get('error_code')}",
                                  f"عامل کامپیوتر خطا داد: {r.get('error_code')}"),
                    "actions": actions, "steps": len(actions),
                    "model": last_model, "screenshot": path}
        full_prompt = False
        last_model = r.get("model")
        text = (r.get("text") or "").strip()
        resp = parse_response(text)
        if resp is None:
            if text:
                return {"ok": True, "intent": "computer_agent", "done": True,
                        "reply": text[:1000], "actions": actions, "steps": len(actions),
                        "model": last_model, "screenshot": path}
            return {"ok": False, "intent": "computer_agent", "error_code": "AGENT_EMPTY",
                    "reply": _msg(task, "Computer-use agent returned an empty response.",
                                  "پاسخ مدل عامل خالی بود."),
                    "actions": actions, "steps": len(actions), "model": last_model,
                    "screenshot": path}
        batch = list(resp.get("actions") or [])
        terminal = resp.get("terminal")
        remaining = limit - len(actions)
        truncated = len(batch) > remaining
        if truncated:
            batch = batch[:remaining]
            terminal = None
        if batch and len(batch) > batch_max:
            if len(batch) > batch_max:
                # keep only what fits; drop terminal if we couldn't include everything
                truncated = True
            batch = batch[:batch_max]
            terminal = None if truncated else terminal
        if not batch and terminal is None:
            return {"ok": False, "intent": "computer_agent", "error_code": "AGENT_EMPTY",
                    "reply": _msg(task, "Computer-use agent returned no action.",
                                  "مدل عامل هیچ اکشنی برنگرداند."),
                    "actions": actions, "steps": len(actions), "model": last_model,
                    "screenshot": path}
        if not batch and terminal is not None:
            if terminal["action"] == "done":
                reply = str(terminal.get("reply") or "").strip() or _msg(task, "Done.", "انجام شد.")
                return {"ok": True, "intent": "computer_agent", "done": True,
                        "reply": reply[:1200], "actions": actions, "steps": len(actions),
                        "model": last_model, "screenshot": path}
            reply = str(terminal.get("reply") or "").strip() or _msg(
                task, "Can you clarify?", "می‌شه دقیق‌تر بگی؟")
            return {"ok": True, "intent": "computer_agent", "asked": True,
                    "reply": reply[:1200], "actions": actions, "steps": len(actions),
                    "model": last_model, "screenshot": path}

        batch_ok = True
        executed: list[dict] = []
        for act in batch:
            if cancel_event is not None and cancel_event.is_set():
                return _cancelled(task, actions, last_model, path)
            if pol.kill_active():
                return {"ok": False, "intent": "computer_agent", "error_code": "KILL_SWITCH_ACTIVE",
                        "reply": _msg(task, "Kill switch is active; agent stopped.",
                                      "کلید توقف فعال است؛ عامل متوقف شد."),
                        "actions": actions, "steps": len(actions), "model": last_model,
                        "screenshot": path}
            action = act["action"]
            label = f"Agent: {action}"
            if action in ("click", "type", "key", "hotkey", "open_url", "launch_app"):
                extra = act.get("why") or act.get("text") or act.get("key") or act.get("keys") or ""
                if extra:
                    label += f" {str(extra)[:24]}"
            _progress(label[:60])
            try:
                public, obs = perform_action(act, img_w, img_h, cancel_event=cancel_event)
            except Exception as e:
                public, obs = {"action": action, "error": type(e).__name__}, f"error: {type(e).__name__}"
            extra = {}
            for k in ("text", "why", "x", "y", "x1", "y1", "x2", "y2", "button", "clicks",
                      "key", "keys", "direction", "amount", "seconds", "url", "app"):
                if k in act and act.get(k) is not None:
                    v = str(act[k])[:200] if k in ("text", "why", "url") else act[k]
                    extra[k] = v
            record = {"step": len(actions) + 1, "action": dict(public, **extra),
                      "observation": obs}
            actions.append(record)
            executed.append(record)
            check_detail = {k: v for k, v in public.items() if k not in ("text", "text_preview")}
            if "text" in act:
                check_detail["text_chars"] = len(str(act.get("text") or ""))
            pol.audit("agent_action", "allowed" if obs == "ok" else "error",
                      {"request": task[:80], **check_detail, "observation": str(obs)[:120]})
            if obs.startswith("error"):
                batch_ok = False
                consecutive_errors += 1
                break
            consecutive_errors = 0
            if obs == "cancelled" or (cancel_event is not None and cancel_event.is_set()):
                return _cancelled(task, actions, last_model, path)
            if cancel_event is not None:
                if cancel_event.wait(delay):
                    return _cancelled(task, actions, last_model, path)
            else:
                time.sleep(delay)
            if cancel_event is not None and cancel_event.is_set():
                return _cancelled(task, actions, last_model, path)
        last_new_actions = executed
        if not batch_ok:
            if consecutive_errors >= 4:
                obs = executed[-1]["observation"] if executed else "error"
                return {"ok": False, "intent": "computer_agent", "error_code": "AGENT_INPUT_FAILED",
                        "reply": _msg(task, f"Agent action failed repeatedly: {obs}",
                                      f"اجرای عمل عامل چند بار خطا داد: {obs}"),
                        "actions": actions, "steps": len(actions), "model": last_model,
                        "screenshot": path}
            continue
        if terminal is not None:
            if terminal["action"] == "done":
                reply = str(terminal.get("reply") or "").strip() or _msg(task, "Done.", "انجام شد.")
                return {"ok": True, "intent": "computer_agent", "done": True,
                        "reply": reply[:1200], "actions": actions, "steps": len(actions),
                        "model": last_model, "screenshot": path}
            reply = str(terminal.get("reply") or "").strip() or _msg(
                task, "Can you clarify?", "می‌شه دقیق‌تر بگی؟")
            return {"ok": True, "intent": "computer_agent", "asked": True,
                    "reply": reply[:1200], "actions": actions, "steps": len(actions),
                    "model": last_model, "screenshot": path}
    return {"ok": False, "intent": "computer_agent", "error_code": "AGENT_MAX_STEPS",
            "reply": _msg(task, f"I reached the step limit ({max_steps}). Say “continue” to keep going.",
                          f"به سقف مراحل ({max_steps}) رسیدم. بگو «ادامه بده» تا ادامه بدم."),
            "actions": actions, "steps": len(actions), "model": last_model, "screenshot": path}
