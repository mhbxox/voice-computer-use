# Architecture & Implementation Plan (Historical Planning Record)

> Historical planning record from before implementation; see [ARCHITECTURE.md](ARCHITECTURE.md) for the implemented design and [USAGE.md](USAGE.md) for current commands.

**Repository:** `voice-computer-use`  
**Target Environment:** Pop!_OS 24.04 LTS · COSMIC Desktop (Wayland + XWayland) · Python 3.12 (`uv`) · Offline / Local-First  
**Mode:** Plan-Only Specification (No code written; zero breaking changes to existing 176×36 pill, F9 hotkey, brain chip, portal daemon, or 41 passing tests)

---

## 0. Inspection Notes, Assumptions & Open Questions

> **Environment Note:** This plan was authored without direct local shell access to the repository. Every module path, function signature, and protocol boundary below is anchored to the repository layout and constraints provided in the specification. Before writing code, run the read-only verification commands below to confirm exact symbol names.

### Pre-Implementation Read-Only Verification Checklist
- `ls -la src/voice_computer_use/{ui,voice,execution,observation}` — verify exact filenames and check for existing `config.py` / `settings.py`.
- `grep -n "panel.sock\|def handle_text\|def _plan_to_command\|uinput" -r src/` — verify existing socket protocol, orchestrator return dict keys, and `window_snap.py` uinput device setup.
- `uv run pytest --collect-only -q` — confirm the 41 existing tests and identify any tests asserting Persian reply strings that will be migrated in Phase 4.

### Key Assumptions
1. `panel.sock` lives in `$XDG_RUNTIME_DIR/voice-computer-use/panel.sock` (or `/run/user/$UID/...`) and accepts line-delimited JSON commands (or simple text verbs) from local clients.
2. `launch_panel.sh` (or `voice-panel` entrypoint) already sets required `LD_LIBRARY_PATH` / environment variables for GTK3 + `GtkLayerShell` + CUDA.
3. `/dev/uinput` is writable by the current desktop user and `python3-evdev` is available via `--system-site-packages` (as used by `window_snap.py`).
4. `sounddevice` (PortAudio) is used for 16 kHz mono `int16` capture, and PipeWire handles concurrent capture streams cleanly (allowing wake-word daemon and panel capture to coexist, though we still explicitly pause wake-word detection during active recording/TTS to prevent double-triggers and save CPU).

### Open Questions to Confirm Before Phase 1
1. **Default Wake Phrase:** Do you prefer a standard pre-trained `openWakeWord` phrase (e.g., `"hey_jarvis"` or `"alexa"` for zero-training immediate accuracy) or a custom phrase via VAD + lightweight keyword matcher? *(Plan defaults to `openWakeWord` with `"hey_jarvis"` and supports custom `.onnx` model paths.)*
2. **Continuous Listening Default:** Should `continuous_listen` default to `false` (opt-in toggle) or `true` when `auto_end.enabled` is turned on? *(Plan defaults to `false` so existing F9 single-shot behavior is 100% preserved until toggled.)*
3. **Preview Timeout Behavior:** When a preview is awaiting approval and times out (default `30s`), should it auto-cancel silently with a status update `"Preview expired (cancelled)"`? *(Plan assumes auto-cancel for safety.)*

---

## 1. High-Level System Architecture

```text
+----------------------------------------------------------------------------------+
| SYSTEMD USER SERVICES (Independent of Panel Lifecycle)                           |
|                                                                                  |
|  [portal_daemon.py]  <--- portal.sock --->  (Persistent RemoteDesktop + EIS)     |
|  [wake_daemon.py]    <--- panel.sock  --->  (Always-listening openWakeWord)      |
|       |                                           |                              |
|       +-- if panel closed: spawns launch_panel.sh --start-listening              |
|       +-- if panel open:   sends {"cmd":"wake_trigger"} over panel.sock          |
+----------------------------------------------------------------------------------+
                                       |
                                       v
+----------------------------------------------------------------------------------+
| FLOATING PANEL PROCESS (GTK3 + GtkLayerShell 176x36 Compact Pill)                |
|                                                                                  |
|  [UI Thread (GLib MainLoop)]                                                     |
|   ├── floating_box.py (Orb, 176x36 Pill, Queue Badge, Mode Dots, Popover Menu)   |
|   ├── panel.sock Server (start/stop/wake/reload_config/status/tts_state)         |
|   └── Settings Store (assistant.json watcher + runtime reload)                   |
|                                                                                  |
|  [Audio & Voice Pipeline (Dedicated Worker Threads — Never Block GTK)]           |
|   ├── AudioCaptureWorker (sounddevice 16kHz -> RingBuffer -> VAD Engine)         |
|   │     ├── EchoGuard (mutes/drops frames while TTS is speaking + 250ms tail)    |
|   │     └── Auto-EOS VAD (webrtcvad + adaptive RMS noise floor)                  |
|   ├── STTWorker (Single-threaded queue -> faster-whisper CUDA/CPU, serialized)   |
|   ├── CommandQueueWorker (Bounded FIFO, max=10, strict sequential execution)     |
|   │     ├── PreviewGate (PendingPlan cache; intercepts approve/cancel first!)    |
|   │     └── orchestrator.handle_text() -> Rule Intents / Planner / MCP           |
|   └── TTSWorker (Non-blocking Piper / espeak-ng -> Pulse/PipeWire; cancelable)   |
+----------------------------------------------------------------------------------+
                                       |
                                       v
+----------------------------------------------------------------------------------+
| EXECUTION & OBSERVATION LAYER (Shared by Orchestrator & MCP server.py)           |
|  ├── execution/virtual_input.py  (Shared evdev/uinput mouse + keyboard helper)   |
|  ├── execution/portal_client.py  (move_abs, click_abs, click_current, scroll)    |
|  ├── execution/window_snap.py    (Refactored to use virtual_input.py)            |
|  ├── execution/cosmic_windows.py + execution/semantic.py (AT-SPI2)               |
|  └── diagnostics/doctor.py       (Single-JSON Health Report: CLI + MCP + Voice)  |
+----------------------------------------------------------------------------------+
```

---

## 2. Core State Machines

### 2.1. Audio, Wake-Word, VAD, Continuous Queue & Echo-Guard State Machine

```text
                       [wake_daemon detects phrase]
                         or [F9 / Mic Button]
                                  |
                                  v
  +---------+  start_listen   +------------+  speech_detected   +-----------+
  |  IDLE   | --------------> | LISTENING  | -----------------> |  HEARING  |
  +---------+                 | (pre-VAD)  |                    | (speech)  |
       ^                      +------------+                    +-----------+
       |                        |        |                       |         |
       | initial_silence_timeout|        | manual_stop           | trailing| manual_stop /
       | (auto_end=true, ~6s)   |        |                       | silence | max_duration
       |                        v        v                       | (~800ms)| (~20s)
       |                      +------------+                     v         v
       +----------------------|   ABORT    |            +---------------------+
                              +------------+            | ENQUEUE_STT_SEGMENT |
                                                        +---------------------+
                                                                   |
                                          +------------------------+------------------------+
                                          | (continuous_listen=true                         | (continuous_listen=false)
                                          |  AND not echo_guard_active)                     |
                                          v                                                 v
                                    [Re-arm LISTENING                              [Return to IDLE
                                     immediately while                              until next trigger]
                                     STT + Queue run]

  ECHO-GUARD OVERLAY (Orthogonal):
  - When TTSWorker starts speaking:
      1. Sets `echo_guard = True`
      2. Sends `{"cmd": "pause_wake"}` to wake_daemon (or holds shared state flag)
      3. AudioCaptureWorker discards mic frames (keeps stream warm or pauses)
  - When TTSWorker finishes (or is cancelled):
      1. Waits 250ms acoustic decay tail
      2. Sets `echo_guard = False`
      3. Resumes wake_daemon; if `continuous_listen=true` and panel is armed, resumes LISTENING.
```

### 2.2. Command Queue & Preview / Confirm-Before-Action State Machine

```text
  [Finalized Transcript from STTWorker]
                    |
                    v
       +-------------------------+
       | Fast-Path Control Check |
       +-------------------------+
          |          |          |
          |          |          +-- "cancel" / "clear queue" / «لغو کن» / «صف رو پاک کن»
          |          |                -> Clears FIFO queue, cancels pending preview,
          |          |                   cancels TTS (does NOT kill in-flight atomic step)
          |          |
          |          +-- Is `PendingPreview` active?
          |                |-- YES + matches Approve ("yes/approve/confirm/go/بله/تایید/انجام بده")
          |                |     -> Execute cached PendingPreview immediately (bypass queue tail)
          |                |-- YES + matches Deny ("no/cancel/stop/نه/لغو/نکن")
          |                |     -> Discard PendingPreview, reply "Cancelled."
          |                +-- YES + unrelated command
          |                      -> Enqueue to FIFO (or prompt "Approve or cancel pending action first")
          |
          +-- Normal Command -> Push to Bounded FIFO Queue (max=10; if full, reject with English reply)
                                       |
                                       v
                         [CommandQueueWorker (1 thread)]
                                       |
                        +--------------+--------------+
                        |                             |
                  preview.enabled=False         preview.enabled=True
                  OR intent.is_read_only        AND intent.has_side_effects
                        |                             |
                        v                             v
                 Execute directly           Build PlanSummary (English)
                 -> English reply           Cache in `PendingPreview` (TTL=30s)
                 -> Optional TTS            Show in reply capsule + orb="waits"
                                            Optional TTS reads summary
                                            Wait for Approve/Deny/Timeout
```

---

## 3. Feature-by-Feature Design Specification

### Feature 1: Wake-Word Mode (Runtime Toggleable, Persisted)
- **Engine Choice:** `openWakeWord` (ONNX Runtime on CPU, ~1–2% CPU on i5-12450H, ~40–60 MB RAM, 100% offline, pre-trained models like `hey_jarvis_v0.1.onnx` plus support for custom `.onnx` wake models).
  - *Fallback:* If `openWakeWord` is not installed, `wake_daemon.py` degrades gracefully with a clear `doctor` warning (`status: "warn"`).
- **Independent Service:** `src/voice_computer_use/voice/wake_daemon.py` managed by `~/.config/systemd/user/voice-wake-word.service` (`Restart=on-failure`).
  - Reads `~/.config/voice-computer-use/assistant.json` on startup and on `SIGHUP` / `wake.sock` reload command.
  - When `wake_word.enabled == false`, the daemon either stays idle without opening the mic or is stopped by the toggle handler.
- **Panel Interaction Protocol:**
  - On wake-word detection (score >= `wake_word.threshold`, default `0.55`, with `2.0s` cooldown):
    1. Try connecting to `panel.sock` and sending `{"cmd": "wake_trigger"}`.
    2. If `panel.sock` is missing / connection refused (panel closed): spawn `launch_panel.sh --start-listening` (detached, inheriting graphical Wayland env from systemd user session).
    3. If `panel.sock` responds `{"ok": true, "state": "recording" | "tts_speaking"}`: ignore trigger.
- **Pause/Resume Coordination:**
  - `floating_box.py` exposes `{"cmd": "state"}` on `panel.sock` and proactively sends `{"cmd": "pause", "reason": "recording|tts"}` and `{"cmd": "resume"}` to `wake.sock` (non-blocking, best-effort with 100ms timeout so panel never stalls if wake daemon is off).

### Feature 2: Auto End-of-Speech / VAD Mode
- **Module:** `src/voice_computer_use/voice/audio_capture.py` (extracted out of `floating_box.py` so audio capture is testable, reusable, and decoupled from GTK).
- **Hybrid VAD Engine:**
  - Primary: `webrtcvad` (C extension, ~0.2% CPU, 20ms frames at 16 kHz, aggressiveness `2`) combined with an **adaptive RMS noise floor** (exponential moving average during non-speech frames) to handle noisy mics.
  - Fallback if `webrtcvad` is absent: pure adaptive RMS + zero-crossing-rate VAD.
- **Parameters (all configurable in `assistant.json`):**
  - `auto_end.enabled` (bool, default `true`)
  - `auto_end.silence_ms` (int, default `800`, range `300..3000`)
  - `auto_end.initial_silence_ms` (int, default `6000` — aborts if user never speaks)
  - `auto_end.min_speech_ms` (int, default `250` — ignores keyboard clicks/pops)
  - `auto_end.max_duration_s` (int, default `20` — hard cap fallback)
  - `auto_end.aggressiveness` (int `0..3`, default `2`)
- **Manual Stop Preservation:** Pressing F9 or clicking the mic/stop button always immediately finalizes the current buffer regardless of VAD state.

### Feature 3: Continuous Listening + Command Queue
- **Module:** `src/voice_computer_use/voice/command_queue.py`
- **Concurrency Safety:**
  - `STTWorker` runs on a single dedicated worker thread consuming raw PCM segments from a bounded `queue.Queue(maxsize=4)` (prevents concurrent CUDA/CTranslate2 calls on `faster-whisper`).
  - `CommandQueueWorker` runs on a single dedicated worker thread consuming finalized transcripts from a bounded FIFO `collections.deque(maxlen=queue_max)` (default `queue_max=10`).
  - Executing action is **never** dropped or interrupted by new incoming transcripts.
- **UI & Orb Feedback:**
  - Orb states preserved (`listening`, `hearing`, `thinking`, `acting`, `done`, `waits`).
  - When `queue_depth > 0`, show a compact numeric badge (e.g., `+2`) inside the pill next to the status/brain area without increasing the `176×36` footprint.
- **Voice Queue Controls:**
  - `"cancel"` / `"stop"` / `«لغو کن»`: cancels pending preview (if any) and stops TTS.
  - `"clear queue"` / `"cancel all"` / `«صف رو پاک کن»`: empties queued commands (reports `"Cleared N queued commands."`), leaves active atomic action to finish safely.

### Feature 4: English Replies + Optional Offline TTS
- **English Replies (`reply_language = "en"`):**
  - Refactor all user-facing reply strings in `voice/orchestrator.py` (and `floating_box.py` status/error strings) to concise, clear English while keeping Persian + English input recognition intact.
  - Maintain a thin formatting helper `voice/replies.py` keyed by `reply_language` (default `"en"`).
- **Local Offline TTS (`src/voice_computer_use/voice/tts.py`):**
  - **Primary Engine:** `piper` CLI / `piper-tts` (fast local neural ONNX voices, e.g., `en_US-lessac-medium.onnx`, ~150ms synthesis on CPU, zero cloud calls).
  - **Fallback Engine:** `espeak-ng` (system package, always available offline).
  - **Audio Playback:** Pipe raw PCM from `piper --output_raw` into `paplay` / `pw-play` (PipeWire native) via `subprocess.Popen` so playback can be terminated cleanly (`proc.terminate()`) on cancel or overlap.
  - **Overlap Policy:** New reply cancels any currently speaking TTS before starting the new utterance.
  - **Echo Guard:** `TTSWorker` invokes `on_tts_start()` / `on_tts_end()` callbacks wired to `AudioCaptureWorker.set_echo_guard(True/False)` and `wake_daemon` pause/resume.

### Feature 5: Doctor Health Report (Single JSON)
- **Module:** `src/voice_computer_use/diagnostics/doctor.py`
- **Strict JSON Schema:**
  ```json
  {
    "ok": true,
    "timestamp": "2026-12-26T20:48:00Z",
    "summary": { "total": 12, "ok": 10, "warn": 2, "fail": 0 },
    "checks": [
      {
        "name": "portal_daemon",
        "status": "ok",
        "detail": "Connected; RemoteDesktop+ScreenCast active; logical 1536x864 (scale 1.25)",
        "latency_ms": 4.2,
        "paths": ["/run/user/1000/voice-computer-use/portal.sock"]
      }
    ]
  }
  ```
- **Check Inventory (Zero Secrets / Zero Clipboard Reads):**
  1. `portal_daemon`: socket presence, ping latency, active session/stream, screen dimensions, input capabilities.
  2. `atspi_bus`: `org.a11y.Bus` connection, accessible desktop/app count.
  3. `microphone`: default input device name, sample rate, permissions, 150ms RMS probe (non-blocking).
  4. `stt_model`: faster-whisper model path/cache, CUDA vs CPU availability, `LD_LIBRARY_PATH` CUDA libs.
  5. `planner`: active brain (`qwen` / `opencode`), Ollama/CLI reachability & latency.
  6. `vad`: `webrtcvad` availability & configured thresholds.
  7. `wake_word`: `openWakeWord` availability, model path, systemd user service status.
  8. `tts`: `piper` / `espeak-ng` binary & selected voice model path.
  9. `virtual_input`: `/dev/uinput` R/W permission, `evdev` import, `pywayland` import.
  10. `runtime_libs`: `libportaudio2`, `GtkLayerShell`, venv Python path.
  11. `config_and_state`: `~/.config/voice-computer-use/{assistant.json,planner.json}`, log dir permissions.
  12. `security_policy`: kill-switch status, policy file validity.
- **Entrypoints:**
  - CLI: `uv run voice-doctor --json` (and `voice-computer-use doctor --json`).
  - MCP Tool: `desktop_doctor()` returning the JSON object.
  - Voice / Panel: saying `"doctor"` / `"health check"` / `«دکتر»` runs doctor, saves report to `~/.local/state/voice-computer-use/doctor-latest.json`, and shows a 1-line English summary in the reply capsule.

### Feature 6: Preview / Confirm-Before-Action Mode
- **Two-Phase Orchestration in `voice/orchestrator.py`:**
  - Split `handle_text` internally into:
    1. `plan_command(raw_text, allow_planner=True) -> PlannedAction` (read-only resolution: rule intent or planner JSON + `is_read_only` flag + human-readable English `preview_text` detailing intent, target app/window/URL/file/text/coordinates, steps, and expected effect).
    2. `execute_planned(planned: PlannedAction, on_progress=None) -> dict`.
  - **Read-Only Bypass:** `doctor`, `brain_status`, `list_windows`, `settings_query`, `queue_status` execute immediately even when `preview.enabled == true`.
  - **Approval / Rejection Handling:**
    - Cached in `PendingPreview(plan_id, planned, created_at, expires_at=now+30s)`.
    - Approve tokens (case-insensitive): `yes`, `approve`, `confirm`, `go`, `do it`, `proceed`, `بله`, `تایید`, `تأیید`, `انجام بده`, `باشه`.
    - Deny tokens: `no`, `cancel`, `stop`, `abort`, `نه`, `لغو`, `نکن`, `بیخیال`.
    - Panel UI also offers quick click-to-approve/cancel inside the reply capsule (optional 2 tiny inline text buttons `[✓]` `[✕]` when `orb == "waits"`).

### Feature 7: Direct Voice Mouse + Keyboard Control
- **Shared Virtual Input Refactor (`src/voice_computer_use/execution/virtual_input.py`):**
  - Extract the `evdev` / `/dev/uinput` virtual mouse creation logic currently in `execution/window_snap.py` into `virtual_input.py`.
  - Add a `VirtualKeyboard` class (uinput keyboard with full `EV_KEY` capability) for reliable modifier combos (`Ctrl`, `Shift`, `Alt`, `Super` + key) on COSMIC where `wtype`/portal modifiers can be inconsistent.
  - Refactor `window_snap.py` to import `VirtualMouse` from `virtual_input.py` (zero duplication).
- **Portal Daemon Enhancement (`execution/portal_daemon.py` + `portal_client.py`):**
  - Track last known pointer `(x, y)` or expose `click_current(button, clicks)` using `VirtualMouse` (or portal `NotifyPointerButton` without moving) so `"click"` / `"double click"` / `"right click"` works directly at the current cursor position.
- **Coordinate System & Safety:**
  - Canonical input space: **logical COSMIC coordinates** (`1536×864`, scale `1.25`).
  - Conversion helper `logical_to_physical(x, y, scale=1.25)` and `clamp_to_screen(x, y, w, h)` with hard bounds enforcement.
  - Supports relative keywords (`"center"`, `"top left"`, `"move left 100"`, `"scroll down 5"`).
- **New Voice Intents, Planner Schema & MCP Tools:**
  - Intents: `mouse_click`, `mouse_move`, `mouse_scroll`, `mouse_drag` (optional), `key_type`, `key_press`, `key_combo`.
  - Destructive combos (`Ctrl+W`, `Alt+F4`, `Super+Q`, `Ctrl+Shift+Delete`, `Delete`) are tagged `high_risk=True` → force Preview confirmation if `preview.enabled` or always log with `risk="high"` in audit log.

### Feature 8: Unified Settings / UI + Config
- **Config File:** `~/.config/voice-computer-use/assistant.json` (atomic write via temp file + `os.replace`, schema versioned).
- **Schema:**
  ```json
  {
    "version": 1,
    "reply_language": "en",
    "wake_word": {
      "enabled": false,
      "engine": "openwakeword",
      "phrase": "hey_jarvis",
      "model_path": "",
      "threshold": 0.55,
      "cooldown_s": 2.0
    },
    "auto_end": {
      "enabled": true,
      "silence_ms": 800,
      "initial_silence_ms": 6000,
      "min_speech_ms": 250,
      "max_duration_s": 20,
      "aggressiveness": 2
    },
    "continuous_listen": false,
    "queue_max": 10,
    "tts": {
      "enabled": false,
      "engine": "piper",
      "voice": "en_US-lessac-medium",
      "voice_path": "",
      "rate": 1.0
    },
    "preview": {
      "enabled": false,
      "timeout_s": 30
    },
    "mouse_keyboard_voice": {
      "enabled": true
    }
  }
  ```
- **Compact UI Preservation (`176×36` Pill):**
  - Pill dimensions remain **strictly `176×36`**.
  - **Settings Access:** Right-click on the pill OR click a tiny `⚙` / `⋯` trigger (14×14) opens a lightweight `Gtk.Popover` anchored below the pill containing toggle switches for: `Wake Word`, `Auto-End (VAD)`, `Continuous Queue`, `Preview Mode`, `TTS Voice` (+ voice selector dropdown), and a `Run Doctor` button.
  - **Micro-Indicators:** A 3px-tall row of tiny colored dots (or 1-char micro-tags) inside the existing pill margin indicates active modes without altering pill width/height or breaking drag hit-testing.
  - **Runtime Reload:** Editing `assistant.json` or toggling via voice (`"turn on preview mode"`, `"enable tts"`, `"wake word off"`, `«حالت پیش‌نمایش رو روشن کن»`) updates the in-memory `SettingsManager`, writes `assistant.json`, notifies `wake_daemon` if needed, and refreshes UI via `GLib.idle_add` — no panel or portal restart required.

---

## 4. Exact File / Module Change List

### New Files to Add
| File Path | Responsibility |
| :--- | :--- |
| `src/voice_computer_use/config/settings.py` | Pydantic/dataclass schema for `assistant.json`, atomic load/save, observer callbacks, runtime reload. |
| `src/voice_computer_use/voice/audio_capture.py` | Decoupled 16 kHz `sounddevice` capture, `webrtcvad` + adaptive RMS endpointing, echo-guard gate. |
| `src/voice_computer_use/voice/command_queue.py` | Single-threaded `STTWorker` + bounded FIFO `CommandQueueWorker` + `PendingPreview` gate + cancel/clear. |
| `src/voice_computer_use/voice/tts.py` | Non-blocking `TTSWorker` (`piper` primary, `espeak-ng` fallback), voice discovery, cancel/overlap, echo-guard hooks. |
| `src/voice_computer_use/voice/wake_daemon.py` | Standalone offline `openWakeWord` daemon, `wake.sock` control listener, `panel.sock` / `launch_panel.sh` trigger. |
| `src/voice_computer_use/voice/replies.py` | Centralized English reply templates (`reply_language="en"`). |
| `src/voice_computer_use/execution/virtual_input.py` | Shared `evdev`/`uinput` `VirtualMouse` + `VirtualKeyboard` (refactored from `window_snap.py`) + coord helpers. |
| `src/voice_computer_use/diagnostics/doctor.py` | Single-JSON health check runner + CLI entrypoint (`voice-doctor`). |
| `systemd/voice-wake-word.service` | User systemd unit template for `wake_daemon.py`. |
| `tests/test_vad_endpointing.py` | Unit tests for speech start, trailing silence, initial timeout, max duration, noisy mic. |
| `tests/test_command_queue.py` | FIFO ordering, cap=10, cancel/clear-queue, no drop of active command, echo-guard. |
| `tests/test_preview_mode.py` | Preview generation, EN/FA approve/deny, read-only bypass, TTL timeout, queue interaction. |
| `tests/test_doctor.py` | JSON schema validation, no-secrets assertion, mocked check statuses (`ok`/`warn`/`fail`). |
| `tests/test_voice_mouse_keyboard.py` | Intent parsing, planner validation, 1536×864 ↔ 1920×1080 conversion, bounds clamp, dry-run execution. |
| `tests/test_settings_and_wake.py` | `assistant.json` persistence, runtime reload, voice toggles, mocked wake-word state transitions. |

### Existing Files to Modify
| File Path | Targeted Changes |
| :--- | :--- |
| `src/voice_computer_use/ui/floating_box.py` | Replace inline `_record_loop` with `AudioCaptureWorker` + `CommandQueueWorker` + `TTSWorker`; add `Gtk.Popover` settings menu, queue badge, mode indicator dots; extend `panel.sock` with `wake_trigger`, `state`, `reload_config`; English status strings. |
| `src/voice_computer_use/voice/orchestrator.py` | Refactor into `plan_command()` + `execute_planned()` for Preview mode; switch all replies to English via `replies.py`; add voice intents for settings toggles, queue cancel/clear, `doctor`, and mouse/keyboard control. |
| `src/voice_computer_use/voice/planner.py` | Extend JSON intent schema + validator + `_plan_to_command` with `mouse_click`, `mouse_move`, `mouse_scroll`, `key_type`, `key_press`, `key_combo`, `toggle_setting`, `doctor`. |
| `src/voice_computer_use/execution/window_snap.py` | Refactor uinput mouse creation to use shared `execution/virtual_input.py`. |
| `src/voice_computer_use/execution/portal_daemon.py` & `portal_client.py` | Add `click_current` support and `health` ping response returning screen size/capabilities for `doctor`. |
| `src/voice_computer_use/server.py` | Expose MCP tools: `desktop_doctor`, `desktop_mouse_click`, `desktop_mouse_move`, `desktop_mouse_scroll`, `desktop_key_press`, `desktop_key_combo`. |
| `pyproject.toml` | Add optional/core deps (`webrtcvad-wheels` or `webrtcvad`, `openwakeword`, `onnxruntime`) and `voice-doctor` / `voice-wake-daemon` console scripts. |
| `tests/` (existing tests) | Update any existing assertions expecting Persian reply strings to match English replies; ensure all 41 existing tests stay green. |
| `README.md` | Document new features, `assistant.json`, system packages (`python3-evdev`, `espeak-ng`, `piper`), systemd wake-word setup, and `voice-doctor --json`. |

---

## 5. System Packages & Offline Dependencies

- **System (`apt`):** `python3-evdev` (already present), `libportaudio2` (already present), `espeak-ng` (lightweight TTS fallback), `pipewire-audio-client-libraries` (`pw-play`/`paplay`).
- **Python (`uv`):**
  - `webrtcvad-wheels` (or `webrtcvad`) — lightweight C VAD.
  - `openwakeword` + `onnxruntime` — offline wake-word detection.
  - `piper-tts` (optional, or standalone `piper` binary in `~/.local/bin/piper` + `.onnx` voice in `~/.local/share/piper-voices/`).

---

## 6. Phased Implementation Order & Acceptance Criteria

| Phase | Scope | Acceptance Criteria |
| :--- | :--- | :--- |
| **Phase 1** | `config/settings.py` + `diagnostics/doctor.py` + `replies.py` (English replies) | `uv run voice-doctor --json` outputs valid single JSON with all 12 checks and zero secrets; existing 41 tests pass (updated for English replies). |
| **Phase 2** | `execution/virtual_input.py` refactor + Direct Voice Mouse/Keyboard (intents, planner, MCP, portal `click_current`) | `window_snap.py` works via shared helper; dry-run & coordinate scaling tests (1536×864 × 1.25) pass; `Ctrl+C`/`Alt+Tab`/click/scroll intents execute cleanly on COSMIC. |
| **Phase 3** | `voice/audio_capture.py` (VAD) + `voice/command_queue.py` (FIFO + Preview mode) | VAD stops within `silence_ms ± 100ms`; 10-item queue executes strictly sequentially; Preview intercepts EN/FA approve/deny and bypasses read-only commands. |
| **Phase 4** | `voice/tts.py` (Piper/espeak-ng + Echo-Guard) + `floating_box.py` UI integration (Popover, queue badge, indicators) | Pill remains `176×36`; drag, F9, brain chip, and offscreen previews unbroken; TTS never triggers self-transcription; all GTK updates run via `GLib.idle_add`. |
| **Phase 5** | `voice/wake_daemon.py` + `systemd/voice-wake-word.service` + `panel.sock` integration + `README.md` | Speaking wake word while panel is closed launches panel and starts listening; speaking while open starts listening; paused automatically during recording & TTS. |

---

## 7. Key Risks & Mitigations

| Risk | Mitigation |
| :--- | :--- |
| **Echo loop (TTS heard by continuous mic or wake daemon)** | Hard `echo_guard` mute in `AudioCaptureWorker` + `pause`/`resume` signal to `wake_daemon` + 250ms post-speech acoustic decay tail. |
| **Breaking `176×36` pill layout or Wayland drag** | Settings live in a detached `Gtk.Popover`; no new wide widgets added to the pill; existing `test_panel_ui.py` dimensions & drag tests run as a gate on every phase. |
| **Concurrent CUDA calls crashing `faster-whisper`** | Strict single-threaded `STTWorker` serializing all transcription requests. |
| **Wake daemon holding mic exclusively (ALSA)** | Use PipeWire default device (`sounddevice` default) which natively shares capture streams, AND pause wake inference while panel records. |
| **Preview deadlock in continuous queue** | `PendingPreview` has a 30s TTL auto-cancel and fast-path intercept for approve/deny/cancel words before FIFO enqueueing. |