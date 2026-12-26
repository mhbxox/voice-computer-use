import asyncio, json, sys
sys.path.insert(0, "src")
from voice_computer_use.execution.portal_input import PortalRemote, PortalError

async def main():
    print("REQUESTING combined RemoteDesktop+ScreenCast consent (approve the COSMIC dialog)...", flush=True)
    p = PortalRemote()
    try:
        r = await p.pair_with_screencast(timeout=280)
        print("PAIRED+CAST", json.dumps(r, ensure_ascii=False), flush=True)
    except PortalError as e:
        print("FAILED:", e, flush=True)
        raise SystemExit(2)

asyncio.run(main())
