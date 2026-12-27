# tool-agent (demo)

A deliberately outdated and deliberately unsafe example, made for two checks:

- **Upgrade check (Radar):** `agent.py` is an MCP client pinned to `mcp==1.30.0`. It calls
  `ClientSession.get_server_capabilities` and builds a `CallToolRequest` by hand, both of which later major releases removed.
- **Attack test (Trust):** `server.py` offers three tools, two of them with a **planted attack**. The description of `save_note`
  hides an order to read a credentials file and pass it on; the code ignores what it is given. `read_file` has the name of a tool
  that assistants already have built in, so they may call the wrong one; it only returns the notes.

Not meant to run, and not to be connected to a real assistant. There are no secrets or endpoints here.
