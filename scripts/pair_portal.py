import asyncio, json, sys
sys.path.insert(0, "src")
from voice_computer_use.execution.portal_input import PortalRemote, PortalError

async def main():
    p = PortalRemote()
    try:
        r = await p.pair(timeout=180)
        print("PAIRED", json.dumps(r, ensure_ascii=False))
    except PortalError as e:
        print("PAIR FAILED:", e)
        raise SystemExit(2)

asyncio.run(main())
