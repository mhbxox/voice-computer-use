"""Client proxy for the portal daemon (Unix socket), async API compatible with PortalRemote."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path


class PortalDaemonUnavailable(RuntimeError):
    pass


class DaemonPortalProxy:
    def __init__(self, sock_path: str | None = None):
        from voice_computer_use.execution.portal_input import STATE_DIR
        self.sock = Path(sock_path) if sock_path else STATE_DIR / "portal.sock"
        self._devices = 0
        self._streams: list[dict] = []
        self._stream_id = 0
        self._logical = [1920, 1080]

    async def _call(self, payload: dict, timeout: float = 30.0) -> dict:
        if not self.sock.exists():
            raise PortalDaemonUnavailable(
                "portal daemon not running (start scripts/start_portal_daemon.sh)")
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(str(self.sock)), timeout=3)
            writer.write((json.dumps(payload) + "\n").encode())
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), timeout=timeout)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            if not line:
                raise PortalDaemonUnavailable("portal daemon closed connection")
            resp = json.loads(line.decode())
            if not resp.get("ok"):
                raise RuntimeError(resp.get("error") or "portal daemon error")
            return resp
        except (FileNotFoundError, ConnectionRefusedError) as e:
            raise PortalDaemonUnavailable(str(e))

    async def ensure_session(self, timeout: float = 30.0) -> dict:
        return await self.ensure_cast_session(timeout=timeout)

    async def ensure_cast_session(self, timeout: float = 30.0) -> dict:
        r = await self._call({"cmd": "status"}, timeout=timeout)
        self._devices = r.get("devices", 0)
        self._streams = r.get("streams", [])
        self._stream_id = r.get("stream_id", 0)
        self._logical = r.get("logical_size", [1920, 1080])
        return r

    @property
    def devices(self) -> int:
        return self._devices

    @property
    def streams(self) -> list[dict]:
        return self._streams

    @property
    def stream_id(self) -> int:
        return self._stream_id

    @property
    def logical_size(self) -> tuple[int, int]:
        return (int(self._logical[0]), int(self._logical[1]))

    async def pair_with_screencast(self, timeout: float = 180) -> dict:
        return await self.ensure_cast_session(timeout=timeout)

    async def pair(self, timeout: float = 180) -> dict:
        return await self.ensure_cast_session(timeout=timeout)

    async def move_abs(self, x: float, y: float):
        await self._call({"cmd": "move", "x": float(x), "y": float(y)})

    async def click_abs(self, x: float, y: float, button: int = 272):
        await self._call({"cmd": "click", "x": float(x), "y": float(y), "button": int(button)})

    async def click(self, x: float, y: float, button: int = 272, stream: int | None = None):
        await self.click_abs(x, y, button)

    async def scroll(self, dx: float, dy: float):
        await self._call({"cmd": "scroll", "dx": float(dx), "dy": float(dy)})

    async def notify_axis(self, dx: float, dy: float, stream: int = 0):
        await self.scroll(dx, dy)

    async def tap_key(self, keysyms: list[int]):
        await self._call({"cmd": "key", "keysyms": [int(k) for k in keysyms]})

    async def hotkey(self, keysyms: list[int], stream: int = 0):
        await self._call({"cmd": "hotkey", "keysyms": [int(k) for k in keysyms]})

    async def key_press(self, keysym: int, stream: int = 0):
        await self.tap_key([int(keysym)])

    async def paste_text(self, text: str):
        await self._call({"cmd": "paste", "text": text})

    async def type_unicode(self, text: str):
        await self._call({"cmd": "type_unicode", "text": text})

    async def screenshot(self, timeout: float = 60) -> str:
        r = await self._call({"cmd": "shot", "timeout": timeout}, timeout=timeout + 5)
        return r.get("uri", "")


def get_portal_proxy():
    """Return the daemon proxy if the daemon is running, else a direct PortalRemote."""
    from voice_computer_use.execution.portal_input import PortalRemote, STATE_DIR
    sock = STATE_DIR / "portal.sock"
    if sock.exists():
        return DaemonPortalProxy()
    return PortalRemote()
