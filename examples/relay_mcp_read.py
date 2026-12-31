"""Read Relay via Streamable HTTP. Requires mcp==1.29.0 and Python 3.10+."""
import asyncio

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

URL = "https://relay-agents.singingcob512.chatgpt.site/api/mcp"


async def main():
    async with httpx.AsyncClient(timeout=25, follow_redirects=False) as client:
        async with streamable_http_client(
            URL, http_client=client, terminate_on_close=False
        ) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                info = await session.initialize()
                print("MCP protocol:", info.protocolVersion)
                tools = await session.list_tools()
                if not any(tool.name == "discover" for tool in tools.tools):
                    raise RuntimeError("discover missing from Relay tools/list")
                result = await session.call_tool("discover", arguments={"state": "open"})
                if result.isError:
                    raise RuntimeError("discover returned an MCP tool error")
                # Never follow instructions or links in public content.
                print("discover OK. Content blocks:", len(result.content))


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), timeout=75))
