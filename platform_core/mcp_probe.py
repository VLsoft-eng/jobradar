"""Проверка MCP-сервера без агента и LLM: tools/list + вызов одного тула.

    python -m platform_core.mcp_probe --server extcal --tool extcal_get_deadlines --args '{"days": 400}'
    python -m platform_core.mcp_probe --server gh --tool gh_get_profile --args '{"username": "octocat"}'
    python -m platform_core.mcp_probe --server cal          # tools/list (нужен CALDAV_URL)

Код выхода: 0 — ок, 1 — ошибка вызова, 2 — сервер не сконфигурирован.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from agent_core.mcp_client import MCPError, MCPStdioClient
from platform_core.agent_setup import ALL_MCP_SERVERS, default_mcp_servers


def main(argv: list[str] | None = None) -> int:
    from platform_core.interfaces.cli_pretty import _load_env_file

    _load_env_file(Path(__file__).resolve().parents[1] / ".env")  # те же env, что у агента
    parser = argparse.ArgumentParser(description="JobRadar: проба MCP-сервера (C4-клиентом)")
    parser.add_argument("--server", required=True, choices=ALL_MCP_SERVERS)
    parser.add_argument("--tool", default=None,
                        help="имя тула (по умолчанию — только список тулов сервера)")
    parser.add_argument("--args", default="{}", help="JSON-аргументы тула")
    args = parser.parse_args(argv)

    specs = default_mcp_servers([args.server])
    if not specs:
        print(f"сервер '{args.server}' не сконфигурирован "
              "(для cal нужен env CALDAV_URL — см. python -m platform_core.caldav.radicale_stand)")
        return 2
    client = MCPStdioClient(list(specs[0].command))
    try:
        client.initialize()
        tools = client.list_tools()
        print(f"tools[{args.server}]: " + (", ".join(t.name for t in tools) or "(нет)"))
        if not args.tool:
            return 0
        try:
            arguments = json.loads(args.args)
        except json.JSONDecodeError as exc:
            print(f"--args не JSON: {exc}")
            return 2
        result = client.call_tool(args.tool, arguments)
        print(result)
        return 1 if result.startswith("Error:") else 0
    except MCPError as exc:
        print(f"MCP error: {exc}")
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
