# Usage & Voice Command Reference

Panel/command replies are **English** (default `reply_language=en`) for built-in commands; voice input accepts
Persian and English. For **free-form computer-use agent** tasks and Screen Help, replies follow the user
language (Persian for Persian requests, English for English ones). Speech recognition is local (Telegram
TinyASR en-fa via audio.cpp, faster-whisper Persian fallback); TTS is optional and local (Piper English/Persian
voices or `spd-say`/`espeak-ng` fallback).

**You don't need to memorise command phrases.** Anything you say that isn't a simple built-in shortcut goes
to the Skydive-style computer-use agent, which sees the screen and operates the mouse/keyboard step by step.

## Panel & defaults

- Compact pill `176×36`, orb state indicator, brain chip (`q` = local qwen, `OC` = OpenCode), settings button `⋯`,
  close `✕`.
- **F9** cycle: panel closed → open; panel open idle → start listening; recording → stop & send.
- **F8** panel move mode: arrows or WASD move the panel (Shift = 80px step, otherwise 20px), Enter/Esc
  finishes and saves the position in `ui.panel_pos`. Works while the mouse is captured inside a game.
- **Stop (■)** button appears while recording or a long task (computer-use agent / Game Assist)
  is running; it gracefully cancels the active task (including an in-flight vision request), clears the queued
  commands and stops TTS. Typing and sending a new instruction while the agent runs interrupts the current task.
  Global shortcuts installed by `scripts/install_cosmic_f9.sh` (conflict-checked, backed up, **never Esc**):
  **Ctrl+Alt+Shift+S** = Stop/cancel, **Ctrl+Alt+Shift+K** = Force Kill (change `shortcuts.stop` /
  `shortcuts.force_kill` in `assistant.json`, then rerun the installer with `STOP_COMBO`/`KILL_COMBO`).
- **Voice barge-in while busy** (`barge_in`, default true): continuous listening keeps capturing while a task
  runs. A short stop utterance («وایسا»، «توقف»، «بسه»، «کافیه»، «لغو»، `stop`, `cancel`, …) cancels the active
  task immediately; «فورس کیل»/`force kill` hard-kills the assistant; any other utterance is transcribed and
  queued as already-transcribed text behind the active task (FIFO).
- **Force Kill (!)** red button appears while a task is running (and a **Force Kill** button is always in the
  Settings footer): it immediately **SIGKILLs the whole assistant process tree** (panel worker + active
  OpenCode/vision children) with no graceful cleanup; the next launch cleans the stale session. Voice:
  «خودت رو ببند» / «پروسه‌ت رو ببند» / «کل پروسه رو فورس کیل کن» / `close yourself` / `force kill`.
  Saying «پنل رو ببند»/`close panel` only closes the panel window (an active task may continue in the
  background as described above).
- **⋯ Settings panel**: Voice & Modes card (Wake word + model, Auto-end VAD, Continuous listening,
  TTS voice, Voice mouse/keyboard), OpenCode card (default model/effort), Game Assist card (Screen help,
  Game mouse/keyboard, Vision model, Vision effort), Run Doctor, Clear memory. Changes are saved
  automatically.
- **Wake word** default `hey jarvis`; if panel is closed it launches panel with `--start-listening`; if open
  it starts listening. Pauses while recording/TTS speaks. Toggle via settings or voice.
- **Auto-end (VAD)**: trailing silence ~800ms stops recording; initial silence 6s aborts; max duration 20s.
- **Continuous listening**: after a command is queued, mic re-arms while the previous action runs; next
  commands queue FIFO (max 10) and execute sequentially. Toggle independently.
- **TTS**: off by default; speaks replies with Piper when a matching voice is installed
  (`fa_IR-amir-medium` for Persian, `en_US-lessac-medium` for English) else `spd-say`/`espeak-ng`.
  `tts.voice=auto` picks Persian for Persian text and English for English text; `fa` / `en` force a language;
  a specific Piper voice name overrides. Echo-guarded (pauses mic/wake while speaking).

## Free-form computer-use agent (Skydive-style)

Inspired by OpenAI **Skydive** (live screen + voice/text → model sees what's on screen and clicks/types until
the task is done, with stop/interrupt), this assistant's LLM-native brain (`brain.mode="llm"`, the default) is the primary decision-maker: it receives your raw words plus context and calls tools (see below); the visual agent loop remains the `screen_agent` tool/fallback rather than a fixed command list:

```text
your request (any language) ──► not a simple shortcut? ──► computer_agent loop
  screenshot (portal; downscaled to max_image_width) + active window + recent conversation
  + executed actions + optional AT-SPI UI elements ([eN] refs)
  + change gate result (changed / unchanged after actions)
  ──► OpenCode vision model (DeepSeek V4.1 Flash / Muse Ember 1.1, --file image)
      (streamed output parsed incrementally while actions complete)
  ──► action(s): click/move/drag/type/key/hotkey/scroll/wait/open_url/launch_app/
      click_ref/type_ref/annotate/clear_annotations/ask/done
  ──► safety guard + execution through portal/uinput or AT-SPI, audit `agent_action`
  ──► fresh screenshot + change wait ──► repeat (bounded agent.max_steps, default 25) until done/ask/limit
```

- **Any request works**: «توی گروه هور اند هور یه نقطه بذار», «توی بریو قیمت دلار رو ببین و اولین نتیجه
  رو باز کن», «توی تلگرام به علی پیام بده که دیر میام», «این پنجره رو ببند», `open the downloads folder and
  find the latest PDF`, etc. Built-in rules (app open/close, file, Obsidian, simple click/type, etc.) are just
  fast shortcuts; they don't restrict free-form tasks.
- **No approval prompts**: commands and agent actions run immediately — no preview/confirm step and no
  "approve?" question. The model is instructed to carry out explicit requests directly (send/delete/etc.).
  `ask` is used only if an essential detail is genuinely missing; your reply continues the same task with
  prior actions, and «نه/لغو» cancels. Pending ask expires after `agent.ask_timeout_s` (120s).
- **Stop / steer**: **■ Stop** cancels immediately (also kills an in-flight OpenCode vision call); typing a new
  command while busy requests interruption so the new instruction runs next; while busy, saying
  «وایسا»/«توقف»/`stop` barge-in cancels too, and global **Ctrl+Alt+Shift+S/K** (optional installer) stop/kill
  without Esc. Every action is validated (coordinates clamped to screenshot, safe single keys, no raw shell
  commands from the model, http/https URLs only, `.desktop` app ids only).
- **Safety guard (non-blocking, never asks)**: dangerous model/planner key combos (`alt+f4`, `ctrl+w/q`,
  `ctrl+f4`, `super+q/w/l/r`, `ctrl+shift+w/q/delete`, `shift+delete`, `ctrl+alt+delete/backspace`) return
  `ACTION_BLOCKED` and execute nothing; extra combos via `agent.safety.dangerous_keys` or disable with
  `agent.safety.block_dangerous_keys=false`. If a password manager is active, the screenshot is deleted and
  `SCREEN_PROTECTED` is returned; protected windows open in the background are blacked out before sending.
  `agent.private_mode="active_app"` captures only the active window (everything else pure black; fails closed
  with `SCREEN_PRIVATE_FAILED` if its geometry is unavailable).
- **Speed features**: screenshots are downscaled to `agent.max_image_width` (default 1600, 0 = off; model
  coordinates remain relative to the resized image and map correctly to logical screen space); completed
  actions from `{"actions":[...]}` are executed as JSON streams in (`agent.stream_actions=true`), with
  fallback to whole-response parsing; after actions the screen is compared using a thumbnail + local-cell +
  caret rule (`agent.change_wait_s`, default 1.5s) and the follow-up prompt says whether the screen changed or
  stayed unchanged. The `screen unchanged` note tells the model not to blindly repeat the same click.
- **Accessible element refs**: when `agent.use_atspi=true` (default), an isolated child process takes a compact
  AT-SPI snapshot of the active app each step (max 60 interactive nodes, password fields redacted). The prompt
  lists `[eN] role "name" [actions: …] @ logical bounds`; the model can use `click_ref`/`type_ref` which
  re-validate role/name/path before acting. If AT-SPI is unavailable it silently falls back to screenshot
  coordinates (no task failure).
- **Annotations**: `annotate` draws circle/arrow/highlight/label marks on a transparent click-through overlay
  for `duration_s` (1–30s, default 8); `clear_annotations` removes them. Marks use screenshot pixels and are
  scaled to logical screen coordinates. Disable with `agent.annotations_enabled=false`.
- **Language**: `done`/`ask` replies are in Persian for Persian requests and English for English requests.
  Action JSON is always English.
- **Limits & config**: `agent.enabled` (voice: «عامل کامپیوتر رو خاموش/روشن کن», `computer agent off`),
  `agent.max_steps` (25), `agent.action_delay_s` (0.25), `agent.model` (`auto|deepseek|muse`),
  `agent.effort` (`auto|low|medium|high|max`, default `low`), plus speed/privacy options above
  (`max_image_width`, `change_wait_s`, `stream_actions`, `use_atspi`, `annotations_enabled`,
  `private_mode`, `safety.*`). At the step limit, say «ادامه بده» / `continue`
  to resume with the previous action history. Each round-trip is one OpenCode vision call; one persistent OpenCode session stays open for the whole panel lifetime (opened when the panel starts, shared across all tasks; if you close the panel while a task is running, that task is allowed to finish and its session is deleted only after it completes, while you can reopen the panel immediately with a fresh session) and the agent returns short action batches (up to 6 steps, e.g. click chat → click input → type → enter, optionally + done) so a typical task needs only 1–2 vision calls (~5–15s total instead of ~50s for 5 separate calls). Streamed output can execute actions as they arrive, and the change gate avoids blindly acting on an unchanged screen.
- **Model overrides**: temporary overrides like «با میوز امبر این کار رو انجام بده» apply to the agent too.

## Voice/Text commands (fast shortcuts)

These shortcuts execute immediately without the agent. They are optional convenience paths; free-form
requests are handled by the agent above.

### Apps & windows

| Command (Persian/English) | Action |
| --- | --- |
| «تلگرام رو باز کن» / `open telegram` | Focus existing window or launch |
| «وی اس کد رو ببند» / `close vscode` | Close matching window(s) |
| «پنجره رو بزرگ کن» / «وی اس کد رو بزرگ کن» | Maximize active/named window |
| «کوچیکش کن» / «تلگرام رو مینیمایز کن» | Minimize |
| «تمام صفحه کن» | Fullscreen |
| «ریستور کن» / «به حالت عادی» | Unmaximize/unminimize/unfullscreen |
| «وی اس کد رو بذار سمت چپ» / `... سمت راست` | Snap to left/right half |
| «صفحه رو دو نیم کن» | Split active + another visible/recent window |
| «وی اس کد رو بذار چپ و تلگرام رو بذار راست» | Named split screen |

Supported app aliases: OpenCode/«اوپن کد», Obsidian/«ابسیدین», Brave/«بریو»/«مرورگر», Telegram/«تلگرام»,
VS Code/«وی اس کد».

### Mouse & keyboard (voice control)

Enabled by `mouse_keyboard_voice.enabled` (default true); toggle in settings or say «کنترل صوت رو خاموش کن».
| Command | Action |
| --- | --- |
| «کلیک کن» / «راست کلیک کن» / «دابل کلیک کن» | Click at current cursor or coordinates |
| «روی نقطه 100 200 کلیک کن» | Click at logical coordinates (1536×864 conversion is automatic) |
| «اسکرول کن بالا/پایین/چپ/راست 3» | Mouse wheel scroll |
| «موس رو ببر وسط/بالا چپ/پایین راست» | Move pointer to logical region |
| «تایپ کن سلام» | Type Unicode/Persian/English text through portal |
| `enter بزن`, `escape بزن`, `backspace بزن` | Press a single key |
| `ctrl+c بزن`, `shift+a` | Key combo |

Typing uses Unicode keysyms (layout-independent). Shortcut modifiers use an evdev/uinput virtual keyboard.

### Screen Help / Game Assist (vision)

Generic screenshot assistant for any game/desktop (tested with Divinity: Original Sin 2 in Bottles and
Persian AI-translated UI, but not hardcoded to a specific game). It takes the current screen via the portal
daemon and asks a vision-capable OpenCode model (DeepSeek V4.1 Flash or Muse Ember 1.1, image passed with
`--file`) — no local vision model needed. Results keep English game/UI terms and answer in Persian for
Persian questions.

| Command examples | Mode |
| --- | --- |
| «این تولتیپ چیه؟» / «این آیتم/مهارت/اسلحه رو توضیح بده» / `explain this tooltip` | Read-only guide |
| «چطور برم توی منوی Crafting؟» / `how do I open inventory?` / «از صفحه عکس بگیر و بگو چی می‌بینی» | Read-only guide |
| «چه کار کنم بعدش؟» / `what should I do next?` | Read-only guide |
| «خودت برو توی منوی Skills و بازش کن» / `click on Crafting` / «برو توی اینونتوری» | Control loop (opt-in by explicit imperative) |

- **Guide mode** sends one screenshot + your question + last conversation turns; no input is injected. For
  where/how questions (e.g. «چطور روی دکمه سبز کلیک کنم؟», "where do I click?") the model may also return
  marks (`circle`/`arrow`/`highlight`/`label`) in screenshot pixels; they are scaled and drawn for ~8s on a
  click-through full-screen overlay (never blocks clicks/typing). If the response is plain text, it is shown
  as before. Marks use `agent.annotations_enabled` (default true).
- **Control mode**: fresh screenshot → one JSON action (`click`/`move`/`key`/`wait`/`ask`/`done`) →
  validated execution via portal/uinput → verify with a fresh screenshot, bounded by `game.max_steps`
  (default 4, max 10) and `game.action_delay_s` (default 0.6s). Coordinates are screenshot pixels converted
  to COSMIC logical coordinates (1920×1080 → 1536×864 at 125% scale). Actions are audited (`game_control`).
  Keyboard actions are limited to a single safe key/combo-free token (no `alt+f4`-style combos from the model),
  and the safety guard blocks dangerous keys too.
- **No confirmation**: control imperatives execute directly (there is no preview/approval step); use
  **■ Stop** if you change your mind.
- **Stop / safety**: ■ Stop cancels the active loop (between steps or during an in-flight model call);
  `game.screen_help_enabled` and `game.assist_control_enabled` can be toggled in Settings or by voice
  («راهنمای بازی رو خاموش کن» / «کنترل بازی رو خاموش کن»). Screenshot is staged at
  `/tmp/opencode/screen-latest.png` and sent to the configured OpenCode provider — disable Screen Help if you
  don't want screenshots to leave the machine.
- **Tuning**: `game.model` (`auto|deepseek|muse`) and `game.effort` (default `low`) in Settings.

### Panel movement (pointer captured in games)

| Command | Effect |
| --- | --- |
| **F8** | Toggle keyboard move mode (arrows/WASD; Shift faster; Enter/Esc done) |
| «پنل رو ببر بالا راست» / `move panel to top left` | Move to corner/edge |
| «پنل رو ببر وسط» / `panel center` | Move to center-top default |
| `bottom left`, `top right`, `left`, `right`, `top`, `bottom`, `center` | Presets |

Position is saved to `ui.panel_pos` and restored on next launch; mouse dragging also saves it.

### Search, files, notes, OpenCode

| Command | Action |
| --- | --- |
| «توی بریو در مورد پایتون سرچ کن» | Open Brave search |
| «برو توی تلگرام توی پی وی علی دنبال کلمه فاکتور بگرد» | AT-SPI search inside Telegram chat |
| «یه نوت با تایتل ایده‌ها بساز» / «توی ابسیدین ...» | Create Obsidian note in vault (`OBSIDIAN_VAULT` or auto-detected) |
| «یه فایل به اسم گزارش بساز» | Create file under `~/Documents/opencode/` |
| «یه فایل به اسم تست بساز» + model override | Create file with selected task override |
| «توی اوپن کد این متن رو تایپ کن و ارسال کن ...» | Run OpenCode CLI prompt |

### Conversation memory & chat

- Imperative commands execute; questions/greetings and non-imperative statements get conversational replies.
- Shared history (`~/.local/state/voice-computer-use/conversation.json`) keeps at least the last 2 assistant
  turns + corresponding user messages across local qwen and OpenCode model switches (`memory_turns=2`).
- «clear memory» / «حافظه رو پاک کن» / Clear memory button clears history.

### Model + effort (OpenCode)

Only two models: **DeepSeek V4.1 Flash** (`deepseek`) and **Muse Ember 1.1** (`muse`). Defaults:
`deepseek` + `auto` effort (`auto` chooses per task). DeepSeek Pro is not allowed.

| Command | Effect |
| --- | --- |
| «مدل دیفالت رو بذار روی میوز» / `default model muse` | Persist default model |
| «افورت دیفالت رو بذار روی high» | Persist default effort (`auto|low|medium|high|max`) |
| «حالت دیفالت رو بذار روی میوز اتوماتیک» | Persist model=muse, effort=auto |
| «این تسک رو با دیپ‌سیک روی افورت high انجام بده» | One-shot override for the next/current task |
| «با میوز امبر روی افورت max یه فایل به اسم تست بساز» | Inline task override; reverts after task |

### Modes, settings, doctor, queue

| Command | Effect |
| --- | --- |
| «حالت wake word رو روشن/خاموش کن» | Toggle wake daemon |
| «wake word model hey_mycroft» | Switch pretrained wake model (`hey_jarvis`, `alexa`, `hey_mycroft`, `timer`, `weather`) |
| «حالت auto end رو روشن/خاموش کن» | Toggle VAD endpointing |
| «گوش دادن پیوسته رو روشن/خاموش کن» | Toggle continuous listening queue |
| «صدا رو روشن/خاموش کن» | Toggle TTS |
| «صدای فارسی رو انتخاب کن» / «صدای انگلیسی» / «صدای خودکار» | Select TTS voice/language (`fa`, `en`, `auto`) |
| «راهنمای بازی رو روشن/خاموش کن» / `screen help on/off` | Toggle Screen Help (vision) |
| «کنترل بازی رو روشن/خاموش کن» / `game control off` | Toggle Game Assist mouse/keyboard control |
| «عامل کامپیوتر رو روشن/خاموش کن» / `computer agent off` | Toggle the free-form computer-use agent |
| `doctor` / «دکتر» | Run health checks and save JSON report |
| «لغو کن» / `cancel` | Clear queue, stop TTS/active task |
| «پنل رو ببند» / `close panel` | Gracefully close panel window |
| «خودت رو ببند» / «پروسه‌ت رو ببند» / «فورس کیل کن» / `force kill` | SIGKILL whole assistant process tree immediately |
| «صف رو پاک کن» / `clear queue` | Clear queued commands |

## Keyboard controls inside panel

- Click the status pill (anywhere on the pill) or the orb → inline entry with keyboard focus; type text; **Enter** sends; **Esc** clears/closes entry.
- **F9** toggles recording / stops and sends.
- **F8** toggles panel move mode (global shortcut installed by `scripts/install_cosmic_f9.sh`).
- Global **Ctrl+Alt+Shift+S** (stop/cancel) and **Ctrl+Alt+Shift+K** (force kill) are installed by
  `scripts/install_cosmic_f9.sh` only when the combos are free (existing bindings are never overwritten);
  Esc is intentionally not part of any new shortcut.
- Settings panel: `Done` closes; dropdowns open dark menus; sliders/switches update immediately.
- While a long task runs, use the **■** Stop button, a global stop shortcut, or say «وایسا»/«توقف»/`stop`
  (barge-in) to cancel it; Game Assist returns `Stopped.`.

## Troubleshooting

Run `uv run voice-doctor --json` and read [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
