import asyncio, json, os, sys
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = str(Path(__file__).resolve().parents[1])
PARAMS = StdioServerParameters(command="uv", args=["run", "voice-computer-use"], cwd=ROOT,
                               env={**os.environ})

def content_text(res):
    out = []
    for c in res.content:
        out.append(getattr(c, "text", str(c)))
    return "\n".join(out)

async def main():
    async with stdio_client(PARAMS) as (read, write):
        async with ClientSession(read, write) as s:
            await s.initialize()
            tools = await s.list_tools()
            print("TOOLS:", [t.name for t in tools.tools])
            r = await s.call_tool("desktop_status", {})
            print("status:", content_text(r)[:300])
            r = await s.call_tool("desktop_list_windows", {})
            print("list_windows:", content_text(r)[:800])
            r = await s.call_tool("ui_snapshot", {"app": "telegram", "max_nodes": 60})
            txt = content_text(r)
            print("snapshot telegram:", txt[:1500])
            try:
                data = json.loads(txt)
                sid = data.get("snapshot_id")
            except Exception:
                sid = None
            if sid:
                r2 = await s.call_tool("ui_resolve_deterministic", {"snapshot_id": sid, "query": "Search"})
                print("resolve Search:", content_text(r2)[:400])

asyncio.run(main())
