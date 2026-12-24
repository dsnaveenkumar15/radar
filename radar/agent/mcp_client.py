# radar/agent/mcp_client.py
"""The upgrade agent as an MCP client. It reaches Radar's own MCP server in memory: the protocol and the tools an outside
client gets, without a network call from the app to itself. When a Trust address is set, Trust checks the tool list first."""
import asyncio
import hashlib
import json
from typing import Callable, Literal

import anyio
from mcp import Client
from pydantic import BaseModel

PREFIX = "radar_"
USED = ("api_changes", "migration_notes")        # what the investigator needs; the other tools are for outside clients
TIMEOUT_S = 5
MAX_RESULT = 8000

_checked: dict[str, tuple[int, bool]] = {}       # SHA-256 of a tool list -> (findings, any critical), kept for this process


class _Finding(BaseModel):
    tool: str
    rule: str
    severity: Literal["critical", "high", "medium", "low"]
    quote: str


class _CheckResult(BaseModel):
    tools_checked: int
    findings: list[_Finding]


def _ask(server, use):
    """Connect, run `use(client)` and disconnect, all inside TIMEOUT_S. The graph is synchronous and has its own thread."""
    async def go():
        with anyio.fail_after(TIMEOUT_S):
            async with Client(server) as client:
                return await use(client)
    return asyncio.run(go())


def _check(listed: list[dict], url: str) -> tuple[int, bool]:
    key = hashlib.sha256(json.dumps(listed, sort_keys=True).encode()).hexdigest()
    if key not in _checked:
        reply = _ask(url, lambda c: c.call_tool("check_tools", {"tools": listed}))
        if reply.is_error:
            raise ValueError("check_tools returned an error")
        result = _CheckResult.model_validate(reply.structured_content)
        if result.tools_checked != len(listed):
            raise ValueError("Trust did not check the whole list")
        _checked[key] = (len(result.findings), any(f.severity == "critical" for f in result.findings))
    return _checked[key]


class RadarTools:
    def __init__(self, server, schemas: list[dict]):
        self.server, self.schemas = server, schemas
        self.names = {s["function"]["name"] for s in schemas}

    def call(self, name: str, args: dict) -> str:
        """One tool call. An error or a timeout comes back as text: it costs the model one turn, not the run."""
        try:
            reply = _ask(self.server, lambda c: c.call_tool(name.removeprefix(PREFIX), args))
        except Exception:
            return f"{name} did not answer; decide from the change text you already have"
        if reply.is_error:
            return "error: " + " ".join(getattr(part, "text", "") for part in reply.content)[:400]
        text = json.dumps(reply.structured_content, ensure_ascii=False)
        return text if len(text) <= MAX_RESULT else text[:MAX_RESULT] + " ... (cut)"


def connect(server, trust_url: str, say: Callable[[str], None]) -> RadarTools:
    """List the server's tools, have Trust check the list, and offer the model the ones it needs. `say` writes one line
    to the visible trace. Without the tools the agent still has the change text of each candidate."""
    off = RadarTools(server, [])
    try:
        tools = _ask(server, lambda c: c.list_tools()).tools
    except Exception:
        say("Radar's MCP server did not answer, so the agent works from the change text it already has.")
        return off
    say(f"Connected to Radar's own MCP server: it lists {len(tools)} tools, and the agent may use {' and '.join(USED)}.")
    if trust_url:
        listed = [{"name": t.name, "description": t.description or "", "inputSchema": t.input_schema} for t in tools]
        try:
            findings, critical = _check(listed, trust_url)
        except Exception:
            say("Trust did not answer, so the tool list was not checked. The run continues, because these are Radar's own tools.")
        else:
            line = f"Tool list checked by Trust: {findings} finding{'' if findings == 1 else 's'}."
            if critical:
                say(line + " At least one is critical, so the MCP tools are off and the agent works from the change text it already has.")
                return off
            say(line)
    return RadarTools(server, [{"type": "function", "function": {
        "name": PREFIX + t.name, "description": t.description or "", "parameters": t.input_schema}} for t in tools if t.name in USED])
