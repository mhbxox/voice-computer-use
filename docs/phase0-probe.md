# Phase 0 Probe — Historical Findings on Pop!_OS 24.04 / COSMIC

> Historical probe notes (pre-implementation). Current behavior is documented in [ARCHITECTURE.md](ARCHITECTURE.md) and [USAGE.md](USAGE.md).


## پورتال‌ها و پروتکل‌های Wayland
- `org.freedesktop.portal.RemoteDesktop` ✅ با `ConnectToEIS` و همهٔ `NotifyPointer*` / `NotifyKeyboard*`
- `org.freedesktop.portal.ScreenCast` ✅ / `Screenshot` ✅
- `zwlr_layer_shell_v1` v5 ✅ روی cosmic-comp (باکس شناور شدنیه)
- `ext_image_copy_capture_manager_v1` ✅ (مسیر مدرن اسکرین‌شات؛ `wlr_screencopy` نیست)
- `zwp_virtual_keyboard_manager_v1` ✅

## AT-SPI به تفکیک اپ (probe_phase0.py)
| اپ | گره‌های درخت | نتیجه |
|---|---|---|
| Brave Browser | frame با ۳ گره | ❌ عملاً خالی — accessibility پیش‌فرض خاموش؛ نیازمند `--force-renderer-accessibility` یا فعال‌سازی runtime |
| Obsidian (Electron) | ۲ گره | ❌ خالی — همان فلگ لازم است؛ مسیر اصلی: ساخت فایل مستقیم در Vault |
| TelegramDesktop (Flatpak) | پنجرهٔ چت با ۲۴۳۱ گره | ✅ برخلاف انتظار درخت کار می‌کند (Search و لینک‌ها دیده می‌شوند) |
| OpenCode Rune | در AT-SPI نیست | ❌ اپ نیتیو Rune درخت نمی‌دهد — کنترل فقط از API/CLI (`opencode run` / `opencode serve`) |

## STT (تست‌های انجام‌شده)
- Hex (Whisper Large v3 Turbo Persian، Vulkan): گفتار واقعی فارسی WER=17.7% / CER=3.0%؛ متن بلند ۹۹۳ کلمه‌ای با صدای کاربر: WER=24.6% / CER=10.0%
- MohammadBeigi Persian turbo int8 (faster-whisper): WER=19.2% / CER=2.8% — هم‌ردهٔ Hex
- generic turbo: 40% / 8.6% — رد. generic small: 66.8% — رد
- تصمیم: ادامه با مدل فارسی فعلی (Hex)؛ اصلاح آوانگاری/واژگان در لایهٔ Planner (ماژول `stt-normalize`)، نه در vocabulary هگز (تست کردیم: روی این مدل خروجی خالی می‌ده)
- جزئیات: فضای تست محلی STT (خارج از ریپو)

## میکرومدل لوکال
- Minico-M1.1 Q4 روی RTX 2050: ‏~۲۸۷ tok/s (هر دو حالت thinking)، VRAM ‏۳۱۸MB، RAM ‏~۰.۹GB
- بدون محدودسازی خروجی (GBNF/grammar) فرمت ref را رعایت نمی‌کند → در فاز ۲ با گرامر پویا تست شود

## محیط پایتون پروژه
- venv باید روی `/usr/bin/python3.12` + `--system-site-packages` باشد تا `gi.repository.Atspi` دیده شود (پایتون standaloneِ uv آن را نمی‌بیند)
- API‏ PyGObject: فرزند با `get_child_at_index(i)` خوانده می‌شود

## کارهای باز فاز ۰
- [ ] نصب `gstreamer1.0-pipewire` (sudo) — برای ScreenCast فاز ۳
- [ ] تصمیم کاربر: Brave/Obsidian با فلگ accessibility از نو اجرا شوند یا فقط مسیر API/فایل‌سیستم استفاده شود؟
- [ ] تست شورتکات‌های تلگرام (Ctrl+K / Ctrl+F) با RemoteDesktop — در فاز ۲

## Phase 2/3 findings (added during implementation)
- RemoteDesktop pairing works on COSMIC (devices=3 granted; restore_token persisted in ~/.local/state/voice-computer-use/portal_token.json); restore is silent on later sessions.
- Combined RD+ScreenCast pairing timed out once at Start (needs user watching the COSMIC dialog) — retry interactively.
- Semantic click: Telegram chat items expose Press actions; folder list-items have no Action and Selection returns False -> need coordinate click via screencast stream once paired.
- Window focus: gtk-launch does not reliably focus an existing Flatpak window on COSMIC; verify focus via AT-SPI before key injection.
- Micro (Minico Q4 via llama-server + dynamic GBNF): format validity 10/10, semantic accuracy 4/10 on synthetic intents, warm latency ~31ms. Deterministic resolver remains primary; micro is fallback for paraphrases.
- Floating box: GTK4 layer-shell gir unavailable in Ubuntu 24.04 repos -> GTK3 + GtkLayerShell 0.1 (OVERLAY) used; launched successfully with layer_shell=True.
- gstreamer1.0-pipewire installed via apt; pipewiresrc present.
