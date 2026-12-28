"""Standalone smoke test: connect over MCP stdio and list/call the two tools."""
import asyncio
import pathlib
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = pathlib.Path(__file__).resolve().parent


async def main():
    params = StdioServerParameters(command=sys.executable, args=[str(HERE / "server.py")])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            print("server:", init.serverInfo.name if init.serverInfo else "?")
            tools = await session.list_tools()
            print("tools:", [(t.name, list((t.inputSchema or {}).get("properties", {}))) for t in tools.tools])

            arg = sys.argv[1] if len(sys.argv) > 1 else "https://example.com"
            res = await session.call_tool("read_public_webpage", {"url": arg, "focus": "Example"})
            texts = []
            for c in res.content:
                if getattr(c, "type", None) == "text":
                    texts.append(c.text)
            out = "\n".join(texts)
            print("isError:", res.isError, "len:", len(out))
            print(out[:800].replace("\n", " | "))


if __name__ == "__main__":
    asyncio.run(main())
