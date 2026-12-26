"""OpenCode model + effort selection policy.

Allowed OpenCode models (per user request):
  - deepseek -> opencode-go/deepseek-v4.1-flash
  - muse     -> opencode-go/muse-ember-1.1 (Muse Ember 1.1)
DeepSeek Pro is intentionally NOT offered.

Defaults live in assistant.json (opencode.default_model / default_effort).
Per-task overrides are temporary; persistent changes are explicit commands.
"""
from __future__ import annotations

import re

from voice_computer_use.config.settings import get_path, update_settings

MODELS = {
    "deepseek": {"id": "opencode-go/deepseek-v4.1-flash", "label": "DeepSeek V4.1 Flash"},
    "muse": {"id": "opencode-go/muse-ember-1.1", "label": "Muse Ember 1.1"},
}
MODEL_CHOICES = ("deepseek", "muse", "auto")
EFFORT_CHOICES = ("auto", "low", "medium", "high", "max")


def canonical_model_key(alias: str | None) -> str | None:
    if not alias:
        return None
    a = alias.lower().strip()
    if a in ("deepseek", "dipe", "deep", "دیپ سیک", "دیپ‌سیک", "دیپسیک", "دیپ"):
        return "deepseek"
    if a in ("muse", "ember", "muse ember", "muse-ember", "muse_ember",
             "muse ember 1.1", "muse-ember-1.1", "muse ember 1",
             "میوز", "امبر", "میوز امبر", "میوز‌امبر", "میوزامبر"):
        return "muse"
    if a in ("auto", "automatic", "اتوماتیک", "خودکار"):
        return "auto"
    return None


def model_label(key: str) -> str:
    if key in MODELS:
        return MODELS[key]["label"]
    return "Auto"


def parse_model_alias(text: str) -> str | None:
    low = (text or "").lower()
    # Persian with/without ZWNJ and spaces
    if any(k in low for k in ("دیپ سیک", "دیپ‌سیک", "دیپسیک", "deepseek")):
        return "deepseek"
    if any(k in low for k in ("muse", "ember", "میوز", "امبر")):
        return "muse"
    return None


def parse_effort(text: str) -> str | None:
    low = (text or "").lower()
    # order matters: max before high/medium; auto separately
    if any(k in low for k in ("auto", "automatic", "اتوماتیک", "خودکار")):
        return "auto"
    if re.search(r"(?<![\w])(max|maximum|مکس|حداکثر)(?![\w])", low, re.I):
        return "max"
    if re.search(r"(?<![\w])(high|بالا)(?![\w])", low, re.I):
        return "high"
    if re.search(r"(?<![\w])(medium|med|متوسط|مدیوم)(?![\w])", low, re.I):
        return "medium"
    if re.search(r"(?<![\w])(low|پایین)(?![\w])", low, re.I):
        return "low"
    return None


def _auto_choose(task_text: str) -> tuple[str, str]:
    low = (task_text or "").lower()
    n = len(task_text or "")
    complex_kw = ("refactor", "debug", "architecture", "design", "implement", "fix",
                  "test", "code", "project", "repo", "ری‌فکتور", "دیباگ", "معماری",
                  "پیاده‌سازی", "کد", "تست", "پروژه", "برنامه")
    simple_kw = ("open", "close", "click", "scroll", "type", "باز", "ببند", "کلیک",
                 "اسکرول", "تایپ", "بذار", "بزرگ", "کوچیک")
    score = 0
    if n > 120:
        score += 2
    elif n > 50:
        score += 1
    score += sum(1 for k in complex_kw if k in low)
    if any(k in low for k in simple_kw):
        score -= 1
    if score >= 3:
        return "muse", "high"
    if score >= 1:
        return "deepseek", "medium"
    return "deepseek", "low"


def resolve_task_model(model_override: str | None = None,
                       effort_override: str | None = None,
                       task_text: str = "") -> dict:
    """Resolve effective OpenCode model id and effort for one task.

    Order: explicit override > saved default (which may be 'auto').
    """
    default_model = get_path("opencode.default_model", "deepseek")
    default_effort = get_path("opencode.default_effort", "auto")
    m = canonical_model_key(model_override) if model_override else None
    if not m:
        m = canonical_model_key(default_model) or "deepseek"
    e = parse_effort(effort_override or "") or (effort_override or "").lower().strip() or None
    if e not in EFFORT_CHOICES or not e:
        de = str(default_effort or "auto").lower().strip()
        e = de if de in EFFORT_CHOICES else "auto"
    if m == "auto" or e == "auto":
        am, ae = _auto_choose(task_text)
        if m == "auto":
            m = am
        if e == "auto":
            e = ae
    if m not in MODELS:
        m = "deepseek"
    if e not in ("low", "medium", "high", "max"):
        e = "medium"
    return {"model_key": m, "model_id": MODELS[m]["id"],
            "label": MODELS[m]["label"], "effort": e,
            "display": f"{MODELS[m]['label']} ({e})"}


def set_default_model(choice: str) -> dict:
    key = canonical_model_key(choice)
    if key not in MODEL_CHOICES:
        raise ValueError(f"unknown model choice: {choice}")
    update_settings({"opencode": {"default_model": key}})
    return {"ok": True, "default_model": key}


def set_default_effort(choice: str) -> dict:
    e = (parse_effort(choice) or str(choice or "").lower().strip())
    if e not in EFFORT_CHOICES and e not in ("low", "medium", "high", "max"):
        raise ValueError(f"unknown effort: {choice}")
    update_settings({"opencode": {"default_effort": e}})
    return {"ok": True, "default_effort": e}


def default_info() -> dict:
    dm = get_path("opencode.default_model", "deepseek")
    de = get_path("opencode.default_effort", "auto")
    return {"default_model": dm, "default_model_label": model_label(dm),
            "default_effort": de,
            "models": [{"key": k, **v} for k, v in MODELS.items()],
            "efforts": list(EFFORT_CHOICES)}


def strip_override_phrases(text: str) -> str:
    """Best-effort removal of temporary model/effort modifier clauses only."""
    t = text or ""
    model_pat = (r"(?:مدل\s*)?(?:دیپ\s*سیک|دیپ‌سیک|دیپسیک|deepseek(?:\s*v?[\d.]+\s*\w*)?|"
                 r"میوز\s*امبر|میوز|امبر|muse\s*ember(?:\s*1\.1)?|muse|ember)")
    # connector + model phrase
    t = re.sub(r"(?:با|توسط|using|with|روی|on|at|مدل)\s*" + model_pat, " ", t, flags=re.I)
    # leftover standalone model phrase
    t = re.sub(model_pat, " ", t, flags=re.I)
    effort_words = (r"(?:max|maximum|high|medium|low|auto|automatic|"
                    r"مکس|حداکثر|بالا|متوسط|مدیوم|پایین|اتوماتیک|خودکار)")
    # connector + optional effort keyword + level
    t = re.sub(r"(?:روی|با|at|on)\s*(?:(?:افورت|effort|حالت)\s*)?" + effort_words +
               r"(?=\s|$|[،,.;؛])", " ", t, flags=re.I)
    t = re.sub(r"(?:افورت|effort|حالت)\s*" + effort_words, " ", t, flags=re.I)
    # standalone level token
    t = re.sub(r"(?:^|\s)" + effort_words + r"(?=\s|$|[،,.;؛])", " ", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" ،,.;؛")
    return t
