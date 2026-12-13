# the agent's side of mcp
# at startup it asks each server which tools it has and wraps each one as a langchain tool
# each call opens a short connection with that server's own token and closes it again so there is no session to go stale
# this process then holds three tokens and no bank login and it never imports the bank code

import asyncio
import json
import logging

from langchain_core.tools import StructuredTool
from mcp.client.client import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from .config import settings

log = logging.getLogger("bank_agent")

SERVERS = ("accounts", "transactions", "service")


# the address and the secret token of one server
def server_target(name: str) -> tuple[str, str]:
    return getattr(settings, f"mcp_{name}_url"), getattr(settings, f"mcp_{name}_token").get_secret_value()


# the error shape the model already knows from the local tools
def error_text(code: str, message: str) -> str:
    return json.dumps({"ok": False, "error": code, "message": message})


# opens a client for one server with its bearer token on every request
def open_client(name: str) -> Client:
    url, token = server_target(name)
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    return Client(streamable_http_client(url, http_client=http))


async def list_server_tools(name: str) -> list:
    async with open_client(name) as client:
        tools = await client.list_tools()
        return list(getattr(tools, "tools", tools))


async def call_server_tool(name: str, tool: str, arguments: dict) -> str:
    async with open_client(name) as client:
        result = await client.call_tool(tool, arguments)
        text = "".join(getattr(part, "text", "") for part in result.content)
        failed = getattr(result, "is_error", getattr(result, "isError", False))
        return error_text("tool_error", text or "The tool failed.") if failed else text


# runs one tool call from normal code and always returns text the model can read and never raises
def call_tool(name: str, tool: str, arguments: dict) -> str:
    try:
        return asyncio.run(asyncio.wait_for(call_server_tool(name, tool, arguments), settings.mcp_call_timeout_seconds))
    except TimeoutError:
        log.warning("mcp tool %s on %s timed out", tool, name)
        return error_text("tool_timeout", "The bank tool took too long to answer.")
    except Exception:
        # details stay in the server log and the model gets a plain message
        log.exception("mcp tool %s on %s failed", tool, name)
        return error_text("tool_unavailable", "The bank tools are not reachable right now.")


# wraps one server tool so langgraph can call it and the schema comes from the server
def make_tool(server: str, tool) -> StructuredTool:
    schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema")

    def run(**arguments) -> str:
        return call_tool(server, tool.name, arguments)

    return StructuredTool(name=tool.name, description=tool.description or "", args_schema=schema, func=run)


# the tools grouped by team and each group comes from the server of that team
# it stops with a clear message when a server is not running because an agent without tools would answer wrongly
def mcp_toolset() -> dict[str, list]:
    toolset: dict[str, list] = {}
    for name in SERVERS:
        try:
            found = asyncio.run(list_server_tools(name))
        except Exception as error:
            raise RuntimeError(f"cannot reach the {name} mcp server at {server_target(name)[0]}. start the servers with scripts/run_mcp_servers.py") from error
        toolset[name] = [make_tool(name, t) for t in found]
        log.info("loaded %s tools from the %s server: %s", len(found), name, [t.name for t in found])
    return toolset
