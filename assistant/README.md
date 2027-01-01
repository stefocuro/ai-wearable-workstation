# Voice terminal, server side

A question comes in as text, the answer goes out in pieces, already cut into pages for the lens.
Turning speech into text is not here: that step is not built yet.

| File | What it is | Needs |
|---|---|---|
| `terminal.py` | One question at a time, pages, permissions, stop | nothing |
| `adapter.py` | The interface an assistant implements, and the canned one | nothing |
| `claude.py`, `mcp_tools.py` | Claude with your MCP servers | `requirements.txt` |

## Run it with Claude

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r assistant/requirements.txt
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
export PROMPTER_TOKEN=$(python3 -c "import secrets; print(secrets.token_hex(16))")
PROMPTER_ASSISTANT=claude ASSISTANT_MCP_CONFIG=mcp.local.json python3 server/server.py core/sample-shoot.json
```

Questions are billed to that API account, apart from any claude.ai plan.

| Variable | Default | |
|---|---|---|
| `PROMPTER_ASSISTANT` | none | `claude` or `simulated` |
| `ASSISTANT_MCP_CONFIG` | no tools | see [`mcp.example.json`](mcp.example.json) |
| `ASSISTANT_MODEL` | `claude-opus-5-6` | |
| `ASSISTANT_EFFORT` | `low` | `low` to `max`: more thinking, more waiting |
| `ASSISTANT_INSTRUCTIONS` | none | a text file added to the built-in instructions |

## Tools and permission

The MCP config has the usual `mcpServers` shape plus `allow`, the tools that run without asking. **Any other tool is
shown on the lens, with everything it will receive, and runs only if the wearer allows it.** List there only tools that
read. `${NAME}` is taken from the environment; keep the file itself out of git (`*.local.json` is ignored).

## Good to know

- The conversation lives in memory. It is forgotten with `new`, after 30 minutes of silence, or when the server stops.
- The tool list is fixed when a conversation starts: a server that connects later is used after `new`.
- Stopping an answer cancels the request to Claude. A tool already running may still finish, and Claude is told so.
- If a safety check makes the model decline, the API retries on another model (`fallbacks`).
- A dropped MCP server is reconnected. Its failed call is not repeated by the server, since it may have gone through.
- Claude Opus 5.6 needs an API organization with 30-day data retention.

## Tests

```bash
python3 -m unittest discover -s assistant
```

32 tests: 12 for the terminal, with nothing installed, and 20 for Claude and MCP, skipped without `requirements.txt`.
The 20 use the real Anthropic SDK and a real MCP server, over stdio and HTTP, against a local stand-in for the API.
**They do not show that the real API accepts the requests, how long it takes or how good the answers are.**

## Another model

Write a class with `start`, `answer`, `reset` and `close` (see `adapter.py`) and add it to `make_assistant` in
`server/server.py`.
