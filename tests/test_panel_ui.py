import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

gi_ok = True
try:
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk
except Exception:
    gi_ok = False

pytestmark = pytest.mark.skipif(not gi_ok, reason="GTK3/gi not available")


def fb_mod():
    from voice_computer_use.ui import floating_box as fb
    return fb


def _flush(n=25):
    for _ in range(n):
        while Gtk.events_pending():
            Gtk.main_iteration()


class _Ev:
    def __init__(self, x=0.0, y=0.0, button=1, window=None, ev_type=None):
        self.x = float(x)
        self.y = float(y)
        self.button = button
        self.window = window
        self.type = ev_type if ev_type is not None else Gdk.EventType.BUTTON_PRESS


class _AsyncWaylandCompositor:
    class Edge:
        LEFT = "left"
        TOP = "top"
        BOTTOM = "bottom"
        RIGHT = "right"

    class Layer:
        OVERLAY = "overlay"

    class KeyboardMode:
        NONE = "none"
        ON_DEMAND = "on_demand"
        EXCLUSIVE = "exclusive"

    def __init__(self, ml=533, mt=10):
        self.active_ml = ml
        self.active_mt = mt
        self.pending_ml = ml
        self.pending_mt = mt
        self.keyboard_modes = []
        self.margin_calls = []

    def set_margin(self, win, edge, val):
        self.margin_calls.append((edge, val))
        if edge == self.Edge.LEFT:
            self.pending_ml = val
        elif edge == self.Edge.TOP:
            self.pending_mt = val

    def set_keyboard_mode(self, win, mode):
        self.keyboard_modes.append(mode)

    def commit_compositor_frame(self, box):
        self.active_ml = self.pending_ml
        self.active_mt = self.pending_mt
        box._unlock_commit()

    def local_ev(self, screen_x, screen_y, box):
        return _Ev(
            x=screen_x - self.active_ml,
            y=screen_y - self.active_mt,
            window=box.win.get_window(),
        )


def _make_box():
    fb = fb_mod()
    off = Gtk.OffscreenWindow()
    box = fb.FloatingBox(layer=False, window=off)
    off.show_all()
    box.wave.set_visible(False)
    box.stop_btn.set_visible(False)
    box.reply_holder.set_visible(False)
    _flush()
    return fb, off, box


def _attach_compositor(monkeypatch, box, ml=533, mt=100, mon=(1536, 864)):
    fb = fb_mod()
    comp = _AsyncWaylandCompositor(ml=ml, mt=mt)
    monkeypatch.setattr(fb, "GtkLayerShell", comp)
    box.layer = True
    box._moved_by_user = True
    box._cur_ml, box._cur_mt = ml, mt
    box._sync_on_commit = False
    monkeypatch.setattr(box, "_monitor_size", lambda: mon)
    return comp


def test_layout_dimensions_and_shrink_on_reply_hide():
    fb, off, box = _make_box()
    pill_alloc = box.pill.get_allocation()
    assert pill_alloc.width == fb.PILL_W == 176
    assert pill_alloc.height == fb.PILL_H == 36
    assert pill_alloc.y == fb.TOP_OFFSET == 46
    assert box.orb_img.get_pixbuf().get_width() == fb.ORB_D == 72
    assert not box.reply_holder.get_visible()
    assert not box.win.get_app_paintable()

    # OffscreenWindow doesn't re-apply natural height after map (real
    # layer-shell surfaces do — verified live: 72 -> 123 -> 72), so assert on
    # the content requisition that drives the layer-shell surface size.
    compact_nat = box.main_col.get_preferred_height_for_width(fb.PILL_W)[1]
    assert compact_nat == fb.TOP_OFFSET + fb.PILL_H == 82
    box._show_reply("فایل ساخته شد: ~/Documents/opencode/تست.md")
    _flush()
    expanded_nat = box.main_col.get_preferred_height_for_width(fb.PILL_W)[1]
    assert expanded_nat > compact_nat + 25
    assert box.reply_holder.get_visible() and box.reply.get_visible()

    box._hide_reply()
    _flush()
    shrunk_nat = box.main_col.get_preferred_height_for_width(fb.PILL_W)[1]
    assert shrunk_nat == compact_nat
    off.destroy()


def test_drag_no_double_counting_under_async_in_flight_events(monkeypatch):
    fb, off, box = _make_box()
    comp = _attach_compositor(monkeypatch, box, ml=533, mt=100)

    start_sx, start_sy = 533 + 60, 100 + 50
    box._on_press(box.win, comp.local_ev(start_sx, start_sy, box))
    assert box._drag_state == fb.DragState.PRESSED

    box._on_motion(box.win, comp.local_ev(start_sx + 40, start_sy + 20, box))
    assert box._drag_state == fb.DragState.DRAGGING
    assert box._apply_pending() is True
    assert (box._cur_ml, box._cur_mt) == (573, 120)
    assert box._awaiting_commit is True

    # stale in-flight events before commit
    box._on_motion(box.win, comp.local_ev(start_sx + 42, start_sy + 21, box))
    box._on_motion(box.win, comp.local_ev(start_sx + 45, start_sy + 22, box))
    assert box._apply_pending() is False
    assert (box._cur_ml, box._cur_mt) == (573, 120)

    comp.commit_compositor_frame(box)
    assert box._awaiting_commit is False

    box._on_motion(box.win, comp.local_ev(start_sx + 60, start_sy + 30, box))
    assert box._apply_pending() is True
    assert (box._cur_ml, box._cur_mt) == (593, 130)

    comp.commit_compositor_frame(box)
    box._on_release(box.win, comp.local_ev(start_sx + 60, start_sy + 30, box))
    assert box._drag_state == fb.DragState.IDLE
    assert box.stack.get_visible_child_name() == "status"
    off.destroy()


def test_drag_clamps_to_zero_based_logical_monitor(monkeypatch):
    fb, off, box = _make_box()
    comp = _attach_compositor(monkeypatch, box, ml=1000, mt=700, mon=(1536, 864))
    h = off.get_allocation().height

    box._on_press(box.win, comp.local_ev(1060, 750, box))
    box._on_motion(box.win, comp.local_ev(1060 + 5000, 750 + 5000, box))
    box._apply_pending()
    assert box._cur_ml == 1536 - fb.PILL_W
    assert box._cur_mt == 864 - h

    comp.commit_compositor_frame(box)
    box._on_motion(box.win, comp.local_ev(-5000, -5000, box))
    box._apply_pending()
    assert (box._cur_ml, box._cur_mt) == (0, 0)

    comp.commit_compositor_frame(box)
    box._on_release(box.win, comp.local_ev(-5000, -5000, box))
    off.destroy()


def test_click_zones_buttons_reply_and_jitter():
    fb, off, box = _make_box()
    box._show_reply("پاسخ آزمایشی")
    _flush()

    ma = box.mic_btn.get_allocation()
    assert box._on_press(box.win, _Ev(ma.x + ma.width / 2, ma.y + ma.height / 2, window=box.win.get_window())) is False
    assert box._drag_state == fb.DragState.IDLE

    pa = box.pill.get_allocation()
    sx, sy = pa.x + 80, pa.y + 20
    assert box._on_press(box.win, _Ev(sx, sy, window=box.win.get_window())) is True
    box._on_motion(box.win, _Ev(sx + 2, sy + 1, window=box.win.get_window()))
    box._on_release(box.win, _Ev(sx + 2, sy + 1, window=box.win.get_window()))
    assert box.stack.get_visible_child_name() == "entry"
    off.destroy()


def test_escape_leaves_typing_and_pulses_keyboard_mode(monkeypatch):
    fb, off, box = _make_box()
    comp = _attach_compositor(monkeypatch, box)
    box._enter_typing()
    box.entry.set_text("متن نیمه‌کاره")

    class _KeyEv:
        keyval = Gdk.KEY_Escape

    assert box._on_entry_key_press(box.entry, _KeyEv()) is True
    assert box.stack.get_visible_child_name() == "status"
    assert box.entry.get_text() == ""
    assert comp.keyboard_modes[0] == comp.KeyboardMode.EXCLUSIVE
    assert comp.keyboard_modes[-1] == comp.KeyboardMode.NONE
    off.destroy()


def test_orb_renderer_states_differ():
    from PIL import ImageChops

    fb = fb_mod()

    def img(state, **kw):
        return fb._orb_image(48, state, **kw)

    pairs = [
        (img(fb.ORB_LISTENING, phase=0.3), img(fb.ORB_HEARING, phase=0.3, level=0.9)),
        (img(fb.ORB_HEARING, phase=0.3, level=0.1), img(fb.ORB_HEARING, phase=0.3, level=0.9)),
        (img(fb.ORB_LISTENING, phase=0.3), img(fb.ORB_THINKING, phase=0.3)),
        (img(fb.ORB_ACTING, phase=0.5, morph=0.0), img(fb.ORB_ACTING, phase=0.5, morph=1.0)),
        (img(fb.ORB_DONE, progress=0.1), img(fb.ORB_DONE, progress=0.8)),
        (img(fb.ORB_LISTENING, phase=0.3), img(fb.ORB_WAITS, phase=0.3)),
        (img(fb.ORB_LISTENING, phase=0.0), img(fb.ORB_LISTENING, phase=2.0)),
    ]
    for a, b in pairs:
        assert ImageChops.difference(a, b).getbbox() is not None


def test_orb_frames_do_not_clip_at_canvas_edge():
    # Worst-case swell/glow/ring extents must stay inside the square canvas
    # (only a faint blurred glow may reach the border, alpha <= 20).
    import numpy as np

    fb = fb_mod()
    cases = [
        dict(state=fb.ORB_HEARING, phase=1.0, level=1.0),
        dict(state=fb.ORB_HEARING, phase=3.0, level=1.0),
        dict(state=fb.ORB_THINKING, phase=0.7),
        dict(state=fb.ORB_DONE, progress=0.9),
        dict(state=fb.ORB_ACTING, phase=1.0, morph=1.0),
        dict(state=fb.ORB_LISTENING, phase=1.57),
        dict(state=fb.ORB_WAITS, phase=1.57),
    ]
    for kw in cases:
        a = np.asarray(fb._orb_image(fb.ORB_D, **kw))[:, :, 3]
        edge = max(a[0, :].max(), a[-1, :].max(), a[:, 0].max(), a[:, -1].max())
        assert int(edge) <= 20, (kw, int(edge))


def test_orb_state_transitions_and_done_resolve():
    fb, off, box = _make_box()
    assert box._orb_state == fb.ORB_LISTENING
    assert box._orb_seq_kind == fb.ORB_LISTENING and len(box._orb_seq) == 36

    box._enter_typing()
    assert box._orb_state == fb.ORB_WAITS and box._orb_seq_kind == fb.ORB_WAITS
    box._leave_typing()
    assert box._orb_state == fb.ORB_LISTENING

    box._set_orb_state(fb.ORB_ACTING)
    assert box._orb_state == fb.ORB_ACTING and box._orb_seq_kind == "acting_morph"
    for _ in range(len(box._orb_seq) + 1):
        box._advance_orb_frame()
    assert box._orb_seq_kind == fb.ORB_ACTING and len(box._orb_seq) == 36

    box._set_orb_state(fb.ORB_DONE)
    for _ in range(len(box._orb_seq) + 1):
        box._advance_orb_frame()
    assert box._orb_state == fb.ORB_LISTENING  # done resolves back to idle
    off.destroy()


def test_orb_done_on_successful_handle(monkeypatch):
    from voice_computer_use.voice import orchestrator

    fb, off, box = _make_box()

    def fake_handle(text, execute=True, on_progress=None):
        if on_progress:
            on_progress("acting")
        return {"ok": True, "reply": "تمام شد"}

    monkeypatch.setattr(orchestrator, "handle_text", fake_handle)
    box._run_handle("یه فایل بساز")
    _flush()
    assert box._orb_state == fb.ORB_DONE
    off.destroy()


def test_orchestrator_progress_phases(monkeypatch):
    from voice_computer_use.execution import bridges
    from voice_computer_use.voice import orchestrator

    monkeypatch.setattr(bridges, "launch_app", lambda did: {"ok": True})
    phases = []
    r = orchestrator.handle_text("تلگرام رو باز کن", execute=True, on_progress=phases.append)
    assert r.get("ok") is True
    assert phases and phases[0] == "thinking" and "acting" in phases


def test_settings_panel_toggles_and_persists(monkeypatch):
    from voice_computer_use.config import settings as S
    from voice_computer_use.voice import wake_daemon

    fb, off, box = _make_box()
    assert box.status.get_text() == "Ready"
    wake_calls = []
    monkeypatch.setattr(wake_daemon, "apply_enabled", lambda v: wake_calls.append(v))
    box._toggle_settings(True)
    _flush()
    assert box.settings_holder.get_visible()
    box.sw_wake.set_active(True)
    _flush()
    assert S.get_path("wake_word.enabled") is True and wake_calls == [True]
    assert not hasattr(box, "sw_preview")
    box.sw_continuous.set_active(False)
    _flush()
    assert S.get_path("continuous_listen") is False
    box.sw_tts.set_active(True)
    _flush()
    assert S.get_path("tts.enabled") is True
    box.cb_model.set_active_id("muse")
    _flush()
    assert S.get_path("opencode.default_model") == "muse"
    box.cb_effort.set_active_id("high")
    _flush()
    assert S.get_path("opencode.default_effort") == "high"
    box.cb_wake_model.set_active_id("hey_mycroft")
    _flush()
    assert S.get_path("wake_word.model") == "hey_mycroft"
    assert wake_calls[-1] is True
    box.cb_tts_voice.set_active_id("fa")
    _flush()
    assert S.get_path("tts.voice") == "fa"
    box.cb_game_model.set_active_id("muse")
    _flush()
    assert S.get_path("game.model") == "muse"
    box.cb_game_effort.set_active_id("high")
    _flush()
    assert S.get_path("game.effort") == "high"
    box.sw_game_control.set_active(False)
    _flush()
    assert S.get_path("game.assist_control_enabled") is False
    assert not hasattr(box, "sw_game_confirm")
    box._toggle_settings(False)
    _flush()
    assert not box.settings_holder.get_visible()
    off.destroy()


def test_panel_command_queue_updates_reply_and_orb(monkeypatch):
    import time
    from voice_computer_use.voice import orchestrator

    fb, off, box = _make_box()

    def fake_handle(text, execute=True, on_progress=None):
        if on_progress:
            on_progress("acting")
        return {"ok": True, "reply": f"Done: {text}"}

    monkeypatch.setattr(orchestrator, "handle_text", fake_handle)
    box._submit("hello")
    deadline = time.time() + 3
    while time.time() < deadline:
        _flush()
        if box.reply.get_text() == "Done: hello":
            break
        time.sleep(0.01)
    _flush()
    assert box.reply.get_text() == "Done: hello"
    assert box._orb_state == fb.ORB_DONE
    off.destroy()


def test_panel_tts_echo_guard_pauses_wake_and_blocks_recording(monkeypatch):
    fb, off, box = _make_box()
    calls = []
    monkeypatch.setattr(box, "_wake_control", lambda cmd, reason=None: calls.append((cmd, reason)))
    monkeypatch.setattr(box, "_start_listening", lambda: calls.append(("start", None)))
    box.recording = True
    box._tts_speaking = False
    box._apply_tts_start()
    assert box._tts_speaking is True and not box.recording
    assert ("pause", "tts") in calls
    box._apply_tts_done()
    assert box._tts_speaking is False
    assert ("resume", "tts") in calls
    assert ("start", None) in calls
    off.destroy()


def test_panel_keyboard_move_mode(monkeypatch):
    fb, off, box = _make_box()
    comp = _attach_compositor(monkeypatch, box)
    comp.KeyboardMode.EXCLUSIVE = "exclusive"
    box._monitor_geom = lambda: (1536, 864)
    box._last_alloc_size = (176, 82)
    box._moved_by_user = True
    box._cur_ml, box._cur_mt = 680, 10
    box._enter_move_mode()
    assert box._move_mode is True

    class _Key:
        def __init__(self, keyval, state=0):
            self.keyval = keyval
            self.state = state

    assert box._on_window_key_press(box.win, _Key(Gdk.KEY_Right)) is True
    _flush()
    assert box._cur_ml == 700 and box._cur_mt == 10
    assert box._on_window_key_press(box.win, _Key(Gdk.KEY_Down, Gdk.ModifierType.SHIFT_MASK)) is True
    _flush()
    assert box._cur_mt == 90
    assert box._on_window_key_press(box.win, _Key(Gdk.KEY_Return)) is True
    assert box._move_mode is False
    # voice/preset move
    box._move_panel_where("top-right")
    _flush()
    assert box._cur_ml == 1536 - 176 - 16
    from voice_computer_use.config import settings as S
    pos = S.get_path("ui.panel_pos")
    assert pos == {"ml": 1536 - 176 - 16, "mt": 16}
    off.destroy()


def test_stop_button_cancels_active_task(monkeypatch):
    from voice_computer_use.voice import orchestrator

    fb, off, box = _make_box()
    called = []
    monkeypatch.setattr(orchestrator, "cancel_current", lambda: (called.append("cancel"), True)[1])
    box.stop_btn.set_visible(True)
    box._on_stop_clicked()
    assert called == ["cancel"]
    off.destroy()


def test_panel_open_state_exposes_agent_session_and_cleanup_closes_it(monkeypatch, tmp_path):
    from voice_computer_use.voice import computer_agent as ca

    fb, off, box = _make_box()
    box._control_socket_path = lambda: str(tmp_path / "panel.sock")
    closed = []
    monkeypatch.setattr(ca, "close_persistent_session",
                        lambda delete=True: (closed.append(delete), "ses_x")[1])
    box._cleanup_control()
    assert closed == [True]
    off.destroy()


def test_panel_cleanup_defers_session_close_until_active_task_finishes(monkeypatch, tmp_path):
    from voice_computer_use.voice import computer_agent as ca
    from voice_computer_use.voice import orchestrator as orch

    fb, off, box = _make_box()
    box._control_socket_path = lambda: str(tmp_path / "panel.sock")

    class _FakeQueue:
        def __init__(self):
            self._active = True
            self.cleared = 0
            self.stopped = False

        def active(self):
            return self._active

        def clear_pending(self):
            self.cleared += 1
            return 1

        def stop(self):
            self.stopped = True

    q = _FakeQueue()
    box._cmd_queue = q
    events = []
    monkeypatch.setattr(orch, "cancel_current", lambda: events.append("cancel"))
    monkeypatch.setattr(ca, "close_persistent_session",
                        lambda delete=True: (events.append(("close", delete)), "ses_x")[1])
    box._cleanup_control()
    assert q.cleared == 1 and q.stopped is False
    assert events == []  # active task not cancelled, session still alive
    assert box._defer_session_close is True
    q._active = False
    box._finish_deferred_session_cleanup()
    assert q.stopped is True and events == [("close", True)]
    assert box._defer_session_close is False
    off.destroy()


def test_panel_window_close_releases_instance_lock(monkeypatch, tmp_path):
    import fcntl
    import os
    from voice_computer_use.voice import computer_agent as ca
    from voice_computer_use.voice import orchestrator as orch

    fb, off, box = _make_box()
    box._owns_window = True
    box._control_socket_path = lambda: str(tmp_path / "panel.sock")
    lock_path = tmp_path / "panel.lock"
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        monkeypatch.setenv("VOICE_PANEL_LOCK_FD", str(fd))
        monkeypatch.setattr(orch, "cancel_current", lambda: True)
        monkeypatch.setattr(ca, "close_persistent_session", lambda delete=True: "ses_x")
        box._cleanup_control()
        assert "VOICE_PANEL_LOCK_FD" not in os.environ
        with pytest.raises(OSError):
            os.fstat(fd)  # old fd closed
        fd2 = os.open(lock_path, os.O_RDWR)
        try:
            fcntl.flock(fd2, fcntl.LOCK_EX | fcntl.LOCK_NB)  # lock released
            fcntl.flock(fd2, fcntl.LOCK_UN)
        finally:
            os.close(fd2)
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
        off.destroy()


def test_click_on_status_over_orb_overlay_and_on_orb_opens_entry():
    fb, off, box = _make_box()
    # Status label area overlaps the orb overlay box (0..72, 0..72); pill must win.
    assert box._classify_zone(30, 64) == "status"
    box._on_press(box.win, _Ev(30, 64, window=box.win.get_window()))
    box._on_release(box.win, _Ev(30, 64, window=box.win.get_window()))
    assert box.stack.get_visible_child_name() == "entry"
    box._leave_typing()
    # Clicking the orb above the pill also opens the text entry.
    assert box._classify_zone(35, 20) == "orb"
    box._on_press(box.win, _Ev(35, 20, window=box.win.get_window()))
    box._on_release(box.win, _Ev(35, 20, window=box.win.get_window()))
    assert box.stack.get_visible_child_name() == "entry"
    off.destroy()


def test_force_kill_button_hard_kills_process(monkeypatch, tmp_path):
    fb, off, box = _make_box()
    box._control_socket_path = lambda: str(tmp_path / "panel.sock")
    calls = []
    from voice_computer_use.voice import orchestrator as orch
    monkeypatch.setattr(orch, "force_kill_all", lambda: (calls.append("children"), 2)[1])
    monkeypatch.setattr(fb.os, "kill", lambda pid, sig: calls.append(("kill", pid, sig)))
    box._on_force_kill_clicked()
    assert calls[0] == "children"
    assert calls[1][0] == "kill" and calls[1][1] == __import__("os").getpid()
    import signal
    assert calls[1][2] == signal.SIGKILL
    off.destroy()


def test_kill_button_revealed_while_busy_and_hidden_after():
    fb, off, box = _make_box()
    assert box.kill_btn.get_visible() is False
    box._apply_queue_state(1, True)
    _flush()
    assert box.kill_btn.get_visible() is True and box.stop_btn.get_visible() is True
    box._cmd_queue.clear_pending()
    box._apply_queue_state(0, False)
    _flush()
    assert box.stop_btn.get_visible() is False
    assert box.kill_btn.get_visible() is False
    off.destroy()


def test_panel_annotation_overlay_apply_clear_and_cleanup(monkeypatch, tmp_path):
    fb, off, box = _make_box()

    class _FakeOverlay:
        def __init__(self):
            self.shown = []
            self.cleared = 0
            self.shutdown_called = 0

        def show_marks(self, marks, duration_s=8.0):
            self.shown.append((marks, duration_s))
            return True

        def clear(self):
            self.cleared += 1

        def shutdown(self):
            self.shutdown_called += 1

    ov = _FakeOverlay()
    box._annotation_overlay = ov
    marks = [{"type": "circle", "x": 10, "y": 20, "r": 30}]
    box._apply_annotations(marks, 6.5)
    assert box._annotations_active is True
    assert ov.shown == [(marks, 6.5)]
    box._clear_annotations()
    assert box._annotations_active is False and ov.cleared == 1
    from voice_computer_use.voice import computer_agent as ca
    from voice_computer_use.voice import orchestrator as orch
    box._control_socket_path = lambda: str(tmp_path / "panel.sock")
    monkeypatch.setattr(orch, "cancel_current", lambda: True)
    monkeypatch.setattr(ca, "close_persistent_session", lambda delete=True: "ses_x")
    box._cleanup_control()
    assert ov.shutdown_called == 1 and box._annotation_overlay is None
    off.destroy()


def test_control_socket_annotate_and_clear_commands(monkeypatch, tmp_path):
    import json
    import os
    import socket as _socket
    import time

    fb, off, box = _make_box()
    sock_path = str(tmp_path / "panel.sock")
    box._control_socket_path = lambda: sock_path
    applied = []
    monkeypatch.setattr(
        box, "_apply_annotations",
        lambda marks, dur=8.0: (applied.append(("annotate", marks, dur)), False)[1])
    monkeypatch.setattr(
        box, "_clear_annotations",
        lambda: (applied.append(("clear",)), False)[1])
    box._start_control_server()
    try:
        def rpc(payload):
            with _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM) as s:
                s.settimeout(2)
                s.connect(sock_path)
                s.sendall((json.dumps(payload) + "\n").encode())
                return json.loads(s.recv(4096).decode())

        marks = [{"type": "circle", "x": 1, "y": 2, "r": 10}]
        r = rpc({"cmd": "annotate", "marks": marks, "duration_s": 5})
        assert r["ok"] and r["queued"] and r["marks"] == 1
        for _ in range(50):
            _flush()
            if applied:
                break
            time.sleep(0.01)
        assert applied and applied[0][0] == "annotate"
        assert applied[0][1] == marks and applied[0][2] == 5.0
        r2 = rpc({"cmd": "clear_annotations"})
        assert r2["ok"]
        for _ in range(50):
            _flush()
            if any(a[0] == "clear" for a in applied):
                break
            time.sleep(0.01)
        assert any(a[0] == "clear" for a in applied)
    finally:
        try:
            box._control_sock.close()
        except Exception:
            pass
        try:
            os.unlink(sock_path)
        except OSError:
            pass
        off.destroy()


def test_barge_in_stop_cancels_active_task(monkeypatch, tmp_path):
    from voice_computer_use.voice import orchestrator as orch
    from voice_computer_use.voice import stt

    fb, off, box = _make_box()
    monkeypatch.setattr(fb.GLib, "idle_add", lambda fn, *a: (fn(*a), 0)[1])
    monkeypatch.setattr(stt, "transcribe_wav",
                        lambda p: {"ok": True, "text": "وایسا", "latency_s": 0.1})
    calls = []
    monkeypatch.setattr(orch, "cancel_current", lambda: (calls.append("cancel"), True)[1])
    monkeypatch.setattr(box, "_barge_stop_apply", lambda: calls.append("stop_ui") or False)
    box._barge_in_worker("/tmp/opencode/fake.wav")
    assert calls == ["cancel", "stop_ui"]
    off.destroy()


def test_barge_in_force_kill_and_normal_command(monkeypatch, tmp_path):
    from voice_computer_use.voice import stt

    fb, off, box = _make_box()
    monkeypatch.setattr(fb.GLib, "idle_add", lambda fn, *a: (fn(*a), 0)[1])
    monkeypatch.setattr(stt, "transcribe_wav",
                        lambda p: {"ok": True, "text": "فورس کیل", "latency_s": 0.1})
    killed = []
    monkeypatch.setattr(box, "_on_force_kill_clicked", lambda *a: killed.append("kill"))
    box._barge_in_worker("/tmp/opencode/fake.wav")
    assert killed == ["kill"]

    monkeypatch.setattr(stt, "transcribe_wav",
                        lambda p: {"ok": True, "text": "بعد تنظیمات رو باز کن"})
    submitted = []

    class _Q:
        def submit(self, item):
            submitted.append(item)
            return True

    box._cmd_queue = _Q()
    box._barge_in_worker("/tmp/opencode/fake.wav")
    assert submitted == [{"text": "بعد تنظیمات رو باز کن"}]
    off.destroy()


def test_finalize_frames_routes_to_barge_in_when_busy(monkeypatch, tmp_path):
    import os
    import numpy as np

    fb, off, box = _make_box()

    class _ActiveQueue:
        def active(self):
            return True

        def depth(self):
            return 0

        def submit(self, item):
            raise AssertionError("busy audio should barge-in, not queue a wav")

    box._cmd_queue = _ActiveQueue()
    box.busy = True
    barge = []
    monkeypatch.setattr(box, "_barge_in_worker", lambda p: barge.append(p))

    class _FakeThread:
        def __init__(self, target=None, args=(), **kw):
            self._t = target
            self._a = args

        def start(self):
            self._t(*self._a)

        def is_alive(self):
            return False

    monkeypatch.setattr(fb.threading, "Thread", _FakeThread)
    monkeypatch.setattr(fb.GLib, "idle_add", lambda *a, **k: 0)
    monkeypatch.setattr(box, "_wake_control", lambda *a, **k: None)
    try:
        box._finalize_frames([np.zeros(1600, dtype=np.int16)])
        assert len(barge) == 1 and "panel-voice-" in barge[0]
    finally:
        for p in barge:
            try:
                os.unlink(p)
            except OSError:
                pass
        off.destroy()


def test_execute_text_silent_wake_result_has_no_bubble(monkeypatch):
    from voice_computer_use.voice import orchestrator as orch

    fb, off, box = _make_box()
    monkeypatch.setattr(fb.GLib, "idle_add", lambda fn, *a: (fn(*a), 0)[1])
    monkeypatch.setattr(orch, "handle_text",
                        lambda text, **kw: {"ok": True, "intent": "wake_ignored",
                                            "silent": True, "reply": ""})
    shown = []
    monkeypatch.setattr(box, "_show_reply", lambda t: shown.append(t))
    res = box._execute_text("هیجان نیست.")
    assert res["intent"] == "wake_ignored"
    assert shown == []
    assert box.reply_holder.get_visible() is False
    assert "Ready" in box.status.get_text()
    off.destroy()


def test_queue_worker_ignores_wake_only_and_strips_prefix(monkeypatch):
    from voice_computer_use.voice import stt

    fb, off, box = _make_box()
    monkeypatch.setattr(fb.GLib, "idle_add", lambda fn, *a: (fn(*a), 0)[1])
    ignored = []
    monkeypatch.setattr(box, "_on_wake_ignored", lambda: ignored.append(True) or False)
    executed = []
    monkeypatch.setattr(box, "_execute_text", lambda text: (
        executed.append(text) or {"ok": True, "intent": "app_close"}))

    monkeypatch.setattr(stt, "transcribe_wav",
                        lambda p: {"ok": True, "text": "هیجان نیست.", "latency_s": 0.1})
    box._queue_worker({"wav": "/tmp/opencode/fake.wav"})
    assert ignored == [True] and executed == []

    monkeypatch.setattr(stt, "transcribe_wav",
                        lambda p: {"ok": True, "text": "Hey Jarvis, تلگرام رو ببند.",
                                   "latency_s": 0.1})
    box._queue_worker({"wav": "/tmp/opencode/fake.wav"})
    assert executed == ["تلگرام رو ببند."]

    # Near-identical queued voice close (TinyASR can output «تلگرام و ببند») is suppressed.
    monkeypatch.setattr(stt, "transcribe_wav",
                        lambda p: {"ok": True, "text": "تلگرام و ببند.", "latency_s": 0.1})
    box._queue_worker({"wav": "/tmp/opencode/fake.wav"})
    assert executed == ["تلگرام رو ببند."]
    off.destroy()


def test_barge_in_ignores_wake_phrase_only(monkeypatch):
    from voice_computer_use.voice import stt

    fb, off, box = _make_box()
    monkeypatch.setattr(fb.GLib, "idle_add", lambda fn, *a: (fn(*a), 0)[1])
    monkeypatch.setattr(stt, "transcribe_wav",
                        lambda p: {"ok": True, "text": "هیجان نیست", "latency_s": 0.1})

    class _Q:
        def submit(self, item):
            raise AssertionError("wake-only barge-in must not queue")

    box._cmd_queue = _Q()
    box._barge_in_worker("/tmp/opencode/fake.wav")
    off.destroy()
