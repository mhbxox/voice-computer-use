"""Persistent runtime settings for the voice assistant (assistant.json)."""
from __future__ import annotations

import copy
import json
import os
import threading
import time
from pathlib import Path

CONFIG_PATH = Path(os.environ.get(
    "VOICE_ASSISTANT_CONFIG",
    str(Path.home() / ".config" / "voice-computer-use" / "assistant.json"),
))

WAKE_MODELS = ["hey_jarvis", "alexa", "hey_mycroft", "timer", "weather"]

DEFAULT_SETTINGS: dict = {
    "version": 1,
    "reply_language": "en",
    "wake_word": {
        "enabled": False,
        "engine": "openwakeword",
        "model": "hey_jarvis",
        "phrase": "hey jarvis",
        "threshold": 0.40,
        "cooldown_s": 2.0,
        "patience_frames": 1,
    },
    "auto_end": {
        "enabled": True,
        "silence_ms": 800,
        "initial_silence_ms": 6000,
        "min_speech_ms": 250,
        "max_duration_s": 20,
        "aggressiveness": 2,
    },
    "continuous_listen": True,
    "barge_in": True,
    "queue_max": 10,
    "tts": {
        "enabled": False,
        "engine": "auto",
        "voice": "auto",
        "rate": 0.0,
        "volume": 0.0,
    },
    "mouse_keyboard_voice": {
        "enabled": True,
    },
    "agent": {
        "enabled": True,
        "max_steps": 25,
        "action_delay_s": 0.25,
        "max_batch_actions": 6,
        "ask_timeout_s": 120,
        "model_timeout_s": 120,
        "model": "auto",
        "effort": "low",
        "max_image_width": 1600,
        "change_wait_s": 1.5,
        "stream_actions": True,
        "private_mode": "off",
        "use_atspi": True,
        "annotations_enabled": True,
        "safety": {
            "block_dangerous_keys": True,
            "protected_apps": [
                "bitwarden", "keepassxc", "keepassx", "keepass", "1password",
                "onepassword", "agilebits", "dashlane", "lastpass", "proton pass",
                "protonpass", "keeper", "enpass", "seahorse", "keychain",
                "keychainaccess", "gnome-keyring", "securityagent", "passwords",
            ],
        },
    },
    "game": {
        "screen_help_enabled": True,
        "assist_control_enabled": True,
        "max_steps": 4,
        "action_delay_s": 0.6,
        "model": "auto",
        "effort": "low",
    },
    "conversation": {
        "enabled": True,
        "memory_turns": 2,
    },
    "opencode": {
        "default_model": "deepseek",   # deepseek | muse | auto
        "default_effort": "auto",      # auto | low | medium | high | max
    },
    "brain": {
        "mode": "llm",                 # llm | legacy | off
        "understand_effort": "medium",
        "continuation_effort": "low",
        "max_rounds": 4,
        "timeout_s": 60,
        "presence_enabled": False,
    },
    "shortcuts": {
        "stop": "ctrl+alt+shift+s",
        "force_kill": "ctrl+alt+shift+k",
    },
    "ui": {
        "show_indicators": True,
    },
}

_LOCK = threading.RLock()
_CACHE: tuple[float, dict] | None = None


def _merge(base: dict, override: dict | None) -> dict:
    out = copy.deepcopy(base)
    if not isinstance(override, dict):
        return out
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _read_raw() -> dict:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_settings(force: bool = False) -> dict:
    global _CACHE
    with _LOCK:
        try:
            mtime = CONFIG_PATH.stat().st_mtime
        except OSError:
            mtime = 0.0
        if not force and _CACHE is not None and _CACHE[0] == mtime:
            return copy.deepcopy(_CACHE[1])
        cfg = _merge(DEFAULT_SETTINGS, _read_raw())
        _CACHE = (mtime, copy.deepcopy(cfg))
        return copy.deepcopy(cfg)


def save_settings(cfg: dict) -> bool:
    global _CACHE
    with _LOCK:
        try:
            cfg = _merge(DEFAULT_SETTINGS, cfg)
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = CONFIG_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, CONFIG_PATH)
            _CACHE = (CONFIG_PATH.stat().st_mtime, copy.deepcopy(cfg))
            return True
        except Exception:
            return False


def update_settings(patch: dict) -> dict:
    """Deep-merge patch into saved settings, save atomically, return new config."""
    with _LOCK:
        # force reread in case external edit changed file
        cfg = load_settings(force=True)
        cfg = _merge(cfg, patch)
        save_settings(cfg)
        return load_settings(force=True)


def get_path(path: str, default=None):
    cur = load_settings()
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def set_path(path: str, value) -> dict:
    parts = path.split(".")
    cfg = load_settings(force=True)
    cur = cfg
    for p in parts[:-1]:
        if not isinstance(cur.get(p), dict):
            cur[p] = {}
        cur = cur[p]
    cur[parts[-1]] = value
    save_settings(cfg)
    return load_settings(force=True)


def settings_mtime() -> float:
    try:
        return CONFIG_PATH.stat().st_mtime
    except OSError:
        return 0.0
