"""Shared diagnostics for the public read-only MCP examples."""
import asyncio
import json
import logging
import sys

import httpx
from mcp.shared.exceptions import McpError
from mcp.types import PaginatedRequestParams


class ReadError(Exception):
    """A fixed, safe diagnostic (never a server-supplied message)."""


class Probe:
    def __init__(self):
        self.stage = "connect"
        self.http_failure = None

    async def anonymous_request(self, request):
        # HTTPX maintains a cookie jar even when no cookies were configured.
        # A public read must not depend on or forward credentials.
        for name in ("Authorization", "Cookie", "X-API-Key"):
            request.headers.pop(name, None)

    async def observe_response(self, response):
        # SDK 1.29.0 can swallow HTTP errors on the initialized notification.
        # Record the safe status before SDK handling; do not treat an optional
        # GET/SSE stream's status as a failed JSON-RPC request.
        if response.request.method == "POST" and not response.is_success:
            method = json.loads(response.request.content).get("method", self.stage)
            self.http_failure = (method, _status_diagnostic(response.status_code))
            response.raise_for_status()

    async def require_tool(self, session, name):
        self.stage = "tools/list"
        cursor = None
        seen = set()
        # Tool discovery is paginated in MCP. Bound the work and reject cycles.
        for _ in range(20):
            params = PaginatedRequestParams(cursor=cursor) if cursor else None
            page = await session.list_tools(params=params)
            if any(tool.name == name for tool in page.tools):
                return
            cursor = page.nextCursor
            if not cursor:
                raise ReadError("required read tool missing")
            if cursor in seen:
                raise ReadError("repeated tools/list cursor")
            seen.add(cursor)
        raise ReadError("tools/list page limit exceeded")


def _leaves(error):
    # AnyIO wraps failures in exception groups, including its Python 3.10
    # backport. Do not rely on the 3.11-only ExceptionGroup builtin.
    children = getattr(error, "exceptions", ())
    if children:
        for child in children:
            yield from _leaves(child)
    else:
        yield error


def _status_diagnostic(status):
    if status in (401, 403):
        return f"authentication/access denied (HTTP {status}); verify public /api/mcp URL; do not send tokens"
    if 300 <= status < 400:
        return f"unexpected redirect (HTTP {status}); stopped without following it"
    return f"HTTP {status}"


def _diagnostic(error):
    errors = list(_leaves(error))
    for exc in errors:
        if isinstance(exc, httpx.HTTPStatusError):
            return _status_diagnostic(exc.response.status_code)
    for exc in errors:
        if isinstance(exc, (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException)):
            return "timeout"
        if isinstance(exc, McpError) and exc.error.code == 408:
            return "timeout"
    for exc in errors:
        if isinstance(exc, httpx.RequestError):
            return "connection/transport failure"
        if isinstance(exc, ReadError):
            return str(exc)
        if isinstance(exc, McpError):
            return "MCP protocol/request failure"
    return "connection or MCP protocol failure"


async def run_probe(service, tool, read, *, transport=None, timeout=75):
    """Return a CLI exit code; emit success only after the contexts close."""
    probe = Probe()
    try:
        protocol, count = await asyncio.wait_for(
            read(probe, transport=transport), timeout=timeout
        )
    except Exception as error:
        stage, diagnostic = probe.http_failure or (probe.stage, _diagnostic(error))
        print(f"{service}: {stage}: {diagnostic}", file=sys.stderr)
        return 1
    print("MCP protocol:", protocol)
    print(f"{tool} OK. Content blocks:", count)
    return 0


def run_cli(main):
    # SDK debug/error logs can contain raw server messages and redirect URLs.
    # The standalone example emits only the fixed diagnostics above.
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        return asyncio.run(main())
    finally:
        logging.disable(previous)
