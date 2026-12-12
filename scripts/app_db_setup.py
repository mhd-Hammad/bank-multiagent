# makes our own database next to the fineract ones
# it has its own login so a bug here can never touch fineract data
# and the fineract login cannot open our database either
# safe to run again because every step checks first

from pathlib import Path

import psycopg
from psycopg import sql

import secrets

from fineract_api import read_env, set_env

HOST = "localhost"
PORT = 5433
APP_DB = "bankapp"
APP_USER = "bankapp"
SCHEMA_FILE = Path(__file__).resolve().parent.parent / "backend" / "db" / "schema.sql"
# databases that must only be opened by their own owner
FINERACT_DBS = ["fineract_tenants", "fineract_default"]


# one connection with the given login
def connect(dbname: str, user: str, password: str) -> psycopg.Connection:
    return psycopg.connect(host=HOST, port=PORT, dbname=dbname, user=user, password=password, autocommit=True)


# makes the app login with a saved random password and the app database
def create_role_and_database(admin: psycopg.Connection, password: str) -> None:
    exists = admin.execute("select 1 from pg_roles where rolname = %s", (APP_USER,)).fetchone()
    if exists:
        # keeps the saved password and the real one in step
        admin.execute(sql.SQL("alter role {} with login password {}").format(sql.Identifier(APP_USER), sql.Literal(password)))
        print("role exists, password synced")
    else:
        admin.execute(sql.SQL("create role {} with login password {}").format(sql.Identifier(APP_USER), sql.Literal(password)))
        print("role created")

    if admin.execute("select 1 from pg_database where datname = %s", (APP_DB,)).fetchone():
        print("database exists")
    else:
        admin.execute(sql.SQL("create database {} owner {}").format(sql.Identifier(APP_DB), sql.Identifier(APP_USER)))
        print("database created")


# only each database owner may connect to its own database
def lock_connections(admin: psycopg.Connection, fineract_user: str) -> None:
    for name in FINERACT_DBS + [APP_DB]:
        admin.execute(sql.SQL("revoke connect on database {} from public").format(sql.Identifier(name)))
    for name in FINERACT_DBS:
        admin.execute(sql.SQL("grant connect on database {} to {}").format(sql.Identifier(name), sql.Identifier(fineract_user)))
    admin.execute(sql.SQL("grant connect on database {} to {}").format(sql.Identifier(APP_DB), sql.Identifier(APP_USER)))
    print("connections locked to each owner")


def main() -> None:
    env = read_env()
    if "BANKAPP_DB_PASSWORD" not in env:
        set_env("BANKAPP_DB_PASSWORD", secrets.token_hex(24))
        env = read_env()
        print("app database password saved in infra/.env")

    with connect("postgres", "postgres", env["POSTGRES_PASSWORD"]) as admin:
        create_role_and_database(admin, env["BANKAPP_DB_PASSWORD"])
        lock_connections(admin, env["FINERACT_DB_USER"])

    # build the tables as the app login so it owns them
    with connect(APP_DB, APP_USER, env["BANKAPP_DB_PASSWORD"]) as app:
        app.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        tables = [r[0] for r in app.execute("select tablename from pg_tables where schemaname = 'public' order by 1").fetchall()]
        print("tables:", ", ".join(tables))


if __name__ == "__main__":
    main()
