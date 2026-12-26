"""Long-lived portal daemon: owns ONE RemoteDesktop+ScreenCast session and
serves input commands over a Unix socket to the panel and MCP server."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from voice_computer_use.execution.portal_input import PortalRemote, PortalError, STATE_DIR

SOCK = STATE_DIR / "portal.sock"


class PortalDaemon:
    def __init__(self):
        self.portal = PortalRemote()
        self.lock = asyncio.Lock()

    async def pair(self):
        try:
            r = await self.portal.pair_with_screencast(timeout=900)
            print("DAEMON READY", json.dumps(r), flush=True)
        except Exception as e:
            print("pair failed:", e, flush=True)
            raise

    async def handle(self, req: dict) -> dict:
        cmd = req.get("cmd")
        async with self.lock:
            try:
                if cmd == "status":
                    await self.portal.ensure_cast_session(timeout=5)
                    return {"ok": True, "devices": self.portal.devices,
                            "streams": self.portal.streams,
                            "stream_id": self.portal.stream_id,
                            "logical_size": list(self.portal.logical_size)}
                if cmd == "move":
                    await self.portal.move_abs(float(req["x"]), float(req["y"]))
                    return {"ok": True}
                if cmd == "click":
                    await self.portal.click_abs(float(req["x"]), float(req["y"]),
                                                int(req.get("button", 272)))
                    return {"ok": True}
                if cmd == "scroll":
                    await self.portal.scroll(float(req.get("dx", 0)), float(req.get("dy", 0)))
                    return {"ok": True}
                if cmd == "key":
                    await self.portal.tap_key([int(k) for k in req["keysyms"]])
                    return {"ok": True}
                if cmd == "hotkey":
                    await self.portal.ensure_cast_session(timeout=5)
                    await self.portal.hotkey([int(k) for k in req["keysyms"]])
                    return {"ok": True}
                if cmd == "paste":
                    await self.portal.paste_text(req.get("text", ""))
                    return {"ok": True}
                if cmd == "type_unicode":
                    await self.portal.type_unicode(req.get("text", ""))
                    return {"ok": True}
                if cmd == "shot":
                    uri = await self.portal.screenshot(timeout=float(req.get("timeout", 60)))
                    return {"ok": True, "uri": uri}
                return {"ok": False, "error": f"unknown cmd {cmd}"}
            except Exception as e:
                return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    async def client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            line = await reader.readline()
            if not line:
                return
            req = json.loads(line.decode())
            resp = await self.handle(req)
            writer.write((json.dumps(resp) + "\n").encode())
            await writer.drain()
        except Exception as e:
            try:
                writer.write((json.dumps({"ok": False, "error": str(e)}) + "\n").encode())
                await writer.drain()
            except Exception:
                pass
        finally:
            writer.close()

    async def run(self):
        await self.pair()
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        try:
            SOCK.unlink()
        except FileNotFoundError:
            pass
        server = await asyncio.start_unix_server(self.client, path=str(SOCK))
        os.chmod(SOCK, 0o600)
        print(f"portal daemon listening on {SOCK}", flush=True)
        async with server:
            await server.serve_forever()


def main():
    try:
        asyncio.run(PortalDaemon().run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
