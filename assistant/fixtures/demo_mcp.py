"""A small MCP server for the tests: one tool that reads, one that writes, and some that misbehave."""
import os
import sys
import time

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

server = MCPServer("demo")


@server.tool()
def list_pending(client: str) -> str:
    """Pending work of a client."""
    return f"{client}: film hook 2 ({os.environ.get('DEMO_MARK', 'no mark')})"


@server.tool()
def add_task(task: str) -> str:
    """Add a task."""
    with open(os.environ["DEMO_TASKS"], "a", encoding="utf-8") as file:
        file.write(task + "\n")
    return "added"


@server.tool()
def fail() -> str:
    """Always fails."""
    raise ToolError("broken on purpose")


@server.tool()
def slow() -> str:
    """Takes long."""
    time.sleep(3)
    return "done"


@server.tool()
def die() -> str:
    """Kills the server."""
    os._exit(1)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        server.run(transport="streamable-http", port=int(sys.argv[1]))
    else:
        server.run()
