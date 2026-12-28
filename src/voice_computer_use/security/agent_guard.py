"""Non-blocking safety guard for the computer-use agent/planner.

This module only *classifies* key combos and windows. It never prompts for
approval/confirmation, never blocks on input, and has no side effects at
import time.

Settings (read via ``voice_computer_use.config.settings``, i.e. the
``assistant.json`` config; tests isolate it via ``tests/conftest.py``):

- ``agent.safety.block_dangerous_keys`` (bool, default ``True``) --
  when ``False``, :func:`is_dangerous_key` always returns ``False``.
- ``agent.safety.dangerous_keys`` (list[str], optional) -- extra key combos
  treated as dangerous in addition to :data:`DEFAULT_DANGEROUS_KEYS`.
- ``agent.safety.protected_apps`` (list[str], optional) -- tokens matched
  (case-insensitive substring) against app id/title; when absent the
  :data:`DEFAULT_PROTECTED_APPS` list is used.

Passing ``settings={...}`` explicitly (a full config dict, or one containing
an ``agent.safety`` / top-level ``safety`` section) overrides the loaded
config for that call.
"""
from __future__ import annotations

from voice_computer_use.config import settings as S

_ALIASES = {
    "control": "ctrl",
    "ctl": "ctrl",
    "escape": "esc",
    "del": "delete",
    "return": "enter",
    "spacebar": "space",
    "option": "alt",
    "opt": "alt",
    "win": "super",
    "windows": "super",
    "meta": "super",
    "cmd": "super",
    "command": "super",
    "os": "super",
    "superkey": "super",
    "page_up": "pageup",
    "page_down": "pagedown",
    "prior": "pageup",
    "next": "pagedown",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "bspace": "backspace",
    "caps_lock": "capslock",
    "capslock": "capslock",
    "scroll_lock": "scrolllock",
    "num_lock": "numlock",
}

# Canonical modifier order: ctrl < alt < shift < super, then any other keys.
_MODIFIER_RANK = {"ctrl": 0, "alt": 1, "shift": 2, "super": 3}


def _canonical_part(part: str) -> str:
    p = part.strip().lower().replace(" ", "").replace("_", "")
    # Alias lookup also tolerates the underscore spellings above.
    if p in _ALIASES:
        return _ALIASES[p]
    underscored = part.strip().lower().replace(" ", "_")
    return _ALIASES.get(underscored, p)


def normalize_combo(combo: str) -> str:
    """Return the canonical form of a key combo.

    Lowercases, strips whitespace around ``+``, maps aliases
    (``control``->``ctrl``, ``escape``->``esc``, ``del``->``delete``, ...),
    and orders parts canonically (modifiers ``ctrl, alt, shift, super``
    first, remaining keys after), so ``F4+Alt``, ``Alt+F4`` and
    `` Alt + F4 `` all normalize to ``alt+f4``.
    """
    if not combo or not isinstance(combo, str):
        return ""
    parts: list[str] = []
    if "+" in combo:
        chunks = combo.split("+")
    else:
        chunks = combo.split()
        if len(chunks) == 1 and "-" in combo.strip():
            # e.g. "ctrl-alt-delete" as a single joined token.
            chunks = combo.strip().split("-")
    for chunk in chunks:
        for piece in chunk.split():
            canon = _canonical_part(piece)
            if canon:
                parts.append(canon)
    # Dedupe, keeping first occurrence.
    seen: set[str] = set()
    unique = [p for p in parts if not (p in seen or seen.add(p))]
    modifiers = sorted(
        (p for p in unique if p in _MODIFIER_RANK),
        key=_MODIFIER_RANK.__getitem__,
    )
    keys = sorted(p for p in unique if p not in _MODIFIER_RANK)
    return "+".join(modifiers + keys)


# Includes Freefall's window/tab closing and run/lock combos (MIT; adapted
# from src/freefall/safety/gate.py WINDOWS_* / CLOSE_COMBOS); see
# THIRD_PARTY_NOTICES.md.
DEFAULT_DANGEROUS_KEYS: set[str] = {
    normalize_combo(k)
    for k in (
        "alt+f4",
        "ctrl+f4",
        "ctrl+w",
        "ctrl+q",
        "super+q",
        "super+w",
        "super+l",
        "super+r",
        "ctrl+shift+w",
        "ctrl+shift+q",
        "ctrl+shift+delete",
        "shift+delete",
        "ctrl+alt+delete",
        "ctrl+alt+backspace",
    )
}

# Password manager / credential app names and bundle ids (adapted from
# Freefall's PasswordManagers bundle id + name lists, MIT; see
# THIRD_PARTY_NOTICES.md). Matching is token substring on raw and
# punctuation-squashed text.
DEFAULT_PROTECTED_APPS: list[str] = list(
    dict.fromkeys(
        t.lower()
        for t in (
            "bitwarden",
            "keepassxc",
            "keepassx",
            "keepass",
            "1password",
            "onepassword",
            "agilebits",
            "dashlane",
            "lastpass",
            "proton pass",
            "protonpass",
            "keeper",
            "enpass",
            "seahorse",
            "keychain",
            "keychainaccess",
            "gnome-keyring",
            "securityagent",
            "passwords",
        )
    )
)


def _resolve(settings: dict | None) -> dict:
    if isinstance(settings, dict):
        return settings
    try:
        cfg = S.load_settings()
    except Exception:
        return {}
    return cfg if isinstance(cfg, dict) else {}


def _safety(settings: dict | None) -> dict:
    cfg = _resolve(settings)
    agent = cfg.get("agent")
    if isinstance(agent, dict) and isinstance(agent.get("safety"), dict):
        return agent["safety"]  # type: ignore[return-value]
    if isinstance(cfg.get("safety"), dict):
        return cfg["safety"]
    if any(k in cfg for k in ("block_dangerous_keys", "dangerous_keys", "protected_apps")):
        return cfg
    return {}


def is_dangerous_key(combo: str, settings: dict | None = None) -> bool:
    """True if *combo* is dangerous and blocking is enabled.

    Reads ``agent.safety.block_dangerous_keys`` (default True; False disables
    the check entirely) and ``agent.safety.dangerous_keys`` (optional list of
    additional dangerous combos, normalized before matching).
    """
    normalized = normalize_combo(combo or "")
    if not normalized:
        return False
    safety = _safety(settings)
    enabled = safety.get("block_dangerous_keys", True)
    if enabled is False or enabled == 0 or (
        isinstance(enabled, str) and enabled.strip().lower() in ("false", "no", "off", "0")
    ):
        return False
    if normalized in DEFAULT_DANGEROUS_KEYS:
        return True
    extra = safety.get("dangerous_keys")
    if isinstance(extra, str):
        extra = [extra]
    if isinstance(extra, (list, tuple, set)):
        return any(normalized == normalize_combo(str(k)) for k in extra if k)
    return False


def _protected_tokens(settings: dict | None) -> list[str]:
    configured = _safety(settings).get("protected_apps")
    if isinstance(configured, str):
        configured = [configured]
    if not isinstance(configured, (list, tuple, set)):
        configured = DEFAULT_PROTECTED_APPS
    tokens = [str(t).strip().lower() for t in configured if str(t).strip()]
    return tokens


def _squash(text: str) -> str:
    """Lowercase letters/digits only (Freefall PasswordManagers.squash idea)."""
    return "".join(ch for ch in (text or "").lower() if ch.isalnum())


def _matches(text: str, tokens: list[str]) -> bool:
    haystack = (text or "").lower()
    if not haystack.strip():
        return False
    squashed = _squash(haystack)
    for tok in tokens:
        if tok in haystack:
            return True
        stok = _squash(tok)
        if stok and stok in squashed:
            return True
    return False


def is_protected_app(app_id: str = "", title: str = "", settings: dict | None = None) -> bool:
    """True if any protected token (``agent.safety.protected_apps``, default
    :data:`DEFAULT_PROTECTED_APPS`) is a case-insensitive substring of
    ``f"{app_id} {title}"``. ``None`` values are treated as empty."""
    return _matches(f"{app_id or ''} {title or ''}", _protected_tokens(settings))


_WINDOW_FIELDS = ("app_id", "appId", "appid", "title", "class", "window_class", "name", "wm_class", "app")


def _window_text(window) -> str:
    if isinstance(window, str):
        return window
    if not isinstance(window, dict):
        return ""
    return " ".join(str(window[k]) for k in _WINDOW_FIELDS if window.get(k) is not None)


def find_protected_windows(windows: list[dict], settings: dict | None = None) -> list[dict]:
    """Return the subset of *windows* (dicts) matching protected apps via
    their ``app_id``/``title``/``class``/``name`` (and similar) fields."""
    if not windows:
        return []
    tokens = _protected_tokens(settings)
    return [w for w in windows if _matches(_window_text(w), tokens)]


def is_protected_active(active: dict | None, settings: dict | None = None) -> bool:
    """True if the *active* window dict (or ``None``) is a protected app."""
    if not active:
        return False
    return _matches(_window_text(active), _protected_tokens(settings))
