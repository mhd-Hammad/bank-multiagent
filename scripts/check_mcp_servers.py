# checks the three mcp servers from the outside the way an attacker or the agent would
# a missing token a garbage token an expired token a changed token a token for another server a token signed with a different key
# an unsigned token and a token made with the public key as a password must all be refused
# a login token made for the api must not work on a server either
# a customer token must return only that customer's data and an account of another customer must not be reachable
# no tool may offer a customer id argument because the id comes from the token
# nothing here changes data because every call either fails before it prepares anything or only reads
# start the servers first with run_mcp_servers.py and run auth_setup.py before that

import asyncio
import base64
import hashlib
import hmac
import json
import sys

import httpx
from cryptography.hazmat.primitives.asymmetric import ec
from mcp.client.client import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from fineract_api import ROOT, read_env, server_env_path

# the token code of the api is reused so this script signs exactly like the agent does
sys.path.insert(0, str(ROOT / "backend"))
from app import tokens  # noqa: E402

HOST = "127.0.0.1"
PORTS = {n: int(read_env(server_env_path(n))["MCP_PORT"]) for n in ("accounts", "transactions", "service")}
TOOLS = {
    "accounts": {"get_balance"},
    "transactions": {"get_transactions", "request_statement"},
    "service": {"change_address", "request_cheque_book", "update_kyc_document", "execute_pending_action"},
}
# one safe call per server that returns data or an error and writes nothing
# the service call has a bad postcode so it fails before anything is prepared
SAFE_CALL = {
    "accounts": ("get_balance", {}),
    "transactions": ("get_transactions", {"limit": 1}),
    "service": ("change_address", {"address_line": "12 Test Street", "city": "Kochi", "postcode": "12"}),
}
# one call per server that needs a real customer and writes nothing
NEEDS_CUSTOMER = {
    "accounts": ("get_balance", {}),
    "transactions": ("get_transactions", {"limit": 1}),
    "service": ("change_address", {"address_line": "12 Test Street", "city": "Kochi", "postcode": "682001"}),
}
PRIVATE = tokens.load_private_key(ROOT / "backend" / "keys" / "jwt_private.pem")
PUBLIC_PEM = (ROOT / "infra" / "mcp" / "jwt_public.pem").read_bytes()


def url(name: str) -> str:
    return f"http://{HOST}:{PORTS[name]}/mcp"


# a token the way the agent makes it
def good(name: str, cif: str, **options) -> str:
    return tokens.sign(options.pop("key", PRIVATE), cif, options.pop("aud", url(name)), options.pop("ttl", 60), **options)


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


# a token with the header and payload we choose and with no real signature
def forged(name: str, header: dict, signer=None) -> str:
    payload = {"iss": tokens.ISSUER, "sub": "CIF100001", "aud": url(name), "iat": 1, "exp": 9999999999}
    body = b64(json.dumps(header).encode()) + "." + b64(json.dumps(payload).encode())
    return body + "." + (b64(signer(body.encode())) if signer else "")


# the same token with another customer written into the payload and the old signature kept
def changed_subject(token: str, new_sub: str) -> str:
    head, body, signature = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    claims["sub"] = new_sub
    return f"{head}.{b64(json.dumps(claims).encode())}.{signature}"


# a raw post with whatever headers we choose and the body is a plain tools list request
def raw_status(name: str, headers: dict) -> int:
    base = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    try:
        return httpx.post(url(name), headers=base | headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, timeout=10).status_code
    except httpx.HTTPError:
        return -1


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# the same client code the agent uses with the bearer token on every request
async def session(name: str, token: str, call: tuple | None = None):
    http = create_mcp_http_client(headers=bearer(token))
    async with Client(streamable_http_client(url(name), http_client=http)) as client:
        tools = (await client.list_tools())
        tools = list(getattr(tools, "tools", tools))
        result = await client.call_tool(call[0], call[1]) if call else None
        return tools, result


# one tool call as one customer and the answer as parsed json
def run_tool(name: str, cif: str, tool: str, arguments: dict) -> dict:
    _, result = asyncio.run(session(name, good(name, cif), (tool, arguments)))
    return json.loads("".join(getattr(c, "text", "") for c in result.content))


def main() -> int:
    wrong = 0

    def report(ok: bool, text: str) -> None:
        nonlocal wrong
        wrong += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {text}")

    attacker = ec.generate_private_key(ec.SECP256R1())
    others = {n: [m for m in PORTS if m != n][0] for n in PORTS}

    for name in PORTS:
        print(f"--- {name} server on port {PORTS[name]}")
        if raw_status(name, {}) == -1:
            report(False, "not reachable, start the servers first")
            continue
        other = others[name]
        refused = {
            "no token": {},
            "garbage token": bearer("not-a-token"),
            "expired token": bearer(good(name, "CIF100001", ttl=-60)),
            "customer changed in the payload": bearer(changed_subject(good(name, "CIF100001"), "CIF100002")),
            "token made for another server": bearer(good(name, "CIF100001", aud=url(other))),
            "login token made for the api": bearer(good(name, "CIF100001", aud=tokens.API_AUDIENCE)),
            "token signed with another key": bearer(good(name, "CIF100001", key=attacker)),
            "unsigned token with alg none": bearer(forged(name, {"alg": "none", "typ": "JWT"})),
            "hs256 token using the public key as password": bearer(
                forged(name, {"alg": "HS256", "typ": "JWT"}, lambda data: hmac.new(PUBLIC_PEM, data, hashlib.sha256).digest())
            ),
        }
        for label, headers in refused.items():
            status = raw_status(name, headers)
            report(status == 401, f"{label} -> {status} (want 401)")

        token = good(name, "CIF100001")
        origin = raw_status(name, bearer(token) | {"Origin": "http://evil.example"})
        report(origin in (403, 421), f"hostile origin with a good token -> {origin} (want 403)")
        host = raw_status(name, bearer(token) | {"Host": "evil.example"})
        report(host in (403, 421), f"hostile host header with a good token -> {host} (want 403 or 421)")

        try:
            tools, result = asyncio.run(session(name, good(name, "CIF100001"), SAFE_CALL[name]))
            names = {t.name for t in tools}
            report(names == TOOLS[name], f"good token lists exactly {sorted(names)}")
            with_id = [t.name for t in tools if "customer_id" in (getattr(t, "input_schema", None) or getattr(t, "inputSchema")).get("properties", {})]
            report(not with_id, f"no tool offers a customer id argument {with_id or ''}")
            with_flag = [t.name for t in tools if any(k.startswith("confirmed") for k in (getattr(t, "input_schema", None) or getattr(t, "inputSchema")).get("properties", {}))]
            report(not with_flag, f"no tool offers a confirmed flag the model could set {with_flag or ''}")
            # only the hidden tool that the api calls after the click may take a document number
            with_number = [t.name for t in tools if t.name != "execute_pending_action" and "document_number" in (getattr(t, "input_schema", None) or getattr(t, "inputSchema")).get("properties", {})]
            report(not with_number, f"no tool the model can call takes a document number {with_number or ''}")
            text = "".join(getattr(c, "text", "") for c in result.content)
            data = json.loads(text)
            expected = data.get("error") == "invalid_address" if name == "service" else data.get("ok") is True
            report(expected, f"customer token safe call {SAFE_CALL[name][0]} -> {text[:80]}")

            tool, args = NEEDS_CUSTOMER[name]
            _, result = asyncio.run(session(name, good(name, "discovery"), (tool, args)))
            data = json.loads("".join(getattr(c, "text", "") for c in result.content))
            report(data.get("ok") is False and data.get("error") == "not_signed_in", f"token without a customer is refused by the bank -> {data.get('error')}")

            blocked = run_tool(name, "CIF100020", tool, args)
            report(blocked.get("error") == "customer_blocked", f"blocked customer is refused -> {blocked.get('error')}")
            if name == "service":
                # the one tool that runs a change refuses a normal customer token because it has no confirm scope
                ran = run_tool(name, "CIF100001", "execute_pending_action", {"action_id": "00000000-0000-0000-0000-000000000000"})
                report(ran.get("error") == "not_allowed", f"execute_pending_action with an ordinary customer token -> {ran.get('error')}")
        except Exception as error:
            report(False, f"good token failed: {type(error).__name__}: {str(error)[:140]}")

    # whose data comes back is decided by the token alone
    print("--- ownership")
    try:
        mine = run_tool("accounts", "CIF100001", "get_balance", {})
        theirs = run_tool("accounts", "CIF100002", "get_balance", {})
        report(mine["ok"] and theirs["ok"] and mine["data"] != theirs["data"], "two customers get two different balance answers from the same server")
        tail_theirs = theirs["data"][0]["account_no"][-4:]
        tails_mine = {a["account_no"][-4:] for a in mine["data"]}
        if tail_theirs in tails_mine:
            report(False, "test data clash, the two customers share the last four digits")
        else:
            asked = run_tool("transactions", "CIF100001", "get_transactions", {"limit": 1, "account_ending": tail_theirs})
            report(asked.get("ok") is False and asked.get("error") == "account_not_found", f"customer 1 asking for the account of customer 2 -> {asked.get('error')}")
            asked = run_tool("service", "CIF100001", "request_cheque_book", {"leaves": 25, "account_ending": tail_theirs})
            report(asked.get("ok") is False and asked.get("error") == "account_not_found", f"customer 1 ordering a cheque book on the account of customer 2 -> {asked.get('error')}")
    except Exception as error:
        report(False, f"ownership test failed: {type(error).__name__}: {str(error)[:140]}")

    print(f"\nunexpected results: {wrong}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
