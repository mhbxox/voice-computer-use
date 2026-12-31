"""Planner layer (the assistant's "brain"): turns free-form voice commands into
a small JSON intent schema.  Two configurable backends:

  * local    — local Ollama model (default qwen2.5:3b)
  * opencode — OpenCode CLI with a chosen model (e.g. the same model as the agent)

Config file: ~/.config/voice-computer-use/planner.json
Override with env: VOICE_PLANNER_BACKEND=local|opencode
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import httpx

from voice_computer_use.voice.opencode_cli import find_opencode_exe

CONFIG_PATH = Path(os.environ.get(
    "VOICE_PLANNER_CONFIG",
    Path.home() / ".config" / "voice-computer-use" / "planner.json",
))

DEFAULT_CONFIG = {
    "backend": "local",
    "local": {
        "model": "qwen2.5:3b",
        "url": "http://127.0.0.1:11434",
        "timeout": 20.0,
    },
    "opencode": {
        "model": "opencode-go/deepseek-v4.1-flash",
        "timeout": 60.0,
    },
}

SYSTEM_PROMPT = """You are the planner for a voice assistant on Linux.
Convert the user's Persian/English command into ONE JSON object. Output JSON only, no text.

Allowed intents:
1. {"intent":"app_launch","app":"telegram|brave|obsidian|opencode|vscode"}
2. {"intent":"app_close","app":"telegram|brave|obsidian|opencode|vscode"}
3. {"intent":"web_search","query":"<search query>"}
4. {"intent":"telegram_search","chat":"<chat name>","word":"<word to find>"}
5. {"intent":"obsidian_create_note","title":"<note title>","folder":"<folder>"}
6. {"intent":"fs_write_file","name":"<file name>"}
7. {"intent":"opencode_send_prompt","prompt":"<text to send to OpenCode>","effort":"high|medium|low|null","model":"claude|null"}
8. {"intent":"window_control","action":"maximize|minimize|restore|fullscreen|unmaximize|unfullscreen","app":"telegram|brave|obsidian|opencode|vscode|null"}
9. {"intent":"window_snap","side":"left|right","app":"telegram|brave|obsidian|opencode|vscode|null"}
10. {"intent":"window_split","left_app":"telegram|brave|obsidian|opencode|vscode|null","right_app":"telegram|brave|obsidian|opencode|vscode|null"}
11. {"intent":"mouse_click","button":"left|right|middle","clicks":1|2,"x":null,"y":null}
12. {"intent":"mouse_scroll","direction":"up|down|left|right","amount":1}
13. {"intent":"mouse_move","where":"center|top left|top right|bottom left|bottom right|left|right|top|bottom","x":null,"y":null}
14. {"intent":"key_type","text":"<text to type>"}
15. {"intent":"key_press","key":"enter|escape|tab|backspace|delete|space|up|down|left|right|home|end|pageup|pagedown|f1..f12"}
16. {"intent":"key_combo","keys":"ctrl+c"}
17. {"intent":"doctor"}
18. {"intent":"unknown"}

Rules:
- Opening/bringing up an app: app_launch.
- Closing an app/window: app_close.
- Maximize/minimize/restore/fullscreen a window: window_control (app null means active window).
- Put one window on the left/right half of the screen: window_snap.
- Split the screen in two with two apps side by side: window_split (left/right app, null if unspecified).
- Search on the web / google / brave / internet: web_search.
- Search inside a Telegram private chat for a word: telegram_search.
- Creating a note in Obsidian: obsidian_create_note.
- Creating a file on disk: fs_write_file.
- Sending/telling/writing something to OpenCode: opencode_send_prompt.
- Mouse click/move/scroll or keyboard typing/key presses: mouse_* / key_* intents.
- Health report / doctor: doctor.
- Questions, greetings, chit-chat, general conversation: unknown (the assistant answers conversationally itself).
- If not clear, return {"intent":"unknown"}.
Examples:
"میخوام برم تلگرام" -> {"intent":"app_launch","app":"telegram"}
"وی اس کد رو ببند" -> {"intent":"app_close","app":"vscode"}
"وی اس کد رو بزرگ کن" -> {"intent":"window_control","action":"maximize","app":"vscode"}
"صفحه رو دو نیم کن" -> {"intent":"window_split","left_app":null,"right_app":null}
"وی اس کد رو بذار سمت چپ و تلگرام رو بذار سمت راست" -> {"intent":"window_split","left_app":"vscode","right_app":"telegram"}
"قیمت دلار رو سرچ کن" -> {"intent":"web_search","query":"قیمت دلار"}
"تو تلگرام پی وی مریم دنبال کلمه قبض بگرد" -> {"intent":"telegram_search","chat":"مریم","word":"قبض"}
"یه نوت با عنوان ایده‌ها بساز" -> {"intent":"obsidian_create_note","title":"ایده‌ها","folder":""}
"برو توی اوپن کد بهش بگو باگ رو درست کن" -> {"intent":"opencode_send_prompt","prompt":"باگ رو درست کن","effort":null,"model":null}
"راست کلیک کن" -> {"intent":"mouse_click","button":"right","clicks":1,"x":null,"y":null}
"اسکرول کن پایین" -> {"intent":"mouse_scroll","direction":"down","amount":1}
"تایپ کن سلام" -> {"intent":"key_type","text":"سلام"}
"Enter بزن" -> {"intent":"key_press","key":"enter"}
"ctrl+c بزن" -> {"intent":"key_combo","keys":"ctrl+c"}
"doctor" -> {"intent":"doctor"}
"""

ALLOWED_APPS = {"telegram", "brave", "obsidian", "opencode", "vscode"}
ALLOWED_INTENTS = {"app_launch", "app_close", "web_search", "telegram_search",
                   "obsidian_create_note", "fs_write_file", "opencode_send_prompt",
                   "window_control", "window_snap", "window_split",
                   "mouse_click", "mouse_scroll", "mouse_move", "key_type",
                   "key_press", "key_combo", "doctor", "unknown"}
WINDOW_ACTIONS = {"maximize", "minimize", "restore", "fullscreen",
                  "unmaximize", "unfullscreen", "unminimize"}


# ---------------------------------------------------------------- config
def _deep_merge(base: dict, override: dict) -> dict:
    out = json.loads(json.dumps(base))
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        if CONFIG_PATH.exists():
            cfg = _deep_merge(cfg, json.loads(CONFIG_PATH.read_text()))
    except Exception:
        pass
    if os.environ.get("VOICE_PLANNER_MODEL"):
        cfg["local"]["model"] = os.environ["VOICE_PLANNER_MODEL"]
    if os.environ.get("OLLAMA_URL"):
        cfg["local"]["url"] = os.environ["OLLAMA_URL"]
    if os.environ.get("VOICE_PLANNER_BACKEND"):
        cfg["backend"] = os.environ["VOICE_PLANNER_BACKEND"]
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
    tmp.replace(CONFIG_PATH)


def get_backend() -> str:
    b = load_config().get("backend", "local")
    return b if b in ("local", "opencode") else "local"


def set_backend(backend: str, model: str | None = None) -> dict:
    backend = backend.lower().strip()
    if backend not in ("local", "opencode"):
        raise ValueError("backend must be 'local' or 'opencode'")
    cfg = load_config()
    cfg["backend"] = backend
    if model:
        if "deepseek" in str(model).lower() and "pro" in str(model).lower():
            raise ValueError("DeepSeek Pro is not an allowed model")
        cfg[backend]["model"] = model
    save_config(cfg)
    return {"ok": True, "backend": backend, "model": cfg[backend]["model"]}


def set_model(backend: str, model: str) -> dict:
    return set_backend(backend, model=model)


# ---------------------------------------------------------------- helpers
def _parse_json_object(content: str) -> dict | None:
    """Extract the first JSON object from model text (handles fenced blocks)."""
    if not content:
        return None
    text = content.strip()
    # strip markdown fences
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch == "{":
            try:
                obj, _end = dec.raw_decode(text[i:])
                if isinstance(obj, dict):
                    return obj
            except Exception:
                continue
    return None


def _validate_plan(obj: dict | None) -> dict | None:
    if not isinstance(obj, dict):
        return None
    intent = obj.get("intent")
    if intent not in ALLOWED_INTENTS or intent == "unknown":
        return None
    strings = ("app", "query", "chat", "word", "title", "folder", "name", "prompt")
    for k in strings:
        if k in obj and obj[k] is not None and not isinstance(obj[k], str):
            obj[k] = str(obj[k])
    if intent in ("app_launch", "app_close"):
        app = (obj.get("app") or "").lower().strip()
        if app not in ALLOWED_APPS:
            return None
        obj["app"] = app
    if intent == "web_search" and not (obj.get("query") or "").strip():
        return None
    if intent == "telegram_search" and not ((obj.get("chat") or "").strip() and (obj.get("word") or "").strip()):
        return None
    if intent == "obsidian_create_note" and not (obj.get("title") or "").strip():
        obj["title"] = "یادداشت جدید"
    if intent == "fs_write_file" and not (obj.get("name") or "").strip():
        return None
    if intent == "opencode_send_prompt" and not (obj.get("prompt") or "").strip():
        return None
    if intent == "window_control":
        action = str(obj.get("action") or "").lower().strip()
        if action not in WINDOW_ACTIONS:
            return None
        app = str(obj.get("app") or "").lower().strip() or None
        if app and app not in ALLOWED_APPS:
            return None
        obj["action"], obj["app"] = action, app
    if intent == "window_snap":
        side = str(obj.get("side") or "").lower().strip()
        if side not in ("left", "right"):
            return None
        app = str(obj.get("app") or "").lower().strip() or None
        if app and app not in ALLOWED_APPS:
            return None
        obj["side"], obj["app"] = side, app
    if intent == "window_split":
        for k in ("left_app", "right_app"):
            app = str(obj.get(k) or "").lower().strip() or None
            if app and app not in ALLOWED_APPS:
                return None
            obj[k] = app
    if intent == "mouse_click":
        button = str(obj.get("button") or "left").lower().strip()
        if button not in ("left", "right", "middle"):
            return None
        try:
            clicks = int(obj.get("clicks") or 1)
        except Exception:
            clicks = 1
        if clicks not in (1, 2, 3):
            clicks = 1
        obj["button"], obj["clicks"] = button, clicks
        for k in ("x", "y"):
            v = obj.get(k)
            if v is not None:
                try:
                    obj[k] = float(v)
                except Exception:
                    return None
            else:
                obj[k] = None
    if intent == "mouse_scroll":
        direction = str(obj.get("direction") or "down").lower().strip()
        if direction not in ("up", "down", "left", "right", "بالا", "پایین", "چپ", "راست"):
            return None
        mapping = {"بالا": "up", "پایین": "down", "چپ": "left", "راست": "right"}
        obj["direction"] = mapping.get(direction, direction)
        try:
            obj["amount"] = max(1, min(10, int(obj.get("amount") or 1)))
        except Exception:
            obj["amount"] = 1
    if intent == "mouse_move":
        where = str(obj.get("where") or "center").lower().strip()
        if where not in ("center", "top left", "top right", "bottom left",
                         "bottom right", "left", "right", "top", "bottom"):
            return None
        obj["where"] = where
        for k in ("x", "y"):
            v = obj.get(k)
            if v is not None:
                try:
                    obj[k] = float(v)
                except Exception:
                    return None
            else:
                obj[k] = None
    if intent == "key_type" and not str(obj.get("text") or "").strip():
        return None
    if intent == "key_press":
        key = str(obj.get("key") or "").lower().strip()
        if not key:
            return None
        obj["key"] = key
    if intent == "key_combo":
        keys = str(obj.get("keys") or "").replace(" ", "").lower().strip()
        if not keys:
            return None
        obj["keys"] = keys
    return obj


def _plan_local(text: str, cfg: dict, timeout: float | None = None) -> dict | None:
    local = cfg.get("local", {})
    url = local.get("url", DEFAULT_CONFIG["local"]["url"]).rstrip("/")
    body = {
        "model": local.get("model", DEFAULT_CONFIG["local"]["model"]),
        "stream": False,
        "format": "json",
        "keep_alive": "2m",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
        "options": {"temperature": 0, "num_predict": 120},
    }
    try:
        r = httpx.post(f"{url}/api/chat", json=body,
                       timeout=float(timeout or local.get("timeout", 20.0)))
        r.raise_for_status()
        content = (r.json().get("message") or {}).get("content") or ""
    except Exception:
        return None
    return _validate_plan(_parse_json_object(content))


def _extract_opencode_text(stdout: str) -> str:
    """Extract assistant text from `opencode run --format json` event stream."""
    chunks: list[str] = []
    plain: list[str] = []
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("{"):
            try:
                ev = json.loads(line)
            except Exception:
                plain.append(line)
                continue
            if isinstance(ev, dict):
                part = ev.get("part") or {}
                if ev.get("type") == "text" and isinstance(part, dict):
                    t = part.get("text")
                    if isinstance(t, str):
                        chunks.append(t)
                elif isinstance(part, dict) and part.get("type") == "text":
                    t = part.get("text")
                    if isinstance(t, str):
                        chunks.append(t)
                elif ev.get("type") == "text" and isinstance(ev.get("text"), str):
                    chunks.append(ev["text"])
        else:
            plain.append(line)
    if chunks:
        return "\n".join(chunks)
    return "\n".join(plain)


def _plan_opencode(text: str, cfg: dict, timeout: float | None = None,
                   model: str | None = None, effort: str | None = None) -> dict | None:
    oc = cfg.get("opencode", {})
    resolved = None
    try:
        from voice_computer_use.voice import model_policy
        resolved = model_policy.resolve_task_model(model, effort, text)
    except Exception:
        resolved = None
    if resolved:
        model = resolved["model_id"]
        # Command execution should use the lowest (fastest) effort unless the user
        # explicitly overrode effort for this task.
        effort_val = effort or "low"
    else:
        model = model or oc.get("model") or DEFAULT_CONFIG["opencode"]["model"]
        effort_val = effort or "low"
    exe = find_opencode_exe()
    if not exe:
        return None
    prompt = (
        "You are a command classifier. Read the user's command and reply with ONLY a JSON "
        "object (no markdown, no prose) matching one of the schemas below.\n\n"
        + SYSTEM_PROMPT
        + "\nUser command: "
        + text
        + "\nJSON:"
    )
    cmd = [exe, "run", "--format", "json"]
    if model:
        cmd += ["--model", f"{model}#{effort_val}" if effort_val else model]
    try:
        from voice_computer_use.voice import computer_agent as _ca
        cmd += ["--session", _ca.get_or_create_session_id(), "--title", _ca.SESSION_TITLE]
    except Exception:
        pass
    cmd.append(prompt)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=float(timeout or oc.get("timeout", 60.0)))
    except Exception:
        return None
    if r.returncode != 0:
        return None
    content = _extract_opencode_text(r.stdout)
    obj = _parse_json_object(content)
    if obj is None:
        obj = _parse_json_object(r.stdout)
    return _validate_plan(obj)


# ---------------------------------------------------------------- public
def plan_command(text: str, timeout: float | None = None,
                 model: str | None = None, effort: str | None = None) -> dict | None:
    """Run the configured planner backend; returns a validated plan dict or None."""
    cfg = load_config()
    backend = cfg.get("backend", "local")
    if backend == "opencode":
        return _plan_opencode(text, cfg, timeout=timeout, model=model, effort=effort)
    return _plan_local(text, cfg, timeout=timeout)


def chat_reply(text: str, history: list[dict] | None = None,
               model: str | None = None, effort: str | None = None,
               backend: str | None = None) -> dict:
    """Conversational reply using the active brain backend + shared history."""
    from voice_computer_use.voice import memory
    hist = history if history is not None else memory.recent()
    cfg = load_config()
    b = backend or cfg.get("backend", "local")
    sys_prompt = (
        "You are a concise, friendly local voice assistant. Reply in English. "
        "Continue the conversation naturally using the provided history."
    )
    lines = [sys_prompt]
    for m in hist:
        who = "User" if m.get("role") == "user" else "Assistant"
        lines.append(f"{who}: {m.get('content', '')}")
    lines.append(f"User: {text}")
    prompt = "\n".join(lines)

    if b == "opencode":
        exe = find_opencode_exe()
        if exe:
            try:
                from voice_computer_use.voice import model_policy
                resolved = model_policy.resolve_task_model(model, effort, text)
                cmd = [exe, "run", "--format", "json", "--model",
                       f"{resolved['model_id']}#{resolved['effort']}"]
                try:
                    from voice_computer_use.voice import computer_agent as _ca
                    cmd += ["--session", _ca.get_or_create_session_id(), "--title", _ca.SESSION_TITLE]
                except Exception:
                    pass
                cmd.append(prompt)
                r = subprocess.run(cmd, capture_output=True, text=True,
                                   timeout=float(cfg.get("opencode", {}).get("timeout", 60.0)))
                if r.returncode == 0:
                    content = _extract_opencode_text(r.stdout).strip()
                    if content:
                        return {"ok": True, "text": content, "backend": "opencode",
                                "model": resolved["display"]}
            except Exception:
                pass
        # fall through to local chat model
    local = cfg.get("local", {})
    url = local.get("url", DEFAULT_CONFIG["local"]["url"]).rstrip("/")
    body = {
        "model": local.get("model", DEFAULT_CONFIG["local"]["model"]),
        "stream": False,
        "messages": [{"role": "system", "content": sys_prompt}]
        + [{"role": m.get("role", "user"), "content": m.get("content", "")} for m in hist]
        + [{"role": "user", "content": text}],
        "options": {"temperature": 0.4, "num_predict": 180},
    }
    try:
        r = httpx.post(f"{url}/api/chat", json=body,
                       timeout=float(local.get("timeout", 20.0)))
        r.raise_for_status()
        content = ((r.json().get("message") or {}).get("content") or "").strip()
        if content:
            return {"ok": True, "text": content, "backend": "local"}
    except Exception:
        pass
    return {"ok": False, "error_code": "CHAT_BACKEND_UNAVAILABLE"}


def backend_info() -> dict:
    cfg = load_config()
    b = cfg.get("backend", "local")
    return {"backend": b, "model": (cfg.get(b) or {}).get("model", ""),
            "config_path": str(CONFIG_PATH)}


def main(argv: list[str] | None = None) -> int:
    """CLI: planner.py [show | local [model] | opencode [model]]"""
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("show", "status"):
        print(json.dumps(backend_info(), ensure_ascii=False))
        return 0
    if args[0] in ("local", "opencode"):
        model = args[1] if len(args) > 1 else None
        print(json.dumps(set_backend(args[0], model=model), ensure_ascii=False))
        return 0
    print("usage: planner.py [show | local [model] | opencode [model]]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
