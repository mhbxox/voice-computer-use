import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voice_computer_use.observation.atspi_worker import prune, resolve
from voice_computer_use.security import policy as pol


def fake_tree():
    return {
        "role": "frame", "name": "Win", "states": [], "actions": [], "path": (), "depth": 0,
        "children": [
            {"role": "entry", "name": "Search", "states": ["focused"], "actions": [], "path": (0,), "depth": 1, "children": []},
            {"role": "push button", "name": "Save", "states": [], "actions": ["click"], "path": (1,), "depth": 1, "children": []},
            {"role": "password text", "name": "secret123", "states": [], "actions": [], "path": (2,), "depth": 1, "children": []},
            {"role": "panel", "name": "", "states": [], "actions": [], "path": (3,), "depth": 1, "children": [
                {"role": "link", "name": "Docs", "states": [], "actions": ["jump"], "path": (3, 0), "depth": 2, "children": []},
            ]},
        ],
    }


def test_pruner_assigns_refs_and_redacts():
    kept, lines = prune(fake_tree())
    text = "\n".join(lines)
    assert "[e1] entry 'Search'" in text
    assert "[REDACTED]" in text and "secret123" not in text
    assert any(k["name"] == "Docs" for k in kept)
    assert all(k["ref"].startswith("e") for k in kept)


def test_app_allowed_and_hard_deny():
    p = {"allow": ["brave", "telegram"], "hard_deny": ["keepassxc", "zenity"]}
    assert pol.app_allowed("Brave Browser", p)
    assert not pol.app_allowed("KeePassXC", p)
    assert not pol.app_allowed("Totem", p)  # deny by default when allowlist non-empty


def test_write_path_roots(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    p = {"allowed_write_roots": ["~/Documents/opencode"]}
    assert pol.write_path_allowed(tmp_path / "Documents/opencode/x.md", p)
    assert not pol.write_path_allowed(tmp_path / "Documents/other/x.md", p)
    assert not pol.write_path_allowed("/etc/passwd", p)
