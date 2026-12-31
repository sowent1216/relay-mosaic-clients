"""Exercise the actual MCP 1.29.0 client with HTTPX's in-memory transport.

No live endpoint, credentials, or third-party inference is used.
"""
import asyncio
import contextlib
import io
import json
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch

import httpx
from mcp.types import LATEST_PROTOCOL_VERSION

from examples import mosaic_mcp_read, relay_mcp_read


CASES = (
    (relay_mcp_read, "Relay", "discover", {"state": "open"}),
    (mosaic_mcp_read, "mosAIc", "gallery", {}),
)
INITIAL = ["initialize"]
LIST = INITIAL + ["notifications/initialized", "tools/list"]
CALL = LIST + ["tools/call"]
UNTRUSTED = "UNTRUSTED_RESPONSE_DO_NOT_PRINT"


class FakeServer:
    def __init__(self, test, module, tool, args, fail_at=None, failure=None):
        self.test = test
        self.module = module
        self.tool = tool
        self.args = args
        self.fail_at = fail_at
        self.failure = failure
        self.methods = []
        self.requests = []

    async def __call__(self, request):
        t = self.test
        self.requests.append(request)
        t.assertEqual(str(request.url), self.module.URL)
        t.assertEqual(request.method, "POST")
        for header in ("authorization", "cookie", "x-api-key"):
            t.assertNotIn(header, request.headers)
        message = json.loads(request.content)
        t.assertEqual(message["jsonrpc"], "2.0")
        method = message["method"]
        self.methods.append(method)
        t.assertIn(method, CALL)
        if method == "tools/call":
            t.assertEqual(message["params"]["name"], self.tool)
            t.assertEqual(message["params"]["arguments"], self.args)

        if method == self.fail_at:
            if self.failure == "connect":
                raise httpx.ConnectError(UNTRUSTED, request=request)
            if self.failure == "read_timeout":
                raise httpx.ReadTimeout(UNTRUSTED, request=request)
            if self.failure == "hang":
                await asyncio.Event().wait()
            if isinstance(self.failure, int):
                return httpx.Response(
                    self.failure, text=UNTRUSTED,
                    headers={"Location": "https://example.invalid/never-follow"},
                )
            if self.failure == "rpc":
                return httpx.Response(200, json={
                    "jsonrpc": "2.0", "id": message["id"],
                    "error": {"code": -32603, "message": UNTRUSTED},
                })

        if method == "notifications/initialized":
            t.assertNotIn("id", message)
            return httpx.Response(202)
        t.assertIn("id", message)
        if method == "initialize":
            result = {
                "protocolVersion": LATEST_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "offline-fixture", "version": "1"},
            }
        elif method == "tools/list":
            target = {"name": self.tool, "inputSchema": {"type": "object"}}
            # Include write-looking tools to check that they are never called.
            other = {"name": "publish", "inputSchema": {"type": "object"}}
            if self.failure == "missing":
                result = {"tools": [other]}
            elif self.failure == "empty_list":
                result = {"tools": []}
            elif self.failure == "malformed_list":
                result = {"tools": "not-an-array"}
            elif self.failure in ("paginated", "cursor_cycle"):
                if self.failure == "cursor_cycle" or not message.get("params", {}).get("cursor"):
                    result = {"tools": [other], "nextCursor": "next"}
                else:
                    t.assertEqual(message["params"]["cursor"], "next")
                    result = {"tools": [target]}
            else:
                result = {"tools": [other, target]}
        else:
            result = {
                "content": [] if self.failure == "empty_content" else [
                    {"type": "text", "text": UNTRUSTED}
                ],
                "isError": self.failure == "tool_error",
            }
        headers = {}
        if self.failure == "cookie" and method == "initialize":
            headers["Set-Cookie"] = "session=fixture; Path=/; Secure"
        return httpx.Response(200, headers=headers, json={
            "jsonrpc": "2.0", "id": message["id"], "result": result,
        })


class OfflineMCP(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # The transport is in memory, but any accidental real HTTP/DNS
        # (including redirects) must also be blocked.
        for target in ("socket.getaddrinfo", "socket.socket.connect",
                       "socket.socket.connect_ex", "socket.socket.sendto"):
            guard = patch(target, side_effect=AssertionError("Network disabled"))
            blocked = guard.start()
            self.addCleanup(guard.stop)
            self.addCleanup(blocked.assert_not_called)

    async def check(self, failure=None, at=None, expected=CALL, diagnostic=None):
        for module, service, tool, args in CASES:
            with self.subTest(service=service, failure=failure, stage=at):
                server = FakeServer(self, module, tool, args, at, failure)
                stdout, stderr = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    code = await asyncio.wait_for(
                        module.main(
                            transport=httpx.MockTransport(server),
                            timeout=0.25 if failure == "hang" else 5,
                        ),
                        timeout=10,
                    )
                self.assertEqual(server.methods, expected)
                self.assertEqual(len(server.requests), len(expected))
                for request in server.requests:
                    self.assertEqual(str(request.url), module.URL)
                    self.assertEqual(request.method, "POST")
                    for header in ("authorization", "cookie", "x-api-key"):
                        self.assertNotIn(header, request.headers)
                self.assertNotIn(UNTRUSTED, stdout.getvalue() + stderr.getvalue())
                if diagnostic is None:
                    self.assertEqual(code, 0)
                    self.assertIn("MCP protocol:", stdout.getvalue())
                    count = 0 if failure == "empty_content" else 1
                    self.assertIn(f"{tool} OK. Content blocks: {count}", stdout.getvalue())
                    self.assertEqual(stderr.getvalue(), "")
                else:
                    self.assertEqual(code, 1)
                    self.assertEqual(stdout.getvalue(), "")
                    self.assertIn(service + ":", stderr.getvalue())
                    self.assertIn(diagnostic, stderr.getvalue())

    async def test_success(self):
        await self.check()

    async def test_empty_read_success(self):
        await self.check("empty_content")

    async def test_server_cookie_not_forwarded(self):
        await self.check("cookie")

    async def test_connect_failure(self):
        await self.check("connect", "initialize", INITIAL, "initialize: connection/transport failure")

    async def test_http_timeout(self):
        await self.check("read_timeout", "initialize", INITIAL, "initialize: timeout")

    async def test_overall_timeout(self):
        await self.check("hang", "initialize", INITIAL, "initialize: timeout")

    async def test_authentication_401(self):
        await self.check(401, "initialize", INITIAL, "initialize: authentication/access denied (HTTP 401)")

    async def test_access_denied_403(self):
        await self.check(403, "initialize", INITIAL, "initialize: authentication/access denied (HTTP 403)")

    async def test_wrong_endpoint_404(self):
        await self.check(404, "initialize", INITIAL, "initialize: HTTP 404")

    async def test_redirect_not_followed(self):
        await self.check(302, "initialize", INITIAL, "initialize: unexpected redirect (HTTP 302)")

    async def test_notifying_initialized_auth_failure(self):
        # SDK may log the failure internally; the CLI suppresses raw SDK logs.
        with self.assertLogs("mcp.client.streamable_http", level="ERROR"):
            await self.check(401, "notifications/initialized",
                             INITIAL + ["notifications/initialized"],
                             "notifications/initialized: authentication/access denied (HTTP 401)")

    async def test_tools_list_http_failure(self):
        await self.check(503, "tools/list", LIST, "tools/list: HTTP 503")

    async def test_tools_list_auth_failure(self):
        await self.check(401, "tools/list", LIST, "tools/list: authentication/access denied (HTTP 401)")

    async def test_tools_list_rpc_failure(self):
        await self.check("rpc", "tools/list", LIST, "tools/list: MCP protocol/request failure")

    async def test_tools_list_timeout(self):
        await self.check("hang", "tools/list", LIST, "tools/list: timeout")

    async def test_missing_read_tool(self):
        await self.check("missing", expected=LIST, diagnostic="tools/list: required read tool missing")

    async def test_empty_tool_list(self):
        await self.check("empty_list", expected=LIST,
                         diagnostic="tools/list: required read tool missing")

    async def test_malformed_tool_list(self):
        await self.check("malformed_list", expected=LIST,
                         diagnostic="tools/list: connection or MCP protocol failure")

    async def test_paginated_tools(self):
        await self.check("paginated", expected=LIST + ["tools/list", "tools/call"])

    async def test_paginated_cursor_cycle(self):
        await self.check("cursor_cycle", expected=LIST + ["tools/list"],
                         diagnostic="tools/list: repeated tools/list cursor")

    async def test_tool_execution_error(self):
        await self.check("tool_error", diagnostic="returned an MCP tool error")

    async def test_tool_execution_timeout(self):
        await self.check("hang", "tools/call", CALL, "tools/call: timeout")


class OfflineCLI(unittest.TestCase):
    setUp = OfflineMCP.setUp

    def test_direct_script_exit_status_and_sanitized_output(self):
        real_client = httpx.AsyncClient
        for module, service, tool, args in CASES:
            for failure in (None, 401, 302):
                with self.subTest(service=service, failure=failure):
                    server = FakeServer(self, module, tool, args,
                                        "notifications/initialized", failure)
                    def mocked_client(*a, **kw):
                        kw["transport"] = httpx.MockTransport(server)
                        return real_client(*a, **kw)
                    path = Path(module.__file__)
                    stdout, stderr = io.StringIO(), io.StringIO()
                    with patch.object(httpx, "AsyncClient", side_effect=mocked_client), \
                            patch.object(sys, "path", [str(path.parent), *sys.path]), \
                            contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                        with self.assertRaises(SystemExit) as exit_ctx:
                            runpy.run_path(str(path), run_name="__main__")
                    self.assertEqual(exit_ctx.exception.code, 0 if failure is None else 1)
                    self.assertEqual(server.methods, CALL if failure is None else
                                     INITIAL + ["notifications/initialized"])
                    if failure is None:
                        self.assertIn(f"{tool} OK", stdout.getvalue())
                        self.assertEqual(stderr.getvalue(), "")
                    else:
                        self.assertEqual(stdout.getvalue(), "")
                        self.assertIn(f"HTTP {failure}", stderr.getvalue())
                    self.assertNotIn(UNTRUSTED, stdout.getvalue() + stderr.getvalue())
                    self.assertNotIn("example.invalid", stderr.getvalue())
                    self.assertNotIn("Traceback", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
