"""Wake-phrase detection and stripping for utterances captured by the panel.

The panel keeps the microphone open while waiting (continuous listen), so the
wake phrase itself can be captured and transcribed as a normal command.  STT
models also mangle the phrase, especially with a Persian accent (for example
"hey jarvis" -> "هیجان نیست").  This module recognises those variants without
touching the wake-word daemon and lets callers ignore a wake-only utterance or
strip a leading wake phrase from a real command.

No side effects at import time; configuration is read lazily.
"""
from __future__ import annotations

import re
import unicodedata

from voice_computer_use.config import settings as settings_mod

WAKE_MODEL_PHRASES = {
    "hey_jarvis": ["hey_jarvis", "hey jarvis", "هی جارویس"],
    "alexa": ["alexa", "الکسا"],
    "hey_mycroft": ["hey_mycroft", "hey mycroft", "هی مایکرافت"],
    "timer": ["timer", "تایمر"],
    "weather": ["weather", "ودر"],
}

# Observed / likely STT spellings for each model, including Persian-accent
# mishearings.  Keys are compacted (see _compact) before comparison.
MISHEARD_ALIASES = {
    "hey_jarvis": [
        "hey jarvis", "hey_jarvis", "heyjarvis", "hi jarvis", "hey jervis",
        "هی جارویس", "حی جارویس", "هیجارویس", "حیجارویس",
        "هی جرویس", "حی جرویس", "هی جاربیس", "حی جاربیس",
        "هی جابیس", "حی جابیس", "پی جابیس", "پیجابیس", "هیجابیس", "حیجابیس",
        "هیجان نیست", "هیجانی نیست", "حیجان نیست", "حیجانی نیست",
        "هیجان نیستی", "هیجانی نیستی", "حیجان نیستی", "حیجانی نیستی",
    ],
    "alexa": ["alexa", "الکسا", "الکسا", "الکسا"],
    "hey_mycroft": ["hey mycroft", "hey_mycroft", "hi mycroft", "هی مایکرافت",
                    "هی مایکروفت", "حی مایکرافت"],
    "timer": ["timer", "تایمر", "تأیمر", "تایم ر"],
    "weather": ["weather", "ودر", "ویدر", "وِدر"],
}

_TOKEN_RE = re.compile(
    r"[0-9a-z\u0621-\u063a\u0641-\u064a\u066e-\u06d3]+", re.IGNORECASE)
_STRIP_CHARS = " \t\r\n,،.؛;:!?؟-–—\"'«»()[]{}"
_TRANS = str.maketrans({
    "ي": "ی", "ى": "ی", "ك": "ک", "ة": "ه", "ۀ": "ه",
    "ؤ": "و", "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ئ": "ی",
})
_DIACRITIC_RE = re.compile(r"[\u064b-\u065f\u0670\u0640]")


def fold_text(text: str) -> str:
    """Normalize Arabic/Persian orthography and ligatures for matching."""
    t = unicodedata.normalize("NFKC", text or "")
    t = t.replace("\u200c", " ").replace("\u200f", " ").replace("\u200e", " ")
    t = t.translate(_TRANS)
    t = _DIACRITIC_RE.sub("", t)
    return t.lower()


def token_matches(text: str) -> list[re.Match]:
    """Return folded token matches with spans into the original text."""
    return list(_TOKEN_RE.finditer(text or ""))


def compact_text(text: str) -> str:
    return "".join(m.group(0) for m in token_matches(fold_text(text)))


def _compact_tokens(tokens: list[re.Match]) -> str:
    return "".join(fold_text(m.group(0)) for m in tokens)


def aliases_for(settings: dict | None = None) -> set[str]:
    """All compact wake-phrase aliases for the configured (or given) wake model."""
    cfg = settings if isinstance(settings, dict) else settings_mod.load_settings()
    ww = (cfg.get("wake_word") or {}) if isinstance(cfg, dict) else {}
    model = str(ww.get("model") or "hey_jarvis")
    phrases = set(WAKE_MODEL_PHRASES.get(model, []))
    phrases.update(MISHEARD_ALIASES.get(model, []))
    custom = str(ww.get("phrase") or "").strip()
    if custom:
        phrases.add(custom)
    return {c for c in (compact_text(p) for p in phrases) if c}


def strip_wake_phrase(text: str, settings: dict | None = None) -> tuple[bool, str]:
    """Strip one or more leading wake phrases.

    Returns ``(matched, remainder)``.  If no wake phrase is found the original
    text is returned unchanged.  A leading conjunction ("و" / "and") after the
    wake phrase is removed as well.
    """
    raw = text or ""
    aliases = aliases_for(settings)
    if not aliases:
        return False, raw
    matched_any = False
    current = raw
    for _ in range(3):
        toks = token_matches(current)
        if not toks:
            break
        found = False
        max_k = min(len(toks), 4)
        # Longest prefix match first (e.g. "hey jarvis" over "hey").
        for k in range(max_k, 0, -1):
            compact = _compact_tokens(toks[:k])
            if compact in aliases:
                rem = current[toks[k - 1].end():]
                rem = rem.lstrip(_STRIP_CHARS)
                low_rem = fold_text(rem)
                if low_rem.startswith("and "):
                    rem = rem[4:].lstrip(_STRIP_CHARS)
                elif low_rem == "and":
                    rem = ""
                elif re.match(r"^و(?:\s+|$)", rem):
                    rem = re.sub(r"^و(?:\s+|$)", "", rem, count=1).lstrip(_STRIP_CHARS)
                current = rem.strip()
                matched_any = True
                found = True
                break
        if not found:
            break
        if not current:
            break
    if not matched_any:
        return False, raw
    # Remainder that is only punctuation counts as empty.
    if not token_matches(current):
        current = ""
    return True, current


def is_wake_only(text: str, settings: dict | None = None) -> bool:
    """True when the whole utterance is just a wake phrase (no command after it)."""
    matched, rem = strip_wake_phrase(text, settings)
    return bool(matched and not rem.strip(_STRIP_CHARS))
