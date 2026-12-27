# Usage & Voice Command Reference

Panel/command replies are **English** (default `reply_language=en`) for built-in commands; voice input accepts
Persian and English. For **free-form computer-use agent** tasks and Screen Help, replies follow the user
language (Persian for Persian requests, English for English ones). Speech recognition is local (faster-whisper
Persian fine-tune); TTS is optional and local (Piper English/Persian voices or `spd-say`/`espeak-ng` fallback).

**You don't need to memorise command phrases.** Anything you say that isn't a simple built-in shortcut goes
to the Skydive-style computer-use agent, which sees the screen and operates the mouse/keyboard step by step.

## Panel & defaults

- Compact pill `176×36`, orb state indicator, brain chip (`q` = local qwen, `OC` = OpenCode), settings button `⋯`,
  close `✕`.
- **F9** cycle: panel closed → open; panel open idle → start listening; recording → stop & send.
- **F8** panel move mode: arrows or WASD move the panel (Shift = 80px step, otherwise 20px), Enter/Esc
  finishes and saves the position in `ui.panel_pos`. Works while the mouse is captured inside a game.
- **Stop (■)** button appears while recording or a long task (computer-use agent / Game Assist)
  is running; it cancels the active task (including an in-flight vision request), clears the queued commands
  and stops TTS. Typing and sending a new instruction while the agent runs interrupts the current task.
- **⋯ Settings panel**: Voice & Modes card (Wake word + model, Auto-end VAD, Continuous listening,
  Preview mode, TTS voice, Voice mouse/keyboard), OpenCode card (default model/effort), Game Assist card
  (Screen help, Game mouse/keyboard, Confirm control steps, Vision model, Vision effort), Run Doctor,
  Clear memory. Changes are saved automatically.
- **Wake word** default `hey jarvis`; if panel is closed it launches panel with `--start-listening`; if open
  it starts listening. Pauses while recording/TTS speaks. Toggle via settings or voice.
- **Auto-end (VAD)**: trailing silence ~800ms stops recording; initial silence 6s aborts; max duration 20s.
- **Continuous listening**: after a command is queued, mic re-arms while the previous action runs; next
  commands queue FIFO (max 10) and execute sequentially. Toggle independently.
- **TTS**: off by default; speaks replies with Piper when a matching voice is installed
  (`fa_IR-amir-medium` for Persian, `en_US-lessac-medium` for English) else `spd-say`/`espeak-ng`.
  `tts.voice=auto` picks Persian for Persian text and English for English text; `fa` / `en` force a language;
  a specific Piper voice name overrides. Echo-guarded (pauses mic/wake while speaking).
- **Preview mode**: off by default; before any side-effecting command shows a full English preview and waits
  for approval; auto-cancels after 120s.

## Free-form computer-use agent (Skydive-style)

Inspired by OpenAI **Skydive** (live screen + voice/text → model sees what's on screen and clicks/types until
the task is done, with stop/clarification/confirmation), this assistant's default fallback is a general
desktop agent rather than a fixed command list:

```text
your request (any language) ──► not a simple shortcut? ──► computer_agent loop
  screenshot (portal) + active window + recent conversation + actions so far
  ──► OpenCode vision model (DeepSeek V4.1 Flash / Muse Ember 1.1, --file image)
  ──► one JSON action (click/move/drag/type/key/hotkey/scroll/wait/open_url/launch_app/ask/done)
  ──► execute through portal + uinput, audit `agent_action`
  ──► fresh screenshot ──► repeat (bounded agent.max_steps, default 25) until done/ask/limit
```

- **Any request works**: «توی گروه هور اند هور یه نقطه بذار», «توی بریو قیمت دلار رو ببین و اولین نتیجه
  رو باز کن», «توی تلگرام به علی پیام بده که دیر میام», «این پنجره رو ببند», `open the downloads folder and
  find the latest PDF`, etc. Built-in rules (app open/close, file, Obsidian, simple click/type, etc.) are just
  fast shortcuts; they don't restrict free-form tasks.
- **Ask / confirmation**: the model returns `ask` when something is ambiguous, stuck, or before risky actions
  (sending messages, deleting, paying). Your next reply (e.g. «بله» / «نه» / clarification) continues the same
  agent session with prior actions; «نه/لغو» cancels. Pending ask expires after `agent.ask_timeout_s` (120s).
- **Stop / steer**: **■ Stop** cancels immediately (also kills an in-flight OpenCode vision call); typing a new
  command while busy requests interruption so the new instruction runs next. Preview mode gates agent tasks
  when enabled. Every action is validated (coordinates clamped to screenshot, safe single keys, no raw shell
  commands from the model, http/https URLs only, `.desktop` app ids only).
- **Language**: `done`/`ask` replies are in Persian for Persian requests and English for English requests.
  Action JSON is always English.
- **Limits & config**: `agent.enabled` (voice: «عامل کامپیوتر رو خاموش/روشن کن», `computer agent off`),
  `agent.max_steps` (25), `agent.action_delay_s` (0.25), `agent.model` (`auto|deepseek|muse`),
  `agent.effort` (`auto|low|medium|high|max`, default `low`). At the step limit, say «ادامه بده» / `continue`
  to resume with the previous action history. Each round-trip is one OpenCode vision call; one persistent OpenCode session stays open for the whole panel lifetime (opened when the panel starts, shared across all tasks; if you close the panel while a task is running, that task is allowed to finish and its session is deleted only after it completes, while you can reopen the panel immediately with a fresh session) and the agent returns short action batches (up to 6 steps, e.g. click chat → click input → type → enter, optionally + done) so a typical task needs only 1–2 vision calls (~5–15s total instead of ~50s for 5 separate calls).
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
Preview mode applies to these side-effecting actions.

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

- **Guide mode** sends one screenshot + your question + last conversation turns; no input is injected.
- **Control mode**: fresh screenshot → one JSON action (`click`/`move`/`key`/`wait`/`ask`/`done`) →
  validated execution via portal/uinput → verify with a fresh screenshot, bounded by `game.max_steps`
  (default 4, max 10) and `game.action_delay_s` (default 0.6s). Coordinates are screenshot pixels converted
  to COSMIC logical coordinates (1920×1080 → 1536×864 at 125% scale). Actions are audited (`game_control`).
  Keyboard actions are limited to a single safe key/combo-free token (no `alt+f4`-style combos from the model).
- **Confirmation**: `game.control_confirm` defaults to **true** — control imperatives first show a preview
  plan (“Take a screenshot … control mouse/keyboard step-by-step to: …”) and wait for approval (`yes`/`بله`;
  deny `no`/`لغو`, 120s TTL). Disable in Settings → Game Assist or say «تایید کنترل بازی رو خاموش کن» /
  `game control confirm off` for direct execution. Preview mode also gates control requests.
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
| «حالت preview رو روشن/خاموش کن» | Toggle confirm-before-action |
| «صدا رو روشن/خاموش کن» | Toggle TTS |
| «صدای فارسی رو انتخاب کن» / «صدای انگلیسی» / «صدای خودکار» | Select TTS voice/language (`fa`, `en`, `auto`) |
| «راهنمای بازی رو روشن/خاموش کن» / `screen help on/off` | Toggle Screen Help (vision) |
| «کنترل بازی رو روشن/خاموش کن» / `game control off` | Toggle Game Assist mouse/keyboard control |
| «عامل کامپیوتر رو روشن/خاموش کن» / `computer agent off` | Toggle the free-form computer-use agent |
| «تایید کنترل بازی رو خاموش کن» / `game control confirm off` | Skip the extra confirmation for control requests (default on) |
| `doctor` / «دکتر» | Run health checks and save JSON report |
| «لغو کن» / `cancel` | Cancel pending preview, clear queue, stop TTS |
| «صف رو پاک کن» / `clear queue` | Clear queued commands |

### Preview flow

1. Enable via settings or «حالت preview رو روشن کن» (Game Assist control asks for confirmation even when
   preview mode is off, unless `game.control_confirm` is disabled).
2. Say a command with side effects, e.g. «تلگرام رو باز کن» or a Game Assist control command.
3. Panel shows a full English preview (`Preview: Open or focus the application Telegram ...`) and waits
   with the amber `waits` orb.
4. Approve: `yes`, `approve`, `confirm`, `go`, `do it`, `ok`, «بله», «تایید», «انجام بده», «باشه».
   Deny: `no`, `cancel`, `stop`, `abort`, «نه», «لغو», «نکن».
5. If nothing is approved within 120 seconds, the preview expires/cancels automatically.
6. Read-only commands (`doctor`, brain/settings status, chat, cancel) bypass preview.

## Keyboard controls inside panel

- Click the status pill (anywhere on the pill) or the orb → inline entry with keyboard focus; type text; **Enter** sends; **Esc** clears/closes entry.
- **F9** toggles recording / stops and sends.
- **F8** toggles panel move mode (global shortcut installed by `scripts/install_cosmic_f9.sh`).
- Settings panel: `Done` closes; dropdowns open dark menus; sliders/switches update immediately.
- While a long task runs, use the **■** Stop button to cancel it; Game Assist returns `Stopped.`.

## Troubleshooting

Run `uv run voice-doctor --json` and read [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
