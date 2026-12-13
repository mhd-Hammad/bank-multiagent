# sets up login for step 6
# it makes the signing key pair once with the private key in backend/keys for the api only and the public key in infra/mcp for the servers
# it makes the small database login auth_api that can reach only the login tables and saves its password in backend/.env
# it gives every customer a login with the demo password stored as an argon2id hash
# run app_db_setup.py first so the tables exist and mcp_setup.py so the server files exist
# safe to run again because the key and the password are kept and only customers without a login get one

import secrets
import sys

import psycopg
from argon2 import PasswordHasher
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from psycopg import sql

from fineract_api import AGENT_ENV_FILE, ROOT, read_env, set_env

HOST, PORT, DB = "127.0.0.1", 5433, "bankapp"
ROLE = "auth_api"
PRIVATE_KEY = ROOT / "backend" / "keys" / "jwt_private.pem"
PUBLIC_KEY = ROOT / "infra" / "mcp" / "jwt_public.pem"

# every mock customer gets this password and it is a demo value on purpose
# the check that matters is that a token only ever opens its own customer and that does not depend on the password
DEMO_PASSWORD = "Demo@2026"

# what the login may do and nothing outside this list
GRANTS = [
    "select (id, cif, status) on customer_profiles",
    "select, update on customer_logins",
    "select, insert, update on sessions",
    "insert on audit_log",
]


def admin() -> psycopg.Connection:
    return psycopg.connect(host=HOST, port=PORT, dbname=DB, user="postgres", password=read_env()["POSTGRES_PASSWORD"], autocommit=True)


# makes the key pair when there is none and always writes the public key again from the private one
def setup_keys() -> None:
    if PRIVATE_KEY.exists():
        key = serialization.load_pem_private_key(PRIVATE_KEY.read_bytes(), password=None)
        print("signing key exists and is kept")
    else:
        key = ec.generate_private_key(ec.SECP256R1())
        PRIVATE_KEY.parent.mkdir(parents=True, exist_ok=True)
        PRIVATE_KEY.write_bytes(
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        )
        print("signing key made in backend/keys")
    PUBLIC_KEY.parent.mkdir(parents=True, exist_ok=True)
    PUBLIC_KEY.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    print("public key written to infra/mcp for the servers")


# makes the login with its own password and gives it only its listed rights
def setup_database_role() -> None:
    have = read_env(AGENT_ENV_FILE)
    password = have.get("AUTH_DB_PASSWORD") or secrets.token_hex(24)
    set_env("AUTH_DB_USER", ROLE, AGENT_ENV_FILE)
    set_env("AUTH_DB_PASSWORD", password, AGENT_ENV_FILE)
    with admin() as conn:
        exists = conn.execute("select 1 from pg_roles where rolname = %s", (ROLE,)).fetchone()
        verb = "alter" if exists else "create"
        conn.execute(sql.SQL(f"{verb} role {{}} with login password {{}} nosuperuser nocreatedb nocreaterole").format(sql.Identifier(ROLE), sql.Literal(password)))
        conn.execute(sql.SQL("grant connect on database {} to {}").format(sql.Identifier(DB), sql.Identifier(ROLE)))
        missing = [t for t in ("customer_logins", "sessions") if not conn.execute("select to_regclass(%s)", (t,)).fetchone()[0]]
        if missing:
            sys.exit(f"missing tables {missing}. run scripts/app_db_setup.py first")
        conn.execute(sql.SQL("grant usage on schema public to {}").format(sql.Identifier(ROLE)))
        # start from nothing so a rerun after a change removes old rights
        conn.execute(sql.SQL("revoke all on all tables in schema public from {}").format(sql.Identifier(ROLE)))
        for grant in GRANTS:
            conn.execute(sql.SQL(f"grant {grant} to {{}}").format(sql.Identifier(ROLE)))
    print(f"{ROLE}: database login ready with {len(GRANTS)} grants")


# gives every customer without a login the demo password
def seed_logins() -> None:
    hasher = PasswordHasher()
    with admin() as conn:
        todo = conn.execute(
            "select id from customer_profiles where id not in (select customer_id from customer_logins) order by id"
        ).fetchall()
        for (customer_id,) in todo:
            conn.execute("insert into customer_logins (customer_id, password_hash) values (%s, %s)", (customer_id, hasher.hash(DEMO_PASSWORD)))
        total = conn.execute("select count(*) from customer_logins").fetchone()[0]
    print(f"logins added: {len(todo)}, customers with a login now: {total}")


def main() -> None:
    setup_keys()
    setup_database_role()
    seed_logins()
    print(f"every mock customer signs in with the demo password {DEMO_PASSWORD}")


if __name__ == "__main__":
    main()
