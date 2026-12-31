"""Orchestrator: normalized user text -> intent -> execution -> English reply.

Handles rule intents, conversational chat with shared memory, settings toggles,
doctor, mouse/keyboard control and the free-form computer-use agent.
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import quote

from voice_computer_use import normalize as txnorm
from voice_computer_use.config import settings as settings_mod
from voice_computer_use.execution import bridges
from voice_computer_use.security import policy as pol
from voice_computer_use.voice import memory as mem
from voice_computer_use.voice import model_policy
from voice_computer_use.voice import wake_phrase
from voice_computer_use.voice.replies import R

APP_DESKTOP = {
    "opencode": "ai.opencode.desktop.desktop",
    "open code": "ai.opencode.desktop.desktop",
    "اوپن کد": "ai.opencode.desktop.desktop",
    "obsidian": "md.obsidian.Obsidian.desktop",
    "ابسیدین": "md.obsidian.Obsidian.desktop",
    "آبسیدین": "md.obsidian.Obsidian.desktop",
    "brave": "com.brave.Browser.desktop",
    "بریو": "com.brave.Browser.desktop",
    "telegram": "org.telegram.desktop.desktop",
    "تلگرام": "org.telegram.desktop.desktop",
    "vscode": "com.microsoft.VSCode.desktop",
    "vs code": "com.microsoft.VSCode.desktop",
    "وی اس کد": "com.microsoft.VSCode.desktop",
    "مرورگر": "com.brave.Browser.desktop",
}
APP_FA = {"telegram": "تلگرام", "brave": "بریو", "obsidian": "ابسیدین",
          "opencode": "اوپن کد", "vscode": "وی اس کد"}
APP_EN = {"telegram": "Telegram", "brave": "Brave", "obsidian": "Obsidian",
          "opencode": "OpenCode", "vscode": "VS Code"}
_DESKTOP_EN = {"org.telegram.desktop.desktop": "Telegram",
               "com.brave.Browser.desktop": "Brave", "brave-browser.desktop": "Brave",
               "md.obsidian.Obsidian.desktop": "Obsidian",
               "ai.opencode.desktop.desktop": "OpenCode",
               "opencode-desktop.desktop": "OpenCode",
               "com.microsoft.VSCode.desktop": "VS Code"}


def _app_name(key: str | None = None, desktop_id: str | None = None) -> str:
    if desktop_id and desktop_id in _DESKTOP_EN:
        return _DESKTOP_EN[desktop_id]
    if key:
        kl = key.lower()
        for k, v in APP_EN.items():
            if k in kl or kl in (k, APP_FA.get(k, "")):
                return v
        return key
    return "window"
EFFORT_MAP = {"بالا": "high", "high": "high", "medium": "medium", "مدیوم": "medium",
              "low": "low", "پایین": "low", "max": "max", "مکس": "max",
              "auto": "auto", "اتوماتیک": "auto", "خودکار": "auto"}
WAKE_MODEL_PHRASES = wake_phrase.WAKE_MODEL_PHRASES

# Extra app-name variants seen from Persian STT (TinyASR/Whisper) and common
# typos.  Normalised to compact forms (spaces/ZWNJ dropped, Arabic/Persian
# letters folded) when building the lookup below.
_APP_CANONICAL_KEY = {
    "ai.opencode.desktop.desktop": "opencode",
    "md.obsidian.Obsidian.desktop": "obsidian",
    "com.brave.Browser.desktop": "brave",
    "org.telegram.desktop.desktop": "telegram",
    "com.microsoft.VSCode.desktop": "vscode",
}
_APP_EXTRA_ALIASES = {
    "ai.opencode.desktop.desktop": [
        "opencode", "open code", "اوپن کد", "اوپنکد", "اپن کد", "اپنکد",
        "اوپن‌کد", "open code desktop", "opencode desktop",
    ],
    "md.obsidian.Obsidian.desktop": [
        "obsidian", "ابسیدین", "آبسیدین", "آپسیدین", "اپسیدین", "اوبسیدین",
        "ابسیدی", "آبسیدی", "ابسدیان",
    ],
    "com.brave.Browser.desktop": [
        "brave", "brave browser", "بریو", "براو", "براوزر", "بروزر", "مرورگر",
        "مرورگر وب",
    ],
    "org.telegram.desktop.desktop": [
        "telegram", "telgram", "telegarm", "telegeram", "تلگرام", "تلگرم",
        "تلگروم", "تلگرا", "تلیگرام", "تله گرام", "تبگرام", "تلویام",
        "تیلگرام", "تلگران", "تلگرامو",
    ],
    "com.microsoft.VSCode.desktop": [
        "vscode", "vs code", "وی اس کد", "ویاسکد", "وی اسکد", "وی‌اس‌کد",
        "visual studio code",
    ],
}
_APP_ALIAS_INDEX: dict[str, tuple[str, str]] = {}
for _key, _did in APP_DESKTOP.items():
    _APP_ALIAS_INDEX.setdefault(wake_phrase.compact_text(_key), (_APP_CANONICAL_KEY[_did], _did))
for _did, _aliases in _APP_EXTRA_ALIASES.items():
    for _alias in _aliases:
        _c = wake_phrase.compact_text(_alias)
        if _c:
            _APP_ALIAS_INDEX[_c] = (_APP_CANONICAL_KEY.get(_did, _alias), _did)


def _app_candidate_forms(seg: str) -> list[str]:
    c = wake_phrase.compact_text(seg)
    if not c:
        return []
    forms = [c]
    # Persian colloquial object markers attached to the app name:
    # تلگرامو / تلگرامرو / تلگرامرا
    if len(c) >= 6 and c.endswith("رو"):
        forms.append(c[:-2])
    if len(c) >= 6 and c.endswith("را"):
        forms.append(c[:-2])
    if len(c) >= 5 and c.endswith("و"):
        forms.append(c[:-1])
    return forms

# ---------------------------------------------------------------- memory/state
_PENDING_OVERRIDE: dict | None = None
_OVERRIDE_LOCK = threading.RLock()
_ACTIVE_CANCEL = threading.Event()
_ACTIVE_TASK_KIND: str | None = None
_PENDING_AGENT: dict | None = None
_AGENT_LOCK = threading.RLock()

_BARE_REPLY_TOKENS = {
    "yes", "y", "approve", "approved", "confirm", "confirmed", "go", "do it",
    "proceed", "ok", "okay", "sure", "yes please", "بله", "آره", "اره",
    "تایید", "تأیید", "انجام بده", "باشه", "قبول", "بزن", "اجازه",
    "no", "n", "cancel", "cancelled", "canceled", "stop", "abort", "deny",
    "no thanks", "نه", "خیر", "لغو", "لغو کن", "نکن", "بیخیال", "کنسل", "متوقف",
}
_CANCEL_TOKENS = {"no", "n", "cancel", "cancelled", "canceled", "stop", "abort", "deny",
                  "no thanks", "نه", "خیر", "لغو", "لغو کن", "نکن", "بیخیال", "کنسل", "متوقف"}


def cancel_current() -> bool:
    """Ask the active long-running task (computer-use agent / Game Assist) to stop."""
    _ACTIVE_CANCEL.set()
    return True


def clear_cancel() -> None:
    _ACTIVE_CANCEL.clear()


def force_kill_all() -> int:
    """Immediately SIGKILL child processes (agent/OpenCode/vision/TTS) of this panel process."""
    _ACTIVE_CANCEL.set()
    clear_pending_agent()
    killed = 0
    try:
        from voice_computer_use.voice import vision
        killed += int(vision.kill_all_active() or 0)
    except Exception:
        pass
    try:
        import psutil
        me = psutil.Process(os.getpid())
        for child in me.children(recursive=True):
            try:
                child.kill()
                killed += 1
            except Exception:
                pass
    except Exception:
        pass
    return killed


def interrupt_current() -> bool:
    """Interrupt only a long-running agent/game task (new user input takes priority)."""
    if _ACTIVE_TASK_KIND in ("agent", "game", "brain"):
        _ACTIVE_CANCEL.set()
        return True
    return False


def has_pending_agent() -> bool:
    with _AGENT_LOCK:
        if not _PENDING_AGENT:
            return False
        if time.time() > _PENDING_AGENT.get("expires", 0):
            return False
        return True


def clear_pending_agent() -> None:
    global _PENDING_AGENT
    with _AGENT_LOCK:
        _PENDING_AGENT = None


def get_pending_agent() -> dict | None:
    with _AGENT_LOCK:
        return copy.deepcopy(_PENDING_AGENT) if _PENDING_AGENT else None


def _set_pending_agent(task: str, extra_context: str, actions: list,
                       model_override: dict | None) -> None:
    global _PENDING_AGENT
    try:
        ttl = float(settings_mod.get_path("agent.ask_timeout_s", 120) or 120)
    except Exception:
        ttl = 120.0
    with _AGENT_LOCK:
        _PENDING_AGENT = {
            "task": task, "extra_context": extra_context,
            "actions": list(actions or []), "model_override": model_override,
            "expires": time.time() + max(10.0, ttl),
        }


def _clean_token(text: str) -> str:
    t = (text or "").strip().lower()
    t = re.sub(r"[.!؟?،؛;\"'«»]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def is_cancel_text(text: str) -> bool:
    t = _clean_token(text)
    if not t:
        return False
    if t in _CANCEL_TOKENS:
        return True
    words = t.split()
    return len(words) <= 3 and any(w in _CANCEL_TOKENS for w in words)


_BARGE_STOP_TOKENS = {
    "stop", "cancel", "abort", "halt", "wait", "enough", "quit", "freeze",
    "توقف", "وایسا", "وایستا", "ایست", "بس", "بسه", "کافیه", "کافی", "لغو",
    "کنسل", "متوقف", "صبر", "صبر کن", "نگه دار", "ولش کن", "بیخیال",
}


def is_barge_stop_text(text: str) -> bool:
    """True for short spoken stop/cancel utterances used for barge-in."""
    t = _clean_token(text)
    if not t:
        return False
    if t in _BARGE_STOP_TOKENS:
        return True
    if any(p in t for p in ("وایسا", "توقف", "کافیه", "بسه", "ولش کن", "کنسل کن")):
        return len(t) <= 30
    words = t.split()
    return len(words) <= 3 and any(w in _BARGE_STOP_TOKENS for w in words)


def is_force_kill_text(text: str) -> bool:
    """True when a spoken utterance explicitly asks to force-kill the assistant."""
    low = (text or "").lower()
    cleaned = re.sub(r"[\u200c\s\-_]+", " ", low)
    return any(k in low or k in cleaned for k in (
        "فورس کیل", "فورس‌کیل", "force kill", "forcekill", "سیگکیل", "sigkill",
    ))


def _question_wants_annotations(text: str) -> bool:
    low = (text or "").lower()
    return any(k in low or k in (text or "") for k in (
        "کجا", "کدوم", "کدام", "نشون", "نشان", "علامت", "روی چی", "دکمه",
        "بزنم", "کلیک", "چطوری", "چطور", "چگونه", "where", "which", "show me",
        "point", "click", "how do i", "how to", "tap",
    ))


def _annotations_enabled() -> bool:
    try:
        return bool(settings_mod.get_path("agent.annotations_enabled", True))
    except Exception:
        return True


def _scale_marks_for_screen(raw_marks, src_w: int, src_h: int) -> list[dict]:
    try:
        from voice_computer_use.execution.voice_input import _logical_screen_size
        lw, lh = _logical_screen_size()
    except Exception:
        lw, lh = int(src_w or 0), int(src_h or 0)
    try:
        from voice_computer_use.ui.annotation_overlay import scale_marks_to_logical
        return scale_marks_to_logical(raw_marks, src_w, src_h, lw, lh)
    except Exception:
        return []


def _send_annotations(marks: list[dict], duration_s: float = 8.0) -> bool:
    if not marks:
        resp = _panel_control({"cmd": "clear_annotations"})
        return bool(resp and resp.get("ok"))
    resp = _panel_control({"cmd": "annotate", "marks": marks, "duration_s": duration_s})
    return bool(resp and resp.get("ok"))


# ---------------------------------------------------------------- helpers
def _clipboard_paste(text: str) -> None:
    saved = ""
    try:
        saved = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        pass
    subprocess.run(["wl-copy", text], capture_output=True, timeout=5)
    time.sleep(0.15)


def _clipboard_restore(saved: str) -> None:
    if saved:
        try:
            subprocess.run(["wl-copy", saved], capture_output=True, timeout=5)
        except Exception:
            pass


async def telegram_search(chat_name: str, word: str) -> dict:
    from voice_computer_use.observation import atspi_worker

    bridges.launch_app("org.telegram.desktop.desktop")
    await asyncio.sleep(1.0)
    sel = atspi_worker.press_chat_in_telegram(chat_name, timeout=8.0)
    if not sel.get("ok"):
        return {"ok": False, "error_code": sel.get("error_code", "CHAT_NOT_FOUND"),
                "detail": sel, "chat": chat_name}
    await asyncio.sleep(1.2)
    hits, snap_ids = [], []
    for _ in range(3):
        snap = atspi_worker.snapshot("telegram", max_nodes=400, timeout=10.0)
        snap_ids.append(snap.get("snapshot_id"))
        for k in snap.get("kept", []):
            nm = k.get("name", "")
            if word and word in nm and nm not in hits:
                hits.append(nm[:200])
        if hits:
            break
        await asyncio.sleep(0.4)
    return {"ok": True, "chat": chat_name, "word": word, "selected": sel,
            "hits": hits[:5], "snapshot_id": snap_ids[-1] if snap_ids else None}


def _extract_search_query(text: str) -> str:
    m = re.search(r"(?:^|و\s+|،\s*)(.*?)(?:سرچ|جستجو|جست و جو|بگرد)", text)
    seg = m.group(1) if m else ""
    mm = re.search(r"(?:در\s*مورد|درباره(?:ی)?|برای)\s+(?:من\s+)?(.+)$", seg)
    if mm:
        seg = mm.group(1)
    else:
        seg = re.split(r"(?:رو\s*باز\s*کن|باز\s*کن)\s*(?:و\s*)?", seg)[-1]
        seg = re.sub(r"^(?:توی|در|به)\s+", "", seg.strip())
        seg = re.sub(r"^(?:بریو|brave|مرورگر|گوگل|google)\s*", "", seg.strip(), flags=re.I)
    seg = re.sub(r"\s+(?:رو|را)$", "", seg.strip())
    return seg.strip(" ،.:؛")


def _extract(patterns, text, default=""):
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            return m.group(1).strip(" «»\"'")
    return default


def _find_app_mentions(text: str) -> list[dict]:
    low = text.lower()
    spans: list[tuple[int, int, str, str]] = []
    # 1) Exact substring matches (canonical names, both scripts).
    for key, did in sorted(APP_DESKTOP.items(), key=lambda kv: -len(kv[0])):
        kl = key.lower()
        start = 0
        while True:
            i = low.find(kl, start)
            if i < 0:
                break
            j = i + len(kl)
            if not any(not (j <= s or i >= e) for s, e, _k, _d in spans):
                spans.append((i, j, key, did))
            start = i + 1
    # 2) STT variants / typos / attached Persian clitics matched per token n-gram.
    toks = wake_phrase.token_matches(text)
    for i in range(len(toks)):
        hit = None
        for n in (3, 2, 1):
            if i + n > len(toks):
                continue
            seg = " ".join(t.group(0) for t in toks[i:i + n])
            for form in _app_candidate_forms(seg):
                found = _APP_ALIAS_INDEX.get(form)
                if found:
                    hit = (found, n)
                    break
            if hit:
                break
        if not hit:
            continue
        (ckey, did), n = hit
        a = toks[i].start()
        b = toks[i + n - 1].end()
        if any(not (b <= s or a >= e) for s, e, _k, _d in spans):
            continue
        spans.append((a, b, ckey, did))
    spans.sort(key=lambda x: x[0])
    return [{"pos": i, "end": j, "key": k, "desktop_id": d} for i, j, k, d in spans]


def _nearest_side(text: str, mention: dict) -> str | None:
    low = text.lower()
    center = (mention["pos"] + mention["end"]) / 2.0
    best, best_dist = None, 10 ** 9
    for kw, side in (("سمت چپ", "left"), ("چپ", "left"), ("left", "left"),
                     ("سمت راست", "right"), ("راست", "right"), ("right", "right")):
        start = 0
        while True:
            i = low.find(kw, start)
            if i < 0:
                break
            dist = abs((i + len(kw) / 2.0) - center)
            if dist < best_dist:
                best_dist, best = dist, side
            start = i + 1
    return best


def _looks_conversational(text: str) -> bool:
    low = (text or "").lower().strip()
    if not low:
        return False
    if any(q in low for q in ("?", "؟")):
        return True
    if any(g in low for g in (
        "سلام", "درود", "صبح بخیر", "شب بخیر", "خوبی", "چطوری", "حال تو",
        "ممنون", "مرسی", "خداحافظ", "hello", "hi ", "hey ", "how are you",
        "who are you", "what can you do", "thanks", "thank you", "bye")):
        return True
    if any(w in low for w in (
        "چیه", "چیست", "چرا", "چطور", "چگونه", "کجا", "کیه", "کدوم",
        "چند", "آیا", "می‌تونی", "میتونی", "می‌شه", "میشه", "نظرت",
        "فرق", "معنی", "what is", "why ", "how ", "who ", "where ", "when ")):
        return True
    return False


def _looks_imperative(text: str) -> bool:
    low = (text or "").lower()
    markers = (
        " کن", "کن ", "بزن", "بساز", "باز کن", "ببند", "برو ", "شروع", "حذف",
        "پاک ", "پاک‌", "بذار", "بگذار", "بفرست", "بنویس", "بخوان", "ببین", "بگیر",
        "بده", "بکش", "ببر", "بیار", "بازش", "ببندش", "بنداز", "بگرد", "پخش",
        "rm ", "kill", "run ", "open ", "close ", "click", "type ", "scroll",
        "set ", "delete", "remove", "execute", "launch", "send", "message",
        "put ", "add ", "play ", "post ", "reply", "forward", "download", "upload",
        "turn ", "enable", "disable", "toggle", "make ", "create ", "write ",
    )
    if low.strip().startswith(("بساز", "باز", "ببند", "برو", "پاک", "حذف", "بذار",
                               "بفرست", "بنویس", "run", "open", "close", "send", "put")):
        return True
    return any(m in low for m in markers)


# ---------------------------------------------------------------- model policy parsing
_GENERIC_TASK_WORDS = {
    "انجام", "بده", "انجامش", "بده", "این", "اینو", "تسک", "رو", "را", "کار",
    "برام", "برای", "من", "لطفا", "کن", "بکن", "do", "this", "task", "it", "please",
    "روی", "با", "حالت", "افورت", "effort", "مدل", "model", "توی", "تو",
}


def _is_generic_task_only(clean: str) -> bool:
    words = [w for w in re.split(r"[\s،,.؛;]+", (clean or "").strip()) if w]
    if not words:
        return True
    return all(w in _GENERIC_TASK_WORDS for w in words)


def _parse_default_model_command(text: str) -> dict | None:
    low = text.lower()
    if not any(k in low for k in ("default", "دیفالت", "پیش‌فرض", "پیش فرض", "از این به بعد", "همیشه")):
        return None
    if not any(k in low for k in ("مدل", "model", "حالت", "افورت", "effort", "auto",
                                  "اتوماتیک", "خودکار", "دیپ", "deepseek", "مuse", "muse",
                                  "امبر", "ember", "میوز", "qwen", "لوکال")):
        return None
    if any(k in low for k in ("مغز", "brain", "backend", "qwen", "لوکال", "local")):
        return None  # brain selection branch handles local/opencode
    alias = model_policy.parse_model_alias(text)
    has_auto_word = any(k in low for k in ("auto", "automatic", "اتوماتیک", "خودکار"))
    effort = model_policy.parse_effort(text)
    new_model = alias
    new_effort = effort
    if "افورت" in low or "effort" in low or "حالت" in low:
        if not alias and has_auto_word and ("مدل" in low or "model" in low):
            new_model = "auto"
    if alias is None and has_auto_word and new_effort is None:
        # e.g. "default mode auto" -> effort auto
        new_effort = "auto"
    if alias is None and new_effort is None:
        return None
    return {"kind": "default_model", "default_model": new_model, "default_effort": new_effort,
            "display_effort": new_effort or ""}


def _parse_task_model_override(text: str) -> dict | None:
    alias = model_policy.parse_model_alias(text)
    effort = model_policy.parse_effort(text)
    if not alias and not effort:
        return None
    low = text.lower()
    # Avoid treating conversational questions about a model as overrides
    if _looks_conversational(text):
        pure_question = any(k in low for k in (
            "چیه", "چیست", "چرا", "کجا", "کیه", "کدوم", "فرق", "معنی",
            "what is", "who is", "difference", "compare"))
        has_override_connector = any(k in low for k in (
            "با ", "با‌", "with ", "using ", "روی ", " on "))
        has_task_word = any(k in low for k in (
            "انجام", "بساز", "باز", "ببند", "کلیک", "تایپ", "توضیح", "بنویس",
            "بگو", "search", "open", "do ", "run", "explain"))
        if pure_question and not has_override_connector:
            return None
        if not has_override_connector and not has_task_word:
            return None
    if effort and not alias:
        if not any(k in low for k in ("effort", "افورت", "حالت", "با ", "روی ", "on ", "at ")):
            return None
    clean = model_policy.strip_override_phrases(text)
    return {"model": alias, "effort": effort, "clean": clean or ""}


def _parse_settings_command(text: str) -> dict | None:
    low = text.lower().strip()
    # doctor / health
    if any(k in low for k in ("doctor", "دکتر", "گزارش سلامت", "چک لیست سلامت", "چک‌لیست سلامت", "health check")):
        return {"action": "doctor"}
    # clear memory
    if (("حافظه" in text or "مکالمه" in text) and any(k in low for k in ("پاک", "خالی", "فراموش"))) or \
       any(k in low for k in ("clear memory", "forget conversation", "reset memory")):
        return {"action": "clear_memory"}
    # queue cancel
    if low in ("cancel", "cancel all", "clear queue", "stop") or \
       any(k in text for k in ("صف رو پاک", "صف را پاک", "لغو کن")):
        return {"action": "cancel_queue"}
    # wake word model selection
    if any(k in low for k in ("wake", "ویک", "ویک‌ورد", "کلمه بیدار")):
        for model, aliases in WAKE_MODEL_PHRASES.items():
            if any(a in low or a in text for a in aliases):
                if not any(k in low for k in ("on", "off", "روشن", "خاموش", "فعال", "غیرفعال")):
                    return {"action": "set_wake_model", "model": model}
    # TTS voice / language selection
    if any(k in low or k in text for k in ("voice", "صدا", "صداپیشه", "گوینده", "زبان")):
        if any(k in low or k in text for k in ("فارسی", "persian", " farsi", "fa ")) or low.strip() in ("fa", "voice fa"):
            return {"action": "set_tts_voice", "voice": "fa"}
        if any(k in low or k in text for k in ("انگلیسی", "english")) or low.strip() in ("en", "voice en"):
            return {"action": "set_tts_voice", "voice": "en"}
        if any(k in low or k in text for k in ("خودکار", "auto", "automatic")):
            return {"action": "set_tts_voice", "voice": "auto"}
    # toggles
    on = any(k in low for k in (" turn on", "enable", " on", "روشن", "فعال کن", "فعالش"))
    off = any(k in low for k in ("turn off", "disable", " off", "خاموش", "غیرفعال", "غیر فعال"))
    if on == off:
        # natural "روشنش کن"/"خاموشش کن" handled above; else no toggle.
        # A plain settings-status query ("تنظیمات رو نشون بده") has no on/off
        # word, so it must fall through to the status check below instead of
        # returning None here.
        if not (on or off):
            if any(k in low for k in ("settings", "تنظیمات")) and any(
                    k in low for k in ("show", "status", "نشون", "بگو", "چیه")):
                return {"action": "status"}
            return None
    value = bool(on)
    targets = [
        ("wake_word.enabled", "Wake word", ("wake word", "wakeword", "wake-up", "ویک ورد", "ویک‌ورد", "کلمه بیدار")),
        ("auto_end.enabled", "Auto end-of-speech (VAD)", ("auto end", "auto-end", "auto_end", "end of speech", "vad", "تشخیص سکوت", "قطع خودکار", "پایان حرف")),
        ("continuous_listen", "Continuous listening", ("continuous", "continuous listen", "queue", "گوش دادن مداوم", "گوش دادن پیوسته", "پیوسته", "صف")),
        ("tts.enabled", "TTS voice", ("tts", "text to speech", "text-to-speech", "voice output", "صدا", "گفتار", "حرف بزن")),
        ("mouse_keyboard_voice.enabled", "Voice mouse/keyboard", ("mouse keyboard", "voice input", "موس و کیبورد", "کنترل صوت")),
        ("agent.enabled", "Computer-use agent", ("computer agent", "computer-use", "computer use", "skydive", "عامل کامپیوتر", "ایجنٹ", "ایجنت")),
        ("game.screen_help_enabled", "Screen help", ("screen help", "game help", "vision help", "راهنمای بازی", "راهنمای صفحه", "اسکرین هلپ")),
        ("game.assist_control_enabled", "Game mouse/keyboard", ("game control", "game mouse", "کنترل بازی", "کنترل موس در بازی")),
    ]
    for path, label, kws in targets:
        if any(k in low or k in text for k in kws):
            return {"action": "toggle", "path": path, "label": label, "value": value}
    if any(k in low for k in ("settings", "تنظیمات")) and any(k in low for k in ("show", "status", "نشون", "بگو", "چیه")):
        return {"action": "status"}
    return None


def _parse_input_plan(text: str) -> dict | None:
    """Voice mouse/keyboard command parser (Persian + English)."""
    low = text.lower().strip()
    if ("opencode" in low or "اوپن کد" in text) and any(
            k in low for k in ("تایپ", "بنویس", "بفرست", "ارسال", "prompt", "پرامپت", "بگو")):
        return None
    # ---- scroll ----
    if any(k in low for k in ("scroll", "اسکرول")):
        direction = None
        for kws, d in ((("up", "بالا"), "up"), (("down", "پایین", "پائین"), "down"),
                       (("left", "چپ"), "left"), (("right", "راست"), "right")):
            if any(k in low for k in kws):
                direction = d
                break
        if direction:
            m = re.search(r"(\d+)", low)
            amount = max(1, min(10, int(m.group(1)))) if m else 1
            return {"intent": "mouse_scroll", "direction": direction, "amount": amount}
        return {"intent": "mouse_scroll", "direction": "down", "amount": 1}
    # ---- mouse move ----
    if ("موس" in text or "mouse" in low or "pointer" in low or "نشانگر" in text) and any(
            k in low or k in text for k in ("ببر", "بکش", "move", "برو به", "بذار")):
        m = re.search(r"(?:نقطه|point|coords?|مختصات)\s*(-?\d+(?:\.\d+)?)\s*[ ,،]\s*(-?\d+(?:\.\d+)?)", low)
        if m:
            return {"intent": "mouse_move", "where": "center", "x": float(m.group(1)), "y": float(m.group(2))}
        for kws, wh in ((("top left", "top-left", "بالا چپ", "چپ بالا"), "top left"),
                        (("top right", "top-right", "بالا راست", "راست بالا"), "top right"),
                        (("bottom left", "bottom-left", "پایین چپ", "چپ پایین"), "bottom left"),
                        (("bottom right", "bottom-right", "پایین راست", "راست پایین"), "bottom right"),
                        (("center", "middle", "وسط", "مرکز"), "center"),
                        (("left", "چپ"), "left"), (("right", "راست"), "right"),
                        (("up", "بالا"), "top"), (("down", "پایین"), "bottom")):
            if any(k in low or k in text for k in kws):
                return {"intent": "mouse_move", "where": wh, "x": None, "y": None}
        return {"intent": "mouse_move", "where": "center", "x": None, "y": None}
    # ---- click ----
    if any(k in low for k in ("click", "کلیک")):
        clicks = 2 if any(k in low or k in text for k in ("double", "دابل", "دو بار", "دوبار")) else 1
        button = "left"
        if any(k in low or k in text for k in ("right", "راست")):
            button = "right"
        elif any(k in low or k in text for k in ("middle", "وسط")):
            button = "middle"
        x = y = None
        m = re.search(r"(?:روی|at|نقطه|point)?\s*(-?\d+(?:\.\d+)?)\s*[ ,،]\s*(-?\d+(?:\.\d+)?)", low)
        if m and ("نقطه" in text or "point" in low or "at " in low or "روی" in text):
            x, y = float(m.group(1)), float(m.group(2))
        elif any(k in low for k in ("center", "وسط", "مرکز")):
            x, y = 768.0, 432.0
        return {"intent": "mouse_click", "button": button, "clicks": clicks, "x": x, "y": y}
    # ---- type text ----
    m = re.search(r"(?:تایپ کن|تایپ کن:|بنویس|type)\s*[:\s]*(.+)", text, re.I)
    if m:
        content = m.group(1).strip()
        if content:
            return {"intent": "key_type", "text": content}
    # ---- key combos ----
    combo_m = re.search(r"\b((?:ctrl|control|shift|alt|super|meta)\s*\+\s*[a-zA-Z0-9]+)\b", low)
    if combo_m:
        combo = re.sub(r"\s*", "", combo_m.group(1)).lower()
        combo = combo.replace("control+", "ctrl+")
        return {"intent": "key_combo", "keys": combo}
    # ---- single key press ----
    key_aliases = {
        "enter": ("enter", "اینتر", "انتـر"), "return": ("enter",),
        "escape": ("escape", "esc", "اسکیپ"), "tab": ("tab", "تب"),
        "backspace": ("backspace", "بک اسپیس", "بک‌اسپیس", "بک اسپیس بزن"),
        "delete": ("delete", "del", "دیلیت"), "space": ("space", "اسپیس"),
        "up": ("up", "بالا"), "down": ("down", "پایین"), "left": ("left", "چپ"),
        "right": ("right", "راست"), "home": ("home",), "end": ("end",),
        "pageup": ("pageup", "page up"), "pagedown": ("pagedown", "page down"),
        "f1": ("f1",), "f2": ("f2",), "f3": ("f3",), "f4": ("f4",),
        "f5": ("f5",), "f6": ("f6",), "f7": ("f7",), "f8": ("f8",),
        "f9": ("f9",), "f10": ("f10",), "f11": ("f11",), "f12": ("f12",),
    }
    for key, aliases in key_aliases.items():
        for a in aliases:
            if re.search(rf"(?:^|\s){re.escape(a)}\s*(?:رو\s*)?(?:بزن|press|کن)", low) or \
               re.search(rf"(?:press|بزن)\s+{re.escape(a)}(?:\s|$)", low):
                return {"intent": "key_press", "key": key}
    return None


# ---------------------------------------------------------------- window parsing
def _parse_window_plan(text: str) -> dict | None:
    low = text.lower()
    mentions = _find_app_mentions(text)
    has_left = any(k in low for k in ("چپ", "left"))
    has_right = any(k in low for k in ("راست", "right"))
    split_kw = any(k in low for k in ("دو نیم", "دوتکه", "دو تیکه", "دوتیکه", "نصف کن",
                                      "تقسیم کن", "اسپلیت", "split", "side by side",
                                      "کنار هم", "کنارهم"))

    window_ctx = bool(mentions) or any(k in low for k in (
        "پنجره", "صفحه", "ویندوز", "window", "screen", "دسکتاپ", "desktop", "برنامه"))
    side_verb = split_kw or any(k in low for k in (
        "بذار", "بگذار", "ببر", "بنداز", "بفرست", "کنار", "اسنپ", "snap",
        "tile", "move", "put", "place", "side by side"))
    side_ctx = window_ctx and side_verb
    if (split_kw or has_left or has_right) and side_ctx:
        if mentions:
            if len(mentions) >= 2:
                if split_kw and not has_left and not has_right:
                    return {"kind": "split",
                            "left": {"desktop_id": mentions[0]["desktop_id"], "key": mentions[0]["key"]},
                            "right": {"desktop_id": mentions[1]["desktop_id"], "key": mentions[1]["key"]}}
                assigned = {}
                for m in mentions[:2]:
                    side = _nearest_side(text, m)
                    if side and side not in assigned:
                        assigned[side] = {"desktop_id": m["desktop_id"], "key": m["key"]}
                left_spec = assigned.get("left")
                right_spec = assigned.get("right")
                used_dids = {sp["desktop_id"] for sp in assigned.values() if sp}
                leftovers = [m for m in mentions[:2] if m["desktop_id"] not in used_dids]
                if left_spec is None and leftovers:
                    m = leftovers.pop(0)
                    left_spec = {"desktop_id": m["desktop_id"], "key": m["key"]}
                if right_spec is None and leftovers:
                    m = leftovers.pop(0)
                    right_spec = {"desktop_id": m["desktop_id"], "key": m["key"]}
                if left_spec and right_spec:
                    return {"kind": "split", "left": left_spec, "right": right_spec}
                spec = left_spec or right_spec
                if spec:
                    side = "left" if left_spec else "right"
                    if split_kw:
                        other = "right" if side == "left" else "left"
                        return {"kind": "split", side: spec, other: None}
                    return {"kind": "snap", "side": side, **spec}
            m = mentions[0]
            side = _nearest_side(text, m)
            if side is None:
                side = "left" if has_left else ("right" if has_right else "left")
            spec = {"desktop_id": m["desktop_id"], "key": m["key"]}
            if split_kw:
                other = "right" if side == "left" else "left"
                return {"kind": "split", side: spec, other: None}
            return {"kind": "snap", "side": side, **spec}
        if split_kw or (has_left and has_right):
            return {"kind": "split", "left": None, "right": None}
        if has_left or has_right:
            return {"kind": "snap", "side": "left" if has_left else "right",
                    "desktop_id": None, "key": None}

    if any(k in low for k in ("مغز", "پلنر", "planner", "brain")):
        return None
    fullscreen_kw = any(k in low for k in (
        "تمام صفحه", "تمام‌صفحه", "تمامصفحه", "فول اسکرین", "فول‌اسکرین",
        "fullscreen", "full screen"))
    restore_kw = any(k in low for k in (
        "ریستور", "restore", "حالت عادی", "عادی کن", "برگردون", "نرمال", "normal"))
    minimize_kw = any(k in low for k in (
        "کوچیک", "کوچک", "مینیمایز", "minimize", "minimise", "min "))
    maximize_kw = any(k in low for k in (
        "بزرگ", "ماکسیمایز", "maximize", "maximise", "مکس کن", "max کن"))
    action = None
    if fullscreen_kw:
        action = "fullscreen"
    elif restore_kw:
        action = "restore"
    elif minimize_kw:
        action = "minimize"
    elif maximize_kw:
        action = "maximize"
    if action:
        ctrl_ctx = bool(mentions) or any(k in low for k in (
            "پنجره", "صفحه", "بزرگش", "کوچیکش", "کوچکش", "مکس", "مینیمایز",
            "تمام صفحه", "تمام‌صفحه", "فول اسکرین", "fullscreen", "maximize",
            "minimize", "restore", "ریستور", "حالت عادی", "برگردون"))
        if ctrl_ctx:
            m = mentions[0] if mentions else None
            return {"kind": "control", "action": action,
                    "desktop_id": m["desktop_id"] if m else None,
                    "key": m["key"] if m else None}
    return None


# ---------------------------------------------------------------- planner plan -> phrase
def _plan_to_command(plan: dict) -> str | None:
    intent = plan.get("intent")
    if intent in ("app_launch", "app_close"):
        app = plan.get("app")
        if app not in APP_FA:
            return None
        verb = "ببند" if intent == "app_close" else "باز کن"
        return f"{APP_FA[app]} رو {verb}"
    if intent == "window_control":
        action = plan.get("action")
        verb = {"maximize": "بزرگ کن", "minimize": "کوچیک کن", "restore": "ریستور کن",
                "fullscreen": "تمام صفحه کن", "unmaximize": "از حالت بزرگ دربیار",
                "unfullscreen": "از تمام صفحه دربیار"}.get(action)
        if not verb:
            return None
        app = plan.get("app")
        if app in APP_FA:
            return f"{APP_FA[app]} رو {verb}"
        return f"پنجره رو {verb}"
    if intent == "window_snap":
        side = plan.get("side")
        if side not in ("left", "right"):
            return None
        side_fa = "سمت چپ" if side == "left" else "سمت راست"
        app = plan.get("app")
        if app in APP_FA:
            return f"{APP_FA[app]} رو بذار {side_fa}"
        return f"پنجره رو بذار {side_fa}"
    if intent == "window_split":
        la, ra = plan.get("left_app"), plan.get("right_app")
        if la in APP_FA and ra in APP_FA:
            return f"{APP_FA[la]} رو بذار سمت چپ و {APP_FA[ra]} رو بذار سمت راست"
        if la in APP_FA:
            return f"{APP_FA[la]} رو بذار سمت چپ"
        if ra in APP_FA:
            return f"{APP_FA[ra]} رو بذار سمت راست"
        return "صفحه رو دو نیم کن"
    if intent == "web_search" and plan.get("query"):
        return f"توی بریو در مورد {plan['query']} سرچ کن"
    if intent == "telegram_search" and plan.get("chat") and plan.get("word"):
        return f"برو توی تلگرام توی پی وی {plan['chat']} دنبال کلمه {plan['word']} بگرد"
    if intent == "obsidian_create_note":
        title = plan.get("title") or "یادداشت جدید"
        folder = (plan.get("folder") or "").strip()
        suffix = f" توی فولدر {folder}" if folder else ""
        return f"توی ابسیدین یه نوت بساز با تایتل {title}{suffix}"
    if intent == "fs_write_file" and plan.get("name"):
        return f"یه فایل به اسم {plan['name']} بساز"
    if intent == "opencode_send_prompt" and plan.get("prompt"):
        prefix = "توی اوپن کد"
        if plan.get("model") and "claude" in str(plan.get("model")).lower():
            prefix += " مدل کلود"
        eff = plan.get("effort")
        if eff in ("high", "medium", "low", "max"):
            prefix += f" با افورت {eff}"
        return f"{prefix} این متن رو تایپ کن: {plan['prompt']}"
    if intent == "mouse_click":
        btn = plan.get("button", "left")
        clicks = int(plan.get("clicks", 1))
        base = ("دابل کلیک کن" if clicks == 2 else
                "راست کلیک کن" if btn == "right" else
                "کلیک کن")
        x, y = plan.get("x"), plan.get("y")
        if x is not None and y is not None:
            return f"روی نقطه {x} {y} {base}"
        return base
    if intent == "mouse_scroll":
        d = plan.get("direction", "down")
        fa = {"up": "بالا", "down": "پایین", "left": "چپ", "right": "راست"}.get(d, "پایین")
        return f"اسکرول کن {fa}"
    if intent == "mouse_move":
        x, y = plan.get("x"), plan.get("y")
        if x is not None and y is not None:
            return f"موس رو ببر نقطه {x} {y}"
        wh = plan.get("where", "center")
        fa = {"center": "وسط", "top left": "بالا چپ", "top right": "بالا راست",
              "bottom left": "پایین چپ", "bottom right": "پایین راست",
              "left": "چپ", "right": "راست", "top": "بالا", "bottom": "پایین"}.get(wh, "وسط")
        return f"موس رو ببر {fa}"
    if intent == "key_type" and plan.get("text"):
        return f"تایپ کن {plan['text']}"
    if intent == "key_press" and plan.get("key"):
        return f"{plan['key']} بزن"
    if intent == "key_combo" and plan.get("keys"):
        return f"{plan['keys']} بزن"
    if intent == "doctor":
        return "doctor"
    return None


# ---------------------------------------------------------------- screen help / game assist
def _panel_control(payload: dict, timeout: float = 1.2) -> dict | None:
    try:
        sock_path = os.path.join(os.path.expanduser("~"), ".local", "state",
                                 "voice-computer-use", "panel.sock")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(sock_path)
            sock.sendall((json.dumps(payload) + "\n").encode())
            data = sock.recv(1024).decode(errors="ignore").strip()
            return json.loads(data) if data.startswith("{") else {"ok": True, "raw": data}
    except Exception:
        return None


def _parse_panel_control_command(text: str) -> dict | None:
    """Self-control commands: close/kill the assistant panel process (no model/agent needed)."""
    low = text.lower()

    def has(keys) -> bool:
        for k in keys:
            if any("a" <= ch <= "z" for ch in k):
                if re.search(rf"(?<![a-z]){re.escape(k)}(?![a-z])", low):
                    return True
            elif k in low or k in text:
                return True
        return False

    close_words = ("ببند", "بسته", "خاموش", "بکش", "close", "quit", "exit", "kill",
                   "force", "فورس", "سیگکیل", "sigkill")
    if not has(close_words):
        return None
    self_words = (
        "پنل", "panel", "خودت", "yourself", "دستیار", "assistant", "voice-panel", "voice panel",
        "پروسس", "پروسه", "process", "برنامه‌ت", "برنامه خودت", "برنامه‌ی خودت", "اپ خودت",
        "فورس کیل", "force kill",
    )
    if not has(self_words):
        return None
    force_words = (
        "پروسس", "پروسه", "process", "فورس", "force", "kill", "بکش", "سیگکیل", "sigkill",
        "کلا", "کلاً", "کل ", "همه", "زور",
    )
    panel_word = has(("پنل", "panel"))
    if has(force_words) or not panel_word:
        return {"cmd": "force_kill", "action": "force_kill"}
    return {"cmd": "close_panel", "action": "close_panel"}


def _parse_panel_move_command(text: str) -> dict | None:
    low = text.lower()
    if "پنل" not in text and "panel" not in low:
        return None
    if not any(k in low or k in text for k in (
            "ببر", "بذار", "بنداز", "move", "برو", "کن", "بشه")):
        return None
    where = None
    for kws, dest in (
        (("بالا چپ", "چپ بالا", "top left", "top-left", "upper left"), "top-left"),
        (("بالا راست", "راست بالا", "top right", "top-right", "upper right"), "top-right"),
        (("پایین چپ", "چپ پایین", "bottom left", "bottom-left"), "bottom-left"),
        (("پایین راست", "راست پایین", "bottom right", "bottom-right"), "bottom-right"),
        (("وسط", "مرکز", "center", "centre", "middle"), "center"),
        (("چپ", "left"), "left"),
        (("راست", "right"), "right"),
        (("بالا", "top"), "top"),
        (("پایین", "bottom"), "bottom"),
    ):
        if any(k in low or k in text for k in kws):
            where = dest
            break
    if not where:
        return None
    return {"where": where}


def _active_window_is_game() -> bool:
    try:
        act = bridges.active_window()
    except Exception:
        return False
    if not act:
        return False
    blob = f"{act.get('app_id', '')} {act.get('title', '')}".lower()
    return any(k in blob for k in ("bottles", "wine", "divinity", "steam", "proton", "lutris", "game"))


def _parse_screen_request(text: str) -> dict | None:
    low = text.lower()
    explicit = any(k in low or k in text for k in (
        "اسکرین شات", "اسکرین‌شات", "اسکرینشات", "screenshot", "screen shot",
        "عکس صفحه", "از صفحه عکس", "از صفحه اسکرین", "تولتیپ", "tooltip",
        "راهنمای بازی", "game guide", "راهنما برای بازی"))
    tooltip_ctx = any(k in text or k in low for k in (
        "تولتیپ", "tooltip", "این آیتم", "این مهارت", "این اسکیل", "این سلاح",
        "این زره", "این منو", "این صفحه", "این بازی", "این چیه", "این چیه؟"))
    help_words = any(k in low or k in text for k in (
        "راهنمایی", "راهنما", "کمکم کن", "کمک کن", "چطور", "چجوری", "چگونه",
        "how do i", "how to", "help me", "guide me", "توضیح بده", "explain"))
    game_ctx = any(k in low for k in (
        "بازی", "game", "منو", "menu", "اینونتوری", "inventory", "کرفت", "craft",
        "اسکیل", "skill", "کوئست", "quest", "دیوینیتی", "divinity", "bottles"))
    control_kw = any(k in low or k in text for k in (
        "خودت", "تو برو", "برام", "برای من", "بزن روی", "کلیک کن روی", "کلیک کن برام",
        "باز کن برام", "برو توی", "برو به", "برو داخل", "ببرم", "ببر روی",
        "navigate", "take me", "click on", "open the", "go to", "press "))
    if not (explicit or tooltip_ctx or (help_words and game_ctx) or (control_kw and (game_ctx or explicit or tooltip_ctx))):
        if not (any(k in text for k in ("این چیه", "این چیه؟", "کاربردش", "چیه")) and _active_window_is_game()):
            return None
    control = bool(control_kw)
    if control:
        compound = (len(text) > 90
                    or re.search(r"(?:^|\s)بعد(?:\s|$)", text) is not None
                    or any(k in low or k in text for k in (
                        "و بعد", "و سپس", "بعدش", "سپس", "and then", "then go",
                        "then open", "then click", "after that")))
        if compound:
            # Multi-step tasks that merely mention a screenshot belong to the
            # general computer-use agent, not the short game-control loop.
            return None
    return {"control": control, "question": text}


def _cancelled_result(intent: str, actions: list | None = None,
                      model: str | None = None, path: str | None = None) -> dict:
    return {"ok": False, "intent": intent, "cancelled": True,
            "error_code": "GAME_ASSIST_CANCELLED", "reply": "Stopped.",
            "actions": list(actions or []), "steps": len(actions or []),
            "model": model, "screenshot": path}


def _run_screen_help(question: str, control: bool, progress) -> dict:
    from voice_computer_use.execution import screen_capture as sc
    from voice_computer_use.execution import voice_input as vi
    from voice_computer_use.voice import vision

    cfg = settings_mod.load_settings(force=True)
    gcfg = cfg.get("game", {})
    if not bool(gcfg.get("screen_help_enabled", True)):
        return {"ok": False, "intent": "game_control" if control else "screen_help",
                "error_code": "SCREEN_HELP_DISABLED",
                "reply": "Screen help is disabled in Settings."}
    if control and not bool(gcfg.get("assist_control_enabled", True)):
        return {"ok": False, "intent": "game_control", "error_code": "GAME_CONTROL_DISABLED",
                "reply": "Game mouse/keyboard control is disabled in Settings."}

    cancel = _ACTIVE_CANCEL
    cancel.clear()

    # screenshot
    cap = sc.capture_screenshot()
    if not cap.get("ok"):
        return {"ok": False, "intent": "game_control" if control else "screen_help",
                "error_code": cap.get("error_code", "SCREENSHOT_FAILED"),
                "reply": f"Could not take a screenshot: {cap.get('detail') or cap.get('error_code')}"}
    img_path = cap["path"]
    img_w, img_h = cap.get("width") or 1920, cap.get("height") or 1080
    model_choice = gcfg.get("model") or None
    if str(model_choice).lower() == "auto":
        model_choice = None
    effort = gcfg.get("effort") or None
    if str(effort).lower() == "auto":
        effort = None
    history = mem.recent(turns=2)
    try:
        from voice_computer_use.voice import computer_agent as _ca
        _sess_id = _ca.get_or_create_session_id()
        _sess_title = _ca.SESSION_TITLE
    except Exception:
        _sess_id = None
        _sess_title = None
    if not control:
        want_marks = _annotations_enabled() and _question_wants_annotations(question)
        kw = {}
        if want_marks:
            kw["ask_annotations"] = True
        r = vision.analyze_screen(question, img_path, mode="guide", history=history,
                                  model=model_choice, effort=effort,
                                  image_size=(img_w, img_h), timeout=120.0,
                                  cancel_event=cancel, session_id=_sess_id,
                                  title=_sess_title, **kw)
        if not r.get("ok"):
            if r.get("error_code") == "VISION_CANCELLED":
                return _cancelled_result("screen_help", path=img_path)
            return {"ok": False, "intent": "screen_help", "error_code": r.get("error_code", "VISION_FAILED"),
                    "reply": f"Screen analysis failed: {r.get('error_code')} {r.get('detail', '')}".strip()}
        reply = r["text"]
        marks_out: list[dict] = []
        if want_marks:
            try:
                from voice_computer_use.ui.annotation_overlay import parse_annotations_json
                parsed = parse_annotations_json(reply)
            except Exception:
                parsed = None
            if parsed is not None:
                reply_text, raw_marks = parsed
                if reply_text.strip():
                    reply = reply_text.strip()
                marks_out = _scale_marks_for_screen(raw_marks, img_w, img_h)
            try:
                _send_annotations(marks_out)
            except Exception:
                pass
        return {"ok": True, "intent": "screen_help", "read_only": True, "reply": reply,
                "model": r.get("model"), "screenshot": img_path, "marks": marks_out}

    # control loop: bounded screenshot -> vision JSON action -> execute -> verify
    max_steps = max(1, min(10, int(gcfg.get("max_steps", 4) or 4)))
    delay = max(0.1, min(3.0, float(gcfg.get("action_delay_s", 0.6) or 0.6)))
    actions: list[dict] = []
    last_reply = ""
    last_model = None
    path = img_path
    progress("acting")
    for step in range(max_steps):
        if cancel.is_set():
            return _cancelled_result("game_control", actions, last_model, path)
        if step > 0:
            cap = sc.capture_screenshot(dest=path)
            if not cap.get("ok"):
                last_reply = last_reply or f"Screenshot failed: {cap.get('error_code')}"
                break
            path = cap["path"]
            img_w, img_h = cap.get("width") or img_w, cap.get("height") or img_h
        context = ""
        if actions:
            context = "Actions already executed: " + json.dumps(actions, ensure_ascii=False)
        r = vision.analyze_screen(question, path, mode="control", history=history,
                                  model=model_choice, effort=effort,
                                  image_size=(img_w, img_h), context=context, timeout=120.0,
                                  cancel_event=cancel, session_id=_sess_id,
                                  title=_sess_title)
        if not r.get("ok"):
            if r.get("error_code") == "VISION_CANCELLED" or cancel.is_set():
                return _cancelled_result("game_control", actions, last_model, path)
            last_reply = last_reply or f"Screen analysis failed: {r.get('error_code')}"
            break
        last_model = r.get("model")
        act = vision.parse_action(r.get("text", ""))
        if not act:
            last_reply = r.get("text", "").strip()
            break
        action = act.get("action")
        if action in ("done", "ask"):
            last_reply = str(act.get("reply") or r.get("text") or "").strip()
            break
        if action == "wait":
            try:
                sec = max(0.1, min(3.0, float(act.get("seconds", 0.8))))
            except Exception:
                sec = 0.8
            if cancel.wait(sec):
                return _cancelled_result("game_control", actions, last_model, path)
            actions.append({"action": "wait", "seconds": sec})
            continue
        if action in ("click", "move"):
            try:
                x = int(float(act.get("x")))
                y = int(float(act.get("y")))
            except Exception:
                last_reply = "Model returned invalid coordinates."
                break
            x = max(0, min(img_w - 1, x))
            y = max(0, min(img_h - 1, y))
            lx, ly = sc.screenshot_to_logical(x, y, img_w, img_h)
            why = str(act.get("why") or "")[:120]
            if cancel.is_set():
                return _cancelled_result("game_control", actions, last_model, path)
            if action == "move":
                res = vi.move(None, lx, ly)
                actions.append({"action": "move", "x": x, "y": y, "why": why})
            else:
                button = str(act.get("button") or "left").lower()
                if button not in ("left", "right", "middle"):
                    button = "left"
                try:
                    clicks = max(1, min(2, int(act.get("clicks", 1))))
                except Exception:
                    clicks = 1
                res = vi.click(button, clicks, lx, ly)
                actions.append({"action": "click", "x": x, "y": y, "button": button,
                                "clicks": clicks, "why": why})
            pol.audit("game_control", "allowed" if res.get("ok") else "error",
                      {"action": action, "x": x, "y": y, "why": why})
            if not res.get("ok"):
                last_reply = f"Input action failed: {res.get('error_code')}"
                break
            if cancel.wait(delay):
                return _cancelled_result("game_control", actions, last_model, path)
            continue
        if action == "key":
            key = str(act.get("key") or "").strip()
            if not key:
                last_reply = "Model returned empty key."
                break
            if len(key) > 24 or not re.fullmatch(r"[A-Za-z0-9_]+", key):
                last_reply = "Model returned an unsafe key; stopped."
                break
            try:
                from voice_computer_use.security import agent_guard as _guard
                if _guard.is_dangerous_key(key):
                    pol.audit("agent_guard/blocked", "blocked",
                              {"source": "game_control", "key": key})
                    last_reply = "That key is blocked by the safety guard."
                    break
            except Exception:
                pass
            if cancel.is_set():
                return _cancelled_result("game_control", actions, last_model, path)
            res = vi.press_keys(key)
            actions.append({"action": "key", "key": key,
                            "why": str(act.get("why") or "")[:120]})
            pol.audit("game_control", "allowed" if res.get("ok") else "error",
                      {"action": "key", "key": key})
            if not res.get("ok"):
                last_reply = f"Input action failed: {res.get('error_code')}"
                break
            if cancel.wait(delay):
                return _cancelled_result("game_control", actions, last_model, path)
            continue
        last_reply = str(act.get("reply") or "").strip()
        break
    if cancel.is_set():
        return _cancelled_result("game_control", actions, last_model, path)
    if not last_reply:
        # ask model for concise wrap-up based on last screenshot
        r = vision.analyze_screen(question + " (summarize current state and next step briefly)",
                                  path, mode="guide", history=history,
                                  model=model_choice, effort=effort,
                                  image_size=(img_w, img_h), timeout=120.0,
                                  cancel_event=cancel, session_id=_sess_id,
                                  title=_sess_title)
        if not r.get("ok") and r.get("error_code") == "VISION_CANCELLED":
            return _cancelled_result("game_control", actions, last_model, path)
        last_reply = r.get("text") if r.get("ok") else ""
    if not last_reply:
        last_reply = "Done." if actions else "Could not complete the action."
    return {"ok": True, "intent": "game_control", "reply": last_reply,
            "actions": actions, "steps": len(actions), "model": last_model,
            "screenshot": path}


# ---------------------------------------------------------------- input execution
def _execute_input_plan(plan: dict, progress) -> dict:
    intent = plan["intent"]
    try:
        from voice_computer_use.execution import voice_input as vi
    except Exception as e:
        return {"ok": False, "intent": intent, "error_code": "VOICE_INPUT_UNAVAILABLE",
                "reply": R("input_failed", code=str(e)[:120])}
    progress("acting")
    if intent == "mouse_click":
        r = vi.click(plan.get("button", "left"), int(plan.get("clicks", 1)),
                     plan.get("x"), plan.get("y"))
        if r.get("ok"):
            r["reply"] = R("mouse_clicked", button=plan.get("button", "left"))
        else:
            r["reply"] = R("input_failed", code=r.get("error_code"))
    elif intent == "mouse_scroll":
        d = plan.get("direction", "down")
        amt = int(plan.get("amount", 1))
        dx = {"left": -4.0, "right": 4.0}.get(d, 0.0) * amt
        dy = {"up": -4.0, "down": 4.0}.get(d, 0.0) * amt
        r = vi.scroll(dx, dy)
        r["reply"] = R("mouse_scrolled", direction=d) if r.get("ok") else R("input_failed", code=r.get("error_code"))
    elif intent == "mouse_move":
        if plan.get("x") is not None and plan.get("y") is not None:
            r = vi.move(None, plan.get("x"), plan.get("y"))
        else:
            r = vi.move(plan.get("where", "center"))
        r["reply"] = R("mouse_moved", where=r.get("where", plan.get("where", "center"))) if r.get("ok") else R("input_failed", code=r.get("error_code"))
    elif intent == "key_type":
        r = vi.type_text(plan.get("text", ""))
        r["reply"] = R("text_typed") if r.get("ok") else R("input_failed", code=r.get("error_code"))
    elif intent == "key_press":
        combo = str(plan.get("key", "enter"))
        try:
            from voice_computer_use.security import agent_guard as _guard
            if _guard.is_dangerous_key(combo):
                pol.audit("agent_guard/blocked", "blocked", {"source": "input_plan", "key": combo})
                return {"ok": False, "intent": intent, "error_code": "ACTION_BLOCKED",
                        "reply": "That key is blocked by the safety guard."}
        except Exception:
            pass
        r = vi.press_keys(plan.get("key", "enter"))
        r["reply"] = R("key_pressed", key=plan.get("key")) if r.get("ok") else R("input_failed", code=r.get("error_code"))
    elif intent == "key_combo":
        combo = str(plan.get("keys", ""))
        try:
            from voice_computer_use.security import agent_guard as _guard
            if _guard.is_dangerous_key(combo):
                pol.audit("agent_guard/blocked", "blocked", {"source": "input_plan", "keys": combo})
                return {"ok": False, "intent": intent, "error_code": "ACTION_BLOCKED",
                        "reply": "That key combination is blocked by the safety guard."}
        except Exception:
            pass
        r = vi.press_keys(plan.get("keys", ""))
        r["reply"] = R("key_combo", combo=plan.get("keys")) if r.get("ok") else R("input_failed", code=r.get("error_code"))
    else:
        return {"ok": False, "intent": intent, "error_code": "UNKNOWN_INPUT_INTENT"}
    r["intent"] = intent
    return r


def _wake_daemon_apply(enabled: bool) -> None:
    try:
        from voice_computer_use.voice import wake_daemon
        wake_daemon.apply_enabled(bool(enabled))
    except Exception:
        pass


# ---------------------------------------------------------------- conversation backend
def _chat_fallback(text: str, override: dict | None, progress) -> dict:
    progress("thinking")
    try:
        from voice_computer_use.voice import planner as _planner
        hist = mem.recent()
        r = _planner.chat_reply(text, history=hist,
                                model=(override or {}).get("model"),
                                effort=(override or {}).get("effort"))
    except Exception as e:
        r = {"ok": False, "error_code": str(e)[:120]}
    if r.get("ok") and r.get("text"):
        reply = r["text"]
        return {"ok": True, "intent": "chat", "reply": reply, "chat": True,
                "backend": r.get("backend"), "model": r.get("model")}
    return {"ok": False, "intent": "chat", "error_code": r.get("error_code", "CHAT_FAILED"),
            "reply": R("unknown")}


def _model_note(override: dict | None) -> str:
    if not override:
        return ""
    try:
        resolved = model_policy.resolve_task_model(override.get("model"), override.get("effort"), "")
        return f" [using {resolved['display']}]"
    except Exception:
        return ""


def _execute_computer_agent(task: str, on_progress=None,
                            model_override: dict | None = None, *,
                            extra_context: str = "",
                            prior_actions: list | None = None) -> dict:
    global _ACTIVE_TASK_KIND
    from voice_computer_use.voice import computer_agent

    def _progress(phase: str) -> None:
        if on_progress is not None:
            try:
                on_progress(phase)
            except Exception:
                pass

    cancel = _ACTIVE_CANCEL
    cancel.clear()
    prev_kind = _ACTIVE_TASK_KIND
    _ACTIVE_TASK_KIND = "agent"
    try:
        res = computer_agent.run_computer_agent(
            task, progress=_progress, model_override=model_override,
            cancel_event=cancel, extra_context=extra_context,
            prior_actions=prior_actions)
    finally:
        _ACTIVE_TASK_KIND = prev_kind
    if res.get("asked") or res.get("error_code") == "AGENT_MAX_STEPS":
        _set_pending_agent(task, extra_context, res.get("actions") or [], model_override)
    else:
        clear_pending_agent()
    return res


_TASK_CUES = (
    "اسکرین", "screenshot", "اسکرین‌شات", "کلیک", "تایپ", "پیام", "چت",
    "گروه", "کانال", "فایل", "پوشه", "فولدر", "تب ", "صفحه", "پنجره",
    "موس", "نشانگر", "کیبورد", "مرورگر", "تلگرام", "ابسیدین", "اوپن",
    "برنامه", "سرچ", "جستجو", "اسکرول", "دانلود", "آپلود", "ایمیل", "عکس",
    "فیلم", "ویدیو", "متن", "پیوست", "فرم", "دکمه", "منو", "لینک",
    "browser", "window", "button", "folder", "file", "chat", "message",
    "email", "download", "upload", "scroll", "form", "menu", "click", "type",
)


def _execute_brain(task: str, on_progress=None,
                   model_override: dict | None = None) -> dict:
    """Run the LLM-native brain loop (persistent OpenCode session + tools)."""
    global _ACTIVE_TASK_KIND
    from voice_computer_use.voice import brain as _brain

    def _progress(phase: str) -> None:
        if on_progress is not None:
            try:
                on_progress(phase)
            except Exception:
                pass

    cancel = _ACTIVE_CANCEL
    cancel.clear()
    prev_kind = _ACTIVE_TASK_KIND
    _ACTIVE_TASK_KIND = "brain"
    try:
        res = _brain.run_brain_loop(
            task, execute=True, on_progress=_progress,
            model_override=model_override, cancel_event=cancel)
    finally:
        _ACTIVE_TASK_KIND = prev_kind
    if res.get("asked"):
        # brain task stays waiting_user in task_manager; drop legacy pending
        clear_pending_agent()
    return res


def _is_infrastructure_command(text: str) -> bool:
    """Panel self/settings commands are deterministic infrastructure, not task
    semantics: they bypass the LLM brain entirely (the brain has no tools for
    them) and go straight to the legacy parser in _handle_core."""
    try:
        return bool(_parse_settings_command(text)
                    or _parse_panel_move_command(text)
                    or _parse_panel_control_command(text)
                    or _parse_default_model_command(text))
    except Exception:
        return False


def _should_use_computer_agent(text: str) -> bool:
    clean = _clean_token(text)
    if clean in _BARE_REPLY_TOKENS:
        return False
    if _looks_imperative(text):
        return True
    if _looks_conversational(text):
        return False
    # Short non-conversational noise (e.g. STT garbage) must not launch the
    # slow visual agent.  Require at least two tokens plus a task/UI cue.
    low = (text or "").lower()
    tokens = [t for t in re.split(r"\s+", clean) if t]
    if len(tokens) < 2:
        return False
    if _find_app_mentions(text):
        return True
    return any(cue in low for cue in _TASK_CUES)


# ---------------------------------------------------------------- core handler
def _handle_core(raw_text: str, execute: bool = True, allow_planner: bool = True,
                 on_progress=None, model_override: dict | None = None,
                 skip_chat: bool = False) -> dict:
    def _progress(phase: str) -> None:
        if on_progress is not None and execute:
            try:
                on_progress(phase)
            except Exception:
                pass

    text = txnorm.normalize(raw_text)
    low = text.lower()
    pol.audit("orchestrator", "allowed", {"intent_preview": text[:80]})
    if pol.kill_active():
        return {"ok": False, "error_code": "KILL_SWITCH_ACTIVE", "text": text}
    _progress("thinking")

    # ---- 0) settings / doctor / memory / queue ----
    setting_plan = _parse_settings_command(text)
    if setting_plan:
        action = setting_plan["action"]
        if action == "doctor":
            if not execute:
                return {"ok": True, "intent": "doctor", "read_only": True, "dry_run": True,
                        "reply": ""}
            try:
                from voice_computer_use.diagnostics.doctor import run_doctor, LATEST_PATH
                rep = run_doctor(save=True)
                sm = rep["summary"]
                return {"ok": bool(rep.get("ok")), "intent": "doctor", "read_only": True,
                        "report": rep, "doctor": rep,
                        "reply": R("doctor_saved", path=str(LATEST_PATH),
                                   ok=sm["ok"], warn=sm["warn"], fail=sm["fail"])}
            except Exception as e:
                return {"ok": False, "intent": "doctor", "error_code": str(e)[:120],
                        "reply": f"Doctor failed: {e}"}
        if action == "clear_memory":
            if not execute:
                return {"ok": True, "intent": "clear_memory", "dry_run": True, "reply": ""}
            mem.clear()
            return {"ok": True, "intent": "clear_memory", "reply": R("memory_cleared")}
        if action == "cancel_queue":
            return {"ok": True, "intent": "queue_cancel", "read_only": True,
                    "reply": "Cancelled."}
        if action == "status":
            cfg = settings_mod.load_settings()
            summary = (f"Wake word={'on' if cfg['wake_word']['enabled'] else 'off'} ({cfg['wake_word']['model']}), "
                       f"auto_end={'on' if cfg['auto_end']['enabled'] else 'off'}, "
                       f"continuous={'on' if cfg.get('continuous_listen', True) else 'off'}, "
                       f"TTS={'on' if cfg['tts']['enabled'] else 'off'}")
            return {"ok": True, "intent": "setting_query", "read_only": True,
                    "settings": cfg, "reply": summary}
        if action == "set_wake_model":
            model = setting_plan["model"]
            if not execute:
                return {"ok": True, "intent": "setting_update", "dry_run": True,
                        "path": "wake_word.model", "label": "Wake word model", "value": model,
                        "description": f"wake word model -> {model}", "reply": ""}
            phrase = model.replace("_", " ")
            settings_mod.update_settings({"wake_word": {"model": model, "phrase": phrase}})
            _wake_daemon_apply(bool(settings_mod.get_path("wake_word.enabled", False)))
            return {"ok": True, "intent": "setting_update", "path": "wake_word.model",
                    "value": model, "reply": R("settings_updated", what=f"wake word model = {model}")}
        if action == "set_tts_voice":
            voice = setting_plan["voice"]
            label = {"fa": "Persian", "en": "English", "auto": "auto"}.get(voice, voice)
            if not execute:
                return {"ok": True, "intent": "setting_update", "dry_run": True,
                        "path": "tts.voice", "label": "TTS voice", "value": voice,
                        "description": f"speech voice -> {label}", "reply": ""}
            settings_mod.update_settings({"tts": {"voice": voice}})
            return {"ok": True, "intent": "setting_update", "path": "tts.voice",
                    "value": voice, "reply": R("settings_updated", what=f"TTS voice = {label}")}
        if action == "toggle":
            path, label, value = setting_plan["path"], setting_plan["label"], bool(setting_plan["value"])
            if not execute:
                return {"ok": True, "intent": "setting_update", "dry_run": True,
                        "path": path, "label": label, "value": value,
                        "description": f"{label} = {'on' if value else 'off'}", "reply": ""}
            settings_mod.set_path(path, value)
            if path == "wake_word.enabled":
                _wake_daemon_apply(value)
            return {"ok": True, "intent": "setting_update", "path": path, "value": value,
                    "reply": R("settings_updated", what=f"{label} is {'ON' if value else 'OFF'}")}

    # ---- 0b) persistent default OpenCode model/effort ----
    dm = _parse_default_model_command(text)
    if dm:
        new_model = dm.get("default_model")
        new_effort = dm.get("default_effort")
        if not execute:
            return {"ok": True, "intent": "set_model_default", "dry_run": True,
                    "default_model": new_model, "default_effort": new_effort, "reply": ""}
        parts = []
        if new_model:
            model_policy.set_default_model(new_model)
            parts.append(f"model={model_policy.model_label(new_model)}")
        if new_effort:
            model_policy.set_default_effort(new_effort)
            parts.append(f"effort={new_effort}")
        return {"ok": True, "intent": "set_model_default",
                "default_model": new_model, "default_effort": new_effort,
                "reply": R("settings_updated", what="default OpenCode " + ", ".join(parts))}

    # consume pending temporary override from previous message
    global _PENDING_OVERRIDE, _ACTIVE_TASK_KIND
    if model_override is None:
        with _OVERRIDE_LOCK:
            if _PENDING_OVERRIDE is not None:
                model_override = _PENDING_OVERRIDE
                _PENDING_OVERRIDE = None

    # ---- 0b2) panel move commands (keyboard/voice; works while pointer captured in games) ----
    pm = _parse_panel_move_command(text)
    if pm:
        if not execute:
            return {"ok": True, "intent": "move_panel", "where": pm["where"], "dry_run": True,
                    "reply": ""}
        resp = _panel_control({"cmd": "move_panel", "where": pm["where"]})
        ok = bool(resp and resp.get("ok"))
        return {"ok": ok, "intent": "move_panel", "where": pm["where"],
                "reply": (f"Moved panel to {pm['where'].replace('-', ' ')}." if ok
                          else "Panel is not running.")}

    # ---- 0b3) assistant self close / force-kill commands (never routed to the GUI agent) ----
    pctl = _parse_panel_control_command(text)
    if pctl:
        action = pctl["action"]
        if not execute:
            return {"ok": True, "intent": action, "action": action, "dry_run": True, "reply": ""}
        resp = _panel_control(pctl)
        ok = bool(resp and resp.get("ok"))
        reply = ("Force-killing assistant process." if action == "force_kill"
                 else "Closing panel.") if ok else "Panel is not running."
        return {"ok": ok, "intent": action, "action": action, "reply": reply}

    # ---- 0c) screen help / game assist (vision model + optional mouse/keyboard control) ----
    sp = _parse_screen_request(text)
    if sp:
        control = bool(sp["control"])
        if not execute:
            return {"ok": True, "intent": "game_control" if control else "screen_help",
                    "question": sp["question"], "control": control, "dry_run": True,
                    "read_only": not control, "reply": ""}
        prev_kind = _ACTIVE_TASK_KIND
        _ACTIVE_TASK_KIND = "game" if control else None
        try:
            return _run_screen_help(sp["question"], control, _progress)
        finally:
            _ACTIVE_TASK_KIND = prev_kind

    # ---- 0d) direct voice mouse/keyboard commands ----
    input_plan = _parse_input_plan(text)
    if input_plan and _parse_screen_request(text) is None:
        # Simple atomic input commands stay fast; compound UI tasks (e.g. "click on X in Telegram")
        # are handed to the general computer-use agent instead of blindly clicking at the cursor.
        if input_plan.get("intent") == "mouse_click" and input_plan.get("x") is None:
            residual = re.sub(
                r"(راست|چپ|دابل|دو\s*بار|دوبار|کلیک|کن|بزن|روی|موس|mouse|click|double|right|left|middle|center|وسط|مرکز)\s*",
                " ", text, flags=re.I).strip(" .،,؟?!")
            if residual:
                input_plan = None
        elif input_plan.get("intent") in ("key_type", "key_press", "key_combo") and any(
                k in text or k in low for k in (
                    "تلگرام", "telegram", "بریو", "brave", "ابسیدین", "obsidian",
                    "اوپن کد", "opencode", "وی اس کد", "vscode", "توی ", "داخل ")):
            input_plan = None
    if input_plan:
        enabled = settings_mod.get_path("mouse_keyboard_voice.enabled", True)
        if not enabled:
            return {"ok": False, "intent": input_plan["intent"], "error_code": "VOICE_INPUT_DISABLED",
                    "reply": "Voice mouse/keyboard control is disabled in settings."}
        if not execute:
            return {"ok": True, "dry_run": True, **input_plan, "reply": ""}
        r = _execute_input_plan(input_plan, _progress)
        r["reply"] = (r.get("reply") or "") + _model_note(model_override if input_plan["intent"] == "chat" else None)
        return r

    # ---- 1) Brain selection (local qwen <-> OpenCode) ----
    if any(k in low for k in ("مغز", "مغزت", "مغزتو", "پلنر", "planner", "brain")):
        from voice_computer_use.voice import planner as _planner
        if any(k in low for k in ("چی", "چیه", "کدوم", "کیه", "چیه؟", "status", "show")):
            info = _planner.backend_info()
            name = "local qwen" if info["backend"] == "local" else "OpenCode"
            policy = model_policy.default_info()
            reply = (f"Current brain: {name} ({info.get('model')}). "
                     f"Default OpenCode: {policy['default_model_label']} / effort {policy['default_effort']}.")
            return {"ok": True, "intent": "brain_info", "read_only": True, "info": info,
                    "model_policy": policy, "reply": reply}
        want = None
        if any(k in low for k in ("qwen", "کوان", "کوآن", "لوکال", "محلی", "local", "ollama")):
            want = "local"
        elif any(k in low for k in ("خودت", "opencode", "اوپن کد", "مدل اصلی", "بزرگ", "ابر", "remote")):
            want = "opencode"
        if want:
            if not execute:
                return {"ok": True, "intent": "set_brain", "backend": want, "dry_run": True}
            r = _planner.set_backend(want)
            label = "local qwen2.5:3b" if want == "local" else f"OpenCode ({r.get('model')})"
            return {"ok": True, "intent": "set_brain", "backend": want, "model": r.get("model"),
                    "reply": f"Switched brain to {label}."}

    # ---- 2) Telegram search (only the specific "search chat X for word Y" command) ----
    if ("تلگرام" in text or "telegram" in low) and ("دنبال" in text or "سرچ" in text or "بگرد" in text):
        chat = _extract([r"پی\s*وی\s+(\S+)", r"چت\s+(\S+)", r"پیوی\s+(\S+)"], text, "")
        word = _extract([r"کلمه\s+(\S+)", r"دنبال\s+(\S+)\s+بگرد"], text, "")
        if not (chat and word):
            chat = word = ""
        if chat and word:
            if not execute:
                return {"ok": True, "intent": "telegram_search", "chat": chat, "word": word,
                        "dry_run": True, "text": text}
            _progress("acting")
            r = asyncio.run(telegram_search(chat, word))
            reply = (f"Telegram search in “{chat}” for “{word}”: found {len(r.get('hits', []))} matches."
                     if r.get("ok") else f"Telegram search failed: {r.get('error_code')}")
            return {"ok": r.get("ok", False), "intent": "telegram_search", "result": r, "reply": reply}

    # ---- 3) Web search (skip when the request targets another app/UI; let the agent handle it) ----
    _web_word = any(k in text for k in ("سرچ", "جستجو", "جست و جو", "بگرد"))
    _other_ui = any(k in low for k in (
        "تلگرام", "telegram", "واتساپ", "whatsapp", "پیام", "چت", "گروه", "کانال",
        "فایل", "پوشه", "دسکتاپ", "برنامه", "پنجره", "تلویزیون", "بازی", "ایمیل", "mail"))
    _explicit_web = any(k in low for k in (
        "بریو", "brave", "گوگل", "google", "مرورگر", "browser", "وب", "اینترنت", "web", "google"))
    if _web_word and (_explicit_web or not _other_ui):
        query = _extract_search_query(text)
        url = f"https://search.brave.com/search?q={quote(query)}" if query else "https://search.brave.com"
        if not execute:
            return {"ok": True, "intent": "web_search", "query": query, "url": url, "dry_run": True}
        _progress("acting")
        r = bridges.open_url(url)
        reply = R("web_search", query=query) if r.get("ok") else R("web_search_failed", code=r.get("error_code"))
        return {**r, "intent": "web_search", "query": query, "url": url, "reply": reply}

    # ---- 4) Obsidian note ----
    if ("obsidian" in low or "ابسیدین" in text or "آبسیدین" in text) and any(
            k in text for k in ("نوت", "یادداشت", "بساز", "ایجاد", "فایل")):
        title = _extract([r"تایتل(?:ش)?\s+(?:بذار\s+)?(.+)", r"به اسم\s+(.+)", r"با تایتل\s+(.+)"],
                         text, "یادداشت جدید")
        title = re.split(r"\s+و\s+", title)[0][:60]
        folder = _extract([r"فولدر\s+(\S+\s*\S*)", r"در\s+(\S+)\s+بساز"], text, "")
        vault = os.environ.get("OBSIDIAN_VAULT") or bridges.find_obsidian_vault() or ""
        if not execute:
            return {"ok": True, "intent": "obsidian_create_note", "title": title,
                    "folder": folder, "vault": vault, "dry_run": True}
        if not vault:
            return {"ok": False, "intent": "obsidian_create_note", "error_code": "VAULT_NOT_FOUND",
                    "reply": "Could not find the Obsidian vault; set OBSIDIAN_VAULT."}
        _progress("acting")
        r = bridges.create_obsidian_note(vault, folder or "ایده ها", title, text, open_in_app=True)
        reply = R("note_created", title=title) if r.get("ok") else R("note_failed", code=r.get("error_code"))
        return {**r, "intent": "obsidian_create_note", "reply": reply}

    # ---- 5) OpenCode prompt ----
    if "opencode" in low and any(k in low for k in ("تایپ", "بنویس", "بفرست", "ارسال", "پرامپت", "prompt", "بگو")):
        prompt = _extract([r"تایپ کن[:\s]*(.+)", r"بنویس[:\s]*(.+)", r"بفرست[:\s]*(.+)", r"بگو[:\s]*(.+)"], text, "")
        if not prompt or re.fullmatch(r"(?:و\s*)?(?:ارسال کن|بفرست|تایپ کن)\s*\.?", prompt.strip()):
            prompt = text
        ov_model = (model_override or {}).get("model")
        ov_effort = (model_override or {}).get("effort")
        resolved = model_policy.resolve_task_model(ov_model, ov_effort, prompt)
        if not execute:
            return {"ok": True, "intent": "opencode_send_prompt",
                    "model": resolved["model_key"], "effort": resolved["effort"],
                    "prompt": prompt[:200], "dry_run": True}
        _progress("acting")
        r = bridges.send_opencode_prompt(prompt, model=resolved["model_id"], effort=resolved["effort"])
        reply = (r.get("response_preview") or "No response received (a new session may have been created).")[:800]
        if model_override:
            reply += _model_note(model_override)
        return {**r, "intent": "opencode_send_prompt", "reply": reply,
                "model": resolved["model_key"], "effort": resolved["effort"]}

    # ---- 6) File creation (simple standalone command only; compound tasks go to agent) ----
    _compound = any(k in low or k in text for k in (
        "و بعد", "بعدش", "سپس", "then ", "screenshot", "اسکرین‌شات", "اسکرین شات",
        "برو توی", "برو به", "تلگرام", "مرورگر", "بریو", "brave", "ابسیدین", "obsidian"))
    if _compound and any(k in low or k in text for k in (
            "فایل", "نوت", "یادداشت", "تلگرام", "مرورگر", "بریو", "brave", "screenshot")):
        # Let the general computer-use agent handle multi-step desktop workflows.
        pass
    elif ("فایل" in text or "file" in low) and any(k in text or k in low for k in ("بساز", "ایجاد کن", "create")) and not _compound:
        name = _extract([r"به اسم\s+(\S+)", r"با اسم\s+(\S+)"], text, "یادداشت")
        safe = re.sub(r"\.(md|txt)$", "", name)
        path = f"~/Documents/opencode/{safe}.md"
        if not execute:
            return {"ok": True, "intent": "fs_write_file", "path": path, "dry_run": True}
        _progress("acting")
        r = bridges.write_file(path, text + "\n", overwrite=False)
        reply = R("file_created", path=r.get("file_path")) if r.get("ok") else R("file_failed", code=r.get("error_code"))
        return {**r, "intent": "fs_write_file", "path": path, "reply": reply}

    # ---- 7) Window management ----
    win_plan = _parse_window_plan(text)
    if win_plan:
        kind = win_plan.get("kind")

        def _exec_snap_spec(spec: dict | None, side: str) -> dict:
            if not spec:
                return {"ok": False, "error_code": "NO_SECOND_WINDOW"}
            if spec.get("desktop_id"):
                return bridges.snap_app(spec["desktop_id"], side)
            queries = spec.get("queries") or []
            return bridges.snap_window(queries, side)

        def _spec_label(spec: dict | None, res: dict | None = None) -> str:
            if spec and (spec.get("key") or spec.get("desktop_id")):
                return _app_name(spec.get("key"), spec.get("desktop_id"))
            if spec and spec.get("label"):
                return spec["label"]
            if res and res.get("app_id"):
                return res.get("title") or res.get("app_id")
            return "window"

        if kind == "control":
            action, did, key = win_plan["action"], win_plan.get("desktop_id"), win_plan.get("key")
            if not execute:
                return {"ok": True, "intent": "window_control", "action": action,
                        "desktop_id": did, "key": key, "dry_run": True}
            _progress("acting")
            r = bridges.manage_app(did, action)
            label = _app_name(key, did) if key else "the active window"
            if r.get("ok"):
                verb_key = {"maximize": "maximized", "minimize": "minimized",
                            "restore": "restored", "fullscreen": "fullscreen",
                            "unmaximize": "window_changed", "unfullscreen": "unfullscreen"}.get(action, "window_changed")
                reply = R(verb_key, label=label)
            else:
                code = r.get("error_code")
                reply = (R("window_not_found") if code in ("WINDOW_NOT_FOUND", "NO_ACTIVE_WINDOW")
                         else f"Window control failed: {code}")
            return {**r, "intent": "window_control", "action": action, "key": key, "reply": reply}

        if kind == "snap":
            side, did, key = win_plan["side"], win_plan.get("desktop_id"), win_plan.get("key")
            if not execute:
                return {"ok": True, "intent": "window_snap", "side": side,
                        "desktop_id": did, "key": key, "dry_run": True}
            _progress("acting")
            r = bridges.snap_app(did, side)
            label = _app_name(key, did) if key else "the active window"
            if r.get("ok"):
                reply = R("snap_left", label=label) if side == "left" else R("snap_right", label=label)
            else:
                code = r.get("error_code")
                reply = (R("window_not_found") if code in (
                    "WINDOW_NOT_FOUND", "NO_ACTIVE_WINDOW", "NO_WINDOW_GEOMETRY")
                         else f"Could not snap window: {code}")
            return {**r, "intent": "window_snap", "side": side, "key": key, "reply": reply}

        if kind == "split":
            left, right = win_plan.get("left"), win_plan.get("right")
            needs_fallback = (not left or not right) and execute
            act = None
            if needs_fallback:
                try:
                    act = bridges.active_window()
                    wins = bridges.list_windows()
                except Exception:
                    act, wins = None, []
                if not left and act:
                    q = act.get("identifier") or act.get("app_id")
                    if q:
                        left = {"desktop_id": None, "key": None, "queries": [q],
                                "label": (act.get("title") or act.get("app_id") or "active window")[:28]}
                if not right:
                    act_id = (act or {}).get("identifier")
                    visible = [w for w in (wins or [])
                               if w.get("identifier")
                               and "minimized" not in (w.get("states") or [])
                               and not (act_id and w.get("identifier") == act_id)]
                    pick = None
                    try:
                        recents = bridges.recent_windows()
                    except Exception:
                        recents = []
                    for rec in recents:
                        rid, ra = rec.get("identifier") or "", rec.get("app_id") or ""
                        for w in visible:
                            if (rid and w.get("identifier") == rid) or (ra and w.get("app_id") == ra):
                                pick = w
                                break
                        if pick:
                            break
                    if pick is None and visible:
                        pick = visible[0]
                    if pick:
                        right = {"desktop_id": None, "key": None,
                                 "queries": [pick["identifier"]],
                                 "label": (pick.get("title") or pick.get("app_id") or "window")[:28]}
            if not execute:
                return {"ok": True, "intent": "window_split",
                        "left": left.get("desktop_id") if left else None,
                        "left_key": left.get("key") if left else None,
                        "right": right.get("desktop_id") if right else None,
                        "right_key": right.get("key") if right else None,
                        "dry_run": True}
            if not left or not right:
                return {"ok": False, "intent": "window_split", "error_code": "NO_SECOND_WINDOW",
                        "reply": R("no_second_window")}
            _progress("acting")
            rl = _exec_snap_spec(left, "left")
            rr = _exec_snap_spec(right, "right")
            ok = bool(rl.get("ok") and rr.get("ok"))
            if ok:
                reply = R("split", left=_spec_label(left, rl), right=_spec_label(right, rr))
            else:
                err = next((x.get("error_code") for x in (rl, rr) if not x.get("ok")), "UNKNOWN")
                reply = R("split_failed", code=err)
            return {"ok": ok, "intent": "window_split", "left": rl, "right": rr, "reply": reply}

    # ---- 8) Close app/window (only simple "close <app>" commands) ----
    _close_task_words = any(k in low or k in text for k in (
        "پیام", "بفرست", "بنویس", "تایپ", "بذار", "بگذار", "بساز", "کلیک", "سرچ",
        "جستجو", "بگرد", "ببین", "بخوان", "بگیر", "بده", "بزن", "ببر", "بکش",
        "پیام", "send", "message", "write", "type", "click", "search", "put ", "add ",
        "post", "reply", "play ", "submit"))
    if any(k in low for k in ("ببند", "بستن", "بسته کن", "close", "quit")) and not _close_task_words:
        mentions = _find_app_mentions(text)
        if mentions:
            m = mentions[0]
            key, did = m["key"], m["desktop_id"]
            if not execute:
                return {"ok": True, "intent": "app_close", "desktop_id": did,
                        "key": key, "dry_run": True}
            _progress("acting")
            r = bridges.close_app(did)
            n = int(r.get("closed") or 0)
            nm = _app_name(key, did)
            if r.get("ok") and n > 0:
                reply = R("closed_one", key=nm) if n == 1 else R("closed_many", key=nm, n=n)
            elif r.get("error_code") == "WINDOW_NOT_FOUND":
                reply = R("window_not_open", key=nm)
            else:
                reply = R("close_failed", key=nm, code=r.get("error_code"))
            return {**r, "intent": "app_close", "key": key, "reply": reply}

    # ---- 9) Open/focus app (only for a simple "open/focus this app" command) ----
    _open_words = any(k in low for k in (
        "باز کن", "بازش کن", "باز کنم", "بازش", "بیار", "بیارش", "فعال کن",
        "برو توی", "برو به", "بریم", "برید", "بفرست جلو", "focus", "open",
        "launch", "switch to", "bring up"))
    _task_words = any(k in low or k in text for k in (
        "پیام", "بفرست", "بنویس", "تایپ", "بذار", "بگذار", "بساز", "کلیک", "سرچ",
        "جستجو", "جست و جو", "پاک", "حذف", "بگرد", "ببین", "بخوان", "بگیر", "بده",
        "بزن", "ببر", "بکش", "پخش", "send", "message", "write", "type", "click",
        "search", "delete", "remove", "put ", "add ", "post", "comment", "reply",
        "play ", "pause", "download", "upload", "fill", "submit"))
    if _open_words and not _task_words:
        mentions = _find_app_mentions(text)
        if mentions:
            m = mentions[0]
            key, did = m["key"], m["desktop_id"]
            if not execute:
                return {"ok": True, "intent": "app_launch", "desktop_id": did, "key": key, "dry_run": True}
            _progress("acting")
            r = bridges.launch_app(did)
            nm = _app_name(key, did)
            if r.get("ok"):
                reply = R("activated", key=nm) if r.get("activated") else R("launched", key=nm)
            else:
                reply = R("open_failed", key=nm, code=r.get("error_code"))
            return {**r, "intent": "app_launch", "key": key, "reply": reply}

    # ---- 10) General computer-use agent (Skydive-style free-form fallback) ----
    agent_enabled = bool(settings_mod.get_path("agent.enabled", True)) and os.environ.get("VOICE_AGENT", "1") != "0"
    if (agent_enabled and allow_planner and execute and _should_use_computer_agent(text)
            and os.environ.get("VOICE_PLANNER", "1") != "0"):
        res = _execute_computer_agent(text, on_progress=_progress, model_override=model_override)
        if model_override and res.get("intent") == "computer_agent":
            res["reply"] = (res.get("reply") or "") + _model_note(model_override)
        return res

    # ---- 10b) Structured planner fallback (when agent is disabled/unavailable) ----
    if allow_planner and execute and os.environ.get("VOICE_PLANNER", "1") != "0":
        try:
            from voice_computer_use.voice.planner import plan_command
            plan = plan_command(text, model=(model_override or {}).get("model"),
                                effort=(model_override or {}).get("effort"))
        except Exception:
            plan = None
        if plan:
            phrase = _plan_to_command(plan)
            if phrase:
                res = _handle_core(phrase, execute=execute, allow_planner=False,
                                   on_progress=on_progress,
                                   model_override=model_override, skip_chat=skip_chat)
                res["via"] = "planner"
                res["planner"] = plan
                return res

    # ---- 11) Conversational chat fallback ----
    if execute and not skip_chat and (_looks_conversational(text) or not _looks_imperative(text)):
        r = _chat_fallback(text, model_override, _progress)
        if r.get("ok"):
            if model_override:
                r["reply"] = r.get("reply", "") + _model_note(model_override)
            return r
        return r

    return {"ok": False, "intent": "unknown", "text": text,
            "reply": f"I didn't catch a command in that — heard: “{text[:80]}”. "
                     f"Try saying it another way (for example: “Create a file named X”)."}


# ---------------------------------------------------------------- public wrapper
def handle_text(raw_text: str, execute: bool = True, allow_planner: bool = True,
                on_progress=None) -> dict:
    """Public entry: model override parsing, pending agent clarification, execution, memory."""
    global _PENDING_OVERRIDE

    # 0) Wake phrase captured by continuous listening must stay silent and never
    #    become a task (or consume a pending agent clarification).
    wake_only = wake_phrase.is_wake_only(raw_text)
    if wake_only:
        return {"ok": True, "intent": "wake_ignored", "read_only": True,
                "silent": True, "reply": "", "text": ""}
    wake_matched, wake_rem = wake_phrase.strip_wake_phrase(raw_text)
    if wake_matched and wake_rem:
        raw_text = wake_rem

    normalized = txnorm.normalize(raw_text)
    pol.audit("orchestrator", "allowed", {"intent_preview": normalized[:80]})
    if pol.kill_active():
        return {"ok": False, "error_code": "KILL_SWITCH_ACTIVE", "text": normalized}

    _brain_mode = "legacy"
    try:
        from voice_computer_use.voice import brain as _brain_mod
        _brain_mode = _brain_mod.brain_mode()
    except Exception:
        _brain_mode = "legacy"
    if execute and _brain_mode == "llm" and has_pending_agent():
        # Stale legacy clarification must not swallow input in brain mode;
        # the brain/task manager decides what this utterance means.
        clear_pending_agent()

    # 1) Pending computer-use agent clarification / max-steps continuation (no approval gating)
    if execute and _brain_mode != "llm" and has_pending_agent():
        pend = get_pending_agent() or {}
        if is_cancel_text(raw_text):
            clear_pending_agent()
            reply = ("لغو شد." if any(k in raw_text for k in ("لغو", "نه", "خیر", "نکن", "بی‌خیال", "بیخیال"))
                     else "Cancelled.")
            res = {"ok": True, "intent": "agent_cancelled", "read_only": True, "reply": reply}
            mem.record_exchange(normalized, reply)
            return res
        # A fresh self-contained command (e.g. «تلگرام رو ببند») supersedes the
        # old clarification instead of being treated as its answer.
        if _looks_imperative(raw_text) and _clean_token(raw_text) not in _BARE_REPLY_TOKENS:
            clear_pending_agent()
        else:
            clear_pending_agent()
            extra = pend.get("extra_context") or ""
            extra = (extra + "\n" if extra else "") + f"User reply/clarification: {raw_text}"
            res = _execute_computer_agent(
                pend.get("task") or normalized, on_progress=on_progress,
                model_override=pend.get("model_override"),
                extra_context=extra, prior_actions=pend.get("actions") or [])
            if pend.get("model_override") and res.get("intent") == "computer_agent":
                res["reply"] = (res.get("reply") or "") + _model_note(pend.get("model_override"))
            res["continued_from_ask"] = True
            mem.record_exchange(normalized, res.get("reply") or "")
            return res

    # 2) Model default / temporary override parsing
    model_override = None
    core_text = normalized
    dm = _parse_default_model_command(normalized)
    if not dm:
        ov = _parse_task_model_override(normalized)
        if ov:
            model_override = {"model": ov.get("model"), "effort": ov.get("effort")}
            clean = ov.get("clean", "")
            if _is_generic_task_only(clean):
                if execute:
                    with _OVERRIDE_LOCK:
                        _PENDING_OVERRIDE = model_override
                display = model_policy.resolve_task_model(ov.get("model"), ov.get("effort"), "")["display"]
                res = {"ok": True, "intent": "set_task_model", "read_only": True,
                       "model_override": model_override, "display": display,
                       "reply": f"Got it — the next task will use {display}. What should I do?"}
                if execute:
                    mem.record_exchange(normalized, res["reply"])
                return res
            core_text = clean or normalized

    # 3) Normal execution — commands run immediately (no preview/approval step)
    # Panel/settings infrastructure commands bypass the brain: the model has
    # no tools for them and must never "answer about" closing the panel
    # instead of doing it. Everything else is LLM-first in brain mode.
    if execute and _brain_mode == "llm" and not _is_infrastructure_command(core_text):
        res = _execute_brain(core_text, on_progress=on_progress,
                             model_override=model_override)
        # NOTE: BRAIN_TIMEOUT deliberately NOT in the fallback set — the brain
        # already burned its timeout; running planner/agent afterwards would
        # stack another minutes-long wait on top of the failure.
        if (res.get("error_code") in ("BRAIN_UNAVAILABLE", "BRAIN_CALL_FAILED",
                                      "BRAIN_PARSE_FAILED", "BRAIN_EMPTY")
                and not res.get("tool_calls")):
            # Brain never ran: self-recover through the legacy engine.
            res = _handle_core(core_text, execute=execute, allow_planner=allow_planner,
                               on_progress=on_progress, model_override=model_override)
        if execute:
            if model_override and res.get("intent") == "chat":
                res["reply"] = (res.get("reply") or "") + _model_note(model_override)
            if res.get("intent") != "clear_memory":
                mem.record_exchange(normalized, res.get("reply") or "")
        return res
    res = _handle_core(core_text, execute=execute, allow_planner=allow_planner,
                       on_progress=on_progress, model_override=model_override)
    if execute:
        if model_override and res.get("intent") == "chat":
            res["reply"] = (res.get("reply") or "") + _model_note(model_override)
        if res.get("intent") != "clear_memory":
            mem.record_exchange(normalized, res.get("reply") or "")
    return res
