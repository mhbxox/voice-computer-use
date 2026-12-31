"""Resolve the real OpenCode CLI binary reliably.

GUI/session launchers (COSMIC desktop, systemd user services, the floating
panel, the wake-word daemon) often start with a much smaller PATH than an
interactive zsh shell.  OpenCode installs itself into ``~/.opencode/bin`` and
normally adds that directory from ``~/.zshrc`` only.  If we blindly call
``shutil.which("opencode")`` from such a process we can pick up an unrelated
``/usr/bin/opencode`` (for example the ``opencode-rune`` binary), which exits
0 without producing events and turns every vision request into VISION_EMPTY.

Search order:
1. ``VOICE_OPENCODE_BIN`` then ``OPENCODE_BIN`` (explicit executable override)
2. ``~/.opencode/bin/opencode`` (official installer location)
3. ``~/.local/bin/opencode``
4. ``~/.bun/bin/opencode``
5. ``/usr/local/bin/opencode``
6. ``shutil.which("opencode")`` fallback
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

_ENV_OVERRIDES = ("VOICE_OPENCODE_BIN", "OPENCODE_BIN")


def _is_executable_file(path: Path) -> bool:
    try:
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False


def find_opencode_exe() -> str | None:
    """Return the path of the OpenCode CLI to execute, or None if missing."""
    for env_name in _ENV_OVERRIDES:
        raw = (os.environ.get(env_name) or "").strip()
        if raw:
            candidate = Path(raw).expanduser()
            if _is_executable_file(candidate):
                return str(candidate)

    home = Path.home()
    candidates = [
        home / ".opencode" / "bin" / "opencode",
        home / ".local" / "bin" / "opencode",
        home / ".bun" / "bin" / "opencode",
        Path("/usr/local/bin/opencode"),
    ]
    seen: set[str] = set()
    for candidate in candidates:
        text = str(candidate)
        if text in seen:
            continue
        seen.add(text)
        if _is_executable_file(candidate):
            return text

    found = shutil.which("opencode")
    return found or None
