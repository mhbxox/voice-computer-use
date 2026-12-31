"""LLM-native brain: one persistent OpenCode session reasons over noisy STT
text + context, emits structured JSON, tools execute, observations feed back,
loop until done / a clarifying question / max rounds. Never raises in the loop.
Parallel modules (tools, task_manager) are imported lazily so this module
loads even before they land.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time

from voice_computer_use.voice.planner import _extract_opencode_text, _parse_json_object

MODEL_CALLER = None  # optional callable(prompt, effort, task_text) -> dict

_ARABIC_RE = re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")


def _is_persian(text: str) -> bool:
    return bool(_ARABIC_RE.search(text or ""))


def _human_error_reply(raw_text: str) -> str:
    if _is_persian(raw_text):
        return "متأسفانه نتونستم انجامش بدم؛ لطفاً یه راه دیگه رو امتحان کن و دوباره بگو."
    return "Sorry, I couldn't do that. Please try a different way and say it again."


def _human_done_reply(raw_text: str) -> str:
    return "انجام شد." if _is_persian(raw_text) else "Done."


def _human_cancel_reply(raw_text: str) -> str:
    return "لغو شد." if _is_persian(raw_text) else "Cancelled."


_EMPTY_REPLY_EN = "Done."


def brain_mode() -> str:
    env = (os.environ.get("VOICE_BRAIN_MODE") or "").strip()
    if env:
        return env.lower()
    try:
        from voice_computer_use.config.settings import get_path
        return str(get_path("brain.mode", "llm") or "llm").strip().lower()
    except Exception:
        return "llm"


def _setting(path: str, default):
    try:
        from voice_computer_use.config.settings import get_path
        v = get_path(path, default)
        return default if v is None else v
    except Exception:
        return default


# --------------------------------------------------------------- parsing
def _brace_scan(text: str) -> dict | None:
    if not text:
        return None
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch == "{":
            try:
                obj, _ = dec.raw_decode(text[i:])
                if isinstance(obj, dict):
                    return obj
            except Exception:
                continue
    return None


def _normalize_calls(raw) -> list[dict]:
    calls: list[dict] = []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return calls
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        args = entry.get("arguments", entry.get("args", {}))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                args = {}
        if not isinstance(args, dict):
            args = {}
        calls.append({"name": name.strip(), "arguments": args})
    return calls


def parse_brain_response(text: str) -> dict | None:
    if not text or not isinstance(text, str):
        return None
    obj = None
    try:
        obj = _parse_json_object(text)
    except Exception:
        obj = None
    if obj is None:
        obj = _brace_scan(text)
    if not isinstance(obj, dict):
        return None
    reply = obj.get("reply")
    if not isinstance(reply, str):
        reply = ""
    calls = []
    if "tool_calls" in obj:
        calls = _normalize_calls(obj.get("tool_calls"))
    elif obj.get("tool_call") is not None:
        calls = _normalize_calls(obj.get("tool_call"))
    out: dict = {"reply": reply, "tool_calls": calls}
    if obj.get("ask"):
        out["ask"] = True
    return out


def _load_module(name: str):
    try:
        import importlib
        return importlib.import_module(name)
    except Exception:
        return None


def validate_tool_calls(calls) -> tuple[list[dict], list[dict]]:
    valid, rejected = [], []
    tools_mod = _load_module("voice_computer_use.voice.tools")
    known = None
    if tools_mod is not None:
        t = getattr(tools_mod, "TOOLS", None)
        if isinstance(t, dict) and t:
            known = set(t.keys())
        elif isinstance(t, (list, tuple, set)) and t:
            known = set(t)
    for c in calls or []:
        if not isinstance(c, dict) or not isinstance(c.get("name"), str):
            rejected.append({"name": str((c or {}).get("name") if isinstance(c, dict) else c),
                             "error_code": "UNKNOWN_TOOL"})
            continue
        if known is not None and c["name"] not in known:
            rejected.append({"name": c["name"], "error_code": "UNKNOWN_TOOL"})
        else:
            valid.append({"name": c["name"],
                          "arguments": c.get("arguments") if isinstance(c.get("arguments"), dict) else {}})
    return valid, rejected


# --------------------------------------------------------------- context
def _trunc(s, n: int) -> str:
    s = " ".join(str(s or "").split())
    return s[:n]


def _app_hints() -> str:
    tools_mod = _load_module("voice_computer_use.voice.tools")
    if tools_mod is None:
        return ""
    cat = getattr(tools_mod, "APP_CATALOGUE", None)
    parts: list[str] = []
    try:
        if isinstance(cat, dict):
            for key, val in cat.items():
                label = val.get("label") or val.get("name") or key if isinstance(val, dict) else (val or key)
                parts.append(f"{key} ({label})" if str(label) != str(key) else str(key))
        elif isinstance(cat, (list, tuple)):
            for item in cat:
                if isinstance(item, dict):
                    name = item.get("name") or item.get("id") or item.get("key") or ""
                    label = item.get("label") or item.get("name") or name
                    if name:
                        parts.append(f"{name} ({label})" if str(label) != str(name) else str(name))
                elif item:
                    parts.append(str(item))
    except Exception:
        return ""
    return ", ".join(parts)[:400]


def build_context(raw_text, *, task=None, observations=None, history_turns=2,
                  previous_task=None) -> str:
    sections: list[str] = []
    # active + open windows
    try:
        from voice_computer_use.execution import bridges
        try:
            aw = bridges.active_window()
            if isinstance(aw, dict) and aw:
                app = _trunc(aw.get("app_id") or aw.get("app") or aw.get("desktop_id") or "", 60)
                title = _trunc(aw.get("title") or "", 80)
                sections.append(f"Active window: {app} — {title}".rstrip(" —"))
        except Exception:
            pass
        try:
            wins = bridges.list_windows() or []
            lines = []
            for w in list(wins)[:12]:
                if isinstance(w, dict):
                    app = _trunc(w.get("app_id") or w.get("app") or "", 60)
                    title = _trunc(w.get("title") or "", 80)
                    lines.append(f"- {app}: {title}")
            if lines:
                sections.append("Open windows:\n" + "\n".join(lines))
        except Exception:
            pass
    except Exception:
        pass
    # short-term history
    try:
        from voice_computer_use.voice import memory
        hist = memory.recent(history_turns) if history_turns else []
        if hist:
            lines = []
            for m in hist:
                if isinstance(m, dict):
                    who = "User" if m.get("role") == "user" else "Assistant"
                    lines.append(f"{who}: {_trunc(m.get('content') or '', 300)}")
                    if isinstance(m, str):
                        lines.append(_trunc(m, 300))
            # str entries handled above via dict check; add fallback
            if lines:
                sections.append("Recent conversation:\n" + "\n".join(lines))
    except Exception:
        try:
            from voice_computer_use.voice import memory
            txt = memory.format_for_prompt(history_turns) if hasattr(memory, "format_for_prompt") else ""
            if txt:
                sections.append("Recent conversation:\n" + _trunc(txt, 1200))
        except Exception:
            pass
    # long-term memory
    try:
        ms = _load_module("voice_computer_use.voice.memory_store")
        if ms is not None:
            txt = ms.format_for_prompt()
            if txt:
                sections.append("Long-term memory:\n" + str(txt)[:1500])
    except Exception:
        pass
    # task summary
    try:
        tm = _load_module("voice_computer_use.voice.task_manager")
        mgr = getattr(tm, "manager", tm) if tm is not None else None
        if mgr is not None and hasattr(mgr, "format_for_prompt"):
            fmt_task = task
            # real TaskManager.format_for_prompt wants a Task object, not a dict
            if isinstance(task, dict) and task.get("id") and hasattr(mgr, "get"):
                try:
                    fetched = mgr.get(task["id"])
                    if fetched is not None:
                        fmt_task = fetched
                except Exception:
                    pass
            txt = mgr.format_for_prompt(fmt_task)
            if txt:
                sections.append("Task:\n" + _trunc(txt, 800))
    except Exception:
        pass
    if task is not None:
        try:
            if isinstance(task, dict) and task.get("interpretation"):
                sections.append("Task interpretation: " + _trunc(task.get("interpretation"), 200))
        except Exception:
            pass
    # previous task still waiting for the user's reply (continuation)
    if previous_task is not None:
        try:
            tm = _load_module("voice_computer_use.voice.task_manager")
            mgr = getattr(tm, "manager", tm) if tm is not None else None
            prev_obj = previous_task
            if isinstance(previous_task, dict) and previous_task.get("id") and mgr is not None \
                    and hasattr(mgr, "get"):
                fetched = mgr.get(previous_task["id"])
                if fetched is not None:
                    prev_obj = fetched
            txt = ""
            if mgr is not None and hasattr(mgr, "format_for_prompt"):
                txt = mgr.format_for_prompt(prev_obj)
            if not txt and isinstance(prev_obj, dict):
                bits = []
                if prev_obj.get("raw_text"):
                    bits.append("User request: " + _trunc(prev_obj.get("raw_text"), 300))
                if prev_obj.get("pending_question"):
                    bits.append("Pending question: " + _trunc(prev_obj.get("pending_question"), 300))
                txt = "\n".join(bits)
            if txt:
                sections.append(
                    "Previous task awaiting the user's reply:\n" + _trunc(txt, 900) + "\n"
                    "The new user text may be the answer to its pending question, a correction, "
                    "or a completely new task — decide from context.")
        except Exception:
            pass
    # app catalogue hint (one line)
    try:
        hints = _app_hints()
        if hints:
            sections.append("Known apps: " + hints)
    except Exception:
        pass
    if observations:
        try:
            sections.append("Observations:\n" + json.dumps(observations, ensure_ascii=False)[:2000])
        except Exception:
            pass
    return "\n".join(s for s in sections if s).strip()


# --------------------------------------------------------------- prompt
_INSTRUCTIONS = """You are the brain of a voice assistant on a Linux desktop.
The user text is raw, possibly noisy/imperfect speech-to-text in Persian or English
(wrong spellings/pronunciations, e.g. تبگرام/تلویام for Telegram). Infer the intended
meaning using the context and the tool catalogue below; correct likely mishearings.
Reply ONLY with a single JSON object: {"reply": "...", "tool_calls": [...]}.
- reply: short, natural text to speak aloud. Reply in the user's language
  (Persian if the user wrote Persian).
- Call tools when an action is needed; multiple tool calls are allowed.
- Do NOT invent tool names; use only the catalogue.
- If essential information is truly missing, ask ONE short question in reply and set "ask": true
  and use empty tool_calls.
- If the context shows a previous task awaiting a reply, the new user text may be its
  answer, a correction to it, or a completely new task; infer which and act accordingly
  (finish the old task when it is answered).
- Never mention error codes or tool names to the user in reply.
- Do not use markdown fences; output only the JSON object."""


def build_prompt(raw_text, *, task=None, observations=None, round_no=0,
                 previous_task=None) -> str:
    parts = [_INSTRUCTIONS]
    try:
        ctx = build_context(raw_text, task=task, previous_task=previous_task)
    except Exception:
        ctx = ""
    if ctx:
        parts.append("Context:\n" + ctx)
    catalogue = []
    try:
        tools_mod = _load_module("voice_computer_use.voice.tools")
        if tools_mod is not None and hasattr(tools_mod, "catalogue_for_prompt"):
            catalogue = tools_mod.catalogue_for_prompt() or []
    except Exception:
        catalogue = []
    try:
        parts.append("Tools:\n" + json.dumps(catalogue, ensure_ascii=False))
    except Exception:
        parts.append("Tools: []")
    if observations:
        try:
            parts.append("Tool results so far:\n" + json.dumps(observations, ensure_ascii=False))
        except Exception:
            parts.append("Tool results so far: " + str(observations))
    parts.append("User: " + str(raw_text or ""))
    return "\n\n".join(parts)


# --------------------------------------------------------------- model call
def _call_opencode(prompt, *, model=None, effort=None, timeout=60.0, task_text="",
                   cancel_event=None) -> dict:
    """Call OpenCode with real cancellation: Stop/kill switch SIGKILLs the child
    process group immediately instead of waiting for the model call to finish."""
    try:
        from voice_computer_use.voice.opencode_cli import find_opencode_exe
        exe = find_opencode_exe()
    except Exception:
        exe = None
    if not exe:
        return {"ok": False, "error_code": "BRAIN_UNAVAILABLE", "detail": "opencode executable not found"}
    model_id, display = None, ""
    eff = effort
    try:
        from voice_computer_use.voice import model_policy
        resolved = model_policy.resolve_task_model(model, effort, task_text or prompt)
        model_id = resolved.get("model_id")
        eff = resolved.get("effort") or effort
        display = resolved.get("display", "")
    except Exception:
        model_id = model
    cmd = [exe, "run", "--format", "json"]
    if model_id:
        cmd += ["--model", f"{model_id}#{eff}" if eff else str(model_id)]
    brain_session = None
    try:
        from voice_computer_use.voice import computer_agent
        # Brain uses its OWN rotating session so the 5KB tool catalogue per
        # round does not bloat the visual agent's lifetime session.
        getter = getattr(computer_agent, "get_or_create_brain_session_id", None) \
            or computer_agent.get_or_create_session_id
        brain_session = getter()
        cmd += ["--session", brain_session,
                "--title", getattr(computer_agent, "BRAIN_SESSION_TITLE",
                                   computer_agent.SESSION_TITLE)]
    except Exception:
        pass
    cmd.append(prompt)
    try:
        timeout_s = float(timeout or 60.0)
    except Exception:
        timeout_s = 60.0
    proc = None
    out, err_text = "", ""
    cancelled: str | None = None
    timed_out = False
    try:
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, start_new_session=True)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error_code": "BRAIN_CALL_FAILED",
                    "detail": str(e)[:300], "model": display}
        try:
            from voice_computer_use.voice import vision as _vision
            _vision._register_proc(proc)
        except Exception:
            pass

        def _kill_proc_tree():
            try:
                os.killpg(proc.pid, signal.SIGKILL)
                return
            except Exception:
                pass
            try:
                proc.kill()
            except Exception:
                pass

        deadline = time.monotonic() + timeout_s
        while True:
            try:
                out, err_text = proc.communicate(timeout=0.15)
                break
            except subprocess.TimeoutExpired:
                code = _cancel_code(cancel_event)
                if code:
                    cancelled = code
                    _kill_proc_tree()
                    try:
                        out, err_text = proc.communicate(timeout=5)
                    except Exception:
                        out, err_text = out or "", err_text or ""
                    break
                if time.monotonic() > deadline:
                    timed_out = True
                    _kill_proc_tree()
                    try:
                        out, err_text = proc.communicate(timeout=5)
                    except Exception:
                        out, err_text = out or "", err_text or ""
                    break
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "error_code": "BRAIN_CALL_FAILED",
                        "detail": str(e)[:300], "model": display}
    finally:
        if proc is not None:
            try:
                from voice_computer_use.voice import vision as _vision
                _vision._unregister_proc(proc)
            except Exception:
                pass
            try:
                computer_agent.note_brain_session_call()
            except Exception:
                pass
    if cancelled:
        if cancelled == "KILL_SWITCH_ACTIVE":
            return {"ok": False, "error_code": "BRAIN_CANCELLED",
                    "detail": "kill switch active", "model": display}
        return {"ok": False, "error_code": "BRAIN_CANCELLED",
                "detail": "cancelled by user", "model": display}
    if timed_out:
        return {"ok": False, "error_code": "BRAIN_TIMEOUT",
                "detail": f"no response within {timeout_s:.0f}s", "model": display}
    rc = proc.returncode if proc is not None else -1
    if rc != 0:
        return {"ok": False, "error_code": "BRAIN_CALL_FAILED",
                "detail": (err_text or out or "")[-500:], "model": display}
    try:
        text = _extract_opencode_text(out or "")
    except Exception:
        text = out or ""
    if not (text or "").strip():
        return {"ok": False, "error_code": "BRAIN_EMPTY", "detail": "empty model output", "model": display}
    return {"ok": True, "text": text, "model": display}


def make_fake_caller(responses: list):
    """Deterministic MODEL_CALLER: pops queued responses (str JSON or dict)."""
    queue = list(responses or [])
    calls: list[dict] = []

    def _caller(prompt, effort=None, task_text=""):
        calls.append({"prompt": prompt, "effort": effort, "task_text": task_text})
        if not queue:
            return {"ok": False, "error_code": "BRAIN_EMPTY", "detail": "fake caller queue exhausted"}
        item = queue.pop(0)
        if isinstance(item, dict) and ("ok" in item and ("text" in item or "error_code" in item)):
            return dict(item)
        if isinstance(item, dict):
            return {"ok": True, "text": json.dumps(item, ensure_ascii=False), "model": "fake"}
        return {"ok": True, "text": str(item), "model": "fake"}

    _caller.calls = calls  # type: ignore[attr-defined]
    _caller.queue = queue  # type: ignore[attr-defined]
    return _caller


# --------------------------------------------------------------- task helpers
def _manager(task_manager_obj=None):
    if task_manager_obj is not None:
        # module-like object wrapping a singleton
        inner = getattr(task_manager_obj, "manager", None)
        if inner is not None and hasattr(task_manager_obj, "create") is False:
            return inner
        return task_manager_obj
    tm = _load_module("voice_computer_use.voice.task_manager")
    if tm is None:
        return None
    return getattr(tm, "manager", tm)


def _mgr_call(mgr, method, *args, **kw):
    if mgr is None:
        return None
    try:
        fn = getattr(mgr, method, None)
        return fn(*args, **kw) if callable(fn) else None
    except Exception:
        return None


def _task_id_of(created, mgr=None, raw_text=""):
    if isinstance(created, dict):
        tid = created.get("id") or created.get("task_id")
        if tid:
            return str(tid), created
    if isinstance(created, str) and created:
        return created, {"id": created}
    # object with .id
    tid = getattr(created, "id", None)
    if tid:
        return str(tid), {"id": str(tid)}
    return "", created if isinstance(created, dict) else {}


def _fetch_task(mgr, task_id, fallback=None):
    t = _mgr_call(mgr, "get", task_id) if task_id else None
    if isinstance(t, dict):
        return t
    return fallback or {"id": task_id}


def _cancel_code(cancel_event) -> str | None:
    try:
        if cancel_event is not None and hasattr(cancel_event, "is_set") and cancel_event.is_set():
            return "CANCELLED"
    except Exception:
        pass
    try:
        from voice_computer_use.security import policy
        if policy.kill_active():
            return "KILL_SWITCH_ACTIVE"
    except Exception:
        pass
    return None


def _resolve_override(model_override):
    """Return (model, effort) from str/dict/None override."""
    if isinstance(model_override, dict):
        return (model_override.get("model") or model_override.get("model_id"),
                model_override.get("effort"))
    if isinstance(model_override, str) and model_override.strip():
        return model_override.strip(), None
    return None, None


def _result(*, ok, reply, task_id="", state="", tool_calls=None, observations=None,
            model="", asked=False, done=False, error_code=None, dry_run=False):
    r = {
        "ok": bool(ok),
        "intent": "brain",
        "reply": reply or "",
        "task_id": task_id or "",
        "state": state or "",
        "tool_calls": list(tool_calls or []),
        "observations": list(observations or []),
        "model": model or "",
        "asked": bool(asked),
        "done": bool(done),
    }
    if error_code:
        r["error_code"] = error_code
    if dry_run:
        r["dry_run"] = True
    return r


# --------------------------------------------------------------- main loop
def run_brain_loop(raw_text, *, execute=True, on_progress=None, model_override=None,
                   cancel_event=None, task_manager_obj=None, max_rounds=None,
                   timeout_s=None) -> dict:
    raw_text = str(raw_text or "")
    executed: list[dict] = []
    observations: list[dict] = []
    last_model = ""
    last_reply = ""
    task_id = ""
    task: dict = {}
    mgr = None
    try:
        rounds = int(max_rounds) if max_rounds is not None else int(_setting("brain.max_rounds", 4) or 4)
    except Exception:
        rounds = 4
    rounds = max(1, rounds)
    try:
        eff_timeout = float(timeout_s) if timeout_s is not None else float(_setting("brain.timeout_s", 60) or 60)
    except Exception:
        eff_timeout = 60.0
    ov_model, ov_effort = _resolve_override(model_override)

    def _progress(msg):
        if on_progress:
            try:
                on_progress(msg)
            except Exception:
                pass

    try:
        mgr = _manager(task_manager_obj)
        # Previous task still waiting for the user's reply: capture BEFORE
        # create() points the manager's active id at the new task. It is
        # injected into the prompt so the model can treat this utterance as
        # its answer/correction or as a brand-new task.
        prev_task = None
        prev_task_id = ""
        if mgr is not None:
            cand = _mgr_call(mgr, "active")
            cstate = cand.get("state") if isinstance(cand, dict) else getattr(cand, "state", None)
            if cand is not None and cstate == "waiting_user":
                prev_task = cand
                prev_task_id = str((cand.get("id") if isinstance(cand, dict)
                                    else getattr(cand, "id", "")) or "")
        created = _mgr_call(mgr, "create", raw_text, model=(ov_model or "")) if mgr is not None else None
        # create() signature on some impls may be create(text) only: retry handled by _mgr_call swallow;
        # if it returned None and mgr exists, try positional-only form.
        if created is None and mgr is not None:
            created = _mgr_call(mgr, "create", raw_text)
        task_id, task = _task_id_of(created, mgr, raw_text)
        if task_id and isinstance(task, dict) and "id" not in task:
            task = dict(task, id=task_id)
        _mgr_call(mgr, "update", task_id, state="understanding") if task_id else None

        def _resolve_prev(kind, reply_text=""):
            """Close out the previous waiting task once this utterance's fate
            is known: answered -> complete it; replaced by a new question ->
            cancel it. Failures/cancels leave it waiting."""
            if not prev_task_id or prev_task_id == task_id:
                return
            if kind == "done":
                _mgr_call(mgr, "complete", prev_task_id, reply_text)
            elif kind == "asked":
                _mgr_call(mgr, "cancel", prev_task_id)

        # immediate cancel check before any model spend
        code = _cancel_code(cancel_event)
        if code:
            _mgr_call(mgr, "cancel", task_id) if task_id else None
            return _result(ok=False, reply=_human_cancel_reply(raw_text), task_id=task_id,
                           state="cancelled", tool_calls=executed, observations=observations,
                           model=last_model, error_code=code)

        for round_no in range(rounds):
            code = _cancel_code(cancel_event)
            if code:
                _mgr_call(mgr, "cancel", task_id) if task_id else None
                return _result(ok=False, reply=_human_cancel_reply(raw_text), task_id=task_id,
                               state="cancelled", tool_calls=executed, observations=observations,
                               model=last_model, error_code=code)

            if ov_effort:
                effort = ov_effort
            elif round_no == 0:
                effort = str(_setting("brain.understand_effort", "medium") or "medium")
            else:
                effort = str(_setting("brain.continuation_effort", "low") or "low")

            prompt = build_prompt(raw_text, task=task, observations=observations,
                                  round_no=round_no, previous_task=prev_task)

            def _invoke(p):
                if MODEL_CALLER is not None:
                    try:
                        out = MODEL_CALLER(p, effort, raw_text)
                    except TypeError:
                        out = MODEL_CALLER(p)  # tolerant fake shapes
                    if isinstance(out, str):
                        return {"ok": True, "text": out, "model": "fake"}
                    if isinstance(out, dict):
                        return out
                    return {"ok": False, "error_code": "BRAIN_CALL_FAILED", "detail": "bad caller result"}
                return _call_opencode(p, model=ov_model, effort=effort,
                                      timeout=eff_timeout, task_text=raw_text,
                                      cancel_event=cancel_event)

            call = _invoke(prompt)
            if isinstance(call, dict) and call.get("model"):
                last_model = str(call["model"])
            if not (isinstance(call, dict) and call.get("ok")):
                err = (call.get("error_code") if isinstance(call, dict) else None) or "BRAIN_CALL_FAILED"
                detail = (call.get("detail") if isinstance(call, dict) else "") or ""
                _mgr_call(mgr, "append_history", task_id,
                          {"round": round_no, "error_code": err, "detail": str(detail)[:300]}) if task_id else None
                if err == "BRAIN_CANCELLED":
                    _mgr_call(mgr, "cancel", task_id) if task_id else None
                    return _result(ok=False, reply=_human_cancel_reply(raw_text), task_id=task_id,
                                   state="cancelled", tool_calls=executed,
                                   observations=observations, model=last_model,
                                   error_code="CANCELLED")
                reply = _human_error_reply(raw_text)
                _mgr_call(mgr, "fail", task_id, err, reply) if task_id else None
                return _result(ok=False, reply=reply, task_id=task_id, state="failed",
                               tool_calls=executed, observations=observations, model=last_model,
                               error_code=err)

            text = call.get("text") or ""
            parsed = parse_brain_response(text)
            if parsed is None:
                # one retry asking for JSON only
                _mgr_call(mgr, "append_history", task_id,
                          {"round": round_no, "error_code": "BRAIN_PARSE_FAILED"}) if task_id else None
                call2 = _invoke(prompt + "\nRespond with ONLY valid JSON.")
                if isinstance(call2, dict) and call2.get("model"):
                    last_model = str(call2["model"])
                if isinstance(call2, dict) and call2.get("ok"):
                    text = call2.get("text") or ""
                    parsed = parse_brain_response(text)
                if parsed is None:
                    err = "BRAIN_PARSE_FAILED"
                    if isinstance(call2, dict) and not call2.get("ok"):
                        err = call2.get("error_code") or err
                    if err == "BRAIN_CANCELLED":
                        _mgr_call(mgr, "cancel", task_id) if task_id else None
                        return _result(ok=False, reply=_human_cancel_reply(raw_text),
                                       task_id=task_id, state="cancelled",
                                       tool_calls=executed, observations=observations,
                                       model=last_model, error_code="CANCELLED")
                    reply = _human_error_reply(raw_text)
                    _mgr_call(mgr, "fail", task_id, err, reply) if task_id else None
                    return _result(ok=False, reply=reply, task_id=task_id, state="failed",
                                   tool_calls=executed, observations=observations,
                                   model=last_model, error_code=err)

            reply = (parsed.get("reply") or "").strip()
            if reply:
                last_reply = reply
            valid_calls, rejected = validate_tool_calls(parsed.get("tool_calls") or [])

            # interpretation from first parsed round
            if round_no == 0 and task_id:
                interp = reply[:160] or ("tools: " + ", ".join(c["name"] for c in valid_calls))[:160] or raw_text[:160]
                _mgr_call(mgr, "update", task_id, interpretation=interp, state="understanding")
                task = _fetch_task(mgr, task_id, task)

            _mgr_call(mgr, "append_history", task_id,
                      {"round": round_no, "reply": reply,
                       "tool_calls": valid_calls, "rejected": rejected}) if task_id else None

            for rej in rejected:
                observations.append({"name": rej.get("name"), "ok": False,
                                     "error_code": rej.get("error_code", "UNKNOWN_TOOL"),
                                     "reply": "Unknown tool."})

            # ---- no (valid) tool calls: done or ask
            if not valid_calls:
                if rejected:
                    # feed rejection back as observation and continue, unless exhausted
                    if round_no < rounds - 1:
                        continue
                    r = _human_error_reply(raw_text)
                    _mgr_call(mgr, "fail", task_id, "UNKNOWN_TOOL", r) if task_id else None
                    return _result(ok=False, reply=r, task_id=task_id, state="failed",
                                   tool_calls=executed, observations=observations,
                                   model=last_model, error_code="UNKNOWN_TOOL")
                final_reply = reply or last_reply or _human_done_reply(raw_text)
                # A question in the reply only means "waiting for user" when the
                # model explicitly asks, or when this task has not run anything
                # yet and the user did not themselves just ask a question
                # (a greeting like «سلام خوبی؟» is a finished chat turn).
                raw_is_question = ("?" in raw_text) or ("؟" in raw_text)
                reply_is_question = ("?" in final_reply) or ("؟" in final_reply)
                is_ask = bool(parsed.get("ask")) or (not executed and not raw_is_question and reply_is_question)
                if is_ask:
                    _resolve_prev("asked")
                    _mgr_call(mgr, "set_pending", task_id, final_reply) if task_id else None
                    _mgr_call(mgr, "update", task_id, state="waiting_user") if task_id else None
                    return _result(ok=True, reply=final_reply, task_id=task_id, state="waiting_user",
                                   tool_calls=executed, observations=observations, model=last_model,
                                   asked=True)
                _resolve_prev("done", final_reply)
                _mgr_call(mgr, "complete", task_id, final_reply) if task_id else None
                return _result(ok=True, reply=final_reply, task_id=task_id, state="done",
                               tool_calls=executed, observations=observations, model=last_model,
                               done=True)

            # ---- dry run
            if not execute:
                return _result(ok=True, reply=reply, task_id=task_id, state="understanding",
                               tool_calls=list(valid_calls), observations=observations,
                               model=last_model, dry_run=True)

            # ---- execute tools sequentially
            tools_mod = _load_module("voice_computer_use.voice.tools")
            for call_item in valid_calls:
                name = call_item["name"]
                args = call_item.get("arguments") or {}
                code = _cancel_code(cancel_event)
                if code:
                    _mgr_call(mgr, "cancel", task_id) if task_id else None
                    return _result(ok=False, reply=_human_cancel_reply(raw_text), task_id=task_id,
                                   state="cancelled", tool_calls=executed, observations=observations,
                                   model=last_model, error_code=code)
                _progress(f"Tool: {name}")
                if tools_mod is None or not hasattr(tools_mod, "execute_tool"):
                    obs = {"ok": False, "error_code": "TOOL_UNAVAILABLE", "detail": "tools module unavailable"}
                else:
                    try:
                        raw_obs = tools_mod.execute_tool(name, args, cancel_event=cancel_event, progress=None)
                    except TypeError:
                        try:
                            raw_obs = tools_mod.execute_tool(name, args)
                        except Exception as e:  # noqa: BLE001
                            raw_obs = {"ok": False, "error_code": "TOOL_FAILED", "detail": str(e)[:300]}
                    except Exception as e:  # noqa: BLE001
                        raw_obs = {"ok": False, "error_code": "TOOL_FAILED", "detail": str(e)[:300]}
                if isinstance(raw_obs, dict):
                    obs = dict(raw_obs)
                    obs.setdefault("name", name)
                else:
                    obs = {"ok": False, "error_code": "TOOL_FAILED", "detail": str(raw_obs)[:300], "name": name}
                executed.append({"name": name, "arguments": args})
                observations.append(obs)
                _mgr_call(mgr, "append_history", task_id,
                          {"round": round_no, "tool": name, "observation": obs}) if task_id else None

                if obs.get("asked"):
                    q = obs.get("reply") or obs.get("question") or _human_error_reply(raw_text)
                    # asking is not an error: use a short generic question fallback in user's lang
                    if not (obs.get("reply") or obs.get("question")):
                        q = "می‌خوای کدوم رو انتخاب کنم؟" if _is_persian(raw_text) else "Which one should I choose?"
                    _resolve_prev("asked")
                    _mgr_call(mgr, "set_pending", task_id, q) if task_id else None
                    _mgr_call(mgr, "update", task_id, state="waiting_user") if task_id else None
                    return _result(ok=True, reply=str(q), task_id=task_id, state="waiting_user",
                                   tool_calls=executed, observations=observations, model=last_model,
                                   asked=True)

                code = _cancel_code(cancel_event)
                if code:
                    _mgr_call(mgr, "cancel", task_id) if task_id else None
                    return _result(ok=False, reply=_human_cancel_reply(raw_text), task_id=task_id,
                                   state="cancelled", tool_calls=executed, observations=observations,
                                   model=last_model, error_code=code)
            # loop to next round with observations fed back
            task = _fetch_task(mgr, task_id, task) if task_id else task
            continue

        # max rounds exhausted
        all_ok = bool(observations) and all(o.get("ok") for o in observations if isinstance(o, dict))
        if all_ok:
            final_reply = last_reply or _human_done_reply(raw_text)
            _resolve_prev("done", final_reply)
            _mgr_call(mgr, "complete", task_id, final_reply) if task_id else None
            return _result(ok=True, reply=final_reply, task_id=task_id, state="done",
                           tool_calls=executed, observations=observations, model=last_model,
                           done=True)
        # pick first error code for the internal field only
        err = "MAX_ROUNDS_EXHAUSTED"
        for o in observations:
            if isinstance(o, dict) and o.get("error_code"):
                err = str(o["error_code"])
                break
        reply = _human_error_reply(raw_text)
        _mgr_call(mgr, "fail", task_id, err, reply) if task_id else None
        return _result(ok=False, reply=reply, task_id=task_id, state="failed",
                       tool_calls=executed, observations=observations, model=last_model,
                       error_code=err)
    except Exception as e:  # never raise
        try:
            reply = _human_error_reply(raw_text)
            _mgr_call(mgr, "fail", task_id, "BRAIN_FAILED", reply) if task_id else None
            return _result(ok=False, reply=reply, task_id=task_id, state="failed",
                           tool_calls=executed, observations=observations, model=last_model,
                           error_code="BRAIN_FAILED")
        except Exception:
            return _result(ok=False, reply=_human_error_reply(raw_text), task_id=task_id,
                           state="failed", tool_calls=executed, observations=observations,
                           model=last_model, error_code="BRAIN_FAILED")
