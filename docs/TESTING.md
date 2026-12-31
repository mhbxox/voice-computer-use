# Testing Guide

## Automated tests

```bash
uv sync --frozen
uv run pytest -q
# 420 passed
```

The suite includes:

| Area | Tests |
| --- | --- |
| VAD + queue | `tests/test_vad_queue.py` (trailing silence, initial timeout, max duration, blip rejection, 2D single-channel mic frames, FIFO bounds/ordering/clear) |
| Conversation & memory | `tests/test_conversation.py` (last 2 assistant turns, cross-backend history, clear memory, temporary model override chat) |
| Model policy | `tests/test_model_policy.py` (only DeepSeek/Muse Ember, no DeepSeek Pro, effort parsing, defaults persistence, planner mapping) |
| Orchestrator & security | `tests/test_orchestrator.py`, `tests/test_security.py`, `tests/test_voice_input.py`, `tests/test_wake_word.py`, `tests/test_planner.py` |
| Doctor | `tests/test_doctor.py` (single JSON, 12 checks, summary math, no sensitive fields) |
| TTS & Persian | `tests/test_tts.py` (engine detection, voice list, Persian Piper voice resolution, auto language selection, fallback, enabled/disabled worker callbacks) |
| STT (TinyASR + fallback) | `tests/test_stt_tinyasr.py` (output parsing, language mapping, env paths/availability, engine selection, mocked audio.cpp invocation, empty output, whisper fallback, error/timeout handling) |
| LLM-native brain/tools/task/memory | `tests/test_brain.py`, `tests/test_brain_integration.py`, `tests/test_tools.py`, `tests/test_memory_store.py`, `tests/test_task_manager.py` (fake model caller, noisy-STT tool selection, ask/waiting, fallback to legacy, dangerous-key tool guard); `scripts/eval_brain.py` fake 9/9 noisy transcripts (`--live` opt-in) |
| Computer-use agent (Skydive-style) | `tests/test_computer_agent.py` (prompt/action JSON parsing, batches with terminal done, panel-lifetime persistent session lifecycle/title «دستیار صوتی» + stale cleanup + reuse across tasks + close/delete, short follow-ups, batch stop-on-error/replan, multi-step click/drag/type/hotkey/scroll/open_url/launch_app/done with coordinate scaling, free-form phrase routing, app/click/typing rule non-hijacking, clarification continuation/cancel, direct execution with legacy preview config ignored, stop cancel, agent toggle/unsafe action validation) |
| Agent integrations (new) | `tests/test_agent_integrations.py` (dangerous-hotkey blocking + toggle + input-plan guard, untrusted-text prompt rule, `SCREEN_PROTECTED`, protected-window blackout + resize, private mode fail-closed, Freefall-derived change gate/caret, changed/unchanged prompt notes, streamed execution once + error replan + streaming runner, click_ref/type_ref + snapshot fallback/format, annotation scaling/marks + Screen Help guide marks/fallback/disabled, barge-in classifiers) |
| Safety guard | `tests/test_agent_guard.py` (combo normalization/order/aliases, defaults, block toggle, custom dangerous keys, protected-app matching and squashed names, None safety) |
| Streaming parser | `tests/test_streaming_json.py` (char/arbitrary chunk splits, batches emitted before outer close, fences/prose, nested marks, escaped quotes/Persian, duplicate prevention, reset) |
| AT-SPI bridge | `tests/test_atspi_bridge.py` (mocked child: snapshot parsing/redaction/truncation, click/type payload + revalidation errors, timeout/signal/garbage mapping, prompt formatting) |
| Annotation overlay | `tests/test_annotation_overlay.py` (mark validation/clamping/NaN/labels/count, JSON parsing, offscreen-safe overlay methods) + panel UI socket/overlay tests |
| Shortcut installer | `tests/test_shortcuts_install.py` (fresh F9/F8/Stop/Kill entries + backup, idempotency, conflicts preserved, no Esc binding, bash syntax) |
| MCP tools | `tests/test_mcp_tools.py` (screen_help/agent/session/stop/panel RPC, kill-switch gating, invalid positions, no secrets) |
| Benchmarks / E2E | `tests/test_bench_agent.py` (fake benchmark metrics/scenarios, CLI JSON/output, offline E2E exit 0) |
| Screen Help / Game Assist | `tests/test_vision_game.py` (vision guide/control prompts, JSON action parsing, screenshot→logical scaling, read-only help flow, bounded control loop running directly with no confirmation, unsafe key rejection, toggles, cancellation after action, compound-task routing to agent, TTS/game voice settings, STT game vocabulary + auto language) |
| Panel UI | `tests/test_panel_ui.py` (176×36 pill, drag math, orb frames, settings panel toggles including Game Assist/TTS voice, queue execution, TTS echo guard, F8 move mode + persisted `ui.panel_pos`, Stop cancels active task, Force Kill SIGKILL handler and visibility, annotate/clear commands + overlay apply/cleanup, barge-in stop/kill/queue/finalize routing) |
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
`dbus-run-session` with a fake `$HOME` (no portal/AT-SPI daemons, 420 passed). Benchmark/offline E2E commands:
`PYTHONPATH=src .venv/bin/python scripts/e2e_fake.py` and `.venv/bin/python scripts/bench_agent.py --fake`
(see [BENCHMARKS.md](BENCHMARKS.md)).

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
- [ ] Models: switch model/effort defaults via Settings/voice; one-shot override reverts after task;
      confirm DeepSeek Pro not selectable.
- [ ] TTS: enable; English reply spoken via Piper (English voice if installed) or `spd-say`; Persian reply
      (e.g. Screen Help in Persian) spoken by `fa_IR-amir-medium` Piper; `صدای فارسی`/`صدای انگلیسی` switch;
      microphone/wake pause during speech; Stop cancels speech.
- [ ] Free-form computer-use agent: say a request not covered by shortcuts (e.g. «توی گروه … یه نقطه بذار» in
      Telegram, or open browser/search/click result); verify it takes screenshots, moves position, performs
      requested actions immediately (no approval prompt), replies in Persian/English, shows orb acting +
      status step labels, and stops with ■ Stop or new typed instruction. Verify `agent.max_steps` limit +
      «ادامه بده», pending clarification continuation/cancel, and `agent_action` audit entries. Test with both
      DeepSeek and Muse.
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
- [ ] Game Assist control: runs directly with no confirmation preview; bounded steps execute with orb
      `acting`; Stop (■) cancels mid-loop; audit log has `game_control` entries.
- [ ] Game Assist toggles: «راهنمای بازی رو خاموش کن» / «کنترل بازی رو خاموش کن» and Settings card disable each part.
- [ ] Force Kill: while an agent task runs, red **!** appears next to ■; clicking it (and Settings → Force Kill)
      immediately terminates panel and OpenCode child; no panel/wake/portal leftover from panel; relaunch opens
      fresh panel and stale session is cleaned. Voice «خودت رو ببند»/«پروسه‌ت رو ببند» does the same without
      agent GUI clicking; «پنل رو ببند» closes the window gracefully.
- [ ] Global shortcuts: rerun `./scripts/install_cosmic_f9.sh` (conflict-safe, backup); confirm Ctrl+Alt+Shift+S
      cancels an active task, Ctrl+Alt+Shift+K force-kills, existing COSMIC bindings are untouched, and no new
      shortcut uses Esc.
- [ ] Barge-in: while an agent/Game Assist task runs, say «وایسا»/«توقف»/`stop` → cancels immediately without Esc;
      start another task and say a normal follow-up → it is transcribed while busy and queued behind the active
      task; «فورس کیل»/`force kill` hard-kills.
- [ ] Safety guard: ask the agent to press `alt+f4`/`ctrl+w` → `ACTION_BLOCKED` in audit, nothing sent; open
      Bitwarden/KeePassXC as active window and ask Screen Help/agent → `SCREEN_PROTECTED`, no screenshot file;
      open it in background behind another app → its rectangle is black in `/tmp/opencode/screen-latest.png`;
      set `agent.private_mode="active_app"` → everything outside active window black.
- [ ] Speed/privacy: verify screenshots are ≤ `agent.max_image_width` wide (1600 default) and click coordinates
      still land correctly; confirm unchanged screen yields a `screen unchanged` note in follow-ups; streamed
      batch executes actions in order without duplicates.
- [ ] AT-SPI refs: in an AT-SPI-capable app (e.g. Telegram), prompt shows Accessible UI elements `[eN]` and
      click_ref/type_ref works; if accessibility is unavailable the agent still works via coordinates.
- [ ] Annotations: ask Screen Help «چطور روی … کلیک کنم؟» → overlay draws marks for ~8s and is click-through
      (clicks/typing pass to apps below); agent `annotate`/`clear_annotations` actions work; turning
      `agent.annotations_enabled=false` stops marks.
- [ ] Bench/E2E: run `scripts/bench_agent.py --fake` and `scripts/e2e_fake.py` (PASS, exit 0).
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
  interrupt/escape stop, configurable speed — implemented here with
  screenshot-step CLI vision models + portal/uinput because OpenCode CLI vision is request/response per step.
- A compound request containing “screenshot” plus “بعد برو …” was fixed to route to the general
  `computer_agent` (not the short Screen Help/Game Assist loop) and `VISION_EMPTY` now retries once.
- Freefall (MIT) review and porting (Dec 2026): adapted its screen-change gate (thumbnail + local-cell +
  caret suppression) into `execution/screen_diff.py`, its password-manager bundle/name list and squashed
  matching into `security/agent_guard.py`, and its untrusted-screen-text prompt-injection rule; attributed
  in `THIRD_PARTY_NOTICES.md` (no approval/confirmation gate, multi-provider support, macOS/SwiftUI or cloud
  decision model copied — user requested keeping direct execution and existing model/platform scope).
- STT (TinyASR en-fa q4_0 via audio.cpp, Dec 31 2026): Persian sample wav transcribed in 0.29 s on CPU with
  `engine=tinyasr`; faster-whisper Persian turbo int8 remains the offline fallback.
- STT (faster-whisper Persian turbo int8, legacy): a synthesized English game sentence (“open the inventory and check
  the quest log tooltip for crafting skills and source points”) transcribed verbatim with `language=fa`
  and `language=auto`. A Persian Piper phrase containing transliterated game terms produced
  Persian transliterations (`تولیکی`, `اینونطوری`, `کوئست لاد`) — `INITIAL_PROMPT` now biases towards common
  English game terms; human speech with clear English terms should be checked live.
- Persian Piper `fa_IR-amir-medium` (~61 MB) synthesized a Persian test sentence in ~2.4s; `spd-say -l fa`
  fallback is available when no Piper Persian voice is installed.
