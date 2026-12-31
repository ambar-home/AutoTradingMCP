"""Offline checks for the local research tool and the research agent."""
import json
import unittest
from unittest.mock import patch

import requests

from search_server import mcp, search_web


class SearchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.post = self.enterContext(patch("search_server.requests.post"))
        self.response = self.post.return_value.__enter__.return_value
        self.response.status_code = 200
        self.enterContext(patch("search_server.BASE_URL", "http://searxng:8080"))

    async def test_schema_and_bounded_search(self):
        self.enterContext(patch("search_server.socket.gethostbyname", return_value="172.18.0.5"))
        tools = await mcp.list_tools()
        self.assertEqual([t.name for t in tools], ["search_web"])
        rows = [
            None, {"url": "file:///private", "title": "bad"},
            {"url": "https://[bad", "title": "bad"},
            {"url": "https://example.org/item", "title": "  Update  ", "content": "x" * 900,
             "publishedDate": "2026-12-01", "irrelevant": "ignored"},
            {"url": "https://example.org/item", "title": "duplicate"},
            {"url": "https://example.org/more", "title": "More"},
            {"url": "https://example.org/last", "title": "Last"},
        ]
        self.response.iter_content.return_value = [json.dumps({"results": rows}).encode()]
        args = {"query": "  NSE company results  ", "limit": 2, "time_range": "month"}
        await mcp.call_tool("search_web", args)
        self.post.assert_called_once_with(
            "http://searxng:8080/search",
            data={"q": "NSE company results", "format": "json", "language": "en", "time_range": "month"},
            headers={"X-Real-IP": "172.18.0.5"}, timeout=(3, 12), allow_redirects=False, stream=True,
        )
        results = search_web(**args)
        self.assertEqual([r.title for r in results], ["Update", "More"])
        self.assertEqual(len(results[0].snippet), 450)
        self.assertEqual(results[0].published, "2026-12-01")
        self.assertIsNone(results[1].published)

    def test_addresses_stay_private_and_resolution_failure_allows_search(self):
        self.response.iter_content.return_value = [b'{"results":[]}']
        with patch("search_server.BASE_URL", "https://search.example.org"):
            search_web("public query")
            self.assertEqual(self.post.call_args.kwargs["headers"], {})
        with patch("search_server.socket.gethostbyname", side_effect=OSError):
            self.assertEqual(search_web("public query"), [])
            self.assertEqual(self.post.call_args.kwargs["headers"], {})

    async def test_invalid_tool_inputs_never_reach_search(self):
        from mcp.server.fastmcp.exceptions import ToolError

        for fields in ({"query": " "}, {"query": "x"*301}, {"limit": 0}, {"limit": 6},
                       {"limit": True}, {"time_range": "week"}):
            with self.subTest(fields=fields), self.assertRaises(ToolError):
                await mcp.call_tool("search_web", {"query": "NSE", **fields})
        self.post.assert_not_called()

    def test_empty_blocked_or_bad_response(self):
        self.response.iter_content.return_value = [b'{"results":[]}']
        self.assertEqual(search_web("NSE"), [])
        for payload in (b'{"results":[],"unresponsive_engines":[["engine","timeout"]]}',
                        b"{}", b"bad json", b"x"*1_000_001):
            self.response.iter_content.return_value = [payload]
            with self.assertRaises(ValueError):
                search_web("NSE")
        for status in (301, 403, 429, 500):
            self.response.status_code = status
            with self.assertRaisesRegex(ValueError, str(status) if status != 403 else "denied"):
                search_web("NSE")

    def test_no_fallback_or_private_error_details(self):
        self.post.side_effect = requests.Timeout("private fixture")
        with self.assertRaisesRegex(ValueError, "unreachable") as error:
            search_web("NSE")
        self.assertNotIn("private fixture", str(error.exception))
        self.post.assert_called_once()

    async def test_researcher_uses_local_search_and_selected_model(self):
        from mcp_params import researcher_mcp_server_params
        from traders import get_researcher

        params = researcher_mcp_server_params("fixture")
        self.assertEqual(len(params), 3)
        self.assertTrue(params[-1]["args"][0].endswith("search_server.py"))
        self.assertEqual(set(params[-1]["env"]), {"SEARXNG_URL"})
        researcher = await get_researcher([], "gpt-6-luna")
        self.assertEqual(researcher.model, "gpt-6-luna")
        self.assertIn("search_web", researcher.instructions)
        self.assertIn("Summarize", researcher.instructions)
