# checks that each mcp database login can do its own job and is refused everything else
# every test write is rolled back so nothing changes
# one throwaway request row is made by the admin so the tests have something to point at and it is removed at the end
# run it after mcp_setup.py and again after any change to the grants

import sys

import psycopg
from psycopg import errors

from fineract_api import read_env, server_env_path

HOST, PORT, DB = "127.0.0.1", 5433, "bankapp"
PREP_KEY = "role-check-prep"

SELECT_PROFILES = "select id from customer_profiles limit 1"
SELECT_FLAGS = "select id from transaction_flags limit 1"
SELECT_CHEQUE = "select id from cheque_books limit 1"
SELECT_AUDIT = "select id from audit_log limit 1"
INSERT_REQUEST = "insert into service_requests (customer_id, request_type, payload, idempotency_key) select id, 'statement', '{}'::jsonb, 'role-check' from customer_profiles limit 1"
INSERT_STATEMENT = "insert into statements (request_id, customer_id, fineract_account_id, period_start, period_end, delivery_channel) select id, customer_id, 1, current_date, current_date, 'email' from service_requests where idempotency_key = 'role-check-prep'"
INSERT_CHEQUE = "insert into cheque_books (request_id, customer_id, fineract_account_id, leaves, delivery_address) select id, customer_id, 1, 25, 'x' from service_requests where idempotency_key = 'role-check-prep'"
INSERT_AUDIT = "insert into audit_log (actor, action) values ('role-check', 'role-check')"
UPDATE_VERIFIED = "update customer_profiles set address_verified_on = current_date where id = (select min(id) from customer_profiles)"
UPDATE_SEGMENT = "update customer_profiles set segment = 'standard' where id = (select min(id) from customer_profiles)"
UPDATE_STATUS = "update service_requests set status = 'received', updated_at = now() where id = (select min(id) from service_requests)"
DELETE_REQUESTS = "delete from service_requests"

# each login with the statements to try and whether each should work
EXPECTED = {
    "accounts": [
        (SELECT_PROFILES, True),
        (SELECT_FLAGS, False), (SELECT_CHEQUE, False), (SELECT_AUDIT, False),
        (INSERT_REQUEST, False), (INSERT_AUDIT, False), (UPDATE_VERIFIED, False), (DELETE_REQUESTS, False),
    ],
    "transactions": [
        (SELECT_PROFILES, True), (SELECT_FLAGS, True), (INSERT_REQUEST, True), (INSERT_STATEMENT, True), (INSERT_AUDIT, True),
        (SELECT_CHEQUE, False), (INSERT_CHEQUE, False), (UPDATE_VERIFIED, False), (UPDATE_SEGMENT, False),
        (UPDATE_STATUS, False), (SELECT_AUDIT, False), (DELETE_REQUESTS, False),
    ],
    "service": [
        (SELECT_PROFILES, True), (INSERT_REQUEST, True), (INSERT_CHEQUE, True), (INSERT_AUDIT, True),
        (UPDATE_VERIFIED, True), (UPDATE_STATUS, True), (SELECT_CHEQUE, True),
        (SELECT_FLAGS, False), (UPDATE_SEGMENT, False), (INSERT_STATEMENT, False), (SELECT_AUDIT, False), (DELETE_REQUESTS, False),
    ],
}


# runs one statement and rolls it back so the result is only allowed or refused
def attempt(conn: psycopg.Connection, statement: str) -> str:
    try:
        conn.execute(statement)
        return "allowed"
    except errors.InsufficientPrivilege:
        return "refused"
    except Exception as error:
        return f"error {type(error).__name__}"
    finally:
        conn.rollback()


def admin() -> psycopg.Connection:
    return psycopg.connect(host=HOST, port=PORT, dbname=DB, user="postgres", password=read_env()["POSTGRES_PASSWORD"], autocommit=True)


def main() -> int:
    env = read_env()
    wrong = 0
    with admin() as root:
        root.execute("insert into service_requests (customer_id, request_type, payload, idempotency_key) select id, 'statement', '{}'::jsonb, %s from customer_profiles limit 1 on conflict do nothing", (PREP_KEY,))
    try:
        for name, checks in EXPECTED.items():
            conn = psycopg.connect(host=HOST, port=PORT, dbname=DB, user=f"mcp_{name}", password=read_env(server_env_path(name))["MCP_DB_PASSWORD"], autocommit=False)
            print(f"--- mcp_{name}")
            for statement, should_allow in checks:
                expected = "allowed" if should_allow else "refused"
                result = attempt(conn, statement)
                ok = result == expected
                wrong += not ok
                print(f"{'ok  ' if ok else 'FAIL'} expected {expected:8} got {result:8} | {statement[:80]}")
            conn.close()
    finally:
        with admin() as root:
            root.execute("delete from service_requests where idempotency_key = %s", (PREP_KEY,))
    print(f"\nunexpected results: {wrong}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
