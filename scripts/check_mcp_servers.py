# checks the three mcp servers from the outside the way an attacker or the agent would
# no token a wrong token another server's token and a hostile browser origin must all be refused
# the right token must list the right tools and read tools must return real data
# nothing here changes data because the only write tool called is asked to confirm first
# start the servers first with run_mcp_servers.py

import asyncio
import json
import sys

import httpx
from mcp.client.client import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from fineract_api import read_env, server_env_path

HOST = "127.0.0.1"
# every port and token comes from that server's own file
PORTS = {n: int(read_env(server_env_path(n))["MCP_PORT"]) for n in ("accounts", "transactions", "service")}
TOOLS = {
    "accounts": {"get_balance"},
    "transactions": {"get_transactions", "request_statement"},
    "service": {"change_address", "request_cheque_book", "update_kyc_document"},
}
# one safe call per server that returns data and writes nothing
SAFE_CALL = {
    "accounts": ("get_balance", {"customer_id": "CIF100001"}),
    "transactions": ("get_transactions", {"customer_id": "CIF100001", "limit": 1}),
    "service": ("update_kyc_document", {"customer_id": "CIF100001", "document_type": "PAN", "document_number": "ABCDE1234F", "confirmed": False}),
}


def url(name: str) -> str:
    return f"http://{HOST}:{PORTS[name]}/mcp"


# a raw post with whatever headers we choose and the body is a plain tools list request
def raw_status(name: str, headers: dict) -> int:
    base = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    try:
        return httpx.post(url(name), headers=base | headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, timeout=10).status_code
    except httpx.HTTPError:
        return -1


# the same client code the agent uses with the bearer token on every request
async def with_token(name: str, token: str, call: tuple | None = None):
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    async with Client(streamable_http_client(url(name), http_client=http)) as client:
        tools = await client.list_tools()
        names = {t.name for t in getattr(tools, "tools", tools)}
        result = None
        if call:
            result = await client.call_tool(call[0], call[1])
        return names, result


def main() -> int:
    env = read_env()
    wrong = 0

    def report(ok: bool, text: str) -> None:
        nonlocal wrong
        wrong += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {text}")

    for name in PORTS:
        token = read_env(server_env_path(name))["MCP_TOKEN"]
        other = read_env(server_env_path([n for n in PORTS if n != name][0]))["MCP_TOKEN"]
        print(f"--- {name} server on port {PORTS[name]}")
        if raw_status(name, {}) == -1:
            report(False, "not reachable, start the servers first")
            continue
        report(raw_status(name, {}) == 401, f"no token -> {raw_status(name, {})} (want 401)")
        report(raw_status(name, {"Authorization": "Bearer wrong"}) == 401, "wrong token -> 401")
        report(raw_status(name, {"Authorization": f"Bearer {other}"}) == 401, "another server's token -> 401")
        report(raw_status(name, {"Authorization": f"Bearer {token}", "Origin": "http://evil.example"}) in (403, 421), f"hostile origin with a good token -> {raw_status(name, {'Authorization': f'Bearer {token}', 'Origin': 'http://evil.example'})} (want 403)")
        report(raw_status(name, {"Authorization": f"Bearer {token}", "Host": "evil.example"}) in (403, 421), f"hostile host header with a good token -> {raw_status(name, {'Authorization': f'Bearer {token}', 'Host': 'evil.example'})} (want 403 or 421)")
        try:
            names, result = asyncio.run(with_token(name, token, SAFE_CALL[name]))
            report(names == TOOLS[name], f"good token lists exactly {sorted(names)}")
            text = "".join(getattr(c, "text", "") for c in result.content)
            data = json.loads(text)
            expected_error = name == "service"
            report((data.get("error") == "needs_confirmation") if expected_error else data.get("ok") is True, f"safe call {SAFE_CALL[name][0]} -> {text[:90]}")
        except Exception as error:
            report(False, f"good token failed: {type(error).__name__}: {str(error)[:120]}")
    print(f"\nunexpected results: {wrong}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
