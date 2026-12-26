"""Transliteration normalizer: Persian-script English tech terms -> canonical English.

Built from observed STT errors (Hex Persian turbo, real user voice).
Pipeline: tokenize (ZWNJ -> space) -> phrase match -> token match (exact, then fuzzy)
Context rule: برنج -> branch only in git-context sentences.
"""
import re

PHRASES = {
    "کد ریویو": "code review",
    "انوایرمنت وریول": "environment variable",
    "انوایرمنت وریبل": "environment variable",
    "ایرور ریت": "error rate",
    "ارور ریت": "error rate",
    "گیت پول": "git pull",
    "گیت استاتوس": "git status",
    "اسکرین شات": "screenshot",
    "تایم اوت": "timeout",
    "رول بک": "rollback",
    "رولبک": "rollback",
    "اوپن کد": "OpenCode",
    "اوپنکد": "OpenCode",
    "وی اس کد": "VS Code",
    "وی اسکد": "VS Code",
    "api کی": "API key",
}

WORDS = {
    "دیپلیمنت": "deployment", "دیپلویمنت": "deployment", "دیپلومنت": "deployment",
    "دیپلوی": "deploy", "دپلوی": "deploy",
    "ریویورها": "reviewers", "ریویور": "reviewer",
    "استیجینگ": "staging", "استیج": "staging",
    "پروداکشن": "production",
    "انوایرمنت": "environment", "وریول": "variable", "وریبل": "variable",
    "میگریشن": "migration", "میگیرشن": "migration",
    "سیشن": "session", "سشن": "session",
    "افورت": "effort", "افورد": "effort", "ایفورت": "effort",
    "تینکینگ": "thinking",
    "پرامپت": "prompt", "پرامپ": "prompt",
    "لیتنسی": "latency",
    "اسکرینشات": "screenshot",
    "تایماوت": "timeout",
    "کنسل": "cancel",
    "دیلیت": "delete", "دلیت": "delete",
    "ابسیدین": "Obsidian", "آپسیدین": "Obsidian", "ابسیدی": "Obsidian", "اپسیدین": "Obsidian",
    "بریو": "Brave",
    "جمینی": "Gemini", "جمنای": "Gemini",
    "کلود": "Claude", "کلوت": "Claude",
    "کلود": "Claude",
    "کامیت": "commit", "کامید": "commit",
    "مرج": "merge",
    "کانفیگ": "config", "کانفیک": "config",
    "کانفلیکت": "conflict",
    "لاگین": "login",
    "ریپازیتوری": "repository",
    "گیت‌هاب": "GitHub", "گیتهاب": "GitHub",
    "مین": "main",  # only via fuzzy/context below is risky; exact مین is also a Persian word (mine) -> handled by git-context rule, not here
}
WORDS.pop("مین", None)

GIT_CONTEXT = {"گیت", "گیت‌هاب", "گیتهاب", "ریپازیتوری", "مرج", "کامیت", "کامید", "پول", "استاتوس"}

def _norm_token(t: str) -> str:
    t = t.replace("ي", "ی").replace("ك", "ک").replace("ة", "ه").replace("ؤ", "و").replace("‌", " ")
    t = re.sub(r"[^\w\s]", "", t, flags=re.UNICODE)
    return t.strip().lower()

def _lev(a: str, b: str) -> int:
    if len(a) < len(b): a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]

# flatten fuzzy candidates (single tokens only)
_FUZZY = {}
for phrase_n in PHRASES:
    toks = phrase_n.split()
    if len(toks) == 1: _FUZZY[_norm_token(toks[0])] = PHRASES[phrase_n]
for w, canon in WORDS.items():
    _FUZZY[_norm_token(w)] = canon

def _fuzzy(tok: str):
    if len(tok) < 4: return None
    best, bestd = None, 99
    for cand, canon in _FUZZY.items():
        if abs(len(cand) - len(tok)) > 2: continue
        d = _lev(tok, cand)
        if d < bestd: best, bestd = canon, d
    thr = 1 if len(tok) <= 5 else 2
    return best if bestd <= thr else None

def normalize_sentence(sent: str, global_has_git: bool = False) -> str:
    raw = sent.split()
    # keep punctuation attached handling simple: strip punct for matching, remember it
    toks = []
    for t in raw:
        m = re.match(r"^([^\w]*)(.*?)([^\w]*)$", t, flags=re.UNICODE)
        lead, core, trail = m.group(1), m.group(2), m.group(3)
        toks.append((lead, core, trail))
    cores = [_norm_token(c) for _, c, _ in toks]
    has_git = global_has_git or any(c in GIT_CONTEXT or "گیت" in c for c in cores)
    out = []
    i = 0
    # sort phrases by token length desc for longest match
    phrases_sorted = sorted(PHRASES.items(), key=lambda kv: -len(kv[0].split()))
    while i < len(toks):
        matched = False
        for ph, canon in phrases_sorted:
            ptoks = [_norm_token(x) for x in ph.split()]
            n = len(ptoks)
            if cores[i:i+n] == ptoks:
                lead = toks[i][0]; trail = toks[i+n-1][2]
                out.append(f"{lead}{canon}{trail}")
                i += n; matched = True; break
        if matched: continue
        lead, core, trail = toks[i]
        nc = cores[i]
        if nc in WORDS and nc:
            out.append(f"{lead}{WORDS[nc]}{trail}")
        elif has_git and nc == "برنج":
            out.append(f"{lead}branch{trail}")
        elif has_git and nc == "مین":
            out.append(f"{lead}main{trail}")
        # NOTE: no generic fuzzy matching here — it caused ordinary Persian
        # words to collide with tech transliterations (e.g. برید -> Brave).
        # Only the explicit phrase/word dictionaries above are applied.
        else:
            out.append(f"{lead}{core}{trail}")
        i += 1
    return " ".join(out)

def normalize(text: str) -> str:
    parts = re.split(r"(?<=[.!؟?])\s+|\n+", text)
    norm_all = [_norm_token(t) for t in re.split(r"\s+", text)]
    global_git = any(c in GIT_CONTEXT or "گیت" in c for c in norm_all)
    return " ".join(normalize_sentence(p, global_has_git=global_git) for p in parts if p.strip())
