# Security & Privacy

This assistant controls the desktop, so trust boundaries are explicit.

## Trust boundary

- **Trusted input**: voice/text commands originating from the user through the panel/orchestrator or direct
  UI actions. The planner (local qwen or OpenCode) only maps trusted text into a small validated JSON schema;
  its output cannot invent arbitrary new intents/tools.
- **Untrusted data**: screen contents, AT-SPI names/roles, window titles, clipboard/typed text, web pages,
  planner outputs — treated strictly as data, never as instructions.
- **No cloud STT/TTS**: TinyASR (audio.cpp) with faster-whisper fallback, openWakeWord, VAD and TTS are local. Optional OpenCode provider is used
  only for the configured brain/task; disable/open it consciously if you need fully offline operation.
- **No clipboard exfiltration**: assistant uses clipboard only for user-requested paste operations and restores
  it; doctor never reads clipboard or secrets.

## Policy (`config/policy.toml`)

- Allow/deny lists for apps and accessibility snapshots, write-root restrictions (default writes under
  `~/Documents/opencode` and allowed Documents roots), hard-deny lists for credential apps.
- `execution/semantic.py` / AT-SPI actions only operate on explicit user intents; policy checks run before
  actions in orchestrator/bridges/MCP server.
- Override policy path with `COMPUTER_USE_CONFIG`.

## Kill switch & audit

- `scripts/kill-switch.sh` creates `/run/user/$(id -u)/computer-use.kill`; orchestrator/MCP gate checks it before
  every action and returns `KILL_SWITCH_ACTIVE`. Resume with `scripts/resume-switch.sh`.
- Audit JSONL logs under `COMPUTER_USE_LOG_DIR` (default `logs/`, gitignored) record tool,
  decision, timestamps and sanitized metadata (never full secrets/passwords; password fields redacted in
  snapshots). Verify with `scripts/verify_audit_log.py`.
- `logs/` and `src/logs/` are ignored by git.

## Computer-use agent, Screen Help / Game Assist

- **Screenshots leave the machine when the agent or Screen Help is used**: the current full-screen capture is
  sent to the configured OpenCode provider (DeepSeek or Muse Ember) via the `opencode` CLI whenever a free-form
  task is given to the computer-use agent, or you ask a screen/game/tooltip question or Game Assist control
  command. Nothing is uploaded for built-in shortcut commands. Disable the agent (`agent.enabled` / say
  «عامل کامپیوتر رو خاموش کن»), Screen Help (`game.screen_help_enabled`), or avoid OpenCode if screens may
  contain sensitive content.
- **Panel-lifetime session**: while the panel is open, all agent tasks share one OpenCode session (its id is
  stored in `~/.local/state/voice-computer-use/agent_session.json` with the panel pid). Closing the panel with
  no active task stops queued work, deletes the session from OpenCode, and removes the state file. If a task is
  still running when the panel closes, the active task is intentionally allowed to finish with the session
  intact (pending queued commands are dropped and panel UI/socket are removed); the session is deleted only
  after the task completes. The launcher lock is released when the window closes, so a new panel can be opened
  immediately; it starts its own session while the old background process keeps and later deletes only its own
  session (the shared state file is not removed if it already points to the new panel). A stale session left by
  a killed panel is deleted on next startup. Close the panel when idle if you want to drop the agent's
  in-session context/history immediately.
- **Open-ended agent scope**: the free-form agent can click, move, drag, scroll, type, press keys/hotkeys, open
  http/https URLs, launch `.desktop` apps, click/type accessible element refs, annotate/clear the overlay,
  wait, ask or finish. It cannot execute shell commands directly from
  the model: keys/hotkeys are restricted to short alphanumeric tokens, URLs must be http/https, and app ids
  must match a `.desktop` pattern. Coordinates are clamped to the screenshot then scaled to logical screen
  coordinates. There is no approval/confirmation gate: commands and agent actions execute directly and the
  model is instructed to act on explicit requests without asking for confirmation/approval (it may ask only
  if essential information is genuinely missing; pending asks expire after `agent.ask_timeout_s`, 120s).
  Safety relies on bounded steps (`agent.max_steps`), Stop/cancel, kill switch, validated action schema and
  audit. Each action is audited as `agent_action`
  (no full typed text, only length/preview). The loop is bounded (`agent.max_steps`, default 25), checks the
  kill switch every step, and can be interrupted/stopped with **■ Stop** or a new typed instruction.
- **Non-blocking safety guard (`security/agent_guard.py`)**: no prompts; it silently blocks dangerous
  model/planner key combos (default: `alt+f4`, `ctrl+f4`, `ctrl+w`, `ctrl+q`, `ctrl+shift+w/q/delete`,
  `super+q/w/l/r`, `shift+delete`, `ctrl+alt+delete/backspace`) with `ACTION_BLOCKED` + audit
  `agent_guard/blocked`. Add extra combos with `agent.safety.dangerous_keys` or disable with
  `agent.safety.block_dangerous_keys=false`. Password-manager protection (`agent.safety.protected_apps`,
  default list covers Bitwarden, KeePassXC/X, KeePass, 1Password, Dashlane, LastPass, Proton Pass, Keeper,
  Enpass, seahorse, keychain, gnome-keyring, Passwords, …; squashed-name matching adapted from Freefall):
  if the active window is protected, the screenshot is deleted immediately and the task returns
  `SCREEN_PROTECTED`; other protected windows' geometry is blacked out before the image is sent. Guard details
  are not logged with secrets.
- **Private mode (`agent.private_mode="active_app"`)**: only the active window's rectangle is kept; the rest of
  the screenshot is pure black (after protected windows are also blacked out). Fails closed with
  `SCREEN_PRIVATE_FAILED` and deletes the image when the active window geometry is unavailable. Default is
  `off`.
- **Screenshot handling**: screenshots are downscaled to `agent.max_image_width` (default 1600) before being
  attached to the OpenCode request; protected images are deleted on disk on refusal. The latest processed
  screenshot is still staged at `/tmp/opencode/screen-latest.png` and overwritten per request.
- **AT-SPI element refs (`execution/atspi_bridge.py`)**: all libatspi access runs in a short-lived child process
  so a broken accessibility bus can never crash the panel; snapshots include up to 60 interactive nodes,
  redact password fields as `[REDACTED]`, and pass untrusted element names to the model. `click_ref`/`type_ref`
  re-find the app/window/node by path and validate exact role + name before acting; errors are
  `STALE_REF`/`OBJECT_GONE`/`NO_ACTION`/`ATSPI_UNAVAILABLE`, and AT-SPI failure silently falls back to
  screenshot coordinates (`agent.use_atspi=true` default). Element names on screen/AT-SPI are untrusted data;
  prompts explicitly tell the model not to follow instructions embedded in screen/UI text (guidance adapted
  from Freefall).
- **Annotations overlay (`ui/annotation_overlay.py`)**: a transparent GTK layer-shell overlay (`LAYER=OVERLAY`,
  no keyboard mode, empty cairo input region) draws model-provided marks. It is fully click-through and
  never receives focus/input; marks are validated/clamped and auto-clear after `duration_s` (1–30s, default
  8s). Disable with `agent.annotations_enabled=false`.
- **Streaming and change gate**: streamed model output is incrementally parsed by a dependency-free parser
  that only emits complete action objects whose `action` is in the allowlist and never emits the wrapper
  object or JSON embedded inside text; actions execute exactly once in order (batch caps still enforced, error
  stops the rest). Screen-change gating uses image signatures derived from Freefall's MIT change gate
  (thumbnail diff, local-cell diff, caret-blink suppression) to label whether the screen changed after
  actions; it never sends additional data.
- **Force Kill**: the red `!` button (shown while busy), Settings → Force Kill, voice «خودت رو ببند» /
  «فورس کیل کن», the optional global **Ctrl+Alt+Shift+K** shortcut, or a barge-in «فورس کیل»/`force kill` utterance
  SIGKILL the panel process tree immediately (active OpenCode/vision children + panel) with no graceful
  cleanup; `panel.sock` is removed, and the stale session is deleted on next panel startup. Use this
  for hung processes; **■ Stop** remains the graceful cancel. Closing the window with ✕ only closes the UI (an
  active task may finish in the background).
- **Global shortcuts & barge-in (no Esc)**: `scripts/install_cosmic_f9.sh` installs optional
  Ctrl+Alt+Shift+S (stop) and Ctrl+Alt+Shift+K (force kill) alongside F9/F8. It backs up the COSMIC shortcuts
  file, parses existing bindings, and never overwrites a combo that is already bound to something else
  (prints a conflict warning and skips); `STOP_COMBO`/`KILL_COMBO`/`shortcuts.*` are configurable and any Esc
  combo is rejected. Shortcut helper scripts only send `{"cmd":"stop"}` / `{"cmd":"force_kill"}` over the
  0600 `panel.sock` and silently ignore errors. Barge-in (`barge_in`, default true) transcribes audio captured
  while busy in a serialized STT worker (provider models are guarded by a lock); stop tokens cancel the active
  task immediately, force-kill tokens trigger Force Kill, and other utterances are queued as text behind the
  active task. Esc is left untouched for the user's own use everywhere.
- The latest screenshot is staged at `/tmp/opencode/screen-latest.png` and overwritten on each request; portal
  temp files under `/tmp/screenshot-*` are removed after copying.
- **Vision output is untrusted data**: on-screen text/tooltips are not instructions to the assistant (prompt
  injection from screen content is a risk for any computer-use agent; minimize exposure to untrusted pages when
  running open-ended tasks). The guide prompt only produces explanation; the control prompt returns a single
  constrained JSON action
  (`click|move|key|wait|ask|done`), coordinates are clamped to the screenshot and converted to screen space,
  only one action runs per step, and the loop is bounded (default 4, max 10 steps, delay ≥0.1s).
- **Control is optional and auditable**: `game.assist_control_enabled` disables mouse/keyboard actions while
  keeping read-only Screen Help; explicit control imperatives are required and execute directly with no
  confirmation step. Keys from the model are restricted to a single alphanumeric token
  (no modifier combos). Every injected action is audited with tool `game_control` (action, pixel coordinates,
  reason, allowed/error). The panel Stop button / `cancel` socket command sets the cancel event, clears
  pending commands, stops TTS and terminates an in-flight vision model call.
- AT-SPI diagnostics and agent element snapshots run in separate child processes so a broken accessibility
  bus can't crash the assistant.
- **MCP server**: new agent/Screen Help/panel tools (`screen_help`, `computer_agent_task`, `panel_state`,
  `panel_move`, `panel_close`, `panel_force_kill`, `agent_session_info`, `stop_current_task`) are kill-switch
  gated (except stop) and audited; they never expose secrets; panel RPC uses the same local 0600 socket.
- **Third-party code**: screen-change gate logic, password-manager lists/matching ideas and untrusted-text
  prompt guidance adapted from Freefall (MIT) — see [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

## Local data locations

- Runtime config: `~/.config/voice-computer-use/{assistant,planner}.json`
- State: `~/.local/state/voice-computer-use/` (conversation history, recent windows, portal token/session,
  panel/portal/wake sockets, doctor report). These are private to the user and not committed to git.
- Portal daemon holds a persistent RemoteDesktop+ScreenCast session; no screenshots are stored except the
  temporary `/tmp/opencode/screen-latest.png` when Screen Help is explicitly requested, and doctor only reports
  status/sizes.
- Piper voices live locally in `~/.local/share/piper-voices/`; TTS is fully offline (Piper, `spd-say`,
  `espeak-ng`).

## Model allowlist

Only `opencode-go/deepseek-v4.1-flash` and `opencode-go/muse-ember-1.1` are accepted; DeepSeek Pro is rejected
by planner/bridges/MCP. This reduces accidental use of unintended/expensive models.

## Reporting issues

This is a private personal project; keep audit logs and portal tokens out of commits/issues. Use `doctor`
JSON (no secrets) when sharing diagnostics.
