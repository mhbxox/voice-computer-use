# Architecture

## High-level processes

```text
+-------------------------------+        +----------------------------------+
| systemd user: wake daemon     |        | portal daemon (persistent)       |
| voice/wake_daemon.py          |        | execution/portal_daemon.py       |
| openWakeWord (hey_jarvis/…)   |        | RemoteDesktop + ScreenCast       |
| wake.sock (control)           |        | portal.sock (JSON line commands) |
+---------------+---------------+        +----------------+-----------------+
                | wake_trigger                                | move/click/scroll/
                v                                             | key/type/screenshot
+---------------+---------------------------------------------+-----------------+
| floating_box.py (GTK3 + GtkLayerShell, 176x36 pill)                          |
|  - orb state machine, reply capsule, inline entry, drag/position             |
|  - settings panel (cards, switches, combos, actions)                         |
|  - panel.sock server (plain toggle/state + JSON wake_trigger/state/...)      |
|  - VAD audio capture thread, FIFO CommandQueue worker, guarded TTS worker    |
+------------------------------------+------------------------------------------+
                                     | orchestrator.handle_text()
                                     v
+--------------------------------------------------------------------------------+
| voice/orchestrator.py                                                          |
|  1. wake-only silent / kill switch       2. LLM brain (brain.mode=llm)         |
|  3. model defaults / temp overrides      4. legacy rules/planner/agent fallback|
|  5. planner fallback (qwen / OpenCode)   6. conversational chat fallback       |
|  shared memory (voice/memory.py), replies (voice/replies.py)                   |
+------+-------------------------+----------------------+------------------------+
       |                         |                      |
       v                         v                      v
 execution/bridges.py     execution/cosmic_windows   diagnostics/doctor.py
 apps/files/Obsidian/     COSMIC toplevel info +    12-check JSON report
 Brave/OpenCode CLI       manager protocols          CLI + MCP + voice/panel
       |
       +-- window_snap.py / virtual_input.py  (uinput mouse/keyboard)
       +-- execution/voice_input.py           (voice mouse/keyboard actions)
       +-- execution/portal_client.py         (portal daemon RPC)
       +-- execution/semantic.py + observation/atspi_worker.py (AT-SPI)
       +-- execution/micro.py                 (optional constrained ref picker)
```

## Processes & services

| Process | Entrypoint | Purpose |
| --- | --- | --- |
| Floating panel | `voice-panel` (`ui/floating_box.py:main`, launched by `scripts/launch_panel.sh`) | UI, audio capture, VAD, queue, TTS playback, direct command execution |
| Portal daemon | `python -m voice_computer_use.execution.portal_daemon` (`scripts/start_portal_daemon.sh`) | Owns one persistent RemoteDesktop+ScreenCast session, socket `~/.local/state/voice-computer-use/portal.sock` |
| Wake daemon | `voice-wake-word.service` → `python -m voice_computer_use.voice.wake_daemon` | openWakeWord always-on detection, control socket `wake.sock` |
| MCP server | `voice-computer-use` (`server.py:main`) | MCP tools for AT-SPI/portal/windows/doctor/mouse/keyboard/etc. |

## Runtime files & sockets

| Path | Role |
| --- | --- |
| `~/.config/voice-computer-use/assistant.json` | Runtime settings (`config/settings.py`), hot-reloaded; atomic save |
| `~/.config/voice-computer-use/planner.json` | Planner backend/model/timeout (`voice/planner.py`) |
| `~/.local/state/voice-computer-use/panel.sock` | Panel control socket: plain `toggle`/`state` and JSON `wake_trigger`, `state`, `start_listening`, `reload_config`, `move_mode` (F8), `move_panel`, `cancel`/`stop`, `close_panel`, `force_kill`, `doctor` |
| `~/.local/state/voice-computer-use/portal.sock` | Portal daemon RPC (`status`, `move`, `click`, `scroll`, `key`, `paste`, `type_unicode`, `shot`) |
| `~/.local/state/voice-computer-use/wake.sock` | Wake daemon RPC (`status`, `pause`/`resume` with reason, `reload`, `shutdown`) |
| `~/.local/state/voice-computer-use/conversation.json` | Shared conversation history (last turns across backends) |
| `~/.local/state/voice-computer-use/agent_session.json` | Current panel-lifetime OpenCode session id + panel pid (`VOICE_AGENT_SESSION_PATH` override); removed & session deleted after panel close (after an active task finishes if one is running); stale sessions cleaned on next open |
| `~/.local/state/voice-computer-use/recent_windows.json` | Recent window MRU for split-screen fallback |
| `~/.local/state/voice-computer-use/doctor-latest.json` | Latest doctor JSON report |
| `~/.local/state/voice-computer-use/portal_token.json` / `session_cast.json` | Portal restore token / stream metadata (private; do not commit) |
| `logs/audit-YYYY-MM-DD.jsonl` (default) | Policy audit log (gitignored) |
| `/tmp/opencode/screen-latest.png` | Latest Screen Help/Game Assist screenshot (overwritten on each capture) |
| `~/.local/share/piper-voices/` | Piper `.onnx` + `.onnx.json` voices (Persian `fa_IR-amir-medium`, English optional) |
| `/tmp/opencode/` | Panel/portal/wake logs and temp WAV files |

## Audio & command pipeline

```text
Mic 16kHz mono int16 (sounddevice, 20ms frames)
   │
   ├─ start via F9 / mic / wake_trigger / wake word (panel closed spawns --start-listening)
   ▼
VADTracker (audio_capture.py)
   - webrtcvad + adaptive RMS noise floor
   - initial_silence 6s, trailing silence 800ms, max_duration 20s, min_speech 250ms
   - ignores short blips; manual stop always works
   │ trailing silence / manual stop
   ▼
_finalize_frames → temp WAV → CommandQueue.submit({"wav": path})
   │
   ├─ continuous_listen && !tts.enabled: re-arm listening immediately (recording while actions run)
   ▼
CommandQueue single worker (bounded max 10 pending, active never dropped)
   │ stt.transcribe_wav()
   ▼
orchestrator.handle_text(text, execute=True, on_progress)
   │
   ├─ model override parse + execution
   ├─ reply displayed via GLib.idle_add
   └─ if tts.enabled: TTSWorker.speak(reply) → echo guard pauses wake/mic while speaking
```

### Free-form computer-use agent (Skydive-style) pipeline

```text
trusted voice/text: any request not matched by a simple fast shortcut
   │
   ▼ orchestrator._handle_core fallback (agent.enabled, VOICE_AGENT!=0, not pure chat question)
computer_agent.run_computer_agent(task, history, extra_context, prior_actions)
   │
   ├─ loop (bounded agent.max_steps=25 per run, action_delay_s=0.25, max_batch_actions=6,
   │         kill-switch checked each action):
   │   1. first call: full prompt + the panel-lifetime OpenCode session (`--session ses_vcu_...`)
   │      (opened on panel start, shared by all tasks, deleted on panel close)
   │      next calls: short follow-up + fresh screenshot on the SAME session
   │   2. screen_capture.capture_screenshot() → fresh /tmp/opencode/screen-latest.png + WxH:
   │      active password manager → delete image, SCREEN_PROTECTED; protected background windows
   │      blacked out (agent.safety.protected_apps); optional private_mode=active_app blacks
   │      everything outside active window (fail closed SCREEN_PRIVATE_FAILED if geometry unknown);
   │      downscale to max_image_width (default 1600)
   │   3. change gate: compare to pre-action signature (screen_diff: thumbnail + local-cell + caret
   │      rule, adapted from Freefall MIT); poll up to change_wait_s; add "screen changed/unchanged"
   │      to the follow-up prompt
   │   4. active window metadata + recent conversation + last actions + optional crash-isolated
   │      AT-SPI snapshot of active app (≤60 nodes, password fields redacted, [eN] refs in prompt)
   │   5. OpenCode vision model (DeepSeek V4.1 Flash / Muse Ember 1.1, --file png, agent.effort);
   │      output streamed through ActionStreamParser (voice/streaming_json.py) so completed actions
   │      execute as JSON arrives (fallback: parse whole response)
   │   6. validate ONE JSON action OR {"actions":[...]} batch (≤6) + optional terminal ask/done:
   │      click/move/drag/type/key/hotkey/scroll/wait/open_url/launch_app/click_ref/type_ref/
   │      annotate/clear_annotations/ask/done; safety guard blocks dangerous keys (ACTION_BLOCKED)
   │   7. execute sequentially via portal/uinput (coords screenshot px → logical), AT-SPI ref actions
   │      (re-validated child process), or panel annotation overlay (click-through Cairo marks);
   │      stop batch on first error, audit `agent_action` / `agent_guard/blocked`, wait delay
   │   8. terminal done → finish; terminal ask → pending; else fresh screenshot → short follow-up
   │
   ├─ done → reply in user's language
   ├─ ask  → store pending agent (task/actions/context, TTL agent.ask_timeout_s=120s);
   │         next user reply continues the same task with history; deny cancels
   └─ max steps → pending agent stored; “ادامه بده”/continue resumes with prior actions
```

`voice/streaming_json.py` (stdlib only) emits complete action objects exactly once from arbitrary text
deltas, including inner actions of a still-open `{"actions":[...]}` batch, while ignoring prose/fences and
strings that merely contain JSON. The change-gate parent `screen_capture.image_signature` /
`poll_for_screen_change` uses `execution/screen_diff.py` state dicts (no extra model calls).

Interrupt/steer: `orchestrator.interrupt_current()` sets the cancel event only when an agent/game task is
active; the panel calls it when the user types a new instruction while busy. **■ Stop** calls
`cancel_current()`, which also terminates an in-flight OpenCode child process group. **Force Kill (`!` / Settings
Force Kill)** calls `orchestrator.force_kill_all()` (SIGKILL all child processes tracked by `vision._ACTIVE_PROCS`
plus `psutil` recursive children) and then `os.kill(os.getpid(), SIGKILL)`; self-close voice intents are handled
deterministically in `_handle_core` (`_parse_panel_control_command` → socket `close_panel`/`force_kill`) before
the general agent, so “close your process” never gets interpreted as GUI clicking. Pending agent state is
handled in `handle_text` before normal routing (clarification continues with prior actions; cancel clears).
The agent only receives UI primitives (no shell tool); keys/hotkeys, URLs and `.desktop` ids are validated,
and the model is instructed to act directly without asking for confirmation/approval.

### Screen Help / Game Assist pipeline

```text
trusted voice/text: "این تولتیپ چیه؟" / "خودت برو توی منوی Skills و بازش کن"
   │
   ▼ orchestrator._parse_screen_request → guide vs control
screen_capture.capture_screenshot()
   │  portal_client DaemonPortalProxy.screenshot() → /tmp/opencode/screen-latest.png (+WxH via PIL)
   ▼
vision.analyze_screen(question, image, mode=guide|control, history)
   │  opencode run --format json --model <deepseek|muse>#<effort> --file <png> <prompt>
   │  child process group with timeout + cancel_event (■ Stop)
   ▼
guide: Persian/English explanation (read-only); for where/how questions model may return JSON {reply, marks}
   marks normalized/scaled → panel.sock {"cmd":"annotate"} → click-through AnnotationOverlay (auto-clear)
control loop (runs directly, no confirmation; bounded max_steps=1..10, action_delay_s):
   parse ONE JSON action {click|move|key|wait|ask|done}
   validate/clamp screenshot-pixel coords → screenshot_to_logical() (1920×1080 → 1536×864)
   execute voice_input.click/move/press_keys (portal move + uinput mouse/keyboard)
   audit "game_control" → fresh screenshot → next model step
   (keys limited to a single safe token, no model-supplied modifier combos; safety guard blocks dangerous keys)
```

Panel movement uses `GtkLayerShell` left/top margins (not pointer drag) so F8/voice move works while a game
captures the mouse; `ui.panel_pos` persists `{ml, mt}` in `assistant.json`. F8 sends
`{"cmd":"move_mode"}` via `panel_move_hotkey.sh`; arrows/WASD adjust margins, Shift = 80px, Enter/Esc exits.
The Stop button calls `orchestrator.cancel_current()` (sets the module cancel event) in addition to clearing
the command queue and stopping TTS; the control loop checks it between steps, during waits, and kills an
in-flight OpenCode vision child process.

### State machines

- **Orb/panel**: `listening` (idle) → `hearing` (recording) / `thinking` (STT/plan) → `acting` (side-effect
  boundary from `on_progress("acting")`) → `done` (transient) or `waits` (error/needs entry).
- **Recording/VAD**: idle → listening → speech detected → trailing silence or max duration → finalize/queue;
  manual stop/cancel transitions; initial silence aborts to `Heard nothing`.
- **Wake/echo**: wake daemon listens when enabled; panel sends `pause` reasons `recording` and `tts`;
  daemon requires `patience_frames` (default 1) consecutive scores ≥ threshold (default 0.40) and cooldown; resumes when reasons clear.
- **Barge-in while busy**: finalized audio captured while the command queue is active goes to a separate
  `panel-barge-in` thread; STT is serialized by a module lock. Wake-only utterances are dropped and leading
  wake phrases stripped first. Stop tokens → `cancel_current()` immediately (+ UI stop/clear queue); force-kill
  tokens → `_on_force_kill_clicked()`; anything else → queue `{"text": ...}` FIFO behind the active task (no
  second STT). Identical pending queue items are coalesced; repeated voice app open/close results within 8s
  are suppressed. Continuous listening rearms unless TTS owns the mic.
- **Wake-only filtering / fuzzy app names**: `voice/wake_phrase.py` matches configured wake phrases plus
  observed STT variants (Persian orthography folding, punctuation/prefix stripping) and returns silent
  `wake_ignored` results (no memory/bubble/TTS). `orchestrator._find_app_mentions` also matches common TinyASR
  app-name variants (e.g. «تبگرام»، «تلویام»، «تلگرم»، «براوزر»). A fresh imperative command supersedes a stale
  pending agent clarification instead of being treated as its answer; short non-actionable noise goes to
  chat/planner rather than the visual agent.
- **Computer-use agent**: task → screenshot/model/action loop (bounded) → `done`/`ask`/limit/cancel;
  `ask` stores `PendingAgent` and the next user reply resumes the task with prior action history; typed new
  input interrupts an active agent (`interrupt_current`); kill switch is checked every step. The panel
  opens one OpenCode session at startup (`open_persistent_session`), all agent tasks/follow-ups reuse it.
  On window destroy (`_cleanup_control`): if no task is active, queued work stops and the session is deleted
  immediately (`close_persistent_session`); if a task is active, queued follow-ups are dropped, the active
  task is NOT cancelled, and the panel process stays alive after the window closes (`run()` waits via
  `_finish_deferred_session_cleanup`) until the task finishes, then deletes the session and exits. On window
  destroy `_release_panel_instance_lock` also releases the launcher flock (`VOICE_PANEL_LOCK_FD`) and removes
  `panel.sock`, so `scripts/launch_panel.sh` can open a fresh panel immediately; it checks for a live panel via
  the control socket (not `pgrep`) and the old background process keeps its own session id, whose close deletes
  only that session and leaves the new panel's `agent_session.json` intact.
- **Settings**: JSON atomic update + hot reload in panel tick (`assistant.json` mtime); UI switches/combos
  call `_on_setting_switch`/`_on_setting_combo`; wake toggle calls `wake_daemon.apply_enabled`.

## Modules

| Module | Responsibility |
| --- | --- |
| `config/settings.py` | `assistant.json` schema (wake_word, auto_end, continuous_listen, barge_in, tts, conversation, opencode, mouse_keyboard_voice, shortcuts, agent incl. enabled/max_steps/action_delay_s/max_batch_actions/ask_timeout_s/model/effort/max_image_width/change_wait_s/stream_actions/private_mode/use_atspi/annotations_enabled/safety, game incl. max_steps/model/effort, ui.panel_pos), merge/atomic save/mtime cache |
| `security/policy.py` | Trusted intent boundary, allow/deny policy, write path rules, kill switch `/run/user/<uid>/computer-use.kill`, audit JSONL |
| `security/agent_guard.py` | Non-blocking dangerous-key guard (`normalize_combo`, `is_dangerous_key`) and password-manager detection (`is_protected_app`/`find_protected_windows`, squashed-name matching adapted from Freefall MIT) |
| `voice/normalize.py` | Persian normalization + transliteration maps (e.g. افورت→effort, برنج→branch) without corrupting normal Persian |
| `voice/stt.py` | Telegram TinyASR en-fa via audio.cpp (default, CPU ~0.3–0.5s), faster-whisper Persian turbo int8 fallback, serialized WAV transcription |
| `voice/audio_capture.py` | `VADTracker` (webrtcvad + adaptive RMS), `microphone_probe` for doctor |
| `voice/command_queue.py` | Bounded FIFO queue + single sequential worker, duplicate-pending coalescing, cancel pending, depth callbacks |
| `voice/wake_phrase.py` | Configured wake-phrase aliases + STT mishearing normalization, `strip_wake_phrase`, `is_wake_only` (silent capture filtering) |
| `voice/wake_daemon.py` | openWakeWord daemon, model selection, control socket, panel trigger/launch, patience/cooldown |
| `voice/tts.py` | `TTSWorker` local offline speech: Piper English/Persian voice resolution (`fa_IR-amir-medium`, optional `en_US-lessac-medium`), script-aware `auto`/`fa`/`en` selection, `spd-say -l fa/en`/`espeak-ng` fallback, cancel/echo callbacks |
| `voice/memory.py` | Shared conversation JSON history (last turns, backend-agnostic), clear, prompt formatting |
| `voice/model_policy.py` | Allowed models (DeepSeek V4.1 Flash, Muse Ember 1.1; no DeepSeek Pro), effort policy, `auto` heuristic, per-task resolution, default persistence |
| `voice/brain.py` | LLM-native brain loop: raw STT + context (windows/history/long-term memory/task) + tool catalogue -> `{reply, tool_calls[]}` on the persistent «دستیار صوتی» session; tool observations feed back (self-recovery), `ask` -> task_manager waiting state, adaptive effort (understand medium / continuation low), humanized errors (no raw codes in replies), legacy fallback on brain-unavailable |
| `voice/tools.py` | 33-tool catalogue + validated executor (apps/windows/web/files/Obsidian/OpenCode/mouse/keyboard/screen/AT-SPI refs/annotate/memory/task), dangerous-key guard, kill-switch/cancel pre-checks, JSON-safe observations |
| `voice/task_manager.py` | Per-request Task state (`understanding/executing/waiting_user/done/failed/cancelled`), pending question, tool history, prompt formatting |
| `voice/memory_store.py` | Long-term memory JSON (preferences only, secret rejection, atomic writes, user-clearable) |
| `voice/planner.py` | qwen/Ollama JSON planner + OpenCode CLI planner (`--format json`), schema validation, `_plan_to_command`, `chat_reply` with history + model/effort |
| `voice/orchestrator.py` | Fast shortcut rules, window/mouse/keyboard/doctor/settings/model commands, temporary overrides, **free-form computer-use agent fallback**, pending clarification continuation, structured planner fallback when agent disabled, chat fallback, memory recording; Screen Help/Game Assist join + direct bounded control loop + guide marks to overlay, unsafe-combo guard for input plans/UI keys, panel-move/self-close commands, barge-in stop/force-kill text classifiers, active-task cancellation/interrupt |
| `voice/replies.py` | English reply templates |
| `voice/vision.py` | OpenCode `--file` screenshot Q&A prompts (guide/control, untrusted-screen-text rule, optional annotation JSON), streamed event runner (`_run_opencode_streaming`) + non-streaming fallback, Persian-aware reply language, action JSON parsing, cancellable/timeout-guarded CLI child process |
| `voice/streaming_json.py` | Incremental stdlib JSON action parser: emits complete actions from streamed deltas/batches exactly once, handles fences/prose/escapes, never emits wrapper/non-action JSON |
| `voice/computer_agent.py` | Skydive-style free-form desktop agent: prompt with screen/active window/history/AT-SPI elements/screen-change note, single-action or batched JSON schema + validation, panel-lifetime persistent OpenCode session titled «دستیار صوتی» (open on panel start, shared across agent/Screen Help/chat tasks, deleted on close; stale sessions cleaned on next open) + short follow-ups, streamed early action execution, screenshot privacy/resize via `screen_capture`, AT-SPI `click_ref`/`type_ref`, overlay `annotate`/`clear_annotations`, sequential batch execution with stop-on-error, audit (`agent_action`/`agent_guard/blocked`), ask/max-step continuation, cancellation |
| `execution/screen_capture.py` | Portal `shot` screenshot → `/tmp/opencode/screen-latest.png`; privacy masking (protected apps active/background, private_mode=active_app), downscale to `max_image_width`, size detection via PIL, physical-pixel → logical-coordinate conversion, `image_signature`/`signatures_differ`/`poll_for_screen_change` change gate |
| `execution/screen_diff.py` | Freefall-derived (MIT) screen-change helpers: thumbnail diff, local-cell diff, caret-blink suppression, state dict from image/path |
| `execution/atspi_bridge.py` | Crash-isolated AT-SPI child-process bridge: snapshot (≤60 interactive nodes, password `[REDACTED]`, [eN] refs/path/role/bounds), `click_ref`/`type_ref` re-validation, prompt formatting, timeout/signal error mapping |
| `execution/portal_input.py` | dbus-next portal RemoteDesktop+ScreenCast client (input), screenshot |
| `execution/portal_daemon.py` / `portal_client.py` | Persistent portal session socket server and async client proxy |
| `execution/protocols/` | Generated Wayland/COSMIC protocol bindings (pywayland) for toplevel info/management, workspace, foreign toplevel |
| `execution/cosmic_windows.py` | List windows/state/geometry, activate/close/maximize/minimize/fullscreen/restore via COSMIC protocols; binds `wl_output` for geometry events; careful pywayland GC cleanup |
| `execution/virtual_input.py` | Shared evdev/uinput `VirtualMouse` + `VirtualKeyboard` (relative move, click, combos, key map) |
| `execution/window_snap.py` | Real titlebar drag-to-edge half-screen snap using portal `move_abs` + virtual mouse button hold |
| `execution/voice_input.py` | Voice/agent actions: click current/coords, scroll, move absolute/named, drag, type Unicode text, press keys/combos; dynamic logical↔physical scaling |
| `execution/bridges.py` | App launch/focus/close, window manage/snap, file write, Obsidian note, OpenCode CLI prompt (allowlist), Brave URL, recent window MRU |
| `execution/semantic.py` | AT-SPI semantic click/type using ref snapshots |
| `observation/atspi_worker.py` | AT-SPI snapshots, deterministic resolver, Telegram chat row Press action |
| `diagnostics/doctor.py` | 12 health checks, single JSON schema, CLI `voice-doctor --json`, saves latest report; AT-SPI probe isolated in a child process so dbind/GLib traps cannot crash the doctor |
| `ui/floating_box.py` | GTK3 layer-shell UI, orb frames, pill, settings panel/cards (incl. Game Assist model/effort & TTS voice), control socket (`move_mode`/`move_panel`/`cancel`/`stop`/`force_kill`/`annotate`/`clear_annotations`, state includes agent_session/annotations_active), audio/VAD/queue/TTS integration, barge-in worker, annotation overlay lifecycle, orb states, drag + F8 keyboard/voice panel move with persisted position; opens panel-lifetime agent session on run and closes/deletes it on destroy |
| `ui/annotation_overlay.py` | Click-through GTK3 layer-shell overlay: pure `normalize_marks`/`parse_annotations_json`/`scale_marks_to_logical`, empty cairo input region, Cairo marks (circle/arrow/highlight/label), auto-clear timer |
| `server.py` | FastMCP server: AT-SPI/UI tools, portal/window/doctor/mouse/keyboard tools, agent/Screen Help/panel-control tools (`screen_help`, `computer_agent_task`, `panel_state`, `panel_move`, `panel_close`, `panel_force_kill`, `agent_session_info`, `stop_current_task`), policy audit |
| `scripts/` | Launch/install/F9+F8/stop/kill shortcuts/portal helper scripts, `panel_stop_hotkey.sh`, `panel_force_kill_hotkey.sh`, `bench_agent.py`, `e2e_fake.py`, `download_tts_voice.sh`; `launch_panel.sh` guards single visible instance via lock + live panel.sock probe (background-closed panels don't block reopening) |

## COSMIC/Wayland notes

- Portal RemoteDesktop pointer coordinates are physical stream pixels (1920×1080 at 125% scale); panel logical
  coordinates are 1536×864. `window_snap.py`/`voice_input.py` derive scale dynamically from portal stream size
  and Gdk monitor geometry (fallback 1.25).
- COSMIC synthetic keyboard via portal/wtype ignores Ctrl/Shift modifiers; typing uses XKB Unicode keysyms and
  shortcuts use an evdev/uinput virtual keyboard.
- COSMIC `zcosmic_toplevel_manager_v1` supports activate/close/maximize/minimize/fullscreen but not half-screen
  tiling; snap uses a real titlebar drag via portal move + uinput left button to left/right screen edge.
- `cosmic_windows.py` binds a `wl_output` so geometry events arrive; pywayland proxy cycles are scrubbed on
  session close to avoid GC segfaults.

## Security model

See [SECURITY.md](SECURITY.md). Only text entering the orchestrator (voice/text from trusted user) creates
intents; screen/AT-SPI/planner outputs are data. Policy allow/deny, write roots, kill switch, bounded steps, Stop/cancel
and audit log add defense in depth, along with the non-blocking agent guard (dangerous-key blocking, password-manager
screenshot protection, optional active-app private mode), prompt guidance against screen/UI prompt injection, and
the crash-isolated AT-SPI child process. Freefall-derived (MIT) parts are attributed in
[THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
