# Usage & Voice Command Reference

The panel replies in **English** (default `reply_language=en`); voice input accepts Persian and English.
Speech recognition is local (faster-whisper Persian fine-tune); TTS is optional and local.

## Panel & defaults

- Compact pill `176×36`, orb state indicator, brain chip (`q` = local qwen, `OC` = OpenCode), settings button `⋯`,
  close `✕`.
- **F9** cycle: panel closed → open; panel open idle → start listening; recording → stop & send.
- **⋯ Settings panel**: Voice & Modes card (Wake word + model, Auto-end VAD, Continuous listening,
  Preview mode, TTS voice, Voice mouse/keyboard), OpenCode card (default model/effort), Run Doctor,
  Clear memory. Changes are saved automatically.
- **Wake word** default `hey jarvis`; if panel is closed it launches panel with `--start-listening`; if open
  it starts listening. Pauses while recording/TTS speaks. Toggle via settings or voice.
- **Auto-end (VAD)**: trailing silence ~800ms stops recording; initial silence 6s aborts; max duration 20s.
- **Continuous listening**: after a command is queued, mic re-arms while the previous action runs; next
  commands queue FIFO (max 10) and execute sequentially. Toggle independently.
- **TTS**: off by default; speaks English replies using Piper if configured else `spd-say`/`espeak-ng`;
  echo-guarded (pauses mic/wake while speaking).
- **Preview mode**: off by default; before any side-effecting command shows a full English preview and waits
  for approval; auto-cancels after 120s.

## Voice/Text commands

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
| `doctor` / «دکتر» | Run health checks and save JSON report |
| «لغو کن» / `cancel` | Cancel pending preview, clear queue, stop TTS (not the active atomic action) |
| «صف رو پاک کن» / `clear queue` | Clear queued commands |

### Preview flow

1. Enable via settings or «حالت preview رو روشن کن».
2. Say a command with side effects, e.g. «تلگرام رو باز کن».
3. Panel shows a full English preview (`Preview: Open or focus the application Telegram ...`) and waits
   with the amber `waits` orb.
4. Approve: `yes`, `approve`, `confirm`, `go`, `do it`, `ok`, «بله», «تایید», «انجام بده», «باشه».
   Deny: `no`, `cancel`, `stop`, `abort`, «نه», «لغو», «نکن».
5. If nothing is approved within 120 seconds, the preview expires/cancels automatically.
6. Read-only commands (`doctor`, brain/settings status, chat, cancel) bypass preview.

## Keyboard controls inside panel

- Click status pill → inline entry; type text; **Enter** sends; **Esc** clears/closes entry.
- **F9** toggles recording / stops and sends.
- Settings panel: `Done` closes; dropdowns open dark menus; sliders/switches update immediately.

## Troubleshooting

Run `uv run voice-doctor --json` and read [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
