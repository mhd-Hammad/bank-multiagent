# sets up the chat store for step 7
# it makes the small database login chat_api that can reach only the conversation tables and a few session columns
# and the cards of prepared changes which it can read and cancel but never run
# and saves its password in backend/.env which is the only file the agent reads
# run app_db_setup.py first so the tables exist
# safe to run again because the password is kept and the rights are set from nothing each time

import secrets
import sys

import psycopg
from psycopg import sql

from fineract_api import AGENT_ENV_FILE, read_env, set_env

HOST, PORT, DB = "127.0.0.1", 5433, "bankapp"
ROLE = "chat_api"

# what the login may do and nothing outside this list
# the messages of a deleted conversation go with it through the foreign key and need no delete right of their own
GRANTS = [
    "select, insert, update, delete on conversations",
    # the count of conversations started each day and it can never be deleted here
    "select, insert, update on chat_usage",
    "select, insert on messages",
    "select (id, customer_id, started_at, last_activity_at, revoked_at) on sessions",
    # the prepared changes of step 7 as the card shows them and the details with the full values are not readable here
    "select (id, customer_id, kind, summary, status, created_at, expires_at, result) on pending_actions",
    "update (status, decided_at, details) on pending_actions",
    "insert on audit_log",
]


def admin() -> psycopg.Connection:
    return psycopg.connect(host=HOST, port=PORT, dbname=DB, user="postgres", password=read_env()["POSTGRES_PASSWORD"], autocommit=True)


def main() -> None:
    password = read_env(AGENT_ENV_FILE).get("CHAT_DB_PASSWORD") or secrets.token_hex(24)
    set_env("CHAT_DB_USER", ROLE, AGENT_ENV_FILE)
    set_env("CHAT_DB_PASSWORD", password, AGENT_ENV_FILE)
    with admin() as conn:
        missing = [t for t in ("conversations", "messages", "pending_actions", "chat_usage") if not conn.execute("select to_regclass(%s)", (t,)).fetchone()[0]]
        if missing:
            sys.exit(f"missing tables {missing}. run scripts/app_db_setup.py first")
        exists = conn.execute("select 1 from pg_roles where rolname = %s", (ROLE,)).fetchone()
        verb = "alter" if exists else "create"
        conn.execute(sql.SQL(f"{verb} role {{}} with login password {{}} nosuperuser nocreatedb nocreaterole").format(sql.Identifier(ROLE), sql.Literal(password)))
        conn.execute(sql.SQL("grant connect on database {} to {}").format(sql.Identifier(DB), sql.Identifier(ROLE)))
        conn.execute(sql.SQL("grant usage on schema public to {}").format(sql.Identifier(ROLE)))
        # start from nothing so a rerun after a change removes old rights
        conn.execute(sql.SQL("revoke all on all tables in schema public from {}").format(sql.Identifier(ROLE)))
        for grant in GRANTS:
            conn.execute(sql.SQL(f"grant {grant} to {{}}").format(sql.Identifier(ROLE)))
    print(f"{ROLE}: database login ready with {len(GRANTS)} grants")


if __name__ == "__main__":
    main()
