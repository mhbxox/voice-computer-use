"""Micro-agent client: Minico via llama-server with dynamic GBNF grammar over valid refs."""
from __future__ import annotations

import os
import httpx

LLAMA_URL = os.environ.get("MICRO_LLAMA_URL", "http://127.0.0.1:8089")


def build_grammar(refs: list[str]) -> str:
    alts = " | ".join(f'"{r}"' for r in refs)
    return f'root ::= {alts} | "NONE"\n'


def select_ref(intent: str, candidates: list[dict], timeout: float = 10.0) -> dict:
    """candidates: [{ref, role, name}] -> constrained choice via llama-server /completion."""
    refs = [c["ref"] for c in candidates]
    if not refs:
        return {"ok": False, "error_code": "NO_CANDIDATES"}
    listing = "\n".join(f'{c["ref"]} {c["role"]} {c["name"]!r}' for c in candidates)
    prompt = (
        "You are a UI element picker. Reply with ONLY one ref id from the list, nothing else.\n"
        f"Elements:\n{listing}\nIntent: {intent}\nRef:"
    )
    grammar = build_grammar(refs)
    try:
        r = httpx.post(f"{LLAMA_URL}/completion",
                       json={"prompt": prompt, "grammar": grammar, "n_predict": 8,
                             "temperature": 0.0, "cache_prompt": True},
                       timeout=timeout)
        r.raise_for_status()
        data = r.json()
    except Exception as e:
        return {"ok": False, "error_code": "MICRO_UNAVAILABLE", "detail": str(e)[:200]}
    content = (data.get("content") or "").strip()
    timings = data.get("timings") or {}
    if content == "NONE" or content not in refs:
        return {"ok": False, "error_code": "MICRO_NONE", "raw": content,
                "latency_ms": round((timings.get("predicted_ms") or 0) + (timings.get("prompt_ms") or 0), 1)}
    return {"ok": True, "selected_ref": content, "grammar_enforced": True,
            "latency_ms": round((timings.get("predicted_ms") or 0) + (timings.get("prompt_ms") or 0), 1),
            "prompt_ms": timings.get("prompt_ms"), "predicted_ms": timings.get("predicted_ms")}
