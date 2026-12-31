import json

import pytest

from voice_computer_use.voice import memory_store as ms


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    p = tmp_path / "sub" / "mem.json"
    monkeypatch.setenv("VOICE_LONGTERM_MEMORY_PATH", str(p))
    return p


def test_path_env_and_default(monkeypatch, tmp_path):
    monkeypatch.setenv("VOICE_LONGTERM_MEMORY_PATH", str(tmp_path / "x.json"))
    assert ms.memory_path() == tmp_path / "x.json"
    monkeypatch.delenv("VOICE_LONGTERM_MEMORY_PATH", raising=False)
    assert ms.memory_path().name == "longterm_memory.json"
    # no side effect at import / path call
    assert not ms.memory_path().exists()


def test_remember_get_upsert_case_insensitive(mem):
    assert ms.remember("City", "Tehran")["ok"] is True
    assert ms.get("city") == "Tehran"
    assert ms.get(" CITY ") == "Tehran"
    r = ms.remember("city", "Shiraz")
    assert r == {"ok": True, "key": "city"}
    assert ms.get("City") == "Shiraz"
    assert len(ms.read_all()) == 1


def test_forget_and_clear(mem):
    ms.remember("a", "1")
    ms.remember("b", "2")
    assert ms.forget("A") == {"ok": True, "forgotten": True}
    assert ms.get("a") is None
    assert ms.forget("missing") == {"ok": True, "forgotten": False}
    assert ms.clear() == {"ok": True, "cleared": 1}
    assert ms.read_all() == []
    assert ms.clear() == {"ok": True, "cleared": 0}


def test_empty_validation(mem):
    assert ms.remember("", "v")["ok"] is False
    assert ms.remember("k", "")["ok"] is False
    assert ms.remember("  ", "v")["ok"] is False


@pytest.mark.parametrize("key,value", [
    ("password", "x"),
    ("my_token", "x"),
    ("api_key_main", "x"),
    ("secret_note", "x"),
    ("رمز عبور", "x"),
    ("normal", "password=hunter2"),
    ("normal2", "token=abc123"),
])
def test_secret_rejection(mem, key, value):
    r = ms.remember(key, value)
    assert r == {"ok": False, "error_code": "SECRET_NOT_STORED"}
    assert ms.get(key) is None


def test_corrupt_file(mem):
    mem.parent.mkdir(parents=True, exist_ok=True)
    mem.write_text("{ not json !!!", encoding="utf-8")
    assert ms.read_all() == []
    assert ms.get("anything") is None
    assert ms.format_for_prompt() == ""
    # remember recovers by overwriting corrupt file
    assert ms.remember("k", "v")["ok"] is True
    assert ms.get("k") == "v"
    data = json.loads(mem.read_text(encoding="utf-8"))
    assert data[0]["key"] == "k"


def test_truncation_and_format(mem):
    ms.remember("k" * 100, "v" * 600)
    entries = ms.read_all()
    assert len(entries[0]["key"]) == 80
    assert len(entries[0]["value"]) == 500
    for i in range(5):
        ms.remember(f"key{i}", "x" * 400)
    text = ms.format_for_prompt(max_chars=200)
    assert len(text) <= 200
    assert text.startswith("-")
    assert ms.format_for_prompt(max_chars=10000).count("- key") >= 1


def test_read_all_max_entries(mem):
    for i in range(5):
        ms.remember(f"k{i}", str(i))
    assert len(ms.read_all(max_entries=2)) == 2
    assert ms.read_all(max_entries=2)[-1]["key"] == "k4"
    assert len(ms.read_all()) == 5


def test_persists_entry_shape(mem):
    ms.remember("editor", "vim", source="brain")
    e = ms.read_all()[0]
    assert set(e) >= {"key", "value", "updated_at", "source"}
    assert isinstance(e["updated_at"], float)
    assert e["source"] == "brain"
