# checks that each database login of the system can do its own job and is refused everything else
# that is the three mcp logins and the auth_api and chat_api logins of the web api
# no mcp login may touch the login tables or the conversation tables
# the auth_api login may touch only the login tables and the chat_api login only the conversation tables
# every test write is rolled back so nothing changes
# one throwaway request row is made by the admin so the tests have something to point at and it is removed at the end
# run it after mcp_setup.py and again after any change to the grants

import sys

import psycopg
from psycopg import errors

from fineract_api import AGENT_ENV_FILE, read_env, server_env_path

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
SELECT_LOGINS = "select password_hash from customer_logins limit 1"
SELECT_SESSIONS = "select id from sessions limit 1"
SELECT_PROFILE_ID_CIF_STATUS = "select id, cif, status from customer_profiles limit 1"
SELECT_SEGMENT = "select segment from customer_profiles limit 1"
UPDATE_LOGIN_FAILS = "update customer_logins set failed_attempts = 0 where customer_id = (select min(customer_id) from customer_logins)"
INSERT_SESSION = "insert into sessions (customer_id, refresh_hash) select id, 'role-check' from customer_profiles limit 1"
UPDATE_SESSION = "update sessions set revoked_at = now() where id = (select id from sessions limit 1)"
SELECT_CONV = "select id from conversations limit 1"
INSERT_CONV = "insert into conversations (session_id, customer_id) select id, customer_id from sessions limit 1 on conflict (session_id) do nothing"
INSERT_MESSAGE = "insert into messages (conversation_id, role, content) select id, 'user', 'x' from conversations limit 1"
UPDATE_MESSAGE = "update messages set content = 'x' where id = (select min(id) from messages)"
DELETE_MESSAGES = "delete from messages"
DELETE_CONV = "delete from conversations"
SELECT_PENDING = "select id, kind, summary, status, expires_at from pending_actions limit 1"
SELECT_PENDING_DETAILS = "select details from pending_actions limit 1"
INSERT_PENDING = "insert into pending_actions (customer_id, kind, details, summary, expires_at) select id, 'kyc_update', '{}'::jsonb, '{}'::jsonb, now() from customer_profiles limit 1"
UPDATE_PENDING_STATE = "update pending_actions set status = 'cancelled', decided_at = now(), details = '{}'::jsonb where id = (select id from pending_actions limit 1)"
UPDATE_PENDING_RESULT = "update pending_actions set result = '{}'::jsonb where id = (select id from pending_actions limit 1)"
UPDATE_PENDING_KIND = "update pending_actions set kind = 'cheque_book' where id = (select id from pending_actions limit 1)"
UPDATE_PENDING_EXPIRY = "update pending_actions set expires_at = now() + interval '1 day' where id = (select id from pending_actions limit 1)"
DELETE_PENDING = "delete from pending_actions"
SELECT_USAGE = "select conversations from chat_usage limit 1"
INSERT_USAGE = "insert into chat_usage (customer_id, day, conversations) select customer_id, current_date + 400, 1 from sessions limit 1"
UPDATE_USAGE = "update chat_usage set conversations = 1 where customer_id = (select customer_id from chat_usage limit 1)"
DELETE_USAGE = "delete from chat_usage"
SELECT_REFRESH_HASH = "select refresh_hash from sessions limit 1"
SELECT_SESSION_COLS = "select id, customer_id, started_at, last_activity_at, revoked_at from sessions limit 1"
UPDATE_PASSWORD_HASH_OF_PROFILE = "update customer_profiles set status = 'active' where id = (select min(id) from customer_profiles)"

# each login with the statements to try and whether each should work
EXPECTED = {
    "accounts": [
        (SELECT_PROFILES, True),
        (SELECT_FLAGS, False), (SELECT_CHEQUE, False), (SELECT_AUDIT, False),
        (INSERT_REQUEST, False), (INSERT_AUDIT, False), (UPDATE_VERIFIED, False), (DELETE_REQUESTS, False),
        (SELECT_LOGINS, False), (SELECT_SESSIONS, False), (INSERT_SESSION, False), (SELECT_CONV, False), (INSERT_MESSAGE, False),
        (SELECT_PENDING, False), (INSERT_PENDING, False), (SELECT_USAGE, False), (INSERT_USAGE, False),
    ],
    "transactions": [
        (SELECT_PROFILES, True), (SELECT_FLAGS, True), (INSERT_REQUEST, True), (INSERT_STATEMENT, True), (INSERT_AUDIT, True),
        (SELECT_CHEQUE, False), (INSERT_CHEQUE, False), (UPDATE_VERIFIED, False), (UPDATE_SEGMENT, False),
        (UPDATE_STATUS, False), (SELECT_AUDIT, False), (DELETE_REQUESTS, False),
        (SELECT_LOGINS, False), (SELECT_SESSIONS, False), (INSERT_SESSION, False), (SELECT_CONV, False), (INSERT_MESSAGE, False),
        (SELECT_PENDING, False), (INSERT_PENDING, False), (SELECT_USAGE, False), (INSERT_USAGE, False),
    ],
    "service": [
        (SELECT_PROFILES, True), (INSERT_REQUEST, True), (INSERT_CHEQUE, True), (INSERT_AUDIT, True),
        (UPDATE_VERIFIED, True), (UPDATE_STATUS, True), (SELECT_CHEQUE, True),
        (SELECT_FLAGS, False), (UPDATE_SEGMENT, False), (INSERT_STATEMENT, False), (SELECT_AUDIT, False), (DELETE_REQUESTS, False),
        (SELECT_LOGINS, False), (SELECT_SESSIONS, False), (INSERT_SESSION, False), (SELECT_CONV, False), (INSERT_MESSAGE, False),
        # it makes a proposal and runs it later and moves it through its states but cannot change what the proposal says or when it ends
        (SELECT_PENDING, True), (SELECT_PENDING_DETAILS, True), (INSERT_PENDING, True), (UPDATE_PENDING_STATE, True), (UPDATE_PENDING_RESULT, True),
        (UPDATE_PENDING_KIND, False), (UPDATE_PENDING_EXPIRY, False), (DELETE_PENDING, False),
        (SELECT_USAGE, False), (INSERT_USAGE, False),
    ],
    # the login of the web api reaches only the login tables and the three profile columns it needs
    "auth_api": [
        (SELECT_PROFILE_ID_CIF_STATUS, True), (SELECT_LOGINS, True), (UPDATE_LOGIN_FAILS, True),
        (INSERT_SESSION, True), (UPDATE_SESSION, True), (SELECT_SESSIONS, True), (INSERT_AUDIT, True),
        (SELECT_SEGMENT, False), (UPDATE_SEGMENT, False), (SELECT_FLAGS, False), (SELECT_CHEQUE, False),
        (SELECT_AUDIT, False), (INSERT_REQUEST, False), (DELETE_REQUESTS, False), (UPDATE_VERIFIED, False),
        (UPDATE_PASSWORD_HASH_OF_PROFILE, False), (SELECT_CONV, False), (INSERT_MESSAGE, False),
        (SELECT_PENDING, False), (INSERT_PENDING, False), (SELECT_USAGE, False), (INSERT_USAGE, False),
    ],
    # the login of the chat store reaches only the conversation tables and five session columns
    "chat_api": [
        (SELECT_CONV, True), (INSERT_CONV, True), (INSERT_MESSAGE, True), (DELETE_CONV, True), (SELECT_SESSION_COLS, True),
        (UPDATE_MESSAGE, False), (DELETE_MESSAGES, False), (SELECT_REFRESH_HASH, False), (UPDATE_SESSION, False),
        (SELECT_LOGINS, False), (SELECT_PROFILE_ID_CIF_STATUS, False), (SELECT_AUDIT, False),
        (INSERT_REQUEST, False), (SELECT_FLAGS, False),
        # it may read the card text and cancel and record that and it can never read the exact details or make or run a change
        (SELECT_PENDING, True), (UPDATE_PENDING_STATE, True), (INSERT_AUDIT, True),
        (SELECT_PENDING_DETAILS, False), (INSERT_PENDING, False), (UPDATE_PENDING_RESULT, False), (UPDATE_PENDING_KIND, False),
        (UPDATE_PENDING_EXPIRY, False), (DELETE_PENDING, False),
        # it counts the conversations started each day and it can never delete the count
        (SELECT_USAGE, True), (INSERT_USAGE, True), (UPDATE_USAGE, True), (DELETE_USAGE, False),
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
            # the mcp logins come from their own files and the auth_api login from the agent file
            if name == "auth_api":
                user, password = "auth_api", read_env(AGENT_ENV_FILE)["AUTH_DB_PASSWORD"]
            elif name == "chat_api":
                user, password = "chat_api", read_env(AGENT_ENV_FILE)["CHAT_DB_PASSWORD"]
            else:
                user, password = f"mcp_{name}", read_env(server_env_path(name))["MCP_DB_PASSWORD"]
            conn = psycopg.connect(host=HOST, port=PORT, dbname=DB, user=user, password=password, autocommit=False)
            print(f"--- {user}")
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
