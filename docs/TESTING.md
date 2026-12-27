# Testing Guide

## Automated tests

```bash
uv sync --frozen
uv run pytest -q
# 120 passed
```

The suite includes:

| Area | Tests |
| --- | --- |
| VAD + queue | `tests/test_vad_queue.py` (trailing silence, initial timeout, max duration, blip rejection, FIFO bounds/ordering/clear) |
| Preview mode | `tests/test_preview_mode.py` (approval/denial, 120s TTL, unrelated command waits, read-only bypass, Persian approval) |
| Conversation & memory | `tests/test_conversation.py` (last 2 assistant turns, cross-backend history, clear memory, temporary model override chat) |
| Model policy | `tests/test_model_policy.py` (only DeepSeek/Muse Ember, no DeepSeek Pro, effort parsing, defaults persistence, planner mapping) |
| Orchestrator & security | `tests/test_orchestrator.py`, `tests/test_security.py`, `tests/test_voice_input.py`, `tests/test_wake_word.py`, `tests/test_planner.py` |
| Doctor | `tests/test_doctor.py` (single JSON, 12 checks, summary math, no sensitive fields) |
| TTS & Persian | `tests/test_tts.py` (engine detection, voice list, Persian Piper voice resolution, auto language selection, fallback, enabled/disabled worker callbacks) |
| Computer-use agent (Skydive-style) | `tests/test_computer_agent.py` (prompt/action JSON parsing, batches with terminal done, panel-lifetime persistent session lifecycle + stale cleanup + reuse across tasks + close/delete, short follow-ups, batch stop-on-error/replan, multi-step click/drag/type/hotkey/scroll/open_url/launch_app/done with coordinate scaling, free-form phrase routing, app/click/typing rule non-hijacking, ask→approve/deny continuation, stop cancel, preview gating, agent toggle/unsafe action validation) |
| Screen Help / Game Assist | `tests/test_vision_game.py` (vision guide/control prompts, JSON action parsing, screenshot→logical scaling, read-only help flow, bounded control loop, default confirmation + approve/execute, unsafe key rejection, toggles, cancellation after action, preview gating, TTS/game voice settings, STT game vocabulary + auto language) |
| Panel UI | `tests/test_panel_ui.py` (176×36 pill, drag math, orb frames, settings panel toggles including Game Assist/TTS voice, queue execution, preview orb, TTS echo guard, F8 move mode + persisted `ui.panel_pos`, Stop cancels active task) |
| AT-SPI/policy | `tests/test_phase1.py` (pruner redaction, policy allow/deny, write roots) |

### GitHub Actions CI

Workflow: `.github/workflows/tests.yml` (Ubuntu 24.04):

1. Installs system packages needed for headless tests (`python3-gi`, GTK3, GtkLayerShell, AT-SPI,
   `at-spi2-core`, `gsettings-desktop-schemas`, PortAudio, evdev, xvfb, speech-dispatcher).
   Without `gsettings-desktop-schemas`, the AT-SPI bus launcher itself traps with SIGTRAP; the doctor's
   AT-SPI probe also runs in a guarded subprocess so a broken accessibility bus can never crash the suite.
2. Creates a system-site-packages venv: `uv venv --system-site-packages`.
3. `uv sync --frozen` and runs `xvfb-run -a dbus-run-session -- uv run pytest -q`.

Tests use temporary config/memory paths via `tests/conftest.py`; they never touch your real assistant config,
conversation memory, portal daemon, or wake word daemon. Headless-verified locally under Xvfb + a fresh
`dbus-run-session` with a fake `$HOME` (no portal/AT-SPI daemons, 120 passed).

## Manual live checklist (COSMIC/Wayland desktop)

These require the real desktop session and hardware and are verified manually after UI/audio/input changes:

- [ ] `uv run voice-doctor --json` → 12 checks, inspect any `warn/fail` details.
- [ ] Launch panel (`./scripts/launch_panel.sh` or app launcher "Voice Panel"); pill is compact and draggable.
- [ ] Settings `⋯`: open/close, toggle switches, dropdown menus render dark/readable, Done works.
- [ ] F9 cycle: closed → opens panel; open idle → starts recording; recording → stops & sends.
- [ ] Voice command with real mic (e.g. «یه فایل به اسم تست بساز»): VAD auto-stops on silence and executes.
- [ ] Continuous queue: speak a second command while the first executes; it queues and runs sequentially.
- [ ] Wake word: enable in Settings; with panel closed say “hey jarvis” → panel opens and records;
      with panel open say it → listening starts; check wake pauses during recording/TTS.
- [ ] Preview mode: enable; command shows English preview and waits; `yes`/`بله` executes; `no`/`لغو`
      cancels; wait 120s for auto-cancel.
- [ ] Models: switch model/effort defaults via Settings/voice; one-shot override reverts after task;
      confirm DeepSeek Pro not selectable.
- [ ] TTS: enable; English reply spoken via Piper (English voice if installed) or `spd-say`; Persian reply
      (e.g. Screen Help in Persian) spoken by `fa_IR-amir-medium` Piper; `صدای فارسی`/`صدای انگلیسی` switch;
      microphone/wake pause during speech; Stop cancels speech.
- [ ] Free-form computer-use agent: say a request not covered by shortcuts (e.g. «توی گروه … یه نقطه بذار» in
      Telegram, or open browser/search/click result); verify it takes screenshots, moves position, asks before
      sensitive send/delete, replies in Persian/English, shows orb acting + status step labels, and stops with
      ■ Stop or new typed instruction. Verify `agent.max_steps` limit + «ادامه بده», preview confirmation,
      ask pending clarification/deny, and `agent_action` audit entries. Test with both DeepSeek and Muse.
- [ ] Panel-lifetime session: panel state socket shows `agent_session: ses_vcu_...` after startup; two
      consecutive tasks use the same session id; closing the panel when idle deletes `agent_session.json` and
      removes the session from `opencode session list`; reopening creates a new session id; force-killing the
      panel and reopening cleans the stale session.
- [ ] Close panel during an active agent task: window/panel socket close immediately, task continues to
      completion in background (check audit `agent_action` until `done`), session stays alive while running,
      then its session is deleted; pending queued commands are dropped.
- [ ] Reopen panel immediately while the old background task is still running: launch succeeds (launcher lock
      released on window close; not blocked by old process), new panel gets a new `agent_session` id, old task
      finishes and deletes only its old session without removing new `agent_session.json`; idle close/reopen
      repeats cleanly.
- [ ] Screen Help (read-only): with a game (e.g. DOS2 in Bottles) or Persian-translated tooltip visible, ask
      «این تولتیپ چیه؟» / «چطور برم توی Crafting؟»; verify reply language (Persian for Persian, English for
      English), English game terms kept, tooltip text read correctly. Test both DeepSeek and Muse Ember.
- [ ] Game Assist control: default `game.control_confirm=true` shows a confirmation preview for control
      commands; approve (`بله`/`yes`) executes bounded steps with orb `acting`; deny/timeout cancels.
      Stop (■) cancels mid-loop. With preview ON it is still gated; with `control_confirm` off verify bounded
      max steps, Stop works, audit log has `game_control` entries.
- [ ] Game Assist toggles: «راهنمای بازی رو خاموش کن» / «کنترل بازی رو خاموش کن» and Settings card disable each part.
- [ ] Panel move: F8 enters move mode (arrows/WASD/Shift/Enter/Esc) even while a game captures the pointer;
      reopen panel and confirm saved position restored; voice «پنل رو ببر بالا راست» works; drag also persists.
- [ ] Mouse/keyboard voice: move/click/scroll/type/key-combo and window snap work on COSMIC.
- [ ] Memory: ask a question, switch brain/backend, follow-up question keeps last 2 turns; clear memory works.
- [ ] Portal daemon: only restart if doctor reports portal failure; first pairing may need consent approval.

### Live vision & STT validation notes (Dec 2026)

- DeepSeek V4.1 Flash and Muse Ember 1.1 both read the Persian DOS2 screenshots correctly via
  `opencode run --format json --model ... --file <png>`, transcribed tooltips and explained English terms
  (inventory, skill, crafting, tooltip, Source/AP). End-to-end `handle_text` Screen Help with DeepSeek
  returned a Persian description of the live screen in ~17s.
- Live free-form agent check (DeepSeek V4.1 Flash low): a natural request to move the mouse right ran
  `computer_agent` (screenshot → move action → fresh screenshot → move → `done`) in ~19s before batching;
  after adding persistent sessions + action batches the same check took ~12s and returned 2 moves + done
  from a single batched response path. OpenCode provider latency (not CLI startup) dominates each vision
  call (~3–12s at effort low); the Telegram "send a dot" flow previously recorded by the user took ~44s for
  4 actions (5 separate calls × 9–13s), whereas a batched flow returns click→click→type→enter (+ done) in
  1–2 calls. Audit `agent_action` entries record every executed step either way. OpenAI Skydive /
  open-source alternatives (open-skydive, openSkydive, OpenDive) were reviewed for architecture: continuous
  screen feedback, free-form speech/text requests, step-by-step click/type/scroll/hotkeys, annotations/status,
  interrupt/escape stop, confirmation before sensitive actions, configurable speed — implemented here with
  screenshot-step CLI vision models + portal/uinput because OpenCode CLI vision is request/response per step.
- STT (faster-whisper Persian turbo int8): a synthesized English game sentence (“open the inventory and check
  the quest log tooltip for crafting skills and source points”) transcribed verbatim with `language=fa`
  and `language=auto`. A Persian Piper phrase containing transliterated game terms produced
  Persian transliterations (`تولیکی`, `اینونطوری`, `کوئست لاد`) — `INITIAL_PROMPT` now biases towards common
  English game terms; human speech with clear English terms should be checked live.
- Persian Piper `fa_IR-amir-medium` (~61 MB) synthesized a Persian test sentence in ~2.4s; `spd-say -l fa`
  fallback is available when no Piper Persian voice is installed.
