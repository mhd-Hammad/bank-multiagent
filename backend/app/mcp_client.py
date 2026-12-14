# the agent's side of mcp
# at startup it asks each server which tools it has and wraps each one as a langchain tool
# each call opens a short connection and closes it again so there is no session to go stale
# every call carries a new signed token that names the signed in customer and one server and lives about a minute
# the token comes from the run config that the api filled in so the model never sees or chooses it
# this process holds the signing key and no bank login and it never imports the bank code

import asyncio
import json
import logging

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from mcp.client.client import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from . import tokens
from .config import settings
from .context import customer_of
from .signing import signing_key

log = logging.getLogger("bank_agent")

SERVERS = ("accounts", "transactions", "service")
# the name on the token that only lists tools and a server refuses every tool call that carries it
DISCOVERY = "discovery"
# tools a server offers that the model must never see
# the api calls them itself with a token that has the confirm scope and the model's own tokens never have one
HIDDEN_TOOLS = {"execute_pending_action"}


# the address of one server
def server_url(name: str) -> str:
    return getattr(settings, f"mcp_{name}_url")


# the error shape the model already knows from the local tools
def error_text(code: str, message: str) -> str:
    return json.dumps({"ok": False, "error": code, "message": message})


# opens a client for one server and every request carries a new signed token made for that server and that customer
# a scope is added only for the call the api makes after the customer pressed confirm
def open_client(name: str, customer_id: str, scope: str | None = None) -> Client:
    url = server_url(name)
    extra = {"scope": scope} if scope else {}
    token = tokens.sign(signing_key(), customer_id or DISCOVERY, url, settings.server_token_seconds, **extra)
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    return Client(streamable_http_client(url, http_client=http))


async def list_server_tools(name: str) -> list:
    async with open_client(name, DISCOVERY) as client:
        tools = await client.list_tools()
        return list(getattr(tools, "tools", tools))


async def call_server_tool(name: str, tool: str, arguments: dict, customer_id: str, scope: str | None = None) -> str:
    async with open_client(name, customer_id, scope) as client:
        result = await client.call_tool(tool, arguments)
        text = "".join(getattr(part, "text", "") for part in result.content)
        failed = getattr(result, "is_error", getattr(result, "isError", False))
        return error_text("tool_error", text or "The tool failed.") if failed else text


# runs one tool call from normal code and always returns text the model can read and never raises
def call_tool(name: str, tool: str, arguments: dict, customer_id: str, scope: str | None = None) -> str:
    try:
        return asyncio.run(asyncio.wait_for(call_server_tool(name, tool, arguments, customer_id, scope), settings.mcp_call_timeout_seconds))
    except TimeoutError:
        log.warning("mcp tool %s on %s timed out", tool, name)
        return error_text("tool_timeout", "The bank tool took too long to answer.")
    except Exception:
        # details stay in the server log and the model gets a plain message
        log.exception("mcp tool %s on %s failed", tool, name)
        return error_text("tool_unavailable", "The bank tools are not reachable right now.")


# wraps one server tool so langgraph can call it and the schema comes from the server
# the config argument is filled in by langchain and is not part of the schema the model sees
def make_tool(server: str, tool) -> StructuredTool:
    schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema")

    def run(config: RunnableConfig, **arguments) -> str:
        return call_tool(server, tool.name, arguments, customer_of(config))

    return StructuredTool(name=tool.name, description=tool.description or "", args_schema=schema, func=run)


# the tools grouped by team and each group comes from the server of that team
# it stops with a clear message when a server is not running because an agent without tools would answer wrongly
def mcp_toolset() -> dict[str, list]:
    toolset: dict[str, list] = {}
    for name in SERVERS:
        try:
            found = asyncio.run(list_server_tools(name))
        except Exception as error:
            raise RuntimeError(f"cannot reach the {name} mcp server at {server_url(name)}. start the servers with scripts/run_mcp_servers.py") from error
        toolset[name] = [make_tool(name, t) for t in found if t.name not in HIDDEN_TOOLS]
        log.info("loaded %s tools from the %s server: %s", len(found), name, [t.name for t in found])
    return toolset


# runs a prepared change on the service server after the customer pressed confirm
# only the api calls this and the token it signs here is the only one in the system with the confirm scope
def execute_pending(customer_id: str, action_id: str, document_number: str | None = None) -> str:
    arguments = {"action_id": action_id}
    # a document number is sent only for a kyc update and only with the click
    if document_number:
        arguments["document_number"] = document_number
    return call_tool("service", "execute_pending_action", arguments, customer_id, scope="confirm")
