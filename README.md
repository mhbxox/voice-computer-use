# Voice Computer-Use Assistant

[![Tests](https://github.com/mhbxox/voice-computer-use/actions/workflows/tests.yml/badge.svg?branch=master)](https://github.com/mhbxox/voice-computer-use/actions/workflows/tests.yml)

A local-first, Persian/English voice & text assistant for **Pop!_OS 24.04 / COSMIC / Wayland**.
It floats in a compact Skydive-style layer-shell panel, listens with a local Persian Whisper model,
plans commands with a local qwen model or OpenCode (DeepSeek / Muse Ember), controls apps, windows,
mouse/keyboard, files, Obsidian, Telegram and Brave, and can speak replies with offline TTS.

> Everything sensitive stays local by default: no cloud STT/TTS, no clipboard exfiltration, policy-gated
> actions, kill switch and audit logs. See [docs/SECURITY.md](docs/SECURITY.md).

![Floating panel](assets/screenshots/panel-idle.png) ![Settings panel](assets/screenshots/settings-panel.png)

## Features

- **Floating panel**: GTK3 + `GtkLayerShell` pill (`176×36`), animated orb states (`listening`, `hearing`,
  `thinking`, `acting`, `done`, `waits`), English reply capsule, inline text entry, F9/global socket control.
- **Wake word**: offline `openWakeWord` daemon (`hey jarvis` default, selectable pretrained models:
  `hey_jarvis`, `alexa`, `hey_mycroft`, `timer`, `weather`). If the panel is closed, wake opens it and starts
  listening; if open, it starts listening. Pauses automatically while recording/TTS speaks.
- **Hands-free voice**: VAD endpointing (trailing silence auto-stop, max duration, initial silence timeout),
  continuous listening with a bounded FIFO command queue executed sequentially while listening continues.
- **English replies + optional TTS**: all panel replies are English; offline TTS via Piper (if installed)
  or `spd-say`/`espeak-ng`, toggleable with voice selection and echo guard.
- **Shared conversation memory**: last conversation turns are shared across local qwen and OpenCode models
  (including model switches); questions/chat get conversational replies, imperatives are executed.
- **Preview / confirm mode**: shows a full English plan before side-effecting actions and waits for
  approve/deny, with a 120s auto-cancel TTL. Read-only commands bypass preview.
- **OpenCode models & effort**: only DeepSeek V4.1 Flash and Muse Ember 1.1; selectable default model/effort
  (`auto|low|medium|high|max`), automatic per-task choice, persistent defaults and one-shot per-task overrides.
- **Computer-use tools**:
  - app open/focus/close, COSMIC window maximize/minimize/restore/fullscreen, half-screen snap/split-screen;
  - voice mouse click/scroll/move and keyboard type/key-press/key-combo;
  - Brave web search, Telegram AT-SPI chat search, Obsidian notes, files, OpenCode prompts;
  - MCP server exposing desktop/UI/portal/window/doctor/input tools.
- **Doctor health report**: one JSON with checks for portal, AT-SPI, microphone, STT, planner, VAD,
  wake word, TTS, virtual input, runtime libraries, config/state and security.
- **Settings panel** inside the floating box (`⋯` button): modern cards, toggles, selectors, Run Doctor,
  Clear memory — no need to edit JSON for daily changes.

## Quick Start

```bash
# 1) system dependencies (Pop!_OS/Ubuntu)
sudo apt update
sudo apt install -y python3-evdev python3-gi python3-gi-cairo \
  libportaudio2 libnotify-bin speech-dispatcher speech-dispatcher-espeak-ng \
  gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1 gir1.2-atspi-2.0 \
  pipewire-audio-client-libraries wtype

# 2) Python environment (uv)
git clone https://github.com/mhbxox/voice-computer-use.git
cd voice-computer-use
uv venv --system-site-packages
uv sync

# 3) local models (examples)
ollama pull qwen2.5:3b                 # local planner/chat brain
# OpenCode CLI: install & authenticate, then `opencode models` should list models

# 4) install desktop entry, icon and wake-word service
./scripts/install.sh
./scripts/install_cosmic_f9.sh          # optional F9 global hotkey

# 5) pair portal input daemon once (may ask for desktop consent)
./scripts/start_portal_daemon.sh        # or use scripts/pair_screencast.py first
# in another terminal / after pairing:
uv run voice-panel                      # or launch "Voice Panel" from app launcher
```

Health check at any time:

```bash
uv run voice-doctor --json | python3 -m json.tool
```

Details: [docs/SETUP.md](docs/SETUP.md) · [docs/USAGE.md](docs/USAGE.md) · [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)

## Usage

### Panel controls

| Control | Action |
| --- | --- |
| Click **⋯** | Open/close the Settings panel inside the floating box |
| Mic button / **F9** / wake word | Start listening; during recording stop & send |
| **✕** | Close panel |
| Brain chip **q** / **OC** | Toggle local qwen ↔ OpenCode planner |
| Click status / type | Type a command inline, Enter sends, Esc cancels |
| Settings: **Done** | Close Settings panel |

### Example voice/text commands

- Apps: «تلگرام رو باز کن» / «وی اس کد رو ببند» / “open telegram”
- Windows: «پنجره رو بزرگ کن» / «کوچیکش کن» / «تمام صفحه کن» / «ریستور کن» / «وی اس کد رو بذار سمت چپ» / «صفحه رو دو نیم کن»
- Mouse/keyboard: «راست کلیک کن» / «دابل کلیک کن» / «اسکرول کن پایین 3» / «موس رو ببر وسط» / «تایپ کن سلام» / «enter بزن» / «ctrl+c بزن»
- Search/notes/files: «توی بریو در مورد پایتون سرچ کن» / «برو توی تلگرام توی پی وی علی دنبال کلمه فاکتور بگرد» / «یه نوت با تایتل ایده‌ها بساز» / «یه فایل به اسم گزارش بساز»
- OpenCode: «توی اوپن کد این متن رو تایپ کن: باگ رو درست کن»
- Models: «مدل دیفالت رو بذار روی میوز» / «افورت دیفالت رو بذار روی high» / «حالت دیفالت رو بذار روی میوز اتوماتیک» / «این تسک رو با دیپ‌سیک روی افورت high انجام بده»
- Modes: «حالت wake word رو روشن کن» / «حالت preview رو روشن کن» / «صدا رو روشن کن» / «حافظه رو پاک کن» / `doctor`
- Preview answers: approve `yes` / `approve` / «بله» / «تایید» / «انجام بده»; deny `no` / `cancel` / «نه» / «لغو»

Full reference: [docs/USAGE.md](docs/USAGE.md).

## How it works

```text
wake_daemon.py (openWakeWord) ──┐
                                ▼
                       panel.sock (Unix socket)
                                │
┌───────────────────────────────┴────────────────────────────────┐
│ floating_box.py (GTK3 + GtkLayerShell)                        │
│  orb states · settings panel · VAD audio capture · queue       │
│  English replies · echo-guarded TTS · preview pending orb      │
└───────────────┬───────────────────────────────────────────────┘
                │ orchestrator.handle_text()
                ▼
┌───────────────────────────────────────────────────────────────┐
│ voice/orchestrator.py                                         │
│  rule intents · preview wrapper · memory · model overrides    │
│  planner fallback (qwen / OpenCode) · chat fallback           │
└───────┬───────────────────────┬──────────────────────┬────────┘
        ▼                       ▼                      ▼
 execution/bridges.py    execution/portal_daemon   diagnostics/doctor.py
 cosmic windows, apps,   (RemoteDesktop+ScreenCast)  single JSON health report
 files, Obsidian,        portal.sock → move/click/scroll/type
 OpenCode, search        virtual_input.py uinput mouse/keyboard
```

- Runtime config: `~/.config/voice-computer-use/assistant.json` (settings, platform/model choices)
  and `planner.json` (planner backend).
- State: `~/.local/state/voice-computer-use/` (`panel.sock`, `portal.sock`, `wake.sock`,
  `conversation.json`, `doctor-latest.json`, `recent_windows.json`).
- Logs/audit: `logs/` ignored by git; see [docs/SECURITY.md](docs/SECURITY.md).

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Configuration

Copy examples if needed:

```bash
mkdir -p ~/.config/voice-computer-use
cp config/assistant.example.json ~/.config/voice-computer-use/assistant.json
cp config/planner.example.json ~/.config/voice-computer-use/planner.json
```

Important settings (editable in Settings panel, voice commands, or JSON; hot-reloaded):

- `wake_word.enabled`, `model`, `phrase`, `threshold`, `patience_frames`
- `auto_end.enabled`, `silence_ms`, `initial_silence_ms`, `max_duration_s`
- `continuous_listen`, `queue_max`
- `tts.enabled`, `engine`, `voice`
- `preview.enabled`, `timeout_s` (default 120s)
- `conversation.memory_turns` (default 2)
- `opencode.default_model` (`deepseek|muse|auto`), `default_effort` (`auto|low|medium|high|max`)
- `mouse_keyboard_voice.enabled`

Allowed OpenCode models:

| Key | Model ID | Label |
| --- | --- | --- |
| `deepseek` | `opencode-go/deepseek-v4.1-flash` | DeepSeek V4.1 Flash |
| `muse` | `opencode-go/muse-ember-1.1` | Muse Ember 1.1 |

DeepSeek Pro is not offered and is rejected by bridges/planner/MCP.

## Tests

```bash
uv run pytest -q
# 78 passed
```

Tests cover VAD endpointing, FIFO queue bounds/ordering, preview approve/deny/TTL/read-only bypass,
English replies, conversation memory & cross-backend history, model policy allowlist, doctor JSON schema,
voice mouse/keyboard dry-run & mocked execution, TTS worker, wake-word model/trigger, panel settings/queue/
preview/TTS echo guard.

- **Automated CI** runs the test suite on `ubuntu-24.04` under `xvfb-run` (see `.github/workflows/tests.yml`).
- **Live desktop checks** (COSMIC portal input, real microphone, wake word, TTS audio, AT-SPI apps, window
  snap, GPU STT) require a real Pop!_OS/COSMIC session and cannot be fully exercised in headless CI.
  See the manual checklist in [docs/TESTING.md](docs/TESTING.md).
- Full setup steps: [docs/SETUP.md](docs/SETUP.md) · Troubleshooting: [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).

## Project structure

```text
src/voice_computer_use/
  config/settings.py        runtime assistant.json schema/load/save
  security/policy.py        policy, kill switch, audit
  observation/atspi_worker.py
  execution/                portal input daemon/client, COSMIC windows, snap, virtual/voice input,
                            semantic actions, bridges, micro agent, protocols
  diagnostics/doctor.py     health report JSON + CLI
  voice/                    planner, orchestrator, STT, VAD, queue, wake daemon, TTS, memory,
                            model policy, replies, normalization
  ui/floating_box.py        GTK3 layer-shell floating panel + settings panel
  server.py                 MCP server tools
scripts/                    launch/hotkey/install/portal helper scripts
config/                     policy + example runtime configs
systemd/                    wake-word service template
packaging/                  desktop entry template
assets/icons/               voice-computer-use icon
docs/                       setup, usage, architecture, security, troubleshooting
tests/                      pytest suite
```

## License

MIT — see [LICENSE](LICENSE).
