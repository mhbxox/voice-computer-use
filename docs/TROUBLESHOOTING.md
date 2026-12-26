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
- **No speech recognized**: model `MohammadBeigi/faster-whisper-large-v3-turbo-persian-int8` downloads on first
  use to `~/.cache/huggingface/hub/`; ensure network for first download or pre-populate cache. CUDA failure falls
  back to CPU; ensure `LD_LIBRARY_PATH` includes nvidia cuBLAS/cuDNN wheel libs (launch scripts set this).
- **VAD cuts off too early/late**: adjust `auto_end.silence_ms` (default 800ms), `initial_silence_ms` (6000ms),
  `max_duration_s` (20s), `min_speech_ms` (250ms), or disable auto-end in Settings. Voice «حالت auto end رو خاموش کن».
- **Continuous queue not listening**: check `continuous_listen` toggle (default on); if TTS enabled, listening
  resumes after TTS finishes (echo guard); when queue is full (`queue_max`, default 10) audio is dropped with a reply.
- **Wake word false triggers / not triggering**: default model `hey_jarvis`; increase `wake_word.threshold` (0.55)
  or `patience_frames` (3), or choose a different pretrained model in Settings. Check `systemctl --user status
  voice-wake-word` and `/tmp/opencode/wake-daemon.log`; control socket `wake.sock` supports `status`. Wake is
  paused while panel records/TTS speaks. Saying wake word with panel closed launches
  `scripts/launch_panel.sh --start-listening` (check `/tmp/opencode/panel-launch.log`).

## TTS

- **No audio**: default `spd-say` requires `speech-dispatcher` (+ espeak-ng backend packages); test
  `spd-say -w -l en "hello"`. TTS is off by default — turn on in Settings or say «صدا رو روشن کن».
- **Piper voice**: install `piper` binary + `.onnx` voice model; set TTS voice to path/label in Settings;
  otherwise fallback to `spd-say`. Echo guard pauses mic/wake during speech.

## Planner / OpenCode / models

- **Local brain unreachable**: ensure Ollama running (`curl http://127.0.0.1:11434/api/tags`) and
  `ollama pull qwen2.5:3b`; adjust URL/model in `~/.config/voice-computer-use/planner.json`.
- **OpenCode errors**: `opencode models | grep -E 'deepseek|muse'` must list
  `opencode-go/deepseek-v4.1-flash` and `opencode-go/muse-ember-1.1`. Ensure authenticated/entitled
  `opencode-go` access. DeepSeek Pro is rejected by design.
- **First OpenCode call slow**: CLI/agent startup can take several seconds; planner/chat timeout defaults 60s.
- **Wrong model/effort**: Settings → OpenCode card, or voice «مدل دیفالت رو بذار روی میوز» / «افورت دیفالت رو
  بذار روی high»; temporary override «این تسک رو با دیپ‌سیک روی افورت high انجام بده» reverts automatically.
  Use `python -m voice_computer_use.voice.model_policy` info via `voice-doctor` or inspect `assistant.json`.

## UI / panel

- **Panel missing**: launch `uv run voice-panel` from repo or desktop entry; check `/tmp/opencode/panel-launch.log`;
  single-instance lock `/tmp/opencode/voice-panel-instance.lock`; kill duplicates `pkill -f voice-panel`.
- **F9 doesn't work**: `./scripts/install_cosmic_f9.sh` (backs up COSMIC custom shortcuts file); ensure F9 not
  already bound; test `wtype -k F9` or press F9. Shortcut calls `scripts/panel_hotkey.sh` (uses `panel.sock`).
- **Settings panel**: toggle button `⋯`; dropdown menus styled dark; changes saved automatically to
  `assistant.json`; wake toggle controls wake daemon via `wake.sock`.
- **Preview stuck**: pending preview expires after 120s automatically; say `yes`/«تایید» or `no`/«لغو»;
  `clear_pending_preview` in tests; no execution occurs until approval.

## AT-SPI / Telegram / Obsidian

- **AT-SPI fail**: `gir1.2-atspi-2.0` + `at-spi2-core` session bus; accessibility enabled in COSMIC. doctor
  `atspi_bus` reports accessible app count. Telegram search needs Telegram accessibility labels.
- **Obsidian vault not found**: set `OBSIDIAN_VAULT=/path/to/vault` if auto-detect fails (looks for `.obsidian`
  under `~/Documents`).
- **Policy denied**: check `config/policy.toml` allowed apps/write roots; logs in `logs/audit-*.jsonl`.
  Kill switch: `scripts/kill-switch.sh`; resume: `scripts/resume-switch.sh`.

## Reset state

- Runtime state/sockets: `~/.local/state/voice-computer-use/` (conversation history, recent windows, doctor
  report, portal token/session) — remove individual files to reset; portal token removal triggers pair dialog.
- Config: `~/.config/voice-computer-use/assistant.json` and `planner.json` (examples in `config/`).
- Logs: `/tmp/opencode/*.log` and `logs/audit-*.jsonl` (gitignored).
