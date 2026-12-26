"""An MCP server that reports the name given as its first argument."""

import sys

from mcp.server.mcpserver import MCPServer

if __name__ == "__main__":
    mcp = MCPServer(sys.argv[1])

    @mcp.tool(name="b")
    def tool() -> str:
        """Return a fixed string."""
        return "ok"

    mcp.run()
