import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "install_cosmic_f9.sh"
CFG_REL = ".config/cosmic/com.system76.CosmicSettings.Shortcuts/v1/custom"


def run_install(home: Path, extra_env=None):
    env = dict(os.environ)
    env["HOME"] = str(home)
    env.pop("STOP_COMBO", None)
    env.pop("KILL_COMBO", None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        ["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=True
    )


def cfg_path(home: Path) -> Path:
    return home / CFG_REL


def entries(text):
    pat = re.compile(
        r'modifiers\s*:\s*\[([^\]]*)\]\s*,\s*key\s*:\s*"([^"]*)".*?\)\s*:\s*Spawn\("([^"]*)"\)',
        re.S,
    )
    return [(m.group(1), m.group(2), m.group(3)) for m in pat.finditer(text)]


def test_bash_n():
    for name in ("install_cosmic_f9.sh", "panel_stop_hotkey.sh", "panel_force_kill_hotkey.sh"):
        subprocess.run(["bash", "-n", str(ROOT / "scripts" / name)], check=True)


def test_fresh_install_and_idempotent(tmp_path):
    run_install(tmp_path)
    cfg = cfg_path(tmp_path)
    text = cfg.read_text()
    assert text.rstrip().endswith("}")
    assert text.count("{") == text.count("}")
    found = entries(text)
    by_key = {(mods.strip(), key): target for mods, key, target in found}
    keys = [k for _, k, _ in found]
    assert len(keys) == len(set((m, k) for m, k, _ in found)), "duplicate entries"
    assert by_key[("", "F9")] == str(ROOT / "scripts" / "panel_hotkey.sh")
    assert by_key[("", "F8")] == str(ROOT / "scripts" / "panel_move_hotkey.sh")
    stop = [t for m, k, t in found if k == "s" and {x.strip() for x in m.split(",")} == {"Ctrl", "Alt", "Shift"}]
    kill = [t for m, k, t in found if k == "k" and {x.strip() for x in m.split(",")} == {"Ctrl", "Alt", "Shift"}]
    assert stop == [str(ROOT / "scripts" / "panel_stop_hotkey.sh")]
    kill_target = str(ROOT / "scripts" / "panel_force_kill_hotkey.sh")
    assert kill == [kill_target]
    assert 'Some("Voice Panel: stop / cancel task")' in text
    assert 'Some("Voice Panel: force kill panel")' in text
    backups = list(cfg.parent.glob("custom.bak-*"))
    assert backups, "backup not created"

    first = text
    run_install(tmp_path)
    text2 = cfg.read_text()
    assert text2 == first
    assert len(entries(text2)) == len(found)


def test_conflicting_binding_preserved(tmp_path):
    cfg = cfg_path(tmp_path)
    cfg.parent.mkdir(parents=True)
    conflict = (
        "{\n"
        '    ( modifiers: [Shift, Ctrl, Alt], key: "s", description: Some("Other") ): Spawn("/some/other.sh"),\n'
        "}\n"
    )
    cfg.write_text(conflict)
    result = run_install(tmp_path)
    text = cfg.read_text()
    assert "/some/other.sh" in text
    assert "panel_stop_hotkey.sh" not in text
    assert "panel_force_kill_hotkey.sh" in text
    assert "Conflicts:" in result.stdout
    assert "ctrl+alt+shift+s" in result.stdout.lower() or "Ctrl+Alt+Shift+S" in result.stdout
    assert "/some/other.sh" in result.stdout
    assert text.rstrip().endswith("}")


def test_no_esc_shortcut():
    for name in ("install_cosmic_f9.sh", "panel_stop_hotkey.sh", "panel_force_kill_hotkey.sh"):
        text = (ROOT / "scripts" / name).read_text()
        # No Esc key binding / combo (the word may appear in the pre-existing F8 description text)
        assert not re.search(r'key\s*:\s*"(Esc|Escape)"', text, re.I)
    installer = (ROOT / "scripts" / "install_cosmic_f9.sh").read_text()
    assert "ctrl+alt+shift+s" in installer.lower()
    assert "ctrl+alt+shift+k" in installer.lower()
    assert not re.search(r'(stop_combo|kill_combo)[^\n]*\besc\b', installer, re.I)
