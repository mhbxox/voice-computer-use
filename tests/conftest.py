import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@pytest.fixture(autouse=True)
def _isolate_assistant_state(tmp_path, monkeypatch):
    """Keep tests from reading/writing the real user config or memory."""
    from voice_computer_use.config import settings as S
    monkeypatch.setattr(S, "CONFIG_PATH", tmp_path / "assistant.json")
    S._CACHE = None
    monkeypatch.setenv("VOICE_MEMORY_PATH", str(tmp_path / "conversation.json"))
    monkeypatch.setenv("VOICE_LONGTERM_MEMORY_PATH", str(tmp_path / "longterm_memory.json"))
    # Legacy routing stays the default for the pre-brain test suite; brain
    # tests opt in by setting VOICE_BRAIN_MODE=llm (or settings brain.mode).
    monkeypatch.setenv("VOICE_BRAIN_MODE", "legacy")
    try:
        from voice_computer_use.voice import orchestrator as o
        o._PENDING_OVERRIDE = None
        o._PENDING_AGENT = None
        o._ACTIVE_TASK_KIND = None
        o._ACTIVE_CANCEL.clear()
    except Exception:
        pass
    try:
        from voice_computer_use.voice import memory
        memory.clear()
    except Exception:
        pass
    try:
        from voice_computer_use.voice import task_manager as _tm
        _tm.reset_for_tests()
    except Exception:
        pass
    monkeypatch.setenv("VOICE_AGENT_SESSION_PATH", str(tmp_path / "agent_session.json"))
    try:
        from voice_computer_use.voice import computer_agent as ca
        ca._LIFETIME_SESSION_ID = None
    except Exception:
        pass
    yield
    S._CACHE = None
    try:
        from voice_computer_use.voice import computer_agent as ca
        ca._LIFETIME_SESSION_ID = None
    except Exception:
        pass
