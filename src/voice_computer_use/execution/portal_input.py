"""RemoteDesktop + Screenshot portal client (dbus-next, async).

Correct portal flow:
  CreateSession(opts) -> request handle -> Response{session_handle}
  SelectDevices(session_handle, opts) -> request handle -> Response
  Start(session_handle, parent, opts) -> request handle -> Response{devices, restore_token}
"""
from __future__ import annotations

import asyncio
import json
import secrets
import sys
from pathlib import Path

from dbus_next import BusType, Message, Variant
from dbus_next.aio import MessageBus

STATE_DIR = Path.home() / ".local/state/voice-computer-use"
TOKEN_FILE = STATE_DIR / "portal_token.json"
SESSION_FILE = STATE_DIR / "session_cast.json"
DESKTOP_BUS = "org.freedesktop.portal.Desktop"
DESKTOP_PATH = "/org/freedesktop/portal/desktop"
IFACE_RD = "org.freedesktop.portal.RemoteDesktop"
IFACE_SHOT = "org.freedesktop.portal.Screenshot"


def _tok() -> str:
    return "vcu" + secrets.token_hex(4)


class PortalError(RuntimeError):
    pass


def _opts(d: dict) -> dict:
    return {k: Variant(v, val) for k, (v, val) in d.items()}


class PortalRemote:
    def __init__(self):
        self.bus: MessageBus | None = None
        self.session_handle: str | None = None
        self.devices: int = 0
        self.streams: list[dict] = []
        self.stream_id: int = 0
        self.logical_size: tuple[int, int] = (0, 0)
        self._handler_added = False
        self._received: dict[str, dict] = {}
        self._waiters: dict[str, asyncio.Future] = {}

    async def connect(self):
        if self.bus is None:
            self.bus = await MessageBus(bus_type=BusType.SESSION).connect()
        if not self._handler_added and self.bus is not None:
            self.bus.add_message_handler(self._on_portal_message)
            self._handler_added = True

    def _on_portal_message(self, msg):
        try:
            if msg.member != "Response" or msg.interface != "org.freedesktop.portal.Request":
                return
        except Exception:
            return
        rec = {"response": msg.body[0], "results": msg.body[1]}
        fut = self._waiters.pop(msg.path, None)
        if fut is not None and not fut.done():
            fut.set_result(rec)
        else:
            self._received[msg.path] = rec

    async def _call(self, iface: str, member: str, signature: str, args: list):
        msg = Message(destination=DESKTOP_BUS, path=DESKTOP_PATH, interface=iface,
                      member=member, signature=signature, body=args)
        reply = await self.bus.call(msg)
        if reply.message_type.name == "ERROR":
            raise PortalError(f"{member} failed: {reply.body}")
        return reply.body

    def _wait_response(self, handle: str, timeout: float) -> asyncio.Future:
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        early = self._received.pop(handle, None)
        if early is not None:
            fut.set_result(early)
            return fut
        self._waiters[handle] = fut
        return fut

    async def _request(self, iface: str, member: str, signature: str, args: list, timeout: float) -> dict:
        body = await self._call(iface, member, signature, args)
        handle = body[0]
        fut = self._wait_response(handle, timeout)
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise PortalError(f"{member}: portal response timeout (dialog not approved?)")

    def _saved_token(self) -> str:
        try:
            return json.loads(TOKEN_FILE.read_text()).get("restore_token", "")
        except Exception:
            return ""

    def load_saved_cast(self) -> dict:
        try:
            return json.loads(SESSION_FILE.read_text())
        except Exception:
            return {}

    def _save_cast_state(self, payload: dict) -> None:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        SESSION_FILE.write_text(json.dumps(payload))

    async def pair(self, timeout: float = 180) -> dict:
        await self.connect()
        # 1. CreateSession
        r1 = await self._request(IFACE_RD, "CreateSession", "a{sv}",
                                  [_opts({"handle_token": ("s", _tok()),
                                               "session_handle_token": ("s", _tok())})], timeout)
        if r1["response"] != 0:
            raise PortalError(f"CreateSession cancelled (code={r1['response']})")
        sh = r1["results"]["session_handle"].value
        # 2. SelectDevices (keyboard=1 | pointer=2), persistent via restore token
        sel_opts = {"types": ("u", 3), "multiple": ("b", False), "persist_mode": ("u", 2)}
        if self._saved_token():
            sel_opts["restore_token"] = ("s", self._saved_token())
        r2 = await self._request(IFACE_RD, "SelectDevices", "oa{sv}",
                                  [sh, _opts(sel_opts)], timeout)
        if r2["response"] != 0:
            raise PortalError(f"SelectDevices cancelled (code={r2['response']})")
        # 3. Start
        r3 = await self._request(IFACE_RD, "Start", "osa{sv}",
                                  [sh, "", _opts({"handle_token": ("s", _tok())})], timeout)
        if r3["response"] != 0:
            raise PortalError(f"Start cancelled (code={r3['response']})")
        self.session_handle = sh
        self.devices = r3["results"].get("devices", Variant("u", 0)).value
        rt = r3["results"].get("restore_token")
        if rt:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            TOKEN_FILE.write_text(json.dumps({"restore_token": rt.value}))
        return {"devices": self.devices, "restore_token": rt.value if rt else None,
                "session_handle": sh}

    async def pair_with_screencast(self, timeout: float = 180) -> dict:
        """Combined RD+ScreenCast session: Start returns streams [{node_id, props}] with logical_size."""
        await self.connect()
        r1 = await self._request(IFACE_RD, "CreateSession", "a{sv}",
                                  [_opts({"handle_token": ("s", _tok()),
                                          "session_handle_token": ("s", _tok())})], timeout)
        if r1["response"] != 0:
            raise PortalError(f"CreateSession cancelled (code={r1['response']})")
        sh = r1["results"]["session_handle"].value
        sel_opts = {"types": ("u", 3), "multiple": ("b", False), "persist_mode": ("u", 2)}
        if self._saved_token():
            sel_opts["restore_token"] = ("s", self._saved_token())
        r2 = await self._request(IFACE_RD, "SelectDevices", "oa{sv}", [sh, _opts(sel_opts)], timeout)
        if r2["response"] != 0:
            raise PortalError(f"SelectDevices cancelled (code={r2['response']})")
        # ScreenCast sources on the same session (monitor=1, cursor embedded=1)
        sc_iface = "org.freedesktop.portal.ScreenCast"
        rsel = await self._request(sc_iface, "SelectSources", "oa{sv}",
                                    [sh, _opts({"types": ("u", 1), "multiple": ("b", False),
                                                "cursor_mode": ("u", 1)})], timeout)
        if rsel["response"] != 0:
            raise PortalError(f"SelectSources cancelled (code={rsel['response']})")
        r3 = await self._request(IFACE_RD, "Start", "osa{sv}",
                                  [sh, "", _opts({"handle_token": ("s", _tok())})], timeout)
        if r3["response"] != 0:
            raise PortalError(f"Start cancelled (code={r3['response']})")
        self.session_handle = sh
        res = r3["results"]
        # Persist the fresh restore token FIRST: it is single-use and the old
        # one is invalidated as soon as Start succeeds.
        rt = res.get("restore_token")
        token_val = rt.value if rt is not None else self._saved_token()
        if token_val:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            TOKEN_FILE.write_text(json.dumps({"restore_token": token_val}))
        dev = res.get("devices")
        self.devices = int(dev.value) if dev is not None else 0
        streams = []
        streams_v = res.get("streams")
        for item in (streams_v.value if streams_v is not None else []) or []:
            try:
                node_id, props = item
                def _prop(key, default):
                    v = props.get(key)
                    if v is None:
                        return list(default)
                    val = v.value
                    return list(val) if isinstance(val, (list, tuple)) else val
                size = _prop("size", (0, 0))
                logical = _prop("logical_size", size)
                pos = _prop("position", (0, 0))
                streams.append({"node_id": int(node_id),
                                "size": [int(x) for x in size],
                                "logical_size": [int(x) for x in logical],
                                "position": [int(x) for x in pos]})
            except Exception as e:
                _debug_parse = f"stream parse error: {e}"
                print(_debug_parse, file=sys.stderr, flush=True)
        self.streams = streams
        if streams:
            self.stream_id = streams[0]["node_id"]
            ls = streams[0].get("logical_size") or streams[0].get("size") or [0, 0]
            self.logical_size = (int(ls[0]), int(ls[1]))
        self._save_cast_state({
            "restore_token": token_val,
            "streams": streams,
            "stream_id": self.stream_id,
            "logical_size": list(self.logical_size),
        })
        return {"devices": self.devices, "streams": streams,
                "stream_id": self.stream_id, "logical_size": list(self.logical_size),
                "restore_token": token_val, "session_handle": sh}

    async def ensure_cast_session(self, timeout: float = 240) -> dict:
        if self.session_handle and self.streams:
            return {"devices": self.devices, "streams": self.streams,
                    "stream_id": self.stream_id, "logical_size": list(self.logical_size),
                    "session_handle": self.session_handle}
        r = await self.pair_with_screencast(timeout=timeout)
        return r

    async def ensure_session(self, timeout: float = 180) -> dict:
        if self.session_handle:
            return {"devices": self.devices, "session_handle": self.session_handle}
        return await self.pair(timeout)

    async def notify_motion_absolute(self, x: float, y: float, stream: int | None = None):
        if stream is None:
            stream = self.stream_id
        await self._call(IFACE_RD, "NotifyPointerMotionAbsolute", "oa{sv}udd",
                         [self.session_handle, _opts({}), int(stream), float(x), float(y)])

    async def notify_button(self, button: int, pressed: bool, stream: int = 0):
        # v2 signature: (session, options, button i [evdev], state u) — no stream arg
        await self._call(IFACE_RD, "NotifyPointerButton", "oa{sv}iu",
                         [self.session_handle, _opts({}), int(button), 1 if pressed else 0])

    async def notify_axis(self, dx: float, dy: float, stream: int = 0):
        await self._call(IFACE_RD, "NotifyPointerAxis", "oa{sv}dd",
                         [self.session_handle, _opts({}), float(dx), float(dy)])

    async def notify_keycode(self, keycode: int, pressed: bool):
        await self._call(IFACE_RD, "NotifyKeyboardKeycode", "oa{sv}iu",
                         [self.session_handle, _opts({}), int(keycode), 1 if pressed else 0])

    async def notify_keysym(self, keysym: int, pressed: bool, stream: int = 0):
        # v2 signature: (session, options, keysym i, state u) — no stream arg
        await self._call(IFACE_RD, "NotifyKeyboardKeysym", "oa{sv}iu",
                         [self.session_handle, _opts({}), int(keysym), 1 if pressed else 0])

    async def click(self, x: float, y: float, button: int = 272, stream: int | None = None):
        await self.notify_motion_absolute(x, y, stream)
        await asyncio.sleep(0.05)
        await self.notify_button(button, True, stream)
        await asyncio.sleep(0.06)
        await self.notify_button(button, False, stream)

    async def key_press(self, keysym: int, stream: int = 0):
        await self.notify_keysym(keysym, True, stream)
        await asyncio.sleep(0.03)
        await self.notify_keysym(keysym, False, stream)

    async def hotkey(self, keysyms: list[int], stream: int = 0):
        for ks in keysyms:
            await self.notify_keysym(ks, True, stream)
        await asyncio.sleep(0.03)
        for ks in reversed(keysyms):
            await self.notify_keysym(ks, False, stream)

    async def screenshot(self, timeout: float = 60) -> str:
        await self.connect()
        r = await self._request(IFACE_SHOT, "Screenshot", "sa{sv}",
                                 ["", _opts({"handle_token": ("s", _tok()),
                                                  "interactive": ("b", False)})], timeout)
        if r["response"] != 0:
            raise PortalError(f"Screenshot cancelled (code={r['response']})")
        uri = r["results"].get("uri")
        return uri.value if uri else ""


    async def move_abs(self, x: float, y: float):
        await self.ensure_cast_session()
        await self.notify_motion_absolute(x, y)

    async def click_abs(self, x: float, y: float, button: int = 272):
        await self.ensure_cast_session()
        await self.click(x, y, button)

    async def scroll(self, dx: float, dy: float):
        await self.ensure_cast_session()
        await self.notify_axis(dx, dy)

    async def tap_key(self, keysyms: list[int]):
        await self.ensure_cast_session()
        if len(keysyms) == 1:
            await self.key_press(keysyms[0])
        else:
            await self.hotkey(keysyms)

    async def type_unicode(self, text: str):
        """Type text char by char using XKB Unicode keysyms (works on COSMIC)."""
        await self.ensure_cast_session()
        for ch in text:
            if ch == "\n":
                ks = 0xFF0D
            elif ch == "\t":
                ks = 0xFF09
            elif ch == "\r":
                continue
            else:
                cp = ord(ch)
                ks = cp if cp < 0x80 else (0x01000000 | cp)
            await self.notify_keysym(ks, True)
            await asyncio.sleep(0.005)
            await self.notify_keysym(ks, False)
            await asyncio.sleep(0.006)

    async def paste_text(self, text: str):
        """Insert text at the focused entry (portal keysyms; clipboard paste via
        Ctrl+V proved unreliable on COSMIC because modifier keysyms are not
        honored, so unicode keysym typing is used)."""
        await self.type_unicode(text)
