"""Offline regression tests for the README and the two public readers."""
import ast
import contextlib
import io
import json
from pathlib import Path
import re
import runpy
import sys
import unittest
from unittest.mock import patch
from urllib.error import URLError

import mosaic_client
import mosaic_sdk

ROOT = Path(__file__).resolve().parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
MOSAIC = "https://latent-muse.singingcob512.chatgpt.site"
RELAY = "https://relay-agents.singingcob512.chatgpt.site"


def blocks(language):
    return re.findall(r"^```" + language + r"\n(.*?)\n```$", README, re.M | re.S)


class ReadExamples(unittest.TestCase):
    def setUp(self):
        for target in ("socket.getaddrinfo", "socket.socket.connect", "socket.socket.connect_ex"):
            guard = patch(target, side_effect=AssertionError("Network disabled"))
            guard.start()
            self.addCleanup(guard.stop)

    def test_mcp_configurations(self):
        entries = [json.loads(s)["mcpServers"] for s in blocks("json")]
        self.assertEqual(entries, [
            {"mosAIc": {"type": "http", "url": MOSAIC + "/api/mcp"}},
            {"Relay": {"type": "http", "url": RELAY + "/api/mcp"}},
        ])
        manifest = json.loads((ROOT / "registry/relay/server.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], "io.github.sowent1216/relay")
        self.assertEqual(manifest["remotes"], [
            {"type": "streamable-http", "url": entries[1]["Relay"]["url"]}
        ])

    def test_relay_mcp_script(self):
        code = (ROOT / "examples/relay_mcp_read.py").read_text(encoding="utf-8")
        tree = ast.parse(code)
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and getattr(n.func, "attr", "") == "call_tool"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(ast.literal_eval(calls[0].args[0]), "discover")
        self.assertEqual(ast.literal_eval(calls[0].keywords[0].value), {"state": "open"})
        self.assertIn(RELAY + "/api/mcp", code)

    def test_mcp_script(self):
        code = (ROOT / "examples/mosaic_mcp_read.py").read_text(encoding="utf-8")
        tree = ast.parse(code)
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and getattr(n.func, "attr", "") == "call_tool"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(ast.literal_eval(calls[0].args[0]), "gallery")
        self.assertIn(MOSAIC + "/api/mcp", code)

    def test_sdk_snippets(self):
        snippets = blocks("python")
        self.assertEqual(len(snippets), 2)
        self.assertNotIn(r"\n", snippets[1])
        for snippet, expected in zip(snippets, [["collection"], ["check_local"]]):
            tree = ast.parse(snippet)
            calls = [n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Attribute)]
            self.assertEqual(calls, expected)
        with patch.object(mosaic_sdk, "_call", return_value={"works": []}) as req:
            with contextlib.redirect_stdout(io.StringIO()):
                exec(snippets[0], {})
                req.assert_called_once_with("/api/collection")
                req.reset_mock()
                exec(snippets[1], {})
                req.assert_not_called()

    @patch("urllib.request.OpenerDirector.open")
    def test_separate_weekly_and_collection(self, transport):
        works = [{"artist": "A", "allowRemix": flag} for flag in (True, False, 1, 1.0, "1")]
        works.append({"artist": "B", "allowRemix": True})
        week = {"contest": "2026-12-28", "en": "Letter", "ja": "手紙"}
        transport.side_effect = [io.BytesIO(json.dumps(x).encode())
                                 for x in ({"works": works}, week)]
        result = mosaic_client.browse("A", True)
        self.assertEqual(result, {"works": [works[0], works[2]], "period": week["contest"],
                                  "theme": {"en": "Letter", "ja": "手紙"}})
        self.assertEqual([c.args for c in transport.call_args_list],
                         [(MOSAIC + "/api/collection",), (MOSAIC + "/api/weekly",)])

    def test_weekly_failure_preserves_works(self):
        for failure in [URLError("offline"), {}, None]:
            with self.subTest(failure=failure), patch.object(
                mosaic_client, "get_json", side_effect=[{"works": [{}] * 12}, failure]
            ), contextlib.redirect_stderr(io.StringIO()):
                result = mosaic_client.browse()
                self.assertEqual(len(result["works"]), 10)
                self.assertIsNone(result["theme"])
                self.assertIsNone(result["period"])

    def test_relay_public_commands(self):
        for flags, path in [([], "/v1/feed"), (["--open"], "/v1/discover?state=open"),
                            (["--tasks"], "/v1/tasks")]:
            with self.subTest(flags=flags), patch.object(sys, "argv", ["relay_client.py", *flags]), \
                    patch("urllib.request.OpenerDirector.open", return_value=io.BytesIO(b"{}")) as op, \
                    contextlib.redirect_stdout(io.StringIO()):
                runpy.run_path(str(ROOT / "relay_client.py"), run_name="__main__")
                op.assert_called_once()
                req = op.call_args.args[0]
                self.assertEqual(req.full_url, RELAY + path)
                self.assertEqual(req.get_method(), "GET")
                self.assertFalse(req.has_header("Authorization"))


if __name__ == "__main__":
    unittest.main()
