# Setup & Installation

Target: **Pop!_OS 24.04 LTS / COSMIC / Wayland**. The project is local-first and works without cloud keys.

## 1. Prerequisites

### System packages (Ubuntu/Pop!_OS)

```bash
sudo apt update
sudo apt install -y \
  python3-evdev python3-gi python3-gi-cairo libportaudio2 libnotify-bin \
  speech-dispatcher speech-dispatcher-espeak-ng \
  gir1.2-gtk-3.0 gir1.2-gdkpixbuf-2.0 gir1.2-pango-1.0 \
  gir1.2-gtklayershell-0.1 gir1.2-atspi-2.0 \
  at-spi2-core gsettings-desktop-schemas \
  pipewire-audio-client-libraries wtype ffmpeg
```

- `python3-evdev` + `/dev/uinput` (writable by the desktop user) are used for real mouse/keyboard
  injection (window snap drag, shortcuts, double-clicks).
- `libportaudio2` is needed by `sounddevice` (microphone capture).
- `speech-dispatcher` / `speech-dispatcher-espeak-ng` provide offline `spd-say` fallback TTS.
- `gir1.2-gtklayershell-0.1` is required for the floating panel (GTK3 layer shell).
- `gir1.2-atspi-2.0` enables accessibility-based semantic UI control and Telegram chat search;
  `at-spi2-core` and `gsettings-desktop-schemas` keep the AT-SPI bus launcher healthy (the doctor probes it in
  a child process so a missing bus never crashes diagnostics).
- `wtype` is optional for Wayland typing experiments (the assistant uses its own portal/uinput input path).
- `ffmpeg` is optional (some audio playback utilities); not required for core features.

### Python + uv

Install [uv](https://docs.astral.sh/uv/) and sync the pinned environment:

```bash
git clone https://github.com/mhbxox/voice-computer-use.git
cd voice-computer-use
uv venv --system-site-packages
uv sync
```

`--system-site-packages` is required so the virtualenv can import system-installed PyGObject (`gi`) and
`evdev` from the apt packages above (the local `.venv` already uses this mode).

Python dependency list is in `pyproject.toml`; `uv.lock` pins exact versions. CUDA/cuBLAS/cuDNN wheels for
`faster-whisper` are pulled through Python deps (`nvidia-cublas-cu12`, `nvidia-cudnn-cu12`); the panel launch
scripts add their paths to `LD_LIBRARY_PATH`.

## 2. Models & external services

### Local STT (Persian/English)

`voice/stt.py` defaults to **Telegram TinyASR** (en-fa GGUF, ~39 MB) through the local `audio.cpp` CLI:

```bash
# expected defaults (override with env vars below)
ls ~/.local/share/tinyasr/tinyasr-en-fa-q4_0.gguf
ls ~/app/audio.cpp/build/bin/audiocpp_cli
```

TinyASR runs on CPU via `audiocpp_cli --task asr --family tinyasr --model <gguf> --language fa|en`
(language must be explicit; `auto` maps to `fa`). It takes ~0.3–0.5 s per short utterance.

If the CLI/model is missing or fails, the assistant falls back to **faster-whisper** with model
`MohammadBeigi/faster-whisper-large-v3-turbo-persian-int8` (Hugging Face:
`https://huggingface.co/MohammadBeigi/faster-whisper-large-v3-turbo-persian-int8`), downloaded on first use to
`~/.cache/huggingface/hub/` (CUDA when available, CPU int8 fallback). Force the fallback with
`STT_ENGINE=whisper`; override paths with `TINYASR_CLI` / `TINYASR_MODEL`.

### Local planner brain (qwen via Ollama)

`voice/planner.py` defaults to Ollama at `http://127.0.0.1:11434` with model `qwen2.5:3b`:

```bash
# install Ollama from https://ollama.com/download (or use your package manager)
ollama pull qwen2.5:3b
ollama list
```

If your Ollama URL or model differs, edit `~/.config/voice-computer-use/planner.json` (example:
`config/planner.example.json`) or set env vars `OLLAMA_URL`, `VOICE_PLANNER_MODEL`.

### OpenCode brain (DeepSeek / Muse Ember)

When planner backend is `opencode`, the assistant calls the local `opencode` CLI. Install OpenCode from
`https://opencode.ai/docs/` and authenticate (`opencode auth login`), then verify models:

```bash
opencode models | grep -E 'deepseek|muse'
# opencode-go/deepseek-v4.1-flash   (DeepSeek V4.1 Flash)
# opencode-go/muse-ember-1.1        (Muse Ember 1.1)
```

Only these two OpenCode models are supported by the assistant; DeepSeek Pro is intentionally excluded/rejected.
Access to `opencode-go/*` models requires the appropriate OpenCode provider authentication/subscription on your
machine. Choose the brain via panel chip `q`/`OC`, `planner.json`, or voice: «مغزت رو بذار روی qwen/خودت».

### Wake-word models (offline)

`openwakeword` is installed by `uv sync` and ships pretrained ONNX models; no extra download is needed.
Available models in the installed package: `hey_jarvis`, `alexa`, `hey_mycroft`, `timer`, `weather`.
Default is `hey_jarvis` (phrase: “hey jarvis”), threshold `0.40`, `patience_frames` `1` (tuned for
accented pronunciation; raise them if you get false triggers). The daemon is `voice/wake_daemon.py`; it loads
only the selected model on demand.

### Free-form computer-use agent (Skydive-style, no extra service)

The general agent uses the same OpenCode CLI + vision models (`opencode run --format json --model ...#effort
--file <screenshot>`) and portal daemon screenshot/input as Screen Help; no extra dependency. Configure in
`assistant.json` under `agent`: `enabled`, `max_steps` (25), `action_delay_s` (0.25), `max_batch_actions` (6),
`model` (`auto`), `effort` (`low`), `max_image_width` (1600), `change_wait_s` (1.5), `stream_actions` (true),
`private_mode` (`off` or `active_app`), `use_atspi` (true), `annotations_enabled` (true), and `safety`
(`block_dangerous_keys`, `dangerous_keys`, `protected_apps`). It is enabled by default; say
«عامل کامپیوتر رو خاموش کن» or set `agent.enabled=false` to return to shortcut-only/planner behavior.
Screenshots are sent to the configured OpenCode provider when the agent runs; password managers are blocked
and `private_mode=active_app` restricts captures to the active window (see SECURITY.md).

`shortcuts.stop` / `shortcuts.force_kill` (defaults `ctrl+alt+shift+s` / `ctrl+alt+shift+k`) and `barge_in`
default to sensible values in the example config; `barge_in` enables spoken stop/cancel while a task runs.

### Optional TTS voice (Piper English/Persian)

TTS works out of the box with `spd-say` (speech-dispatcher; Persian voices are available via `-l fa`).
`uv sync` installs `piper-tts`; for much better quality download a Piper voice (~61 MB for Persian
`fa_IR-amir-medium`, or English `en_US-lessac-medium`) from `rhasspy/piper-voices`:

```bash
./scripts/download_tts_voice.sh fa_IR-amir-medium
# optional English neural voice:
./scripts/download_tts_voice.sh en_US-lessac-medium
```

Voices are stored in `~/.local/share/piper-voices/` (override with `PIPER_VOICES_DIR=/path`). Settings →
TTS voice defaults to `auto` (Persian text → Persian Piper voice, English → English Piper voice if present,
otherwise `spd-say`). Choosing `fa` forces Persian Piper for all replies (including English game terms);
`en` forces English. Test:

```bash
printf 'سلام، این یک آزمایش صدای فارسی است.' | .venv/bin/piper \
  --model ~/.local/share/piper-voices/fa_IR-amir-medium.onnx --output-file /tmp/fa-test.wav
spd-say -w -l en "Voice assistant ready"
spd-say -w -l fa "دستیار صوتی آماده است"
```

### Optional micro-agent (Minico)

The micro-agent (`execution/micro.py`, `scripts/run_micro.sh`) is optional and only used as a fallback ref
picker. It requires a local `llama-server` binary (`https://github.com/ggml-org/llama.cpp/releases`) and a
Minico GGUF model. Configure paths with:

```bash
export VOICE_MICRO_LLAMA_SERVER="$HOME/Documents/opencode/tools/llama-b13721/llama-server"
export VOICE_MICRO_MODEL="$HOME/Documents/opencode/models/Minico-M1.1-Q4_K_M.gguf"
./scripts/run_micro.sh
```

Core commands and all tests work without the micro-agent.

## 3. Desktop integration

Run the installer from the repository root:

```bash
./scripts/install.sh
```

It installs:

- desktop entry → `~/.local/share/applications/voice-panel.desktop`
- icon → `~/.local/share/icons/hicolor/256x256/apps/voice-computer-use.png`
- systemd user unit → `~/.config/systemd/user/voice-wake-word.service`
- default configs (only if missing) → `~/.config/voice-computer-use/{assistant,planner}.json`
- reloads/enables/starts `voice-wake-word.service`

Optional global shortcuts: **F9** cycle (closed → open panel; idle → record; recording → stop/send), **F8**
panel move mode (arrows/WASD move, Shift faster, Enter/Esc done — works when a game captures the mouse),
**Ctrl+Alt+Shift+S** stop/cancel and **Ctrl+Alt+Shift+K** force kill:

```bash
./scripts/install_cosmic_f9.sh   # backs up ~/.config/cosmic/.../Shortcuts/v1/custom first
```

It backs up the COSMIC custom shortcuts file, adds missing F9/F8 entries, and adds Stop/Kill only if their
combos are free (it parses existing bindings and warns/skips on conflicts; it never overwrites another binding
and rejects Esc combos). Override with `STOP_COMBO=ctrl+alt+shift+s KILL_COMBO=ctrl+alt+shift+k` (also mirrored
in `assistant.json` `shortcuts.stop`/`shortcuts.force_kill`). F8 calls `scripts/panel_move_hotkey.sh`
(`{"cmd":"move_mode"}`); Stop/Kill call `scripts/panel_stop_hotkey.sh` / `scripts/panel_force_kill_hotkey.sh`
(`{"cmd":"stop"}` / `{"cmd":"force_kill"}` to `panel.sock`); the panel persists its position in `assistant.json`
under `ui.panel_pos`.

## 4. Portal input daemon (RemoteDesktop + ScreenCast)

Mouse/keyboard/scroll/typing use a persistent combined portal session daemon:

```bash
./scripts/start_portal_daemon.sh   # logs to /tmp/opencode/portal-daemon.log
```

On first setup COSMIC may show a consent dialog; approve it once. Subsequent starts restore through the saved
token. The daemon exposes `~/.local/state/voice-computer-use/portal.sock` and must stay running while the
panel is used. Do not kill/restart it casually; if needed, check `uv run voice-doctor --json` first.

## 5. Start & verify

```bash
# run the panel from terminal or desktop launcher "Voice Panel" / «دستیار صوتی»
uv run voice-panel

# or background helper / desktop entry
./scripts/launch_panel.sh

# health report (single JSON, saved to ~/.local/state/voice-computer-use/doctor-latest.json)
uv run voice-doctor --json | python3 -m json.tool
```

Expected checks (12): `portal_daemon`, `atspi_bus`, `microphone`, `stt_model`, `planner`, `vad`,
`wake_word`, `tts`, `virtual_input`, `runtime_libs`, `config_and_state`, `security_policy`.

## 6. Environment variables

| Variable | Meaning |
| --- | --- |
| `VOICE_ASSISTANT_CONFIG` | Override path to `assistant.json` |
| `VOICE_PLANNER_CONFIG` | Override path to `planner.json` |
| `VOICE_MEMORY_PATH` | Override path to `conversation.json` |
| `PIPER_VOICES_DIR` | Override Piper voice directory (default `~/.local/share/piper-voices`) |
| `VOICE_PLANNER_BACKEND` | Force planner `local` or `opencode` |
| `VOICE_AGENT` | Set `0` to disable the free-form computer-use agent fallback |
| `VOICE_AGENT_SESSION_PATH` | Override path of `agent_session.json` (panel-lifetime OpenCode session state) |
| `VOICE_PLANNER` | Set `0` to disable model planner/agent fallback (rules/shortcuts only) |
| `VOICE_PLANNER_MODEL` / `OLLAMA_URL` | Local Ollama model/URL |
| `OBSIDIAN_VAULT` | Explicit Obsidian vault path (used for note creation) |
| `OPENCODE_CLAUDE_MODEL` | Legacy optional OpenCode model override (not required) |
| `COMPUTER_USE_CONFIG` | Path to policy TOML (default `config/policy.toml`) |
| `COMPUTER_USE_LOG_DIR` | Audit log directory (default `logs/` ignored by git) |
| `PANEL_DEBUG=1` | Panel debug messages to stderr |
| `VOICE_MICRO_LLAMA_SERVER`, `VOICE_MICRO_MODEL` | Optional micro-agent paths |
| `STT_MODEL` | Override faster-whisper model id (default Persian turbo int8) |
| `STT_ENGINE` / `VOICE_STT_ENGINE` | `auto` (default TinyASR), `tinyasr`, or `whisper` (force faster-whisper) |
| `TINYASR_CLI` | Override `audiocpp_cli` path (default `~/app/audio.cpp/build/bin/audiocpp_cli`) |
| `TINYASR_MODEL` | Override TinyASR GGUF path (default `~/.local/share/tinyasr/tinyasr-en-fa-q4_0.gguf`) |
| `TINYASR_BACKEND` / `TINYASR_THREADS` / `TINYASR_TIMEOUT_S` | acoustic backend (`cpu`), CPU threads (`4`), timeout seconds (`60`) |

## 7. Uninstall / reset

Stop processes (`pkill -f voice-panel`; `systemctl --user disable --now voice-wake-word.service`) and remove
installed files if desired. Project code stays in the repository; runtime config/state live under
`~/.config/voice-computer-use/` and `~/.local/state/voice-computer-use/`. Audit logs under `logs/` are local
and not committed to git.
