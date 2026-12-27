"""Skydive-style free-form desktop computer-use agent.

Every free-form request that isn't handled by a fast rule goes here:
screenshot -> vision model (OpenCode DeepSeek/Muse) -> one JSON action ->
portal/uinput execution -> fresh screenshot -> repeat until done/ask/limits.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from voice_computer_use.config import settings as S
from voice_computer_use.security import policy as pol
from voice_computer_use.voice import memory as mem
from voice_computer_use.voice import vision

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
    res = a.get("result")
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
        f"User-facing messages (ask/done) must be in {lang}; keep JSON field and action names English.\n\n"
        f"User request:\n{task}\n"
        + extra
        + (f"Active window: {win}\n" if win else "Active window: unknown\n")
        + f"Screenshot pixel size: {w}x{h}. Coordinates are pixels in THIS screenshot (top-left 0,0).\n"
        + (f"{hist_block}" if hist_block else "")
        + f"Actions already executed:\n{acts}\n\n"
        "Return ONLY ONE JSON object (no markdown fences, no prose) for the single next action:\n"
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
        '{"action":"ask","reply":"question to the user (clarification or confirmation before risky action)"}\n'
        '{"action":"done","reply":"short final answer in ' + lang + '"}\n\n'
        "Rules:\n"
        "- Do the task yourself: plan from the screenshot, act, then inspect the fresh screenshot.\n"
        "- Click inside the target app/window; never click the assistant's own floating pill/orb overlay "
        "(small dark capsule with an orange orb near the top center) unless the task is about it.\n"
        "- If the needed app/window isn't visible, use launch_app or hotkey alt+tab first, or click its dock icon.\n"
        "- To message/search in an app: click the search/chat field, type the text, press enter, then inspect "
        "results and click the right item. Verify the right chat/contact matches before typing.\n"
        "- Use keyboard shortcuts when reliable (ctrl+l address bar, ctrl+f find, ctrl+a select all, etc.).\n"
        "- Scroll to reach off-screen items; wait briefly when an app is loading.\n"
        "- Before irreversible/sensitive actions (sending a message/post, deleting, purchasing, changing "
        "account/permissions), use ask for a brief confirmation unless the user's request already explicitly "
        "ordered that exact action. If unsure/ambiguous or stuck, use ask.\n"
        "- When the goal is complete (or the question is answered), return done with a short reply.\n"
        "- Never invent coordinates outside the screenshot. One action per response."
    )


def parse_action(text: str) -> dict | None:
    raw = (text or "").strip()
    if not raw:
        return None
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
    for cand in candidates:
        try:
            obj = json.loads(cand) if isinstance(cand, str) else cand
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get("action") in AGENT_ACTIONS:
            return obj
    return None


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
    delay = max(0.1, min(2.0, float(acfg.get("action_delay_s", 0.35) or 0.35)))
    timeout = float(acfg.get("model_timeout_s", 120) or 120)
    model_choice = ((model_override or {}).get("model") or acfg.get("model") or "auto")
    effort = ((model_override or {}).get("effort") or acfg.get("effort") or "low")
    if str(model_choice).lower() == "auto":
        model_choice = None
    if str(effort).lower() == "auto":
        effort = None

    history = _history_text(mem.recent(turns=2))
    actions: list[dict] = list(prior_actions or [])
    last_model = None
    path = None
    _progress("acting")
    consecutive_errors = 0
    for step in range(max_steps):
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
        prompt = system_prompt(task, (img_w, img_h), active, history, actions,
                               extra_context=extra_context)
        r = vision._run_opencode(prompt, path, model=model_choice, effort=effort,
                                 timeout=timeout, cancel_event=cancel_event)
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
        last_model = r.get("model")
        text = (r.get("text") or "").strip()
        act = parse_action(text)
        if not act:
            if text:
                return {"ok": True, "intent": "computer_agent", "done": True,
                        "reply": text[:1000], "actions": actions, "steps": len(actions),
                        "model": last_model, "screenshot": path}
            return {"ok": False, "intent": "computer_agent", "error_code": "AGENT_EMPTY",
                    "reply": _msg(task, "Computer-use agent returned an empty response.",
                                  "پاسخ مدل عامل خالی بود."),
                    "actions": actions, "steps": len(actions), "model": last_model,
                    "screenshot": path}
        action = act["action"]
        if action == "done":
            reply = str(act.get("reply") or "").strip() or _msg(task, "Done.", "انجام شد.")
            return {"ok": True, "intent": "computer_agent", "done": True,
                    "reply": reply[:1200], "actions": actions, "steps": len(actions),
                    "model": last_model, "screenshot": path}
        if action == "ask":
            reply = str(act.get("reply") or "").strip() or _msg(
                task, "Can you clarify?", "می‌شه دقیق‌تر بگی؟")
            return {"ok": True, "intent": "computer_agent", "asked": True,
                    "reply": reply[:1200], "actions": actions, "steps": len(actions),
                    "model": last_model, "screenshot": path}
        if cancel_event is not None and cancel_event.is_set():
            return _cancelled(task, actions, last_model, path)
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
        actions.append({"step": step + 1, "action": dict(public, **extra),
                        "observation": obs})
        check_detail = {k: v for k, v in public.items() if k not in ("text", "text_preview")}
        if "text" in act:
            check_detail["text_chars"] = len(str(act.get("text") or ""))
        pol.audit("agent_action", "allowed" if obs == "ok" else "error",
                  {"request": task[:80], **check_detail, "observation": str(obs)[:120]})
        if obs.startswith("error"):
            consecutive_errors += 1
            if consecutive_errors >= 4:
                return {"ok": False, "intent": "computer_agent", "error_code": "AGENT_INPUT_FAILED",
                        "reply": _msg(task, f"Agent action failed repeatedly: {obs}",
                                      f"اجرای عمل عامل چند بار خطا داد: {obs}"),
                        "actions": actions, "steps": len(actions), "model": last_model,
                        "screenshot": path}
        else:
            consecutive_errors = 0
        if cancel_event is not None:
            if cancel_event.wait(delay):
                return _cancelled(task, actions, last_model, path)
        else:
            time.sleep(delay)
        if cancel_event is not None and cancel_event.is_set():
            return _cancelled(task, actions, last_model, path)
    return {"ok": False, "intent": "computer_agent", "error_code": "AGENT_MAX_STEPS",
            "reply": _msg(task, f"I reached the step limit ({max_steps}). Say “continue” to keep going.",
                          f"به سقف مراحل ({max_steps}) رسیدم. بگو «ادامه بده» تا ادامه بدم."),
            "actions": actions, "steps": len(actions), "model": last_model, "screenshot": path}
