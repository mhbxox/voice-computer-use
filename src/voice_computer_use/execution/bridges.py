"""Direct bridges (API/CLI/filesystem) shared by MCP server and orchestrator."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path
from urllib.parse import quote


def _slug(title: str) -> str:
    t = re.sub(r"[^\w\- ]", "", title).strip()
    return re.sub(r"\s+", " ", t) or "untitled"


def create_obsidian_note(vault_path: str, folder: str, title: str, content_md: str,
                         open_in_app: bool = True) -> dict:
    vault = Path(vault_path).expanduser()
    dest_dir = (vault / folder).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / (_slug(title) + ".md")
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
    return {"ok": True, "file_path": str(dest), "opened": opened}


def _write_file_allowed(dest: Path) -> bool:
    """Model-driven writes stay inside the user's home (or /tmp). System dirs
    and credential/config stores are always denied — screen text must never
    be able to talk the model into overwriting them."""
    try:
        resolved = dest.resolve()
    except Exception:
        return False
    home = Path.home().resolve()
    allowed_roots = [home, Path("/tmp").resolve()]
    denied_roots = [
        home / ".config", home / ".ssh", home / ".gnupg", home / ".local" / "share" / "keyrings",
        Path("/etc"), Path("/usr"), Path("/boot"), Path("/sys"), Path("/proc"),
        Path("/var"), Path("/bin"), Path("/sbin"), Path("/lib"),
    ]
    if any(resolved == d or d in resolved.parents for d in denied_roots):
        return False
    return any(resolved == r or r in resolved.parents for r in allowed_roots)


def write_file(path: str, content: str, overwrite: bool = False) -> dict:
    dest = Path(path).expanduser()
    if not _write_file_allowed(dest):
        return {"ok": False, "error_code": "PATH_NOT_ALLOWED", "path": str(dest)}
    if dest.exists() and not overwrite:
        return {"ok": False, "error_code": "ALREADY_EXISTS", "path": str(dest)}
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content, encoding="utf-8")
    return {"ok": True, "file_path": str(dest), "bytes_written": len(content.encode())}


ALLOWED_OPENCODE_MODELS = {
    "opencode-go/deepseek-v4.1-flash",
    "opencode-go/muse-ember-1.1",
}


def send_opencode_prompt(prompt: str, model: str | None = None, effort: str | None = None,
                         workdir: str | None = None, timeout_seconds: int = 600,
                         cancel_event=None) -> dict:
    if model and "deepseek" in str(model).lower() and "pro" in str(model).lower():
        return {"ok": False, "error_code": "MODEL_NOT_ALLOWED", "model": model}
    if model and model not in ALLOWED_OPENCODE_MODELS:
        # keep explicit unsupported model rejected to honor the 2-model allowlist
        return {"ok": False, "error_code": "MODEL_NOT_ALLOWED", "model": model}
    try:
        from voice_computer_use.voice.opencode_cli import find_opencode_exe
        exe = find_opencode_exe() or "opencode"
    except Exception:
        exe = "opencode"
    cmd = [exe, "run"]
    if model:
        cmd += ["--model", f"{model}#{effort}" if effort else model]
    cmd.append(prompt)
    try:
        timeout_s = float(timeout_seconds or 600)
    except Exception:
        timeout_s = 600.0
    try:
        proc = subprocess.Popen(cmd, cwd=workdir or None, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, start_new_session=True)
    except OSError as e:
        return {"ok": False, "error_code": "OPENCODE_PROMPT_FAILED", "detail": str(e)[:300]}
    out, err_text = "", ""
    cancelled = False
    timed_out = False

    def _kill_tree():
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except Exception:
            pass
        try:
            proc.kill()
        except Exception:
            pass

    deadline = time.monotonic() + timeout_s
    while True:
        try:
            out, err_text = proc.communicate(timeout=0.15)
            break
        except subprocess.TimeoutExpired:
            if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
                cancelled = True
                _kill_tree()
                try:
                    out, err_text = proc.communicate(timeout=5)
                except Exception:
                    out, err_text = out or "", err_text or ""
                break
            try:
                from voice_computer_use.security import policy as _pol
                kill_on = _pol.kill_active()
            except Exception:
                kill_on = False
            if kill_on:
                cancelled = True
                _kill_tree()
                try:
                    out, err_text = proc.communicate(timeout=5)
                except Exception:
                    out, err_text = out or "", err_text or ""
                break
            if time.monotonic() > deadline:
                timed_out = True
                _kill_tree()
                try:
                    out, err_text = proc.communicate(timeout=5)
                except Exception:
                    out, err_text = out or "", err_text or ""
                break
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error_code": "OPENCODE_PROMPT_FAILED", "detail": str(e)[:300]}
    if cancelled:
        if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
            code = "CANCELLED"
        else:
            code = "KILL_SWITCH_ACTIVE"
        return {"ok": False, "error_code": code, "returncode": proc.returncode,
                "response_preview": (out or "").strip()[:2000],
                "stderr_tail": (err_text or "")[-500:]}
    if timed_out:
        return {"ok": False, "error_code": "TIMEOUT", "returncode": proc.returncode}
    return {"ok": proc.returncode == 0, "returncode": proc.returncode,
            "response_preview": (out or "").strip()[:2000],
            "stderr_tail": (err_text or "")[-500:]}


def open_url(url: str) -> dict:
    """Open a URL in the user's default browser (Brave)."""
    try:
        subprocess.Popen(["brave-browser", url], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        return {"ok": True, "url": url}
    except OSError as e:
        return {"ok": False, "error_code": "OPEN_URL_FAILED", "detail": str(e)}


APP_WINDOW_QUERIES = {
    "org.telegram.desktop.desktop": ["org.telegram.desktop"],
    "md.obsidian.Obsidian.desktop": ["md.obsidian.obsidian"],
    "com.brave.Browser.desktop": ["brave-browser", "com.brave.browser"],
    "brave-browser.desktop": ["brave-browser", "com.brave.browser"],
    "com.microsoft.VSCode.desktop": ["com.microsoft.vscode"],
    "ai.opencode.desktop.desktop": ["ai.opencode.desktop"],
    "opencode-desktop.desktop": ["ai.opencode.desktop"],
}


def _window_queries(desktop_id: str) -> list[str]:
    did = (desktop_id or "").strip()
    if did in APP_WINDOW_QUERIES:
        return APP_WINDOW_QUERIES[did]
    base = did.removesuffix(".desktop").lower()
    return [base] if base else []


def activate_app_window(desktop_id: str) -> dict:
    """Raise/focus an already-open app window via the COSMIC compositor."""
    try:
        from voice_computer_use.execution import cosmic_windows
        queries = _window_queries(desktop_id)
        if not queries:
            return {"ok": False, "error_code": "NO_WINDOW_QUERIES"}
        return cosmic_windows.activate_window(queries)
    except Exception as e:
        return {"ok": False, "error_code": "WINDOW_ACTIVATE_FAILED", "detail": str(e)}


def close_app(desktop_id: str, all_matches: bool = True) -> dict:
    """Close existing window(s) of an app via the COSMIC compositor."""
    try:
        from voice_computer_use.execution import cosmic_windows
        queries = _window_queries(desktop_id)
        if not queries:
            return {"ok": False, "error_code": "NO_WINDOW_QUERIES"}
        return cosmic_windows.close_windows(queries, all_matches=all_matches)
    except Exception as e:
        return {"ok": False, "error_code": "WINDOW_CLOSE_FAILED", "detail": str(e)}


def launch_app(desktop_id: str) -> dict:
    """Activate an existing window if the app is open, else launch it."""
    act = activate_app_window(desktop_id)
    if act.get("ok"):
        remember_window(act.get("identifier", ""), act.get("app_id", ""), act.get("title", ""))
        return {"ok": True, "launched": desktop_id, "activated": True,
                "window": {"app_id": act.get("app_id", ""), "title": act.get("title", ""),
                           "identifier": act.get("identifier", "")}}
    try:
        subprocess.Popen(["gtk-launch", desktop_id], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True, "launched": desktop_id, "activated": False}
    except OSError as e:
        return {"ok": False, "error_code": "LAUNCH_FAILED", "detail": str(e)}


RECENT_WINDOWS_FILE = Path.home() / ".local/state/voice-computer-use/recent_windows.json"


def remember_window(identifier: str = "", app_id: str = "", title: str = "") -> None:
    if not (identifier or app_id):
        return
    rec = {"identifier": identifier or "", "app_id": app_id or "", "title": title or ""}
    try:
        data = json.loads(RECENT_WINDOWS_FILE.read_text()) if RECENT_WINDOWS_FILE.exists() else []
        if not isinstance(data, list):
            data = []
    except Exception:
        data = []
    data = [x for x in data if isinstance(x, dict) and (
        (identifier and x.get("identifier") != identifier) or
        (not identifier and x.get("app_id") != app_id))]
    data.insert(0, rec)
    try:
        RECENT_WINDOWS_FILE.parent.mkdir(parents=True, exist_ok=True)
        RECENT_WINDOWS_FILE.write_text(json.dumps(data[:10], ensure_ascii=False))
    except Exception:
        pass


def recent_windows() -> list[dict]:
    try:
        data = json.loads(RECENT_WINDOWS_FILE.read_text())
        return data if isinstance(data, list) else []
    except Exception:
        return []


def manage_app(desktop_id: str | None, action: str) -> dict:
    """Maximize/minimize/restore/fullscreen a named app window or the active one."""
    try:
        from voice_computer_use.execution import cosmic_windows
        if desktop_id:
            queries = _window_queries(desktop_id)
            if not queries:
                return {"ok": False, "error_code": "NO_WINDOW_QUERIES"}
        else:
            queries = []
        r = cosmic_windows.manage_window(queries, action)
        if r.get("ok"):
            remember_window(r.get("identifier", ""), r.get("app_id", ""), r.get("title", ""))
        return r
    except Exception as e:
        return {"ok": False, "error_code": "WINDOW_ACTION_FAILED", "detail": str(e)[:200]}


def active_window() -> dict | None:
    try:
        from voice_computer_use.execution import cosmic_windows
        return cosmic_windows.active_window()
    except Exception:
        return None


def list_windows() -> list[dict]:
    try:
        from voice_computer_use.execution import cosmic_windows
        return cosmic_windows.list_windows()
    except Exception:
        return []


def snap_window(queries: list[str], side: str) -> dict:
    """Snap a window (matched by raw queries/identifier) to left/right half."""
    try:
        from voice_computer_use.execution import window_snap
        return window_snap.snap_window(queries, side)
    except Exception as e:
        return {"ok": False, "error_code": "SNAP_FAILED", "detail": str(e)[:200]}


def snap_app(desktop_id: str | None, side: str) -> dict:
    """Snap a named app (or the active window when desktop_id is None)."""
    queries: list[str] = []
    if desktop_id:
        queries = _window_queries(desktop_id)
        if not queries:
            return {"ok": False, "error_code": "NO_WINDOW_QUERIES"}
    else:
        act = active_window()
        if not act:
            return {"ok": False, "error_code": "NO_ACTIVE_WINDOW"}
        ident = act.get("identifier") or act.get("app_id") or ""
        if not ident:
            return {"ok": False, "error_code": "NO_ACTIVE_WINDOW"}
        queries = [ident]
    r = snap_window(queries, side)
    if r.get("ok"):
        remember_window(r.get("identifier", ""), r.get("app_id", ""), r.get("title", ""))
    return r


def find_obsidian_vault() -> str | None:
    """Find a vault by locating .obsidian dirs under ~/Documents (bounded depth)."""
    base = Path.home() / "Documents"
    hits = []
    for p in base.rglob(".obsidian"):
        hits.append(str(p.parent))
        if len(hits) >= 5:
            break
    return hits[0] if hits else None
