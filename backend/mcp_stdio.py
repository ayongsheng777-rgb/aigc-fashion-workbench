"""Local stdio MCP entrypoint (`python -m backend.mcp_stdio`).
Used when a local AI assistant (Claude Desktop, Cursor, Antigravity, WorkBuddy) launches the MCP server directly via stdio.
"""

from __future__ import annotations

import anyio

from backend.mcp_server import MCP_INSTANCE


def main() -> None:
    anyio.run(MCP_INSTANCE.run_stdio_async)


if __name__ == "__main__":
    main()
