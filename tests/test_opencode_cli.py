"""Tests for reliable OpenCode CLI discovery (GUI PATH regression)."""
from pathlib import Path
import subprocess

from voice_computer_use.voice import computer_agent as ca
from voice_computer_use.voice import opencode_cli


def _make_exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _isolate(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("VOICE_OPENCODE_BIN", raising=False)
    monkeypatch.delenv("OPENCODE_BIN", raising=False)
    monkeypatch.setattr(opencode_cli.shutil, "which", lambda name: None)


def test_find_opencode_prefers_canonical_home_over_wrong_path(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    real = _make_exe(tmp_path / ".opencode" / "bin" / "opencode")
    _make_exe(tmp_path / ".local" / "bin" / "opencode")
    # Simulate a launcher whose PATH exposes an unrelated /usr/bin/opencode.
    monkeypatch.setattr(opencode_cli.shutil, "which",
                        lambda name: "/usr/bin/opencode")
    assert opencode_cli.find_opencode_exe() == str(real)


def test_find_opencode_env_overrides_win(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    _make_exe(tmp_path / ".opencode" / "bin" / "opencode")
    first = _make_exe(tmp_path / "custom" / "one")
    second = _make_exe(tmp_path / "custom" / "two")
    monkeypatch.setenv("OPENCODE_BIN", str(second))
    monkeypatch.setenv("VOICE_OPENCODE_BIN", str(first))
    assert opencode_cli.find_opencode_exe() == str(first)
    monkeypatch.delenv("VOICE_OPENCODE_BIN")
    assert opencode_cli.find_opencode_exe() == str(second)


def test_find_opencode_ignores_non_executable_override(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    bad = tmp_path / "not-exec"
    bad.write_text("x", encoding="utf-8")
    monkeypatch.setenv("VOICE_OPENCODE_BIN", str(bad))
    assert opencode_cli.find_opencode_exe() is None


def test_find_opencode_falls_back_to_local_bin_then_which(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    local = _make_exe(tmp_path / ".local" / "bin" / "opencode")
    assert opencode_cli.find_opencode_exe() == str(local)
    monkeypatch.setattr(opencode_cli.shutil, "which",
                        lambda name: "/opt/opencode/opencode")
    assert opencode_cli.find_opencode_exe() == str(local)
    local.unlink()
    assert opencode_cli.find_opencode_exe() == "/opt/opencode/opencode"


def test_find_opencode_none_when_missing(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    assert opencode_cli.find_opencode_exe() is None


def test_delete_session_uses_resolved_binary(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd

        class R:
            returncode = 0
        return R()

    monkeypatch.setattr(ca, "find_opencode_exe",
                        lambda: "/home/u/.opencode/bin/opencode")
    monkeypatch.setattr(ca.subprocess, "run", fake_run)
    assert ca._delete_opencode_session("ses_test") is True
    assert seen["cmd"][:2] == ["/home/u/.opencode/bin/opencode", "session"]


def test_launch_panel_exports_opencode_bin_path():
    path = Path(__file__).resolve().parents[1] / "scripts" / "launch_panel.sh"
    text = path.read_text(encoding="utf-8")
    assert 'export PATH="$HOME/.opencode/bin:' in text
    subprocess.run(["bash", "-n", str(path)], check=True)
