"""Tests for the Telegram TinyASR STT engine and faster-whisper fallback."""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from voice_computer_use.voice import stt


def _fake_cli(tmp_path: Path) -> str:
    cli = tmp_path / "audiocpp_cli"
    cli.write_text("#!/bin/sh\nexit 0\n")
    cli.chmod(0o755)
    return str(cli)


def _fake_model(tmp_path: Path) -> str:
    model = tmp_path / "tinyasr-en-fa-q4_0.gguf"
    model.write_bytes(b"fake gguf")
    return str(model)


def _setup_tinyasr(tmp_path, monkeypatch):
    cli = _fake_cli(tmp_path)
    model = _fake_model(tmp_path)
    monkeypatch.setenv("TINYASR_CLI", cli)
    monkeypatch.setenv("TINYASR_MODEL", model)
    monkeypatch.delenv("STT_ENGINE", raising=False)
    monkeypatch.delenv("VOICE_STT_ENGINE", raising=False)
    return cli, model


def test_parse_tinyasr_output_uses_last_text_output_line():
    out = "speech_segments=[{\"text\":\"x\"}]\nfoo_text_output=ignore\ntext_output=سلام دنیا\n"
    assert stt._parse_tinyasr_output(out) == "سلام دنیا"
    # Last text_output line wins.
    assert stt._parse_tinyasr_output("text_output=first\ntext_output=second\n") == "second"
    assert stt._parse_tinyasr_output("") == ""
    assert stt._parse_tinyasr_output("no output marker") == ""


@pytest.mark.parametrize("lang,expected", [
    (None, "fa"), ("auto", "fa"), ("", "fa"), ("fa", "fa"), ("fa-IR", "fa"),
    ("per", "fa"), ("persian", "fa"), ("en", "en"), ("en-US", "en"),
    ("english", "en"), ("de", "fa"),
])
def test_tinyasr_language_mapping(lang, expected):
    assert stt._tinyasr_language(lang) == expected


def test_tinyasr_env_availability(tmp_path, monkeypatch):
    cli, model = _setup_tinyasr(tmp_path, monkeypatch)
    assert stt.tinyasr_cli() == cli
    assert str(stt.tinyasr_model()) == model
    assert stt.tinyasr_available() is True
    assert stt._use_tinyasr() is True

    monkeypatch.setenv("TINYASR_MODEL", str(tmp_path / "missing.gguf"))
    assert stt.tinyasr_model() is None
    assert stt.tinyasr_available() is False

    monkeypatch.setenv("TINYASR_CLI", str(tmp_path / "nope"))
    monkeypatch.setenv("TINYASR_MODEL", model)
    assert stt.tinyasr_cli() is None
    assert stt.tinyasr_available() is False


def test_engine_selection_env_overrides(tmp_path, monkeypatch):
    _setup_tinyasr(tmp_path, monkeypatch)
    monkeypatch.setenv("STT_ENGINE", "whisper")
    assert stt._use_tinyasr() is False
    monkeypatch.setenv("STT_ENGINE", "auto")
    assert stt._use_tinyasr() is True
    monkeypatch.delenv("STT_ENGINE")
    monkeypatch.setenv("VOICE_STT_ENGINE", "faster-whisper")
    assert stt._use_tinyasr() is False


def test_transcribe_wav_uses_tinyasr_command_and_returns_persian(tmp_path, monkeypatch):
    cli, model = _setup_tinyasr(tmp_path, monkeypatch)
    monkeypatch.setenv("TINYASR_BACKEND", "cpu")
    monkeypatch.setenv("TINYASR_THREADS", "3")
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(
            cmd, 0,
            stdout="speech_segments=[]\ntext_output=تلگرام رو ببند\n",
            stderr="verbose log\n",
        )

    monkeypatch.setattr(stt.subprocess, "run", fake_run)
    called = {"whisper": False}
    monkeypatch.setattr(stt, "_transcribe_whisper",
                        lambda path, lang: called.__setitem__("whisper", True) or ("", "fa", "cpu"))
    r = stt.transcribe_wav("/tmp/opencode/fake.wav", language="auto")
    assert r["ok"] is True
    assert r["text"] == "تلگرام رو ببند"
    assert r["language"] == "fa"
    assert r["device"] == "cpu"
    assert r["engine"] == "tinyasr"
    assert r["model"] == "tinyasr-en-fa-q4_0"
    assert called["whisper"] is False
    cmd = captured["cmd"]
    assert cmd[:2] == [cli, "--task"]
    assert cmd[cmd.index("--task") + 1] == "asr"
    assert cmd[cmd.index("--family") + 1] == "tinyasr"
    assert cmd[cmd.index("--model") + 1] == model
    assert cmd[cmd.index("--backend") + 1] == "cpu"
    assert cmd[cmd.index("--threads") + 1] == "3"
    assert cmd[cmd.index("--audio") + 1] == "/tmp/opencode/fake.wav"
    assert cmd[cmd.index("--language") + 1] == "fa"
    assert captured["kwargs"]["timeout"] == 60.0
    assert captured["kwargs"]["start_new_session"] is True
    assert captured["kwargs"]["capture_output"] is True


def test_transcribe_wav_tinyasr_english_language(tmp_path, monkeypatch):
    _setup_tinyasr(tmp_path, monkeypatch)
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout="text_output=open telegram\n", stderr="")

    monkeypatch.setattr(stt.subprocess, "run", fake_run)
    r = stt.transcribe_wav("/tmp/opencode/fake.wav", language="en-US")
    assert r["ok"] and r["text"] == "open telegram" and r["language"] == "en"
    assert captured["cmd"][captured["cmd"].index("--language") + 1] == "en"


def test_transcribe_wav_empty_tinyasr_does_not_fallback(tmp_path, monkeypatch):
    _setup_tinyasr(tmp_path, monkeypatch)
    monkeypatch.setattr(stt.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, stdout="speech_segments=[]\ntext_output=\n", stderr=""))
    called = {"whisper": False}
    monkeypatch.setattr(stt, "_transcribe_whisper",
                        lambda path, lang: called.__setitem__("whisper", True) or ("fallback", "fa", "cpu"))
    r = stt.transcribe_wav("/tmp/opencode/fake.wav")
    assert r["ok"] is False and r["text"] == "" and r["engine"] == "tinyasr"
    assert called["whisper"] is False


def test_transcribe_wav_falls_back_to_whisper_on_tinyasr_error(tmp_path, monkeypatch):
    _setup_tinyasr(tmp_path, monkeypatch)

    def boom(*args, **kwargs):
        raise RuntimeError("TinyASR failed: boom")

    monkeypatch.setattr(stt, "_transcribe_tinyasr", boom)
    monkeypatch.setattr(stt, "_transcribe_whisper", lambda path, lang: ("fallback text", "fa", "cpu"))
    r = stt.transcribe_wav("/tmp/opencode/fake.wav", language="fa")
    assert r["ok"] is True
    assert r["text"] == "fallback text"
    assert r["engine"] == "whisper"
    assert r["model"] == stt.MODEL_ID
    assert r["device"] == "cpu"


def test_transcribe_wav_whisper_engine_skips_tinyasr(tmp_path, monkeypatch):
    _setup_tinyasr(tmp_path, monkeypatch)
    monkeypatch.setenv("STT_ENGINE", "whisper")
    called = {"tiny": False, "whisper": False}

    def tiny(*a, **k):
        called["tiny"] = True
        raise AssertionError("TinyASR should not run")

    def whisper(path, lang):
        called["whisper"] = True
        return ("whisper text", "fa", "cpu")

    monkeypatch.setattr(stt, "_transcribe_tinyasr", tiny)
    monkeypatch.setattr(stt, "_transcribe_whisper", whisper)
    r = stt.transcribe_wav("/tmp/opencode/fake.wav")
    assert r["text"] == "whisper text" and r["engine"] == "whisper"
    assert called == {"tiny": False, "whisper": True}


def test_transcribe_tinyasr_nonzero_exit_reports_stderr(tmp_path, monkeypatch):
    _setup_tinyasr(tmp_path, monkeypatch)
    monkeypatch.setattr(stt.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 2, stdout="", stderr="repack line\nTinyASR does not detect the language\n"))
    with pytest.raises(RuntimeError, match="TinyASR does not detect the language"):
        stt._transcribe_tinyasr("/tmp/opencode/fake.wav", "fa")


def test_transcribe_tinyasr_timeout(tmp_path, monkeypatch):
    _setup_tinyasr(tmp_path, monkeypatch)
    monkeypatch.setenv("TINYASR_TIMEOUT_S", "0.5")

    def timeout(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(stt.subprocess, "run", timeout)
    with pytest.raises(RuntimeError, match="timed out after 0.5s"):
        stt._transcribe_tinyasr("/tmp/opencode/fake.wav", "fa")


def test_transcribe_tinyasr_missing_cli_or_model_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("TINYASR_CLI", str(tmp_path / "missing-cli"))
    monkeypatch.setenv("TINYASR_MODEL", str(tmp_path / "missing.gguf"))
    with pytest.raises(RuntimeError, match="CLI or model not found"):
        stt._transcribe_tinyasr("/tmp/opencode/fake.wav", "fa")


def test_tinyasr_latency_present(tmp_path, monkeypatch):
    _setup_tinyasr(tmp_path, monkeypatch)
    monkeypatch.setattr(stt.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, stdout="text_output=سلام\n", stderr=""))
    t0 = time.monotonic()
    r = stt.transcribe_wav("/tmp/opencode/fake.wav")
    assert time.monotonic() - t0 < 1.0
    assert isinstance(r["latency_s"], float) and r["latency_s"] >= 0.0
