"""Tests for security.agent_guard (non-blocking safety guard)."""
import pytest

from voice_computer_use.security.agent_guard import (
    DEFAULT_DANGEROUS_KEYS,
    DEFAULT_PROTECTED_APPS,
    find_protected_windows,
    is_dangerous_key,
    is_protected_active,
    is_protected_app,
    normalize_combo,
)


# --- normalize_combo -------------------------------------------------------

def test_normalize_case_and_whitespace():
    assert normalize_combo("Alt+F4") == "alt+f4"
    assert normalize_combo("  ALT  +  F4  ") == "alt+f4"
    assert normalize_combo("ctrl + shift + w") == "ctrl+shift+w"


def test_normalize_order_independent():
    assert normalize_combo("F4+Alt") == normalize_combo("Alt+F4") == "alt+f4"
    assert normalize_combo("w+shift+ctrl") == normalize_combo("ctrl+shift+w")
    assert normalize_combo("Delete+Alt+Control") == "ctrl+alt+delete"


def test_normalize_aliases():
    assert normalize_combo("Control+W") == "ctrl+w"
    assert normalize_combo("Escape") == "esc"
    assert normalize_combo("esc") == "esc"
    assert normalize_combo("Shift+Del") == "shift+delete"
    assert normalize_combo("Shift+Delete") == "shift+delete"
    assert normalize_combo("Super+Q") == "super+q"
    assert normalize_combo("Meta+Q") == "super+q"


def test_normalize_empty_and_none_safe():
    assert normalize_combo("") == ""
    assert normalize_combo("   ") == ""
    assert normalize_combo(None) == ""  # type: ignore[arg-type]


# --- DEFAULT_DANGEROUS_KEYS ------------------------------------------------

def test_default_dangerous_keys_content():
    for key in (
        "alt+f4", "ctrl+w", "ctrl+q", "super+q", "super+w",
        "ctrl+shift+w", "ctrl+shift+q", "shift+delete",
        "ctrl+alt+delete", "ctrl+alt+backspace",
    ):
        assert key in DEFAULT_DANGEROUS_KEYS
    assert all(k == k.lower() for k in DEFAULT_DANGEROUS_KEYS)
    assert all(k == normalize_combo(k) for k in DEFAULT_DANGEROUS_KEYS)


# --- is_dangerous_key ------------------------------------------------------

@pytest.mark.parametrize("combo", [
    "alt+f4", "F4+Alt", "ALT+F4", "ctrl+w", "Control+Shift+W",
    "super+q", "shift+del", "ctrl+alt+delete", "ctrl+alt+backspace",
])
def test_is_dangerous_key_defaults(combo):
    assert is_dangerous_key(combo) is True


@pytest.mark.parametrize("combo", ["ctrl+a", "a", "alt+tab", "ctrl+s", "", None])
def test_is_dangerous_key_safe_keys(combo):
    assert is_dangerous_key(combo) is False  # type: ignore[arg-type]


def test_block_toggle_disables():
    off = {"agent": {"safety": {"block_dangerous_keys": False}}}
    assert is_dangerous_key("alt+f4", off) is False
    assert is_dangerous_key("ctrl+w", off) is False
    on = {"agent": {"safety": {"block_dangerous_keys": True}}}
    assert is_dangerous_key("alt+f4", on) is True


def test_custom_dangerous_keys_are_additions():
    cfg = {"agent": {"safety": {"dangerous_keys": ["ctrl+x", "Control+Shift+P"]}}}
    assert is_dangerous_key("ctrl+x", cfg) is True
    assert is_dangerous_key("ctrl+shift+p", cfg) is True
    # Defaults still apply alongside custom additions.
    assert is_dangerous_key("alt+f4", cfg) is True
    assert is_dangerous_key("ctrl+y", cfg) is False


def test_is_dangerous_key_none_settings_and_explicit_dict_safety():
    assert is_dangerous_key("alt+f4", None) is True
    assert is_dangerous_key("ctrl+a", {}) is False


# --- protected apps --------------------------------------------------------

def test_default_protected_apps_content():
    lowered = [a.lower() for a in DEFAULT_PROTECTED_APPS]
    for token in (
        "bitwarden", "keepassxc", "keepassx", "1password", "dashlane",
        "lastpass", "proton pass", "protonpass", "keeper", "enpass",
        "seahorse", "keychain", "gnome-keyring", "passwords",
    ):
        assert token in lowered


@pytest.mark.parametrize("app_id,title", [
    ("bitwarden", ""),
    ("", "Bitwarden - Vault"),
    ("org.keepassxc.KeePassXC", ""),
    ("", "1Password"),
    ("protonpass", ""),
    ("", "Proton Pass"),
    ("gnome-keyring-daemon", ""),
    ("com.dashlane", "Dashlane"),
])
def test_is_protected_app_matches(app_id, title):
    assert is_protected_app(app_id, title) is True


@pytest.mark.parametrize("app_id,title", [
    ("firefox", "Mozilla Firefox"),
    ("code", "main.py - VS Code"),
    ("", ""),
])
def test_is_protected_app_no_match(app_id, title):
    assert is_protected_app(app_id, title) is False


def test_is_protected_app_none_safe():
    assert is_protected_app(None, None) is False  # type: ignore[arg-type]
    assert is_protected_app() is False
    assert is_protected_app("bitwarden", None) is True  # type: ignore[arg-type]


def test_is_protected_app_custom_list():
    cfg = {"agent": {"safety": {"protected_apps": ["myvault"]}}}
    assert is_protected_app("myvault", "", cfg) is True
    assert is_protected_app("bitwarden", "", cfg) is False


def test_find_protected_windows():
    windows = [
        {"app_id": "firefox", "title": "GitHub"},
        {"app_id": "bitwarden", "title": "Vault"},
        {"title": "KeePassXC - Database"},
        {"class": "org.gnome.seahorse", "name": "Passwords and Keys"},
        {"app_id": "code", "title": "editor"},
        {},
        {"app_id": None, "title": None},
    ]
    found = find_protected_windows(windows)
    assert found == [windows[1], windows[2], windows[3]]


def test_find_protected_windows_empty_and_custom():
    assert find_protected_windows([]) == []
    assert find_protected_windows(None) == []  # type: ignore[arg-type]
    cfg = {"agent": {"safety": {"protected_apps": ["myvault"]}}}
    windows = [{"app_id": "myvault"}, {"app_id": "bitwarden"}]
    assert find_protected_windows(windows, cfg) == [windows[0]]


def test_is_protected_active():
    assert is_protected_active({"app_id": "bitwarden", "title": "Vault"}) is True
    assert is_protected_active({"title": "1Password"}) is True
    assert is_protected_active({"app_id": "firefox", "title": "News"}) is False
    assert is_protected_active({}) is False


def test_is_protected_active_none_safe():
    assert is_protected_active(None) is False
    assert is_protected_active(None, {"agent": {"safety": {}}}) is False
