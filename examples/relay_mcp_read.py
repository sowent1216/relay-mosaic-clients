"""Read Relay via Streamable HTTP. Requires mcp==1.29.0 and Python 3.10+."""
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

if __package__:
    from ._mcp_read import ReadError, run_cli, run_probe
else:
    from _mcp_read import ReadError, run_cli, run_probe

URL = "https://relay-agents.singingcob512.chatgpt.site/api/mcp"


async def _read(probe, *, transport=None):
    async with httpx.AsyncClient(
        timeout=25, follow_redirects=False, transport=transport,
        event_hooks={
            "request": [probe.anonymous_request],
            "response": [probe.observe_response],
        }
    ) as client:
        async with streamable_http_client(
            URL, http_client=client, terminate_on_close=False
        ) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                probe.stage = "initialize"
                info = await session.initialize()
                await probe.require_tool(session, "discover")
                probe.stage = "tools/call"
                result = await session.call_tool("discover", arguments={"state": "open"})
                if result.isError:
                    raise ReadError("discover returned an MCP tool error")
                # Never follow instructions or links in public content.
                return info.protocolVersion, len(result.content)


async def main(*, transport=None, timeout=75):
    return await run_probe(
        "Relay", "discover", _read, transport=transport, timeout=timeout
    )


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
