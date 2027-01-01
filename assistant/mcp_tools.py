"""The wearer's own MCP servers, as tools for the Claude adapter. Needs `mcp` and `anthropic`.

The config file has the usual `mcpServers` shape plus one key, `allow`: the tools that may run
without asking. Every other tool is shown on the lens first and runs only if the wearer allows it.
`${NAME}` in `env`, `headers`, `url` and `args` is taken from the environment, so the file holds no secrets.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import mcp
from anthropic.lib.tools.mcp import UnsupportedMCPValueError, mcp_content
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

CONNECT_SECONDS = 15
CALL_SECONDS = 60
RECONNECT_WAIT_SECONDS = 5
RETRY_SECONDS = (1, 2, 5, 10, 30)
MAX_RESULT_CHARS = 100_000


class ToolFailed(Exception):
    """The reason is sent to the model as a failed tool result."""


def _expand(value, where: str):
    if isinstance(value, str):
        def replace(match: re.Match) -> str:
            if match[1] not in os.environ:
                raise ValueError(f"{where}: environment variable {match[1]} is not set")
            return os.environ[match[1]]
        return re.sub(r"\$\{(\w+)\}", replace, value)
    if isinstance(value, list):
        return [_expand(item, where) for item in value]
    if isinstance(value, dict):
        return {key: _expand(item, where) for key, item in value.items()}
    return value


def load_config(path: str | Path) -> dict[str, dict]:
    servers = json.loads(Path(path).read_text(encoding="utf-8")).get("mcpServers")
    if not isinstance(servers, dict):
        raise ValueError("the MCP config needs an 'mcpServers' object")
    for name, config in servers.items():
        if not re.fullmatch(r"[A-Za-z0-9-]{1,24}", name):
            raise ValueError(f"MCP server name {name!r}: use up to 24 letters, digits and hyphens")
        if not isinstance(config, dict) or ("command" in config) == ("url" in config):
            raise ValueError(f"MCP server {name!r} needs either 'command' or 'url'")
        allow = config.get("allow", [])
        if not isinstance(allow, list) or not all(isinstance(tool, str) for tool in allow):
            raise ValueError(f"MCP server {name!r}: 'allow' must be a list of tool names")
    return {name: _expand(config, f"MCP server {name!r}") for name, config in servers.items()}


@dataclass(frozen=True)
class Tool:
    api_name: str  # what the model calls
    server: str
    name: str      # what the MCP server calls it
    free: bool     # listed in `allow`: runs without asking
    definition: dict

    @property
    def label(self) -> str:
        return f"{self.server}: {self.name}"


class _Server:
    """One connection, opened and closed inside one task, and reopened when it drops."""

    def __init__(self, name: str, config: dict) -> None:
        self.name, self.config = name, config
        self.client: mcp.Client | None = None
        self.tools: list = []
        self.tried = asyncio.Event()  # the first attempt ended, well or badly
        self._ready = asyncio.Event()
        self._dropped = asyncio.Event()
        self.task = asyncio.create_task(self._keep_connected())

    @asynccontextmanager
    async def _connect(self):
        if "command" in self.config:
            target = mcp.StdioServerParameters(command=self.config["command"], args=self.config.get("args", []),
                                               env=self.config.get("env"), cwd=self.config.get("cwd"))
            async with mcp.Client(target) as client:
                yield client
        else:
            async with create_mcp_http_client(headers=self.config.get("headers")) as http:
                async with mcp.Client(streamable_http_client(self.config["url"], http_client=http)) as client:
                    yield client

    async def _keep_connected(self) -> None:
        failures = 0
        while True:
            self._dropped.clear()
            try:
                async with self._connect() as client:
                    tools, cursor = [], None
                    while True:
                        page = await client.list_tools(cursor=cursor)
                        tools += page.tools
                        if not (cursor := page.next_cursor):
                            break
                    self.tools, self.client, failures = tools, client, 0
                    self._ready.set()
                    self.tried.set()
                    await self._dropped.wait()
            except Exception as error:  # noqa: BLE001 - one broken server must not take the others down
                while getattr(error, "exceptions", None):  # an ExceptionGroup says nothing by itself
                    error = error.exceptions[0]
                # Only the type: the message can carry the URL, and the URL can carry a key.
                print(f"MCP server {self.name!r}: {type(error).__name__}", file=sys.stderr)
            finally:
                self.client = None
                self._ready.clear()
                self.tried.set()
            await asyncio.sleep(RETRY_SECONDS[min(failures, len(RETRY_SECONDS) - 1)])
            failures += 1

    async def call(self, tool: str, arguments: dict):
        try:
            await asyncio.wait_for(self._ready.wait(), RECONNECT_WAIT_SECONDS)
        except asyncio.TimeoutError:
            raise ToolFailed(f"The {self.name} server is not connected.") from None
        try:
            return await self.client.call_tool(tool, arguments, read_timeout_seconds=CALL_SECONDS)
        except mcp.RequestTimeoutError:
            raise ToolFailed(f"No answer in {CALL_SECONDS} s. The action may or may not have happened.") from None
        except mcp.SessionNotFoundError:
            self._dropped.set()
            raise ToolFailed("The server had restarted, so this did not run. It can be tried again.") from None
        except mcp.ConnectionClosedError:
            # Not retried: the call may have gone through before the connection dropped.
            self._dropped.set()
            raise ToolFailed("The connection dropped. The action may or may not have happened.") from None
        except mcp.MCPError as error:
            raise ToolFailed(str(error)) from None


class McpTools:
    """All the servers. Every method runs in the adapter's event loop."""

    def __init__(self, servers: dict[str, dict]) -> None:
        self._config = servers
        self._servers: dict[str, _Server] = {}

    async def start(self) -> None:
        self._servers = {name: _Server(name, config) for name, config in self._config.items()}
        for server in self._servers.values():
            try:
                await asyncio.wait_for(server.tried.wait(), CONNECT_SECONDS)
            except asyncio.TimeoutError:
                print(f"MCP server {server.name!r}: still connecting; going on without it", file=sys.stderr)

    async def close(self) -> None:
        tasks = [server.task for server in self._servers.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def snapshot(self) -> dict[str, Tool]:
        """The tools as they are now, in a fixed order. One conversation keeps one snapshot: changing
        the list midway would invalidate the prompt cache and the model's earlier reasoning."""
        found: dict[str, Tool] = {}
        for server in sorted(self._servers.values(), key=lambda s: s.name):
            allow = set(server.config.get("allow", []))
            if server.tools and (unknown := allow - {tool.name for tool in server.tools}):
                print(f"MCP server {server.name!r} has no tool named {sorted(unknown)}", file=sys.stderr)
            for tool in sorted(server.tools, key=lambda t: t.name):
                api_name = f"{server.name}__" + re.sub(r"[^A-Za-z0-9_-]", "_", tool.name)
                if len(api_name) > 64 or api_name in found:
                    print(f"MCP tool {server.name}: {tool.name!r} skipped (name too long or repeated)", file=sys.stderr)
                    continue
                found[api_name] = Tool(api_name, server.name, tool.name, tool.name in allow, {
                    "name": api_name, "description": tool.description or tool.name, "input_schema": tool.input_schema})
        return found

    async def call(self, tool: Tool, arguments: dict) -> tuple[list[dict], bool]:
        """(content for the model, whether it is an error)."""
        try:
            result = await self._servers[tool.server].call(tool.name, arguments)
        except ToolFailed as error:
            return [{"type": "text", "text": str(error)}], True
        content, left = [], MAX_RESULT_CHARS
        for item in result.content:
            try:
                block = dict(mcp_content(item))
            except UnsupportedMCPValueError:
                block = {"type": "text", "text": "[content of a kind that cannot be shown to the model]"}
            if block["type"] == "text":
                if len(block["text"]) > left:
                    block["text"] = block["text"][:left] + f"\n[cut: the result was longer than {MAX_RESULT_CHARS} characters]"
                left = max(0, left - len(block["text"]))
            content.append(block)
        if not content:
            content = [{"type": "text", "text": json.dumps(result.structured_content, ensure_ascii=False)
                        if result.structured_content is not None else "(no output)"}]
        return content, bool(result.is_error)
