# gives each mcp server its own config file and the smallest access its job needs
# per server it writes infra/mcp/NAME.env with that server's own port and database and fineract logins and where the public key is
# it makes the matching database login and fineract login with only the rights that server uses
# it writes the three server addresses into backend/.env which is the only file the agent reads
# the old shared secret token of step 5 is removed because a signed token from the api replaces it and auth_setup.py makes the keys
# it moves any old MCP keys out of the shared infra/.env into the new files and keeps the same passwords
# safe to run again because every step checks first and a password already saved is kept

import secrets

import psycopg
from psycopg import sql

from fineract_api import AGENT_ENV_FILE, MCP_ENV_DIR
from fineract_api import connect as fineract_connect
from fineract_api import new_password, read_env, server_env_path, set_env, unset_env

SERVERS = ("accounts", "transactions", "service")
PORTS = {"accounts": 8101, "transactions": 8102, "service": 8103}
DB_HOST, DB_PORT, DB_NAME = "127.0.0.1", 5433, "bankapp"
FINERACT_URL = "https://127.0.0.1:8443/fineract-provider/api/v1"

# what each server may do in our own database and nothing outside this list
# a column list means only those columns can be changed
DB_GRANTS = {
    "accounts": [
        "select on customer_profiles",
    ],
    "transactions": [
        "select on customer_profiles, transaction_flags",
        "select, insert on service_requests",
        "insert on statements",
        "insert on audit_log",
    ],
    "service": [
        "select on customer_profiles",
        "update (address_verified_on) on customer_profiles",
        "select, insert on service_requests",
        "update (status, updated_at) on service_requests",
        "select, insert on cheque_books",
        "insert on audit_log",
        # prepared changes waiting for a click and only the state columns can change after they are saved
        "select, insert on pending_actions",
        "update (status, decided_at, details, result) on pending_actions",
    ],
}

# what each server may do in fineract and nothing outside this list
FINERACT_PERMISSIONS = {
    "accounts": ["READ_CLIENT", "READ_SAVINGSACCOUNT"],
    "transactions": ["READ_CLIENT", "READ_SAVINGSACCOUNT"],
    "service": [
        "READ_CLIENT", "READ_SAVINGSACCOUNT",
        "READ_ADDRESS", "UPDATE_ADDRESS",
        "READ_CLIENTIDENTIFIER", "CREATE_CLIENTIDENTIFIER", "UPDATE_CLIENTIDENTIFIER",
        "READ_CODE", "READ_CODEVALUE",
    ],
}


# one connection as the postgres admin and the admin password stays in infra/.env
def admin(dbname: str) -> psycopg.Connection:
    env = read_env()
    return psycopg.connect(host=DB_HOST, port=DB_PORT, dbname=dbname, user="postgres", password=env["POSTGRES_PASSWORD"], autocommit=True)


# writes the file of one server and keeps every value already there
# a value from the old shared infra/.env is moved over so the existing logins keep working
# anything still missing is made new
def write_server_file(name: str) -> dict[str, str]:
    path = server_env_path(name)
    upper = name.upper()
    have = read_env(path)
    old = read_env()

    def pick(key: str, old_key: str, make) -> str:
        return have.get(key) or old.get(old_key) or make()

    values = {
        "MCP_PORT": have.get("MCP_PORT") or str(PORTS[name]),
        "MCP_JWT_PUBLIC_KEY_FILE": "infra/mcp/jwt_public.pem",
        "MCP_DB_HOST": DB_HOST,
        "MCP_DB_PORT": str(DB_PORT),
        "MCP_DB_NAME": DB_NAME,
        "MCP_DB_USER": f"mcp_{name}",
        "MCP_DB_PASSWORD": pick("MCP_DB_PASSWORD", f"MCP_{upper}_DB_PASSWORD", lambda: secrets.token_hex(24)),
        "MCP_FINERACT_URL": FINERACT_URL,
        "MCP_FINERACT_USER": f"mcp_{name}",
        "MCP_FINERACT_PASSWORD": pick("MCP_FINERACT_PASSWORD", f"MCP_{upper}_FINERACT_PASSWORD", new_password),
    }
    MCP_ENV_DIR.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(f"# the {name} mcp server reads this file and nothing else does\n# it holds only this server's own address and logins\n")
    for key, value in values.items():
        set_env(key, value, path)
    # the shared secret of step 5 is gone for good
    unset_env("MCP_TOKEN", path)
    return values


# the agent gets the address of each server and no bank login and no shared token
def write_agent_file(name: str, values: dict[str, str]) -> None:
    upper = name.upper()
    set_env(f"MCP_{upper}_URL", f"http://127.0.0.1:{values['MCP_PORT']}/mcp", AGENT_ENV_FILE)
    unset_env(f"MCP_{upper}_TOKEN", AGENT_ENV_FILE)


# removes the old shared keys from infra/.env once the new file has them
def drop_old_keys(name: str) -> list[str]:
    upper = name.upper()
    removed = []
    for suffix in ("TOKEN", "DB_PASSWORD", "FINERACT_PASSWORD"):
        key = f"MCP_{upper}_{suffix}"
        if unset_env(key):
            removed.append(key)
    return removed


# makes the login for one server and gives it only its own rights
def setup_database_role(name: str, password: str) -> None:
    role = f"mcp_{name}"
    with admin("postgres") as conn:
        exists = conn.execute("select 1 from pg_roles where rolname = %s", (role,)).fetchone()
        verb = "alter" if exists else "create"
        conn.execute(sql.SQL(f"{verb} role {{}} with login password {{}} nosuperuser nocreatedb nocreaterole").format(sql.Identifier(role), sql.Literal(password)))
        conn.execute(sql.SQL("grant connect on database {} to {}").format(sql.Identifier(DB_NAME), sql.Identifier(role)))
    with admin(DB_NAME) as conn:
        conn.execute(sql.SQL("grant usage on schema public to {}").format(sql.Identifier(role)))
        # start from nothing so a rerun after a change removes old rights
        conn.execute(sql.SQL("revoke all on all tables in schema public from {}").format(sql.Identifier(role)))
        for grant in DB_GRANTS[name]:
            conn.execute(sql.SQL(f"grant {grant} to {{}}").format(sql.Identifier(role)))
    print(f"{role}: database login ready with {len(DB_GRANTS[name])} grants")


# makes a fineract role and user for one server and gives the role only its listed permissions
# on a rerun any permission that is no longer listed is taken away again
def setup_fineract_user(fin, name: str, password: str) -> None:
    role_name, username = f"MCP {name.title()}", f"mcp_{name}"
    wanted = set(FINERACT_PERMISSIONS[name])

    role = next((r for r in fin.get("/roles") if r["name"] == role_name), None)
    role_id = role["id"] if role else fin.post("/roles", {"name": role_name, "description": f"least privilege login for the {name} mcp server"})["resourceId"]
    current = {p["code"] for p in fin.get(f"/roles/{role_id}/permissions")["permissionUsageData"] if p.get("selected")}
    change = {code: True for code in wanted} | {code: False for code in current - wanted}
    fin.put(f"/roles/{role_id}/permissions", {"permissions": change})

    user = next((u for u in fin.get("/users") if u["username"] == username), None)
    body = {"password": password, "repeatPassword": password, "roles": [role_id]}
    if user:
        fin.put(f"/users/{user['id']}", body)
    else:
        fin.post(
            "/users",
            {"username": username, "firstname": "MCP", "lastname": name.title(), "email": f"{username}@example.com", "officeId": 1, "sendPasswordToEmail": False, **body},
        )
    print(f"{username}: fineract login ready with {len(wanted)} permissions")


def main() -> None:
    fin = fineract_connect()
    for name in SERVERS:
        values = write_server_file(name)
        write_agent_file(name, values)
        setup_database_role(name, values["MCP_DB_PASSWORD"])
        setup_fineract_user(fin, name, values["MCP_FINERACT_PASSWORD"])
        removed = drop_old_keys(name)
        print(f"{name}: wrote infra/mcp/{name}.env" + (f" and moved {len(removed)} old keys out of infra/.env" if removed else ""))
    print("agent file backend/.env now holds the three server addresses")
    print("next run scripts/auth_setup.py for the signing keys")


if __name__ == "__main__":
    main()
