# Voice Computer-Use Assistant

[![Tests](https://github.com/mhbxox/voice-computer-use/actions/workflows/tests.yml/badge.svg?branch=master)](https://github.com/mhbxox/voice-computer-use/actions/workflows/tests.yml)

A local-first, Persian/English voice & text assistant for **Pop!_OS 24.04 / COSMIC / Wayland**.
It floats in a compact Skydive-style layer-shell panel, listens with local Telegram TinyASR (Persian/English via audio.cpp; faster-whisper fallback),
plans commands with a local qwen model or OpenCode (DeepSeek / Muse Ember), controls apps, windows,
mouse/keyboard, files, Obsidian, Telegram and Brave, and works like a **Skydive-style free-form computer-use
agent** (see the screen, act step by step for whatever you ask) plus **Screen Help / Game Assist** for games.
Replies can be spoken with offline English/Persian TTS.

> Everything sensitive stays local by default: no cloud STT/TTS, no clipboard exfiltration, policy-gated
> actions, kill switch and audit logs. See [docs/SECURITY.md](docs/SECURITY.md).

![Floating panel](assets/screenshots/panel-idle.png) ![Settings panel](assets/screenshots/settings-panel.png)

## Features

- **Floating panel**: GTK3 + `GtkLayerShell` pill (`176×36`), animated orb states (`listening`, `hearing`,
  `thinking`, `acting`, `done`, `waits`), reply capsule, inline text entry, F9/global socket control.
  **F8** enters keyboard **move mode** (arrows/WASD, Shift = faster, Enter/Esc) because the mouse is captured
  inside games; position persists in `ui.panel_pos`. Voice/preset moves work too (e.g. «پنل رو ببر بالا راست»).
- **Wake word**: offline `openWakeWord` daemon (`hey jarvis` default, selectable pretrained models:
  `hey_jarvis`, `alexa`, `hey_mycroft`, `timer`, `weather`; tuned defaults `threshold=0.40`,
  `patience_frames=1`). If the panel is closed, wake opens it and starts listening; if open, it starts
  listening. Pauses automatically while recording/TTS speaks. Because continuous listening can also capture
  the wake phrase itself, wake-only utterances (including STT mishearings such as «هیجان نیست») are ignored
  silently, and a leading wake phrase is stripped before routing a real command.
- **Hands-free voice**: VAD endpointing (trailing silence auto-stop, max duration, initial silence timeout),
  continuous listening with a bounded FIFO command queue executed sequentially while listening continues.
  Identical pending commands are coalesced, and repeated queued voice open/close commands are suppressed to
  avoid duplicate replies. **Voice barge-in** while a task runs: say «وایسا»/«توقف»/`stop` to cancel
  immediately, «فورس کیل»/`force kill` to hard-kill, or any other command to queue it as already-transcribed
  text for after the active task.
- **Replies + offline TTS**: panel/command replies are English; Screen Help answers in Persian when asked in
  Persian and keeps English game terms. Optional TTS uses Piper voices (including Persian
  `fa_IR-amir-medium`, ~61 MB) with automatic Persian/English script selection, or `spd-say`/`espeak-ng`
  fallback; toggleable in Settings/voice with voice selection and echo guard.
- **LLM-native brain (default, `brain.mode="llm"`)**: one persistent OpenCode session («دستیار صوتی»)
  receives the raw STT text — even misspelled («تبگرام», «تلویام») — plus recent conversation,
  active/open windows, long-term memory and the tool catalogue, and replies with structured
  `{reply, tool_calls[]}`. It may answer naturally, ask one essential question (`ask:true`; the task
  waits in `task_manager`), or call several tools; tool observations feed back into the same loop so
  the model can retry or pick an alternative instead of showing raw error codes. The visual
  `computer_agent` is now the optional `screen_agent` tool, and the old planner/intent engine remains
  as an automatic fallback when the brain is unavailable (or with `brain.mode="legacy"` /
  `VOICE_BRAIN_MODE=legacy`). Understanding runs at `medium` effort, follow-up rounds at `low`
  (`brain.understand_effort` / `brain.continuation_effort`). Long-term preferences are stored only via
  `memory_write` tools (never secrets) in `~/.local/state/voice-computer-use/longterm_memory.json`.
  Evaluate noisy transcripts offline with `scripts/eval_brain.py` (`--live` for the real brain).
  Panel/settings commands («پنل رو ببند», «صدا رو روشن کن», …) are deterministic infrastructure and
  bypass the brain; the brain runs in its own rotating OpenCode session, Stop cancels an in-flight
  model call immediately, and every tool call is audited (file writes are restricted to your home/`/tmp`).
- **Skydive-style computer-use agent (free-form)**: say or type anything in Persian/English — not just a
  fixed phrase list. If no simple fast shortcut applies, the agent takes a screenshot + active-window info,
  asks a vision model (DeepSeek V4.1 Flash or Muse Ember 1.1 via OpenCode `--file`) for one JSON action or
  a **short batch** of up to 6 predictable actions (`click`, `move`, `drag`, `type`, `key`, `hotkey`,
  `scroll`, `wait`, `open_url`, `launch_app`, `click_ref`, `type_ref`, `annotate`, `clear_annotations`, `ask`,
  `done`), executes them through portal/uinput, takes a fresh screenshot and repeats until done. One persistent
  OpenCode session titled «دستیار صوتی» stays open for the whole
  panel lifetime (opened with the panel, shared across all tasks; if you close the panel during a running
  task, that task finishes first and its session is deleted only afterwards—and you can reopen the panel at
  any time with a fresh session) and only short follow-ups are sent, so typical tasks take 1–2 vision calls
  instead of one call per click. It carries
  action + conversation history, replies in your language, executes requested actions directly with **no
  approval/confirmation step** (it only asks if an essential detail is genuinely missing), can be steered by a
  new typed instruction, cancelled with **■ Stop**, and is bounded (`agent.max_steps`, default 25). Speed and
  robustness additions: **streamed action parsing** (completed actions execute as JSON arrives), **batching**,
  **screenshot downscaling** (`agent.max_image_width`, default 1600), **screen-change gating** with
  Freefall-derived thumbnail/local-cell/caret detection (`agent.change_wait_s`, default 1.5s), **AT-SPI
  element refs** via a crash-isolated subprocess (`agent.use_atspi`), and a **click-through annotation
  overlay** for pointing things out (`agent.annotations_enabled`). A **non-blocking safety guard** blocks
  dangerous key combos (`agent.safety.block_dangerous_keys`), refuses screenshots of password managers and
  blacks out their windows when inactive (`agent.safety.protected_apps`), and supports app-scoped
  `agent.private_mode="active_app"` where everything outside the active window is black. Inspired
  by OpenAI Skydive's watch-act-replan loop, adapted to local OpenAI/OpenCode models and COSMIC portal input.
- **Screen Help / Game Assist (generic, not game-specific)**: fast screenshot Q&A for tooltips, menus,
  inventory/skills/crafting, “what is this / what next / how do I open …”, plus a short game-focused control
  loop (runs directly with no confirmation, default max 4 steps, fresh screenshot after each action).
  Works for DOS2 in Bottles and any other game/desktop UI; reads Persian AI-translated or English screens.
  Guide questions that ask where/how can return drawable marks (circle/arrow/highlight/label) shown on the
  click-through full-screen overlay for a few seconds. Disable parts in Settings → Game Assist or
  `agent.enabled`/`agent.annotations_enabled`/`game.*` config.
- **Shared conversation memory**: last conversation turns are shared across local qwen and OpenCode models
  (including model switches); questions/chat get conversational replies, imperatives are executed.
- **OpenCode models & effort**: only DeepSeek V4.1 Flash and Muse Ember 1.1; selectable default model/effort
  (`auto|low|medium|high|max`), automatic per-task choice, persistent defaults and one-shot per-task overrides.
- **Computer-use tools**:
  - app open/focus/close, COSMIC window maximize/minimize/restore/fullscreen, half-screen snap/split-screen;
  - voice mouse click/scroll/move and keyboard type/key-press/key-combo;
  - Brave web search, Telegram AT-SPI chat search, Obsidian notes, files, OpenCode prompts;
  - MCP server exposing desktop/UI/portal/window/doctor/input tools plus agent/Screen Help/panel-control
    tools (`screen_help`, `computer_agent_task`, `panel_state`, `panel_move`, `panel_close`,
    `panel_force_kill`, `agent_session_info`, `stop_current_task`), all policy-gated and audited.
- **Doctor health report**: one JSON with checks for portal, AT-SPI, microphone, STT, planner, VAD,
  wake word, TTS, virtual input, runtime libraries, config/state and security.
- **Settings panel** inside the floating box (`⋯` button): modern cards, toggles, selectors, Game Assist
  model/effort, Run Doctor, Clear memory — no need to edit JSON for daily changes.

## Quick Start

```bash
# 1) system dependencies (Pop!_OS/Ubuntu)
sudo apt update
sudo apt install -y python3-evdev python3-gi python3-gi-cairo \
  libportaudio2 libnotify-bin speech-dispatcher speech-dispatcher-espeak-ng \
  gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1 gir1.2-atspi-2.0 \
  at-spi2-core gsettings-desktop-schemas \
  pipewire-audio-client-libraries wtype

# 2) Python environment (uv)
git clone https://github.com/mhbxox/voice-computer-use.git
cd voice-computer-use
uv venv --system-site-packages
uv sync

# 3) local models (examples)
ollama pull qwen2.5:3b                 # local planner/chat brain
# OpenCode CLI: install & authenticate, then `opencode models` should list models
# optional Persian Piper voice (~61 MB) for offline Persian replies:
./scripts/download_tts_voice.sh fa_IR-amir-medium

# 4) install desktop entry, icon and wake-word service
./scripts/install.sh
./scripts/install_cosmic_f9.sh          # optional conflict-safe global shortcuts: F9, F8, stop, force kill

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
| **F8** | Toggle panel move mode: arrows/WASD move, Shift faster, Enter/Esc done (works while mouse is captured in a game) |
| **■ Stop** | Visible while recording or a long task (agent / Game Assist) is running; gracefully cancels active task + queue + speech |
| **Ctrl+Alt+Shift+S** / **Ctrl+Alt+Shift+K** | Global stop (same as ■) and force kill shortcuts installed by `scripts/install_cosmic_f9.sh` (conflict-checked, configurable via `shortcuts.stop`/`shortcuts.force_kill`; no Esc involved) |
| Voice while busy (**barge-in**) | «وایسا»/«توقف»/`stop`/`cancel` cancels the active task immediately; «فورس کیل»/`force kill` hard-kills; any other utterance is transcribed and queued as text behind the active task |
| **! (red, Force Kill)** | Visible while a task is running (and in Settings footer); immediately **SIGKILLs the whole assistant process tree** (panel + active agent/OpenCode child) with no cleanup — relaunch after |
| Type a new command while the agent runs | Interrupts the current agent task and runs the new instruction next |
| **✕** | Close panel |
| Brain chip **q** / **OC** | Toggle local qwen ↔ OpenCode planner |
| Click status pill or orb / type | Open the inline text entry (works anywhere on the pill, even over the orb overlay); Enter sends, Esc cancels |
| Settings: **Done** | Close Settings panel |

### Example voice/text commands

- Apps: «تلگرام رو باز کن» / «وی اس کد رو ببند» / “open telegram”
- Windows: «پنجره رو بزرگ کن» / «کوچیکش کن» / «تمام صفحه کن» / «ریستور کن» / «وی اس کد رو بذار سمت چپ» / «صفحه رو دو نیم کن»
- Mouse/keyboard: «راست کلیک کن» / «دابل کلیک کن» / «اسکرول کن پایین 3» / «موس رو ببر وسط» / «تایپ کن سلام» / «enter بزن» / «ctrl+c بزن»
- Search/notes/files: «توی بریو در مورد پایتون سرچ کن» / «برو توی تلگرام توی پی وی علی دنبال کلمه فاکتور بگرد» / «یه نوت با تایتل ایده‌ها بساز» / «یه فایل به اسم گزارش بساز»
- OpenCode: «توی اوپن کد این متن رو تایپ کن: باگ رو درست کن»
- Models: «مدل دیفالت رو بذار روی میوز» / «افورت دیفالت رو بذار روی high» / «حالت دیفالت رو بذار روی میوز اتوماتیک» / «این تسک رو با دیپ‌سیک روی افورت high انجام بده»
- Free-form computer-use agent: «توی گروه هور اند هور یه نقطه بذار» / «توی بریو دنبال قیمت دلار بگرد و اولین نتیجه رو باز کن» / «توی تلگرام به علی پیام بده که فردا میام» / «این پنجره رو ببند» / «یه اسکرین‌شات از صفحه بگیر و بفرست» — anything that isn't a simple shortcut goes to the agent automatically
- Screen Help / Game Assist: «این تولتیپ چیه؟» / «این مهارت رو توضیح بده» / «از صفحه عکس بگیر و بگو چی می‌بینی» / «چطور برم توی منوی Crafting؟» / `what should I do next?`
- Game Assist control: «خودت برو توی منوی Skills و بازش کن» / «برو توی اینونتوری» / `click on Crafting` (explicit imperatives; runs directly with no confirmation, bounded steps, Stop button)
- Panel move: «پنل رو ببر بالا راست» / «پنل رو ببر وسط» / `move panel to bottom left` (or F8 + arrows)
- TTS voice: «صدای فارسی رو انتخاب کن» / «صدای انگلیسی» / «صدای خودکار» / «صدا رو روشن کن»
- Modes: «حالت wake word رو روشن کن» / «عامل کامپیوتر رو خاموش کن» / «راهنمای بازی رو خاموش کن» / «کنترل بازی رو خاموش کن» / «حافظه رو پاک کن» / `doctor`
- Close/kill panel: «پنل رو ببند» (close window; active task may finish in background) / «خودت رو ببند» / «پروسه‌ت رو ببند» / «فورس کیل کن» / `close panel` / `force kill` (SIGKILL whole assistant process tree)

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
│  replies · echo-guarded TTS (Piper fa/en) · orb states         │
│  F8 move mode / voice panel move · Stop cancels active task    │
└───────────────┬───────────────────────────────────────────────┘
                │ orchestrator.handle_text()
                ▼
┌───────────────────────────────────────────────────────────────┐
│ voice/orchestrator.py                                         │
│  rule intents · agent fallback · memory · model overrides      │
│  planner fallback (qwen / OpenCode) · chat fallback           │
│  Screen Help / Game Assist (vision + bounded control loop)    │
└───────┬───────────────────────┬──────────────────────┬────────┘
        ▼                       ▼                      ▼
 execution/bridges.py    execution/portal_daemon   diagnostics/doctor.py
 cosmic windows, apps,   (RemoteDesktop+ScreenCast)  single JSON health report
 files, Obsidian,        portal.sock → move/click/scroll/type/shot
 OpenCode, search        virtual_input.py uinput mouse/keyboard
                         execution/screen_capture.py + voice/vision.py
                         screenshot → OpenCode --file vision models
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
- `continuous_listen`, `barge_in` (default true: spoken stop/cancel while busy), `queue_max`
- `tts.enabled`, `engine` (`auto|piper|spd-say`), `voice` (`auto`, Persian/English Piper voice name or `fa`/`en`)
- `conversation.memory_turns` (default 2)
- `opencode.default_model` (`deepseek|muse|auto`), `default_effort` (`auto|low|medium|high|max`)
- `mouse_keyboard_voice.enabled`
- `agent.enabled` (default true), `agent.max_steps` (default 25, max 60), `agent.action_delay_s` (0.25),
  `agent.max_batch_actions` (6), `agent.ask_timeout_s` (120), `agent.model_timeout_s` (120),
  `agent.model` (`auto|deepseek|muse`), `agent.effort` (`auto|low|medium|high|max`, default `low` for fast steps; `low` is the lowest available OpenCode variant — `minimal`/`none` are rejected by the provider),
  `agent.max_image_width` (default 1600; 0 disables downscale), `agent.change_wait_s` (default 1.5s),
  `agent.stream_actions` (default true), `agent.use_atspi` (default true),
  `agent.annotations_enabled` (default true), `agent.private_mode` (`off`|`active_app`),
  `agent.safety.block_dangerous_keys` (default true), `agent.safety.dangerous_keys` (extra combos),
  `agent.safety.protected_apps` (password-manager tokens; defaults cover Bitwarden, KeePassXC, 1Password,
  Dashlane, LastPass, Proton Pass, Keeper, Enpass, seahorse, keychain, Passwords, …)
- `shortcuts.stop` (default `ctrl+alt+shift+s`), `shortcuts.force_kill` (default `ctrl+alt+shift+k`) —
  installed conflict-safely by `scripts/install_cosmic_f9.sh`; Esc is never used
- `game.screen_help_enabled`, `game.assist_control_enabled`,
  `game.max_steps` (default 4, max 10), `game.action_delay_s` (default 0.6),
  `game.model` (`auto|deepseek|muse`), `game.effort` (default `low`)
- `ui.panel_pos` (`{ml, mt}` saved panel position)

Allowed OpenCode models:

| Key | Model ID | Label |
| --- | --- | --- |
| `deepseek` | `opencode-go/deepseek-v4.1-flash` | DeepSeek V4.1 Flash |
| `muse` | `opencode-go/muse-ember-1.1` | Muse Ember 1.1 |

DeepSeek Pro is not offered and is rejected by bridges/planner/MCP.

## Tests

```bash
uv run pytest -q
# 431 passed
```

Tests cover VAD endpointing, FIFO queue bounds/ordering/dedupe, wake-phrase variants/filtering, fuzzy
Persian app-name variants, pending-agent supersession, English replies, conversation memory &
cross-backend history, model policy allowlist, doctor JSON schema, voice mouse/keyboard dry-run & mocked
execution, TTS worker + Persian Piper/fallback selection, wake-word model/trigger, panel settings/queue/TTS
echo guard, clickable text entry, F8 keyboard move mode & persistence, direct execution with no
approval/preview gating (legacy preview config ignored), Skydive-style free-form computer agent (action JSON,
multi-step execution, clarification continuation, stop, rule non-hijacking, safety validation), vision
prompts/JSON action parsing, Screen Help/Game Assist flow + cancellation, STT game vocabulary/auto
language + TinyASR engine/fallback, safety guard (dangerous keys, protected apps), screenshot masking/private mode/resize, streaming
JSON action parser + streamed execution, change gate (Freefall-derived), crash-isolated AT-SPI refs,
annotation overlay + marks, barge-in sequencing, conflict-safe shortcut installer, MCP agent/panel tools,
benchmark + offline fake E2E. See [docs/TESTING.md](docs/TESTING.md) and [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

- **Automated CI** runs the test suite on `ubuntu-24.04` under `xvfb-run` (see `.github/workflows/tests.yml`).
  It installs `at-spi2-core` and `gsettings-desktop-schemas`; the doctor's AT-SPI probe and agent UI-element
  snapshots run in child processes so a missing accessibility bus can never crash the assistant/tests.
- **Live desktop checks** (COSMIC portal input, real microphone, wake word, TTS audio, AT-SPI apps, window
  snap, GPU STT, global stop/kill shortcuts, annotation overlay) require a real Pop!_OS/COSMIC session and
  cannot be fully exercised in headless CI.
  See the manual checklist in [docs/TESTING.md](docs/TESTING.md).
- Full setup steps: [docs/SETUP.md](docs/SETUP.md) · Troubleshooting: [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).

## Project structure

```text
src/voice_computer_use/
  config/settings.py        runtime assistant.json schema/load/save
  security/policy.py        policy, kill switch, audit
  security/agent_guard.py   dangerous-key guard, protected-app detection (password managers)
  observation/atspi_worker.py
  execution/                portal input daemon/client, COSMIC windows, snap, virtual/voice input,
                            screen_capture (portal screenshot + privacy masks + resize + change polling),
                            screen_diff (Freefall-derived screen-change gate), atspi_bridge (isolated
                            subprocess element refs), semantic actions, bridges, micro agent, protocols
  diagnostics/doctor.py     health report JSON + CLI
  voice/                    brain (LLM-native loop), tools, task_manager, memory_store, planner, orchestrator, vision (OpenCode screenshot analysis/action JSON,
                            streaming), streaming_json (incremental action parser), computer_agent,
                            STT, VAD, queue, wake daemon, TTS (Piper English/Persian + fallback), memory,
                            model policy, replies, normalization
  ui/floating_box.py        GTK3 layer-shell floating panel + settings panel + F8 move mode + barge-in
  ui/annotation_overlay.py  click-through full-screen annotation overlay (Cairo marks)
  server.py                 MCP server tools (including agent/panel control)
scripts/                    launch/hotkey/move/stop/kill/install/portal helper scripts,
                            bench_agent.py, e2e_fake.py, download_tts_voice.sh
config/                     policy + example runtime configs
systemd/                    wake-word service template
packaging/                  desktop entry template
assets/icons/               voice-computer-use icon
docs/                       setup, usage, architecture, security, benchmarks, testing, troubleshooting
tests/                      pytest suite (431 tests)
THIRD_PARTY_NOTICES.md      MIT attribution for adapted Freefall code/prompt guidance
```

## License

MIT — see [LICENSE](LICENSE). Portions adapted from Freefall (MIT) are noted in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
