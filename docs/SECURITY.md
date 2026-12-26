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

## Preview / confirmation mode

- When enabled, every side-effecting action first produces an English human-readable explanation and is cached
  as `PendingPreview` with a 120s TTL. Execution requires explicit approval (English/Persian approve tokens);
  unrelated commands do not execute while waiting. Read-only commands bypass.
- High-risk mouse/keyboard actions are audited; voice mouse/keyboard control can be disabled in Settings
  (`mouse_keyboard_voice.enabled`) or voice.

## Local data locations

- Runtime config: `~/.config/voice-computer-use/{assistant,planner}.json`
- State: `~/.local/state/voice-computer-use/` (conversation history, recent windows, portal token/session,
  panel/portal/wake sockets, doctor report). These are private to the user and not committed to git.
- Portal daemon holds a persistent RemoteDesktop+ScreenCast session; no screenshots are stored except when
  explicitly requested, and doctor only reports status/sizes.

## Model allowlist

Only `opencode-go/deepseek-v4.1-flash` and `opencode-go/muse-ember-1.1` are accepted; DeepSeek Pro is rejected
by planner/bridges/MCP. This reduces accidental use of unintended/expensive models.

## Reporting issues

This is a private personal project; keep audit logs and portal tokens out of commits/issues. Use `doctor`
JSON (no secrets) when sharing diagnostics.
