# Testing Guide

## Automated tests

```bash
uv sync --frozen
uv run pytest -q
# 78 passed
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
| TTS | `tests/test_tts.py` (engine detection, voice list, enabled/disabled worker callbacks) |
| Panel UI | `tests/test_panel_ui.py` (176×36 pill, drag math, orb frames, settings panel toggles, queue execution, preview orb, TTS echo guard) |
| AT-SPI/policy | `tests/test_phase1.py` (pruner redaction, policy allow/deny, write roots) |

### GitHub Actions CI

Workflow: `.github/workflows/tests.yml` (Ubuntu 24.04):

1. Installs system packages needed for headless tests (`python3-gi`, GTK3, GtkLayerShell, AT-SPI,
   PortAudio, evdev, xvfb, speech-dispatcher).
2. Creates a system-site-packages venv: `uv venv --system-site-packages`.
3. `uv sync --frozen` and runs `xvfb-run -a uv run pytest -q`.

Tests use temporary config/memory paths via `tests/conftest.py`; they never touch your real assistant config,
conversation memory, portal daemon, or wake word daemon.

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
- [ ] TTS: enable; reply is spoken via Piper (if installed) or `spd-say`; microphone does not transcribe TTS.
- [ ] Mouse/keyboard voice: move/click/scroll/type/key-combo and window snap work on COSMIC.
- [ ] Memory: ask a question, switch brain/backend, follow-up question keeps last 2 turns; clear memory works.
- [ ] Portal daemon: only restart if doctor reports portal failure; first pairing may need consent approval.
