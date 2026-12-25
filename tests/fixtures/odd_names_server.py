"""MCP server whose tool names need escaping to survive Markdown and YAML."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

NAMES = ("b\nc", "back`tick```run", "emoji" + chr(0x1F600))


def build() -> MCPServer:
    server = MCPServer("odd-names")
    for name in NAMES:

        @server.tool(name=name)
        def tool() -> str:
            """Return a fixed string."""
            return "ok"

    return server


if __name__ == "__main__":
    build().run()
