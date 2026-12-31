"""Single-JSON health check (doctor) for the voice assistant."""
from __future__ import annotations

import asyncio
import ctypes.util
import datetime
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from voice_computer_use.config import settings as S

STATE_DIR = Path.home() / ".local/state/voice-computer-use"
LATEST_PATH = STATE_DIR / "doctor-latest.json"


def _check(name: str, fn) -> dict:
    t0 = time.monotonic()
    try:
        status, detail, paths = fn()
    except Exception as e:
        status, detail, paths = "fail", f"{type(e).__name__}: {e}", []
    return {"name": name, "status": status, "detail": str(detail)[:400],
            "latency_ms": round((time.monotonic() - t0) * 1000, 1),
            "paths": paths or []}


def _check_portal() -> tuple[str, str, list[str]]:
    sock = STATE_DIR / "portal.sock"
    if not sock.exists():
        return "fail", "portal daemon socket missing", [str(sock)]
    from voice_computer_use.execution.portal_client import DaemonPortalProxy
    p = DaemonPortalProxy()
    try:
        st = asyncio.run(p.ensure_cast_session(timeout=3))
    except Exception as e:
        return "fail", f"portal daemon unreachable: {type(e).__name__}: {e}", [str(sock)]
    streams = st.get("streams") or []
    size = streams[0].get("size") if streams else None
    logical = streams[0].get("logical_size") if streams else None
    # saved cast state has restore token, do not expose it
    return "ok", f"daemon running; stream={st.get('stream_id')} size={size} logical={logical}", [str(sock)]


def _check_atspi() -> tuple[str, str, list[str]]:
    # Run in a child process: libatspi/dbind can call g_error() (SIGTRAP) when
    # the accessibility bus or gsettings-desktop-schemas is missing, which must
    # never crash the doctor or the test suite.
    code = (
        "import json\n"
        "try:\n"
        " import gi\n"
        " gi.require_version('Atspi', '2.0')\n"
        " from gi.repository import Atspi\n"
        " n = Atspi.get_desktop(0).get_child_count()\n"
        " print(json.dumps({'ok': True, 'n': int(n)}))\n"
        "except Exception as e:\n"
        " print(json.dumps({'ok': False, 'err': type(e).__name__ + ': ' + str(e)}))\n"
    )
    try:
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=6)
    except subprocess.TimeoutExpired:
        return "fail", "AT-SPI probe timed out", []
    except Exception as e:
        return "fail", f"AT-SPI unavailable: {type(e).__name__}: {e}", []
    if r.returncode != 0:
        detail = (r.stderr or r.stdout or "").strip().splitlines()
        tail = detail[-1] if detail else f"exit {r.returncode}"
        return "fail", f"AT-SPI probe failed (exit {r.returncode}): {tail[:160]}", []
    lines = (r.stdout or "").strip().splitlines()
    try:
        data = json.loads(lines[-1]) if lines else {}
    except Exception:
        data = {}
    if data.get("ok"):
        n = int(data.get("n", 0))
        if n > 0:
            return "ok", f"AT-SPI bus reachable; {n} applications", []
        return "warn", "AT-SPI reachable but no applications", []
    return "fail", f"AT-SPI unavailable: {str(data.get('err') or 'unknown')[:200]}", []


def _check_microphone() -> tuple[str, str, list[str]]:
    try:
        import sounddevice as sd
        dev = sd.query_devices(kind="input")
        from voice_computer_use.voice.audio_capture import microphone_probe
        probe = microphone_probe(120)
        if probe.get("ok"):
            return "ok", f"input={dev.get('name')} rms={probe.get('rms')}", []
        return "warn", f"input={dev.get('name')} probe failed: {probe.get('error')}", []
    except Exception as e:
        return "fail", f"microphone error: {type(e).__name__}: {e}", []


def _check_stt() -> tuple[str, str, list[str]]:
    from voice_computer_use.voice import stt
    engine = (os.environ.get("STT_ENGINE") or os.environ.get("VOICE_STT_ENGINE") or "auto").strip().lower()
    forced_whisper = engine in ("whisper", "faster-whisper", "faster_whisper")
    if not forced_whisper and stt.tinyasr_available():
        model = stt.tinyasr_model()
        cli = stt.tinyasr_cli()
        return "ok", f"TinyASR available; model={model}; cli={cli}", [str(model), str(cli)]
    try:
        import faster_whisper  # noqa: F401
        model_id = stt.MODEL_ID
        cache = Path.home() / ".cache/huggingface/hub" / ("models--" + model_id.replace("/", "--"))
        try:
            import ctranslate2
            cuda = ctranslate2.get_cuda_device_count()
        except Exception:
            cuda = 0
        paths = [str(cache)]
        if cache.exists():
            prefix = "" if forced_whisper else "TinyASR not found; fallback "
            status = "ok" if forced_whisper else "warn"
            return status, f"{prefix}faster-whisper available; model={model_id}; cuda_devices={cuda}; cache present", paths
        prefix = "" if forced_whisper else "TinyASR not found; fallback "
        status = "warn"
        return status, f"{prefix}faster-whisper available; model={model_id}; cache not found (will download/need cache)", paths
    except Exception as e:
        return "fail", f"STT unavailable (TinyASR not found and faster-whisper failed): {type(e).__name__}: {e}", []


def _check_planner(cfg: dict) -> tuple[str, str, list[str]]:
    from voice_computer_use.voice import planner
    info = planner.backend_info()
    backend = info.get("backend")
    paths = [info.get("config_path", "")]
    if backend == "local":
        import httpx
        local = cfg.get("local") or planner.DEFAULT_CONFIG.get("local", {})
        url = local.get("url", "http://127.0.0.1:11434").rstrip("/")
        try:
            r = httpx.get(f"{url}/api/tags", timeout=1.5)
            if r.status_code == 200:
                return "ok", f"local brain reachable at {url}; model={info.get('model')}", paths + [url]
            return "warn", f"local brain HTTP {r.status_code} at {url}", paths + [url]
        except Exception as e:
            return "fail", f"local brain unreachable ({url}): {type(e).__name__}", paths + [url]
    exe = shutil.which("opencode")
    if exe:
        return "ok", f"OpenCode CLI present; model={info.get('model')}", paths + [exe]
    return "fail", "OpenCode CLI not found in PATH", paths


def _check_vad() -> tuple[str, str, list[str]]:
    try:
        import webrtcvad  # noqa: F401
        return "ok", "webrtcvad available (with adaptive RMS fallback)", []
    except Exception:
        try:
            import voice_computer_use.voice.audio_capture  # noqa: F401
            return "warn", "webrtcvad missing; using adaptive RMS-only VAD", []
        except Exception as e:
            return "fail", f"VAD unavailable: {e}", []


def _check_wake_word(cfg: dict) -> tuple[str, str, list[str]]:
    wcfg = cfg.get("wake_word", {})
    model = wcfg.get("model", "hey_jarvis")
    try:
        import openwakeword
        from openwakeword import models as owm
        if model not in owm:
            return "warn", f"model '{model}' not in installed openWakeWord models: {sorted(owm.keys())}", []
        path = owm[model]["model_path"]
        if not Path(path).exists():
            return "fail", f"wake model file missing: {path}", [path]
        svc = shutil.which("systemctl") and (STATE_DIR / "wake.sock").exists()
        status = "ok" if (STATE_DIR / "wake.sock").exists() or not wcfg.get("enabled") else "warn"
        return status, f"openWakeWord ready; model={model}; daemon_socket={bool((STATE_DIR / 'wake.sock').exists())}", [path]
    except Exception as e:
        return "fail", f"openWakeWord unavailable: {type(e).__name__}: {e}", []


def _check_tts(cfg: dict) -> tuple[str, str, list[str]]:
    from voice_computer_use.voice import tts
    engine = tts.available_engine(cfg)
    if engine:
        return "ok", f"TTS engine={engine}; enabled={bool(cfg.get('tts', {}).get('enabled'))}; voice={cfg.get('tts', {}).get('voice')}", []
    return "warn", "no TTS engine found (piper/spd-say/espeak-ng)", []


def _check_virtual_input(cfg: dict) -> tuple[str, str, list[str]]:
    paths = ["/dev/uinput"]
    try:
        import evdev  # noqa: F401
    except Exception as e:
        return "fail", f"python3-evdev missing: {e}", paths
    try:
        import pywayland  # noqa: F401
    except Exception as e:
        return "fail", f"pywayland missing: {e}", paths
    u = Path("/dev/uinput")
    if u.exists() and os.access(u, os.R_OK | os.W_OK):
        return "ok", "uinput writable; evdev+pywayland importable", paths
    return "fail", "/dev/uinput not readable/writable", paths


def _check_runtime_libs() -> tuple[str, str, list[str]]:
    pa = ctypes.util.find_library("portaudio")
    paths = [sys.executable]
    detail = f"python={sys.executable}; portaudio={pa or 'missing'}"
    try:
        ld = os.environ.get("LD_LIBRARY_PATH", "")
        paths += [p for p in ld.split(":") if p][:4]
        if pa:
            return "ok", detail, paths
        return "warn", detail, paths
    except Exception:
        return "ok" if pa else "warn", detail, paths


def _check_config_state() -> tuple[str, str, list[str]]:
    paths = [str(S.CONFIG_PATH), str(STATE_DIR)]
    try:
        S.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        cfg = S.load_settings()
        ok_write = os.access(S.CONFIG_PATH.parent, os.W_OK) and os.access(STATE_DIR, os.W_OK)
        return ("ok" if ok_write else "warn",
                f"config={S.CONFIG_PATH} exists={S.CONFIG_PATH.exists()} backend={cfg.get('opencode', {}).get('default_model')}",
                paths)
    except Exception as e:
        return "fail", f"config/state permission error: {e}", paths


def _check_security() -> tuple[str, str, list[str]]:
    try:
        from voice_computer_use.security import policy as pol
        p = pol.load_policy()
        return "ok", f"kill_switch_active={pol.kill_active()} allowed_apps={len(p.get('allow', []))}", []
    except Exception as e:
        return "warn", f"policy check failed: {type(e).__name__}: {e}", []


def run_doctor(save: bool = True) -> dict:
    cfg = S.load_settings(force=True)
    checks = [
        _check("portal_daemon", _check_portal),
        _check("atspi_bus", _check_atspi),
        _check("microphone", _check_microphone),
        _check("stt_model", _check_stt),
        _check("planner", lambda: _check_planner(cfg)),
        _check("vad", _check_vad),
        _check("wake_word", lambda: _check_wake_word(cfg)),
        _check("tts", lambda: _check_tts(cfg)),
        _check("virtual_input", lambda: _check_virtual_input(cfg)),
        _check("runtime_libs", _check_runtime_libs),
        _check("config_and_state", _check_config_state),
        _check("security_policy", _check_security),
    ]
    summary = {"total": len(checks),
               "ok": sum(1 for c in checks if c["status"] == "ok"),
               "warn": sum(1 for c in checks if c["status"] == "warn"),
               "fail": sum(1 for c in checks if c["status"] == "fail")}
    report = {
        "ok": summary["fail"] == 0,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "summary": summary,
        "checks": checks,
    }
    if save:
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            LATEST_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
    return report


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    report = run_doctor(save="--no-save" not in args)
    if "--json" in args:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
