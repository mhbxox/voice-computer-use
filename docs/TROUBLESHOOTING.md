# Troubleshooting

Start with the single-JSON doctor report:

```bash
uv run voice-doctor --json | python3 -m json.tool
# saved at ~/.local/state/voice-computer-use/doctor-latest.json
```

Doctor checks (12): `portal_daemon`, `atspi_bus`, `microphone`, `stt_model`, `planner`, `vad`,
`wake_word`, `tts`, `virtual_input`, `runtime_libs`, `config_and_state`, `security_policy`.

## Portal / mouse / keyboard / window control

- **`portal_daemon` fail or `Invalid session`**: ensure daemon is running:
  `./scripts/start_portal_daemon.sh`; log `/tmp/opencode/portal-daemon.log`.
  First pairing may show COSMIC consent dialog; approve once. Avoid killing/restarting the daemon casually
  (it holds the paired persistent session). If `portal.sock` stale, restart daemon once.
- **Clicks/moves not working**: COSMIC scale is 1.25 (logical 1536×864 ↔ physical 1920×1080); assistant converts
  automatically. Check portal status via `uv run voice-doctor --json`.
- **Keyboard shortcuts not applying**: COSMIC portal/wtype ignores Ctrl/Shift; assistant uses uinput virtual
  keyboard (`/dev/uinput` must be user-writable — check `ls -l /dev/uinput`; install `python3-evdev`).
- **Window snap not snapping**: requires a titlebar (CSD) and pointer drag; window is activated/unmaximized and
  dragged to left/right screen edge. If window has no titlebar (fullscreen/kiosk), restore first.
- **No titlebar/tiling protocol**: COSMIC toplevel manager supports activate/close/maximize/minimize/fullscreen,
  not half-screen; snap uses real mouse drag. If `list_windows` fails, check `pywayland` and `wayland-0/1` env.

## Microphone / STT / VAD

- **`microphone` fail**: install `libportaudio2`; check `arecord -l` / `wpctl status`; `sounddevice` default input.
- **No speech recognized**: default STT is TinyASR via `audiocpp_cli`. Check that
  `~/.local/share/tinyasr/tinyasr-en-fa-q4_0.gguf` and `~/app/audio.cpp/build/bin/audiocpp_cli` exist (override
  with `TINYASR_MODEL` / `TINYASR_CLI`). `voice-doctor` reports TinyASR or the fallback. If it fails, the
  assistant falls back to faster-whisper (`MohammadBeigi/faster-whisper-large-v3-turbo-persian-int8`), which
  downloads on first use to `~/.cache/huggingface/hub/`. Force the fallback with `STT_ENGINE=whisper`. CUDA
  failure falls back to CPU; ensure `LD_LIBRARY_PATH` includes nvidia cuBLAS/cuDNN wheel libs (launch scripts set
  this). Set `TINYASR_TIMEOUT_S` if your machine is very slow.
- **Recording stays on / auto-end never fires, or it says “Heard nothing” after you speak**: sounddevice
  delivers `(N, 1)` frames; `VADTracker` now flattens them before computing RMS. Check `auto_end.enabled`
  and `continuous_listen` in Settings; with continuous listening off, press the stop button (■) to finalize.
- **VAD cuts off too early/late**: adjust `auto_end.silence_ms` (default 800ms), `initial_silence_ms` (6000ms),
  `max_duration_s` (20s), `min_speech_ms` (250ms), or disable auto-end in Settings. Voice «حالت auto end رو خاموش کن».
- **Continuous queue not listening**: check `continuous_listen` toggle (default on); if TTS enabled, listening
  resumes after TTS finishes (echo guard); when queue is full (`queue_max`, default 10) audio is dropped with a reply.
- **Wake word false triggers / not triggering**: default model `hey_jarvis` with tuned defaults
  `wake_word.threshold=0.40` and `patience_frames=1` (Persian-accented “hey jarvis” often scored below the old
  0.55×3 rule). If it still misses, try a clearer “hey jarvis” near the mic or another pretrained model in
  Settings (`hey_mycroft`, `alexa`, …); if it triggers on background speech, raise threshold (~0.5) or
  `patience_frames` (2–3). Check `systemctl --user status voice-wake-word` and `/tmp/opencode/wake-daemon.log`
  for `wake detected`; control socket `wake.sock` supports `status`. Wake is paused while panel records/TTS
  speaks. Saying wake word with panel closed launches `scripts/launch_panel.sh --start-listening` (check
  `/tmp/opencode/panel-launch.log`). While the panel is already open and continuous listening is on, the wake
  phrase can also be captured by the recording; `voice/wake_phrase.py` recognizes common variants (e.g. TinyASR
  output «هیجان نیست»، «حیجارویس»، «پیجابیس») and ignores wake-only captures silently, and strips a leading wake
  phrase from commands like “Hey Jarvis, تلگرام رو ببند”.
- **Mic clipping / misrecognition**: recent recordings peaking at 1.0 with several percent clipped samples can
  hurt STT. Lower the microphone input gain (e.g. `alsamixer` or PipeWire `wpctl set-volume`), speak a bit
  farther from the mic, and prefer clear Persian/English phrasing. STT variants such as «تبگرام»، «تلویام»،
  «تلگرم» still match built-in app shortcuts (e.g. closing/opening Telegram). Short noise is sent to chat/planner
  rather than the visual computer-use agent.

## Free-form computer-use agent (Skydive-style)

- **A request didn't run / old "I didn't catch a command" reply**: enable `agent.enabled` (default true) with
  «عامل کامپیوتر رو روشن کن» / `computer agent on`; ensure `VOICE_AGENT` and `VOICE_PLANNER` env are not `0`.
  Built-in shortcut rules are only fast paths now; any unmatched non-chat request goes to the agent.
- **`AGENT_DISABLED` / `AGENT_MODEL` errors (`OPENCODE_NOT_FOUND`, `VISION_CLI_ERROR`, `VISION_TIMEOUT`, `VISION_EMPTY`)**:
  agent uses the same OpenCode CLI/vision models as Screen Help; verify `opencode models | grep -E 'deepseek|muse'`
  and auth. If every task fails immediately with `VISION_EMPTY`, the process may be picking up the wrong
  `opencode` binary from a minimal GUI PATH (e.g. `/usr/bin/opencode` = `opencode-rune`, which exits 0 with empty
  output). The assistant resolves `VOICE_OPENCODE_BIN` / `OPENCODE_BIN`, then `~/.opencode/bin/opencode`,
  `~/.local/bin/opencode`, and `scripts/launch_panel.sh` prepends `~/.opencode/bin` to PATH. Check which binary
  answers with `opencode --version` (must be the OpenCode CLI, not `opencode-rune`). First call can take several
  seconds (`agent.model_timeout_s` default 120s). Speed tips: keep
  `agent.effort=low` (default), keep batching enabled (`agent.max_batch_actions` default 6) and `agent.model`
  on the faster model; batching + persistent sessions cut typical tasks from ~50s to 1–2 vision calls. Inspect
  why a run was slow via timestamps of `agent_action` lines in `logs/audit-*.jsonl` (model time = gap between
  actions/log start; action delay is only `agent.action_delay_s` 0.25s).
- **Agent asks a question and waits**: only when an essential detail is genuinely missing (there is no
  confirmation/approval step; explicit commands run directly). Reply with the detail; the same task continues
  with previous actions. «نه/لغو» cancels; a new imperative command (e.g. «تلگرام رو ببند») supersedes/clears
  the old pending clarification and runs normally; pending ask expires after `agent.ask_timeout_s` (120s).
- **Repeated bubbled/duplicate commands**: identical pending queue items are coalesced, and repeated queued
  voice open/close commands for the same phrase within 8s are suppressed (TinyASR may alternate «رو»/«و»).
- **Agent stops at step limit (`AGENT_MAX_STEPS`)**: say «ادامه بده»/`continue` to resume with action history, or
  raise `agent.max_steps` (max 60). Check `actions`/audit `agent_action` entries in `logs/audit-*.jsonl` to see
  what it did.
- **Stop / interrupt**: press **■ Stop** on the panel (cancels active agent and kills an in-flight vision call)
  or type a new instruction while busy; the new instruction interrupts the current agent. Kill switch
  (`scripts/kill-switch.sh`) is checked every step and returns `KILL_SWITCH_ACTIVE`.
- **Force kill / close process**: use the red **!** button while busy or **Settings → Force Kill** to SIGKILL
  the entire assistant process tree immediately; or say «خودت رو ببند»/«پروسه‌ت رو ببند»/«فورس کیل کن». These
  self-control phrases are handled directly (never by GUI clicking/alt+tab). «پنل رو ببند» / `close panel` just
  closes the window gracefully. If the panel was force-killed, launch it again normally; the stale session file
  is cleaned automatically.
- **Persistent session / stale session**: the panel opens one OpenCode session on startup (state file
  `~/.local/state/voice-computer-use/agent_session.json`, shown as `agent_session` in panel `state`) and
  deletes it on panel close—unless a task is still running, in which case the active task is allowed to finish
  in the background first (pending queued commands are dropped, the panel process waits until the task ends,
  then deletes only its own session). Closing the window releases the launcher lock and removes `panel.sock`
  immediately, so you can reopen the panel at any time even while the old task is still finishing; the new
  panel gets a fresh session and does not interfere with the old background task/session. If a session gets slow/bloated after many tasks, close and reopen the panel to
  start fresh; if a killer/crash left `agent_session.json`, the next panel start deletes the stale session
  before creating a new one. If `opencode` reports an invalid/stale session mid-task, the agent rotates to a
  new session and retries with a full prompt.
- **Agent types/clicks in the wrong place**: it uses screenshot pixels converted to COSMIC logical coordinates
  (1920×1080 → 1536×864 at 125%) and prefers keyboard shortcuts; if a field isn't focused, it should click first.
  You can steer with a follow-up instruction or rerun with more specific wording/Language. For games that
  capture the pointer, keys/F8 panel move + Screen Help or keyboard-only guidance may work better.
- **Agent too broad / unwanted actions**: set `agent.enabled=false` or say «عامل کامپیوتر رو خاموش کن»; use
  `agent.max_steps=1..5`, use **■ Stop**, or keep the kill switch handy. Model output is treated as untrusted
  data; never leave it running on pages with untrusted instructions.
- **`ACTION_BLOCKED` / model key combos rejected**: the non-blocking safety guard blocks dangerous combos
  (`alt+f4`, `ctrl+w/q`, `super+q/w/l/r`, `ctrl+shift+w/q/delete`, `shift+delete`, `ctrl+alt+delete/backspace`,
  `ctrl+f4`) for agent/planner/Game Assist actions and records `agent_guard/blocked` in audit. Add extras with
  `agent.safety.dangerous_keys` or disable with `agent.safety.block_dangerous_keys=false`.
- **`SCREEN_PROTECTED` / `SCREEN_PRIVATE_FAILED`**: the active app matched `agent.safety.protected_apps`
  (password manager) so the screenshot was deleted and not sent; or `agent.private_mode="active_app"` could not
  find active window geometry (fail closed). Switch away from the password manager; for private mode ensure
  the active window reports geometry via COSMIC (`voice-doctor`). Background protected windows are masked
  black; inspect `/tmp/opencode/screen-latest.png` after a run. `agent.max_image_width` (default 1600) downscales
  screenshots; set 0 to send full resolution if small text is unreadable.
- **`STALE_REF` / `ATSPI_UNAVAILABLE` / wrong element refs**: set `agent.use_atspi=false` to skip accessibility
  snapshots and rely on coordinates. The bridge runs in a child process and silently falls back when the
  accessibility bus is unavailable; on Telegram/AT-SPI apps check `voice-doctor` AT-SPI status and that
  `at-spi2-core`/`gsettings-desktop-schemas` are installed. Refs refresh every screenshot, so never reuse an
  old `eN` ref after the UI changed.
- **Annotations don't appear / block clicks**: marks require `agent.annotations_enabled=true` and a running
  panel (overlay lives in the panel process; `panel.sock` must accept `annotate`). Overlay is click-through
  by design and auto-clears after `duration_s` (default 8s); test manually
  `{"cmd":"annotate","marks":[{"type":"circle","x":100,"y":100,"r":40}]}` to `panel.sock`. If marks are offset,
  check that model marks are screenshot-pixel coords (they are scaled to logical screen); inspect panel log for
  `annotation overlay error`.
- **Streaming / change gate**: `agent.stream_actions=false` disables incremental parsing if a provider's event
  format is unusual; the loop then parses the whole response. `agent.change_wait_s=0` disables polling after
  actions; otherwise an unchanged screen is polled up to `change_wait_s` and described in the follow-up. If a
  screen is intentionally animated, the gate may wait the full timeout before continuing — lower it or set 0.
- **Agent/Screen Help benchmark**: run `PYTHONPATH=src .venv/bin/python scripts/e2e_fake.py` and
  `.venv/bin/python scripts/bench_agent.py --fake`; see [BENCHMARKS.md](BENCHMARKS.md). Live benchmark
  `--live --task "..."` uses real OpenCode/portal.

## Screen Help / Game Assist

- **`SCREEN_HELP_DISABLED` / `GAME_CONTROL_DISABLED`**: enable in Settings → Game Assist or say «راهنمای بازی
  رو روشن کن» / «کنترل بازی رو روشن کن».
- **`SCREENSHOT_FAILED` / portal error**: Screen Help uses `portal.sock` (`shot`); run `voice-doctor --json`
  and ensure the portal daemon is paired/running (`./scripts/start_portal_daemon.sh`). The daemon holds the
  ScreenCast stream used for screenshots.
- **`OPENCODE_NOT_FOUND` / `VISION_CLI_ERROR` / `VISION_TIMEOUT` / `VISION_EMPTY`**: install/authenticate the
  `opencode` CLI and verify `opencode models | grep -E 'deepseek|muse'`; vision uses `opencode run --format json
  --model <model>#<effort> --file <png>`. First call can be slow; timeout is 120s. `VISION_EMPTY` (no text answer
  from the model) is retried once automatically; if it repeats, inspect detail / provider status. Choose
  `game.model`/`game.effort` in Settings or `assistant.json` (DeepSeek V4.1 Flash or Muse Ember 1.1; DeepSeek
  Pro rejected). Multi-step requests that merely mention "screenshot" (e.g. «… بعد برو …») route to the
  free-form computer-use agent instead of the short Screen Help loop.
- **Wrong language / missing game terms**: Screen Help answers Persian for Persian questions and English for
  English; it keeps English game/UI terms. If model output is unclear, ask a more specific question or try
  the other vision model.
- **Control doesn't click where expected**: coordinates returned by the model are screenshot pixels and are
  scaled to COSMIC logical coords (e.g. 1920×1080 screenshot → 1536×864 logical at 125%). Requires portal
  input + `/dev/uinput`; check `voice-doctor`. In games that capture the mouse, keyboard actions or the fresh
  screenshot step may be needed; model is prompted to prefer keys/menus when pointer is locked. Panel move
  mode (F8) works regardless.
- **Stop / cancel**: press ■ Stop on the panel (visible while busy) or send `{"cmd":"stop"}` / `{"cmd":"cancel"}`
  to `panel.sock`; this cancels the loop, clears the queue and kills an in-flight vision CLI call.
- **No confirmation prompts**: Game Assist control and agent tasks run directly; there is no preview/approve
  step. Use **■ Stop** or the kill switch to stop an active task.
- **Unexpected spam of inputs**: set `game.assist_control_enabled=false` / `game.max_steps=1`; audit log
  `logs/audit-*.jsonl` has `game_control` entries.

## TTS

- **No audio**: default `spd-say` requires `speech-dispatcher` (+ espeak-ng backend packages); test
  `spd-say -w -l en "hello"` / `spd-say -w -l fa "سلام"`. TTS is off by default — turn on in Settings or say
  «صدا رو روشن کن».
- **Persian Piper voice**: download with `./scripts/download_tts_voice.sh fa_IR-amir-medium` (saved to
  `~/.local/share/piper-voices/`, override with `PIPER_VOICES_DIR`). `piper` binary comes from `piper-tts`
  (`uv sync`). `tts.voice=auto` selects Persian for Persian text, English for English (if English Piper voice
  absent it falls back to `spd-say`); `fa` forces Persian Piper, `en` forces English; specific voice names pick
  that `.onnx`. Set in Settings → TTS voice or say «صدای فارسی رو انتخاب کن». Check `voice-doctor` tts detail.
- **Piper produces no sound**: verify `piper --model <voice.onnx> --output-file /tmp/x.wav` works and a player
  (`pw-play`/`paplay`/`aplay`) exists; otherwise fallback to `spd-say`. Echo guard pauses mic/wake during speech.

## Planner / OpenCode / models

- **Local brain unreachable**: ensure Ollama running (`curl http://127.0.0.1:11434/api/tags`) and
  `ollama pull qwen2.5:3b`; adjust URL/model in `~/.config/voice-computer-use/planner.json`.
- **OpenCode errors**: `opencode models | grep -E 'deepseek|muse'` must list
  `opencode-go/deepseek-v4.1-flash` and `opencode-go/muse-ember-1.1`. Ensure authenticated/entitled
  `opencode-go` access. DeepSeek Pro is rejected by design.
- **First OpenCode call slow**: CLI/agent startup can take several seconds; planner/chat timeout defaults 60s.
- **Brain unavailable or behaving oddly**: in `brain.mode="llm"` the brain falls back to the legacy engine automatically when the OpenCode call fails — except after a brain **timeout** (no second legacy run is stacked on top). Force legacy with `VOICE_BRAIN_MODE=legacy` or `"brain": {"mode": "legacy"}` in assistant.json. Long-term memory is `~/.local/state/voice-computer-use/longterm_memory.json` — delete it (or say «حافظه بلندمدت رو پاک کن» via memory tools) to forget everything.
- **Panel/settings voice commands** («پنل رو ببند», «خودت رو ببند», «تنظیمات رو نشون بده», «صدا رو روشن کن») are deterministic infrastructure: they bypass the brain and run in the legacy parser, so they work even if the model is unreachable.
- **Brain session**: the brain uses its own rotating OpenCode session (`ses_brain_*`, «دستیار صوتی - مغز»), separate from the visual agent's «دستیار صوتی» session; it rotates every 40 model calls. Stop interrupts an in-flight brain/vision call immediately.
- **`write_file` tool denied (`PATH_NOT_ALLOWED`)**: model-driven file writes are restricted to your home directory and `/tmp`; system dirs and `~/.config`, `~/.ssh`, `~/.gnupg` are always denied.
- **Wrong model/effort**: Settings → OpenCode card, or voice «مدل دیفالت رو بذار روی میوز» / «افورت دیفالت رو
  بذار روی high»; temporary override «این تسک رو با دیپ‌سیک روی افورت high انجام بده» reverts automatically.
  Use `python -m voice_computer_use.voice.model_policy` info via `voice-doctor` or inspect `assistant.json`.

## UI / panel

- **Panel missing**: launch `uv run voice-panel` from repo or desktop entry; check `/tmp/opencode/panel-launch.log`;
  single-instance lock `/tmp/opencode/voice-panel-instance.lock`; kill duplicates `pkill -f voice-panel`.
- **F9 doesn't work**: `./scripts/install_cosmic_f9.sh` (backs up COSMIC custom shortcuts file); ensure F9 not
  already bound; test `wtype -k F9` or press F9. Shortcut calls `scripts/panel_hotkey.sh` (uses `panel.sock`).
- **Stop/kill global shortcuts don't work**: rerun `./scripts/install_cosmic_f9.sh`; it backs up
  `~/.config/cosmic/com.system76.CosmicSettings.Shortcuts/v1/custom` and adds Ctrl+Alt+Shift+S/K only when
  not already bound (conflicts print a warning and are preserved). Override with `STOP_COMBO=... KILL_COMBO=...`
  or `shortcuts.stop`/`shortcuts.force_kill`; Esc is rejected by the installer. Shortcuts call
  `scripts/panel_stop_hotkey.sh` (`{"cmd":"stop"}`) and `scripts/panel_force_kill_hotkey.sh` (`{"cmd":"force_kill"}`).
  Check `panel.sock` exists (`ls ~/.local/state/voice-computer-use/`), and test:
  `echo '{"cmd":"stop"}' | nc -U ~/.local/state/voice-computer-use/panel.sock`.
- **Barge-in doesn't cancel**: ensure `barge_in=true` (default), `continuous_listen=true`, and TTS is not
  holding the mic (echo guard); look for `barge-in stt`/`barge-in stop` lines in the panel log. Stop phrases
  are short («وایسا»، «توقف»، «بسه»، «کافیه»، «لغو»، `stop`, `cancel`, `abort`, …); force kill needs explicit
  «فورس کیل»/`force kill`. Normal utterances while busy are queued as text, not run immediately.
- **F8 / panel move doesn't work**: rerun `./scripts/install_cosmic_f9.sh` to add F8 (calls
  `scripts/panel_move_hotkey.sh` → `{"cmd":"move_mode"}`); in move mode use arrows/WASD, Shift = faster,
  Enter/Esc = done. Voice «پنل رو ببر بالا راست» sends `move_panel` to `panel.sock`. Saved position is
  `ui.panel_pos` in `assistant.json`; delete that key to reset to top-center.
- **Panel launcher says already open / won't start**: check for a stale lock holder with
  `fuser -v /tmp/opencode/voice-panel-instance.lock` and a running `voice-panel`; the portal daemon is launched
  with the lock fd closed so it no longer holds the launcher lock. Remove the lock file only if no panel is
  running.
- **Settings panel**: toggle button `⋯`; dropdown menus styled dark; changes saved automatically to
  `assistant.json`; wake toggle controls wake daemon via `wake.sock`.

## AT-SPI / Telegram / Obsidian

- **AT-SPI fail**: `gir1.2-atspi-2.0` + `at-spi2-core` + `gsettings-desktop-schemas` (missing schemas make the
  AT-SPI bus launcher trap; doctor now probes in a subprocess and reports the failure safely). Accessibility
  enabled in COSMIC; doctor `atspi_bus` reports accessible app count. Telegram search needs Telegram
  accessibility labels.
- **Obsidian vault not found**: set `OBSIDIAN_VAULT=/path/to/vault` if auto-detect fails (looks for `.obsidian`
  under `~/Documents`).
- **Policy denied**: check `config/policy.toml` allowed apps/write roots; logs in `logs/audit-*.jsonl`.
  Kill switch: `scripts/kill-switch.sh`; resume: `scripts/resume-switch.sh`.

## Reset state

- Runtime state/sockets: `~/.local/state/voice-computer-use/` (conversation history, recent windows, doctor
  report, portal token/session) — remove individual files to reset; portal token removal triggers pair dialog.
- Config: `~/.config/voice-computer-use/assistant.json` and `planner.json` (examples in `config/`).
- Logs: `/tmp/opencode/*.log` and `logs/audit-*.jsonl` (gitignored).
