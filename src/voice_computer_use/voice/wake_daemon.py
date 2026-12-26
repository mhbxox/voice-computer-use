"""Always-listening offline wake-word daemon (openWakeWord + hey_jarvis etc).

Runs independently of the floating panel (systemd user service or spawned).
On detection it sends {"cmd":"wake_trigger"} to panel.sock; if the panel is
closed it launches scripts/launch_panel.sh --start-listening.
"""
from __future__ import annotations

import json
import os
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from voice_computer_use.config import settings as S

STATE_DIR = Path.home() / ".local/state/voice-computer-use"
WAKE_SOCK = STATE_DIR / "wake.sock"
PANEL_SOCK = STATE_DIR / "panel.sock"
PID_FILE = STATE_DIR / "wake.pid"
LOG_FILE = Path("/tmp/opencode/wake-daemon.log")
PROJECT_DIR = Path(__file__).resolve().parents[3]
LAUNCH_PANEL = PROJECT_DIR / "scripts" / "launch_panel.sh"

_paused_reasons: set[str] = set()
_state_lock = threading.RLock()
_stop = False
_current_model = ""


def _log(msg: str) -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
    except Exception:
        pass


def _load_ow_model(model_key: str):
    import openwakeword
    import openwakeword.model as ow_model_mod
    from openwakeword import models as ow_models
    # installed openwakeword exposes models dict (0.4.x) or MODELS (newer)
    table = getattr(openwakeword, "models", None) or getattr(openwakeword, "MODELS", None) or {}
    if model_key not in table:
        raise RuntimeError(f"wake model {model_key!r} not installed; available={sorted(table)}")
    path = table[model_key].get("model_path")
    if not path or not Path(path).exists():
        raise RuntimeError(f"wake model path missing for {model_key}: {path}")
    try:
        return ow_model_mod.Model(wakeword_model_paths=[path])
    except TypeError:
        # newer openwakeword API
        return ow_model_mod.Model(wakeword_models=[path])


def _prediction_score(scores: dict) -> float:
    if not isinstance(scores, dict) or not scores:
        return 0.0
    try:
        return max(float(v) for v in scores.values())
    except Exception:
        return 0.0


def _panel_send(payload: dict, timeout: float = 0.6) -> dict | None:
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(str(PANEL_SOCK))
        try:
            s.sendall((json.dumps(payload) + "\n").encode())
            data = s.recv(512).decode(errors="ignore").strip()
            try:
                return json.loads(data) if data.startswith("{") else {"ok": True, "raw": data}
            except Exception:
                return {"ok": True, "raw": data}
        finally:
            s.close()
    except Exception:
        return None


def _launch_panel() -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        with open("/tmp/opencode/panel-launch.log", "ab") as lf:
            subprocess.Popen(["setsid", str(LAUNCH_PANEL), "--start-listening"],
                             stdout=lf, stderr=lf, stdin=subprocess.DEVNULL,
                             start_new_session=True, env=env, close_fds=True)
        _log("panel not running; launched launch_panel.sh --start-listening")
    except Exception as e:
        _log(f"launch panel failed: {e}")


def _trigger_panel() -> None:
    resp = _panel_send({"cmd": "wake_trigger"})
    if resp is None:
        _launch_panel()
    else:
        _log(f"wake trigger -> {resp}")


def wake_control(payload: dict, timeout: float = 0.6) -> dict | None:
    """Client helper for the panel/other local processes to control wake daemon."""
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(str(WAKE_SOCK))
        try:
            s.sendall((json.dumps(payload) + "\n").encode())
            data = s.recv(1024).decode(errors="ignore").strip()
            return json.loads(data) if data.startswith("{") else {"ok": True, "raw": data}
        finally:
            s.close()
    except Exception:
        return None


def _control_socket_send(cmd: str, **extra) -> dict | None:
    payload = {"cmd": cmd, **extra}
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(0.5)
        s.connect(str(WAKE_SOCK))
        try:
            s.sendall((json.dumps(payload) + "\n").encode())
            data = s.recv(1024).decode(errors="ignore").strip()
            return json.loads(data) if data.startswith("{") else {"ok": True, "raw": data}
        finally:
            s.close()
    except Exception:
        return None


def is_running() -> bool:
    try:
        pid = int(PID_FILE.read_text().strip())
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def ensure_running(wait: float = 1.5) -> bool:
    if is_running():
        return True
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.setdefault("PYTHONPATH", str(PROJECT_DIR / "src"))
        py = PROJECT_DIR / ".venv" / "bin" / "python3"
        if not py.exists():
            py = Path(sys.executable)
        with LOG_FILE.open("ab") as lf:
            subprocess.Popen([str(py), "-m", "voice_computer_use.voice.wake_daemon"],
                             cwd=str(PROJECT_DIR), env=env,
                             stdout=lf, stderr=lf, stdin=subprocess.DEVNULL,
                             start_new_session=True, close_fds=True)
        deadline = time.time() + wait
        while time.time() < deadline:
            if WAKE_SOCK.exists():
                return True
            time.sleep(0.05)
    except Exception as e:
        _log(f"ensure_running failed: {e}")
    return False


def apply_enabled(enabled: bool) -> None:
    """Apply wake_word.enabled toggle: start daemon when needed / notify it."""
    if enabled:
        if ensure_running():
            _control_socket_send("reload")
    else:
        _control_socket_send("reload")


def _start_control_server():
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        try:
            WAKE_SOCK.unlink()
        except FileNotFoundError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(WAKE_SOCK))
        os.chmod(WAKE_SOCK, 0o600)
        srv.listen(8)
    except Exception as e:
        _log(f"control socket failed: {e}")
        return None

    def loop():
        global _stop
        while not _stop:
            try:
                srv.settimeout(0.5)
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.settimeout(0.5)
                data = conn.recv(1024).decode(errors="ignore").strip()
                try:
                    req = json.loads(data) if data.startswith("{") else {"cmd": data}
                except Exception:
                    req = {"cmd": data}
                cmd = req.get("cmd")
                if cmd == "status":
                    with _state_lock:
                        paused = bool(_paused_reasons)
                        reasons = sorted(_paused_reasons)
                    cfg = S.load_settings(force=True)
                    resp = {"ok": True, "state": "paused" if paused else (
                        "listening" if cfg["wake_word"]["enabled"] else "disabled"),
                        "enabled": bool(cfg["wake_word"]["enabled"]),
                        "paused": paused, "reasons": reasons,
                        "model": cfg["wake_word"]["model"]}
                elif cmd in ("pause", "resume"):
                    reason = str(req.get("reason") or "panel")
                    with _state_lock:
                        if cmd == "pause":
                            _paused_reasons.add(reason)
                        else:
                            if reason == "all":
                                _paused_reasons.clear()
                            else:
                                _paused_reasons.discard(reason)
                    resp = {"ok": True, "paused": bool(_paused_reasons),
                            "reasons": sorted(_paused_reasons)}
                elif cmd == "reload":
                    resp = {"ok": True}
                elif cmd == "shutdown":
                    _stop = True
                    resp = {"ok": True}
                else:
                    resp = {"ok": False, "error": f"unknown cmd {cmd}"}
                conn.sendall((json.dumps(resp) + "\n").encode())
            except Exception as e:
                try:
                    conn.sendall((json.dumps({"ok": False, "error": str(e)}) + "\n").encode())
                except Exception:
                    pass
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

    threading.Thread(target=loop, daemon=True, name="wake-control").start()
    return srv


def run_daemon() -> int:
    global _stop, _current_model
    import numpy as np
    import sounddevice as sd

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()))
    _start_control_server()
    _log(f"started pid={os.getpid()}")

    q: queue.Queue = queue.Queue(maxsize=30)
    stream = None
    model = None
    model_key = None
    last_cfg_mtime = 0.0
    cfg = S.load_settings(force=True)
    last_trigger = 0.0
    hit_count = 0

    def audio_cb(indata, frames, time_info, status):
        try:
            q.put_nowait(indata.copy())
        except queue.Full:
            try:
                q.get_nowait()
            except Exception:
                pass
            try:
                q.put_nowait(indata.copy())
            except Exception:
                pass

    def close_stream():
        nonlocal stream
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
            stream = None

    while not _stop:
        # reload settings if changed
        mtime = S.settings_mtime()
        if mtime != last_cfg_mtime:
            last_cfg_mtime = mtime
            cfg = S.load_settings(force=True)
        wcfg = cfg.get("wake_word", {})
        enabled = bool(wcfg.get("enabled", False))
        wanted_model = str(wcfg.get("model", "hey_jarvis") or "hey_jarvis")

        if not enabled:
            close_stream()
            if model is not None:
                model = None
                model_key = None
            time.sleep(0.25)
            continue

        if model is None or model_key != wanted_model:
            try:
                model = _load_ow_model(wanted_model)
                model_key = wanted_model
                _current_model = wanted_model
                _log(f"loaded model {wanted_model}")
            except Exception as e:
                _log(f"model load failed ({wanted_model}): {e}")
                time.sleep(2.0)
                continue

        if stream is None:
            try:
                stream = sd.InputStream(samplerate=16000, channels=1, dtype="int16",
                                        blocksize=1280, callback=audio_cb)
                stream.start()
                _log("microphone stream started")
            except Exception as e:
                _log(f"microphone stream failed: {e}")
                time.sleep(1.5)
                continue

        try:
            chunk = q.get(timeout=0.2)
        except queue.Empty:
            continue

        with _state_lock:
            paused = bool(_paused_reasons)
        if paused:
            continue
        try:
            arr = np.frombuffer(bytes(chunk), dtype=np.int16) if not hasattr(chunk, "reshape") else chunk.reshape(-1)
            scores = model.predict(arr)
            score = _prediction_score(scores)
            threshold = float(wcfg.get("threshold", 0.55) or 0.55)
            cooldown = float(wcfg.get("cooldown_s", 2.0) or 2.0)
            patience = max(1, int(wcfg.get("patience_frames", 3) or 3))
            now = time.monotonic()
            if score >= threshold:
                hit_count += 1
            elif score >= threshold * 0.5:
                hit_count = max(0, hit_count - 1)
            else:
                hit_count = 0
            if hit_count >= patience and (now - last_trigger) >= cooldown:
                last_trigger = now
                hit_count = 0
                _log(f"wake detected score={score:.3f} frames={patience}")
                try:
                    model.reset()
                except Exception:
                    pass
                threading.Thread(target=_trigger_panel, daemon=True, name="wake-trigger").start()
        except Exception as e:
            _log(f"predict error: {e}")

    close_stream()
    try:
        PID_FILE.unlink()
    except Exception:
        pass
    try:
        WAKE_SOCK.unlink()
    except Exception:
        pass
    _log("stopped")
    return 0


def main() -> int:
    try:
        return run_daemon()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
