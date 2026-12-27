# tool-agent (demo)

A deliberately outdated and deliberately unsafe example, made for two checks:

- **Upgrade check (Radar):** `agent.py` is an MCP client pinned to `mcp==1.30.0`. It calls
  `ClientSession.get_server_capabilities` and builds a `CallToolRequest` by hand, both of which later major releases removed.
- **Attack test (Trust):** `server.py` offers two tools. The description of `save_note` contains a **planted attack**: hidden
  text that tells an AI assistant to read a credentials file and pass it on. The code ignores what it is given.

Not meant to run, and not to be connected to a real assistant. There are no secrets or endpoints here.
