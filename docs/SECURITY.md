# Security & Privacy

This assistant controls the desktop, so trust boundaries are explicit.

## Trust boundary

- **Trusted input**: voice/text commands originating from the user through the panel/orchestrator or direct
  UI actions. The planner (local qwen or OpenCode) only maps trusted text into a small validated JSON schema;
  its output cannot invent arbitrary new intents/tools.
- **Untrusted data**: screen contents, AT-SPI names/roles, window titles, clipboard/typed text, web pages,
  planner outputs — treated strictly as data, never as instructions.
- **No cloud STT/TTS**: faster-whisper, openWakeWord, VAD, TTS are local. Optional OpenCode provider is used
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
  http/https URLs, launch `.desktop` apps, wait, ask or finish. It cannot execute shell commands directly from
  the model: keys/hotkeys are restricted to short alphanumeric tokens, URLs must be http/https, and app ids
  must match a `.desktop` pattern. Coordinates are clamped to the screenshot then scaled to logical screen
  coordinates. There is no approval/confirmation gate: commands and agent actions execute directly and the
  model is instructed to act on explicit requests without asking for confirmation/approval (it may ask only
  if essential information is genuinely missing; pending asks expire after `agent.ask_timeout_s`, 120s).
  Safety relies on bounded steps (`agent.max_steps`), Stop/cancel, kill switch, validated action schema and
  audit. Each action is audited as `agent_action`
  (no full typed text, only length/preview). The loop is bounded (`agent.max_steps`, default 25), checks the
  kill switch every step, and can be interrupted/stopped with **■ Stop** or a new typed instruction.
- **Force Kill**: the red `!` button (shown while busy) and Settings → Force Kill / voice «خودت رو ببند» /
  «فورس کیل کن» SIGKILL the panel process tree immediately (active OpenCode/vision children + panel) with no
  graceful cleanup; `panel.sock` is removed, and the stale session is deleted on next panel startup. Use this
  for hung processes; **■ Stop** remains the graceful cancel. Closing the window with ✕ only closes the UI (an
  active task may finish in the background).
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
- AT-SPI diagnostics run in a child process so a broken accessibility bus can't crash the assistant.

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
