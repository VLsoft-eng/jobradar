"""gh-mcp (ticket B5): GitHub tools as an MCP server (stdio, JSON-RPC 2.0).

Run: python mcp/gh_mcp.py [--token ENV-or-arg] [--base-url URL] [--timeout 15]
Token: arg --token overrides env GITHUB_TOKEN (credentials stay in env per §6).

Tools: gh_get_profile, gh_list_repos, gh_get_repo, gh_get_readme, gh_get_activity.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent_core.mcp_server import MCPServerBase, serve_stdio  # noqa: E402
from agent_core.tools import gh  # noqa: E402

_SCHEMA_USER = {
    "type": "object",
    "properties": {"username": {"type": "string"}},
    "required": ["username"],
}


class GitHubMCPServer(MCPServerBase):
    name = "gh-mcp"
    version = "0.1.0"

    def __init__(self, token: str = None, base_url: str = gh.GITHUB_API, timeout_s: float = 15.0) -> None:
        self.token = token
        self.base_url = base_url
        self.timeout_s = timeout_s

    def _cfg(self) -> Dict[str, Any]:
        return {"token": self.token, "base_url": self.base_url, "timeout_s": self.timeout_s}

    def list_tools(self) -> List[Dict[str, Any]]:
        repo_schema = {
            "type": "object",
            "properties": {"owner": {"type": "string"}, "repo": {"type": "string"}},
            "required": ["owner", "repo"],
        }
        return [
            {"name": "gh_get_profile", "description": "Профиль пользователя GitHub (login, имя, bio, статистика)", "inputSchema": _SCHEMA_USER},
            {"name": "gh_list_repos", "description": "Публичные репозитории пользователя (топ по звёздам)", "inputSchema": {
                "type": "object",
                "properties": {"username": {"type": "string"}, "limit": {"type": "integer", "description": "default 10"}},
                "required": ["username"],
            }},
            {"name": "gh_get_repo", "description": "Карточка репозитория (описание, звёзды, язык, ветка)", "inputSchema": repo_schema},
            {"name": "gh_get_readme", "description": "README репозитория (markdown, обрезается)", "inputSchema": repo_schema},
            {"name": "gh_get_activity", "description": "Недавние события пользователя (push/PR и т.п.)", "inputSchema": _SCHEMA_USER},
        ]

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Tuple[str, bool]:
        cfg = self._cfg()
        try:
            if name == "gh_get_profile":
                return gh.get_profile(str(arguments["username"]), **cfg), False
            if name == "gh_list_repos":
                return gh.get_repos(str(arguments["username"]), limit=int(arguments.get("limit", 10)), **cfg), False
            if name == "gh_get_repo":
                return gh.get_repo(str(arguments["owner"]), str(arguments["repo"]), **cfg), False
            if name == "gh_get_readme":
                return gh.get_readme(str(arguments["owner"]), str(arguments["repo"]), max_chars=int(arguments.get("max_chars", 4000)), **cfg), False
            if name == "gh_get_activity":
                return gh.get_activity(str(arguments["username"]), limit=int(arguments.get("limit", 10)), **cfg), False
            return f"Error: unknown tool '{name}'", True
        except KeyError as exc:
            return f"Error: missing required argument {exc}", True
        except gh.GitHubError as exc:
            return f"Error: {exc}", True


def main() -> None:
    parser = argparse.ArgumentParser(description="JobRadar gh-mcp server")
    parser.add_argument("--token", default=os.environ.get("GITHUB_TOKEN"))
    parser.add_argument("--base-url", default=gh.GITHUB_API)
    parser.add_argument("--timeout", type=float, default=15.0)
    args = parser.parse_args()
    serve_stdio(GitHubMCPServer(token=args.token, base_url=args.base_url, timeout_s=args.timeout))


if __name__ == "__main__":
    main()
