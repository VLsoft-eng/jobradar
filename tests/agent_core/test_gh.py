"""GitHub tools + gh-mcp server tests (ticket B5).

Runs against a local fake GitHub API - no network. The protocol path goes
through the real MCP client (C4) spawning mcp/gh_mcp.py as a subprocess.
"""
from __future__ import annotations

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from agent_core.llm.mock import MockGateway
from agent_core.loop import AgentLoop, LoopConfig
from agent_core.mcp_client import MCPStdioClient, attach_mcp_tools
from agent_core.tools import gh
from agent_core.tools.registry import ToolRegistry
from contracts.llm import FunctionCall, ToolCall, assistant_json_reply, assistant_tool_calls_reply

GH_MCP = Path(__file__).resolve().parents[2] / "mcp" / "gh_mcp.py"

PROFILE = {
    "login": "octocat",
    "name": "Octo Cat",
    "bio": "cats & code",
    "public_repos": 8,
    "followers": 100,
    "html_url": "https://github.com/octocat",
}
REPOS = [
    {"full_name": "octocat/hello", "stargazers_count": 5, "language": "Python", "updated_at": "2026-01-01T00:00:00Z"},
    {"full_name": "octocat/tiny", "stargazers_count": 1, "language": "Go", "updated_at": "2026-02-01T00:00:00Z"},
]
REPO = {
    "full_name": "octocat/hello",
    "description": "demo",
    "stargazers_count": 5,
    "language": "Python",
    "default_branch": "main",
    "updated_at": "2026-01-01T00:00:00Z",
    "html_url": "https://github.com/octocat/hello",
}
EVENTS = [
    {"type": "PushEvent", "repo": {"name": "octocat/hello"}, "created_at": "2026-03-01T00:00:00Z"},
]


class FakeGitHubHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        routes = self.server.routes  # path -> (status, body)
        path, _, query = self.path.partition("?")
        status, body = routes.get(path, (404, {"message": "Not Found"}))
        payload = body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json" if isinstance(body, dict) or isinstance(body, list) else "text/plain")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_args):
        pass


class FakeGitHubServer:
    def __init__(self):
        self.routes = {
            "/users/octocat": (200, PROFILE),
            "/users/octocat/repos": (200, REPOS),
            "/repos/octocat/hello": (200, REPO),
            "/repos/octocat/hello/readme": (200, "# Hello\n\nworld"),
            "/repos/octocat/missing": (404, {"message": "Not Found"}),
            "/users/octocat/events": (200, EVENTS),
        }
        self.server = HTTPServer(("127.0.0.1", 0), FakeGitHubHandler)
        self.server.routes = self.routes
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class GitHubFunctionsTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeGitHubServer()
        self.cfg = {"token": "test-token", "base_url": self.fake.url}

    def tearDown(self):
        self.fake.stop()

    def test_profile(self):
        text = gh.get_profile("octocat", **self.cfg)
        self.assertIn("octocat", text)
        self.assertIn("Octo Cat", text)
        self.assertIn("8", text)

    def test_repos_sorted_by_stars(self):
        text = gh.get_repos("octocat", limit=5, **self.cfg)
        self.assertLess(text.index("octocat/hello"), text.index("octocat/tiny"))

    def test_repo_and_readme(self):
        self.assertIn("demo", gh.get_repo("octocat", "hello", **self.cfg))
        self.assertIn("# Hello", gh.get_readme("octocat", "hello", **self.cfg))

    def test_activity(self):
        self.assertIn("PushEvent", gh.get_activity("octocat", **self.cfg))

    def test_404_raises_github_error(self):
        with self.assertRaises(gh.GitHubError) as ctx:
            gh.get_repo("octocat", "missing", **self.cfg)
        self.assertIn("404", str(ctx.exception))


class GhMcpProtocolTest(unittest.TestCase):
    """DoD B5: агент отвечает на вопросы о профиле через MCP."""

    def setUp(self):
        self.fake = FakeGitHubServer()
        self.client = MCPStdioClient(
            [sys.executable, str(GH_MCP), "--base-url", self.fake.url, "--token", "test-token"]
        )
        self.client.initialize()

    def tearDown(self):
        self.client.close()
        self.fake.stop()

    def test_server_lists_five_tools(self):
        names = [t.name for t in self.client.list_tools()]
        self.assertEqual(
            names,
            ["gh_get_profile", "gh_list_repos", "gh_get_repo", "gh_get_readme", "gh_get_activity"],
        )

    def test_call_profile_via_mcp(self):
        result = self.client.call_tool("gh_get_profile", {"username": "octocat"})
        self.assertIn("Octo Cat", result)
        self.assertIn("подписчиков", result)

    def test_call_missing_repo_is_error_text(self):
        result = self.client.call_tool("gh_get_repo", {"owner": "octocat", "repo": "missing"})
        self.assertIn("Error:", result)
        self.assertIn("404", result)

    def test_registry_and_loop(self):
        registry = ToolRegistry()
        attach_mcp_tools(registry, self.client, prefix="")

        result, ok = registry.execute("gh_get_profile", '{"username": "octocat"}')
        self.assertTrue(ok)
        self.assertIn("octocat", result)

        # The model answers a profile question using the MCP tool.
        gateway = MockGateway(
            [
                assistant_tool_calls_reply(
                    [ToolCall(id="g1", function=FunctionCall(name="gh_get_profile", arguments='{"username": "octocat"}'))]
                ),
                assistant_json_reply("У octocat 8 публичных репозиториев и 100 подписчиков."),
            ]
        )
        loop = AgentLoop(gateway, registry, LoopConfig(max_iterations=4))
        final = loop.run([], "расскажи про профиль octocat")
        self.assertIn("100 подписчиков", final.final_text)


if __name__ == "__main__":
    unittest.main()
