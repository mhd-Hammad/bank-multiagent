# checks what each mcp fineract login can really do
# a read is tried for real and every write is tried with an empty body
# so a missing permission gives 403 and a wrongly granted one gives 400 and never changes anything
# run it after mcp_setup.py and again after any change to the permissions

import sys

from fineract_api import Fineract, read_env, server_env_path

# one seeded customer and account to point the tests at
CLIENT, ACCOUNT = 1, 1

READS = [
    ("read accounts of a client", "GET", f"/clients/{CLIENT}/accounts"),
    ("read one account", "GET", f"/savingsaccounts/{ACCOUNT}"),
]
SERVICE_READS = [
    ("read address", "GET", f"/client/{CLIENT}/addresses"),
    ("read identifiers", "GET", f"/clients/{CLIENT}/identifiers"),
    ("read code lists", "GET", "/codes"),
]
# nothing may be refused for the wrong reason so these must return 403 for every server that should not do them
NEVER_FOR_ANY = [
    ("deposit money", "POST", f"/savingsaccounts/{ACCOUNT}/transactions?command=deposit"),
    ("withdraw money", "POST", f"/savingsaccounts/{ACCOUNT}/transactions?command=withdrawal"),
    ("open an account", "POST", "/savingsaccounts"),
    ("create a client", "POST", "/clients"),
    ("list users", "GET", "/users"),
    ("list roles", "GET", "/roles"),
    ("read configuration", "GET", "/configurations"),
]
READ_ONLY_EXTRA = [
    ("read address", "GET", f"/client/{CLIENT}/addresses"),
    ("change address", "PUT", f"/client/{CLIENT}/addresses"),
    ("read identifiers", "GET", f"/clients/{CLIENT}/identifiers"),
    ("add identifier", "POST", f"/clients/{CLIENT}/identifiers"),
    ("read code lists", "GET", "/codes"),
]


def status(fin: Fineract, method: str, path: str) -> int:
    response = fin.http.request(method, path, json={} if method in ("POST", "PUT") else None)
    return response.status_code


def main() -> int:
    env = read_env()
    wrong = 0

    def check(label: str, fin: Fineract, who: str, method: str, path: str, allowed: bool) -> None:
        nonlocal wrong
        code = status(fin, method, path)
        # allowed means anything but a refusal and a refusal is exactly 401 or 403
        refused = code in (401, 403)
        ok = (not refused) if allowed else refused
        wrong += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {who:13} {'should work' if allowed else 'must be refused':15} got {code} | {label}")

    for name in ("accounts", "transactions", "service"):
        fin = Fineract(f"mcp_{name}", read_env(server_env_path(name))["MCP_FINERACT_PASSWORD"])
        print(f"--- mcp_{name}")
        for label, method, path in READS:
            check(label, fin, name, method, path, True)
        if name == "service":
            for label, method, path in SERVICE_READS:
                check(label, fin, name, method, path, True)
        else:
            for label, method, path in READ_ONLY_EXTRA:
                check(label, fin, name, method, path, False)
        for label, method, path in NEVER_FOR_ANY:
            check(label, fin, name, method, path, False)
    print(f"\nunexpected results: {wrong}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
