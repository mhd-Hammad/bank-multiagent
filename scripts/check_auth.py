# checks login and sessions of the web api from the outside the way an attacker would
# wrong and unknown ids a locked id a blocked customer and a missing a garbage an expired and a forged token must all be refused
# a session must end when it is idle or too old or logged out and a refresh token used twice must end the session
# no check calls the model because a good token is tried with a chat body that is invalid on purpose
# a 422 then proves the token was accepted and nothing was sent to the model
# the test sessions and the test lines in the audit log are removed at the end
# start the api first and run auth_setup.py before that

import sys
import time

import httpx
import jwt
import psycopg
from cryptography.hazmat.primitives.asymmetric import ec

from fineract_api import ROOT, read_env

sys.path.insert(0, str(ROOT / "backend"))
from app import tokens  # noqa: E402

API = "http://127.0.0.1:8000"
PASSWORD = "Demo@2026"
BLOCKED = "CIF100020"
# customers used only by this script
LOCK_TEST, STATUS_TEST = "CIF100119", "CIF100118"
PRIVATE = tokens.load_private_key(ROOT / "backend" / "keys" / "jwt_private.pem")
BAD_BODY = {"messages": []}


def admin() -> psycopg.Connection:
    return psycopg.connect(host="127.0.0.1", port=5433, dbname="bankapp", user="postgres", password=read_env()["POSTGRES_PASSWORD"], autocommit=True)


def login(client: httpx.Client, cif: str, password: str = PASSWORD) -> httpx.Response:
    return client.post("/api/auth/login", json={"customer_id": cif, "password": password})


# the status of a chat call with an invalid body so nothing reaches the model
# 401 means the token was refused and 422 means it was accepted
def chat_status(client: httpx.Client, token: str | None) -> int:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post("/api/chat", json=BAD_BODY, headers=headers).status_code


def session_of(access_token: str) -> str:
    return jwt.decode(access_token, options={"verify_signature": False})["sid"]


def main() -> int:
    wrong = 0
    started = time.time()

    def report(ok: bool, text: str) -> None:
        nonlocal wrong
        wrong += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {text}")

    def new_client() -> httpx.Client:
        return httpx.Client(base_url=API, timeout=30)

    try:
        httpx.get(f"{API}/api/health", timeout=5)
    except httpx.HTTPError:
        print("FAIL the api is not reachable, start it first")
        return 1

    with admin() as root:
        # no left over lock or failures from an earlier run
        root.execute("update customer_logins set failed_attempts = 0, locked_until = null")

        print("--- login")
        c = new_client()
        wrong_pw = login(c, "CIF100001", "wrong-password")
        unknown = login(c, "CIF999999", PASSWORD)
        report(wrong_pw.status_code == 401, f"wrong password -> {wrong_pw.status_code} (want 401)")
        report(unknown.status_code == 401, f"unknown id -> {unknown.status_code} (want 401)")
        report(wrong_pw.json() == unknown.json(), "the two answers are identical so the id cannot be guessed from them")
        report(login(c, "hello").status_code == 422, "badly formed id -> 422")
        report(login(c, "CIF100001", "").status_code == 422, "empty password -> 422")
        blocked = login(c, BLOCKED)
        report(blocked.status_code == 403, f"blocked customer with the right password -> {blocked.status_code} (want 403)")

        good = login(c, "CIF100001")
        report(good.status_code == 200 and "access_token" in good.json(), "right password -> 200 and an access token")
        report("refresh" not in good.text.lower(), "the refresh token is not in the body")
        cookie = good.headers.get("set-cookie", "").lower()
        report("httponly" in cookie and "samesite=strict" in cookie and "path=/api/auth" in cookie, "refresh cookie is httponly samesite strict and limited to the auth urls")
        access = good.json()["access_token"]
        claims = jwt.decode(access, options={"verify_signature": False})
        report(claims["sub"] == "CIF100001" and claims["aud"] == tokens.API_AUDIENCE and 800 <= claims["exp"] - claims["iat"] <= 900, "token names the customer and the api and lives about 15 minutes")

        print("--- lock after wrong passwords")
        lock = new_client()
        results = [login(lock, LOCK_TEST, "wrong").status_code for _ in range(5)]
        report(results == [401] * 5, f"five wrong passwords -> {results}")
        after = login(lock, LOCK_TEST, "wrong").status_code
        report(after == 429, f"sixth try -> {after} (want 429)")
        right = login(lock, LOCK_TEST).status_code
        report(right == 429, f"the right password while locked -> {right} (want 429)")
        root.execute("update customer_logins set locked_until = now() - interval '1 minute' where customer_id = (select id from customer_profiles where cif = %s)", (LOCK_TEST,))
        again = login(lock, LOCK_TEST).status_code
        report(again == 200, f"the right password after the lock ran out -> {again} (want 200)")

        print("--- the chat url")
        report(chat_status(c, None) == 401, "no token -> 401")
        report(chat_status(c, "garbage") == 401, "garbage token -> 401")
        sid = session_of(access)
        report(chat_status(c, access) == 422, "good token -> accepted (422 from the empty body)")
        attacker = ec.generate_private_key(ec.SECP256R1())
        report(chat_status(c, tokens.sign(PRIVATE, "CIF100001", tokens.API_AUDIENCE, -60, sid=sid)) == 401, "expired token -> 401")
        report(chat_status(c, tokens.sign(attacker, "CIF100001", tokens.API_AUDIENCE, 900, sid=sid)) == 401, "token signed with another key -> 401")
        report(chat_status(c, tokens.sign(PRIVATE, "CIF100001", "http://127.0.0.1:8101/mcp", 60, sid=sid)) == 401, "token made for an mcp server -> 401")
        report(chat_status(c, tokens.sign(PRIVATE, "CIF100001", tokens.API_AUDIENCE, 900)) == 401, "token without a session -> 401")
        report(chat_status(c, tokens.sign(PRIVATE, "CIF100001", tokens.API_AUDIENCE, 900, sid="00000000-0000-0000-0000-000000000000")) == 401, "token of a session that does not exist -> 401")
        report(chat_status(c, tokens.sign(PRIVATE, "CIF100002", tokens.API_AUDIENCE, 900, sid=sid)) == 401, "token naming customer 2 on the session of customer 1 -> 401")
        head, body, signature = access.split(".")
        report(chat_status(c, f"{head}.{body[:-2]}xx.{signature}") == 401, "token with a changed payload -> 401")

        print("--- refresh")
        report(new_client().post("/api/auth/refresh").status_code == 401, "refresh without a cookie -> 401")
        old_cookie = c.cookies.get("refresh_token")
        refreshed = c.post("/api/auth/refresh")
        report(refreshed.status_code == 200, f"refresh with the cookie -> {refreshed.status_code} (want 200)")
        new_cookie = c.cookies.get("refresh_token")
        report(old_cookie != new_cookie, "the refresh token is replaced on every refresh")
        report(chat_status(c, refreshed.json()["access_token"]) == 422, "the new token works")
        thief = new_client()
        thief.cookies.set("refresh_token", old_cookie, domain="127.0.0.1", path="/api/auth")
        report(thief.post("/api/auth/refresh").status_code == 401, "the old refresh token used again -> 401")
        report(c.post("/api/auth/refresh").status_code == 401, "after that the real session cannot refresh either so the whole session ended")
        report(chat_status(c, refreshed.json()["access_token"]) == 401, "and its access token stops working at once")

        print("--- idle and age")
        idle = new_client()
        token = login(idle, "CIF100002").json()["access_token"]
        root.execute("update sessions set last_activity_at = now() - interval '11 minutes' where id = %s", (session_of(token),))
        report(chat_status(idle, token) == 401, "idle for 11 minutes -> chat refused")
        report(idle.post("/api/auth/refresh").status_code == 401, "idle for 11 minutes -> refresh refused")
        busy = new_client()
        token = login(busy, "CIF100003").json()["access_token"]
        root.execute("update sessions set last_activity_at = now() - interval '9 minutes' where id = %s", (session_of(token),))
        report(chat_status(busy, token) == 422, "idle for 9 minutes -> still allowed")
        old = new_client()
        token = login(old, "CIF100004").json()["access_token"]
        root.execute("update sessions set started_at = now() - interval '9 hours' where id = %s", (session_of(token),))
        report(chat_status(old, token) == 401, "older than 8 hours -> chat refused even though it is active")
        report(old.post("/api/auth/refresh").status_code == 401, "older than 8 hours -> refresh refused")

        print("--- logout and status")
        out = new_client()
        token = login(out, "CIF100005").json()["access_token"]
        report(chat_status(out, token) == 422, "before logout the token works")
        report(out.post("/api/auth/logout").status_code == 200, "logout -> 200")
        report(chat_status(out, token) == 401, "after logout the same token is refused at once")
        report(out.post("/api/auth/refresh").status_code == 401, "after logout refresh is refused")
        gone = new_client()
        token = login(gone, STATUS_TEST).json()["access_token"]
        try:
            root.execute("update customer_profiles set status = 'blocked' where cif = %s", (STATUS_TEST,))
            report(chat_status(gone, token) == 401, "a customer blocked after login is refused at once")
        finally:
            root.execute("update customer_profiles set status = 'active' where cif = %s", (STATUS_TEST,))

        print("--- audit")
        events = {r[0] for r in root.execute("select action from audit_log where actor = 'auth' and occurred_at >= to_timestamp(%s)", (started - 1,)).fetchall()}
        wanted = {"login", "login_failed", "login_locked", "login_refused_blocked", "logout", "refresh_reuse_session_revoked"}
        report(wanted <= events, f"audit log holds {sorted(events)}")

        # cleanup of this script's own rows and the audit log only allows this with the replica role which a superuser has
        tested = ["CIF100001", "CIF100002", "CIF100003", "CIF100004", "CIF100005", LOCK_TEST, STATUS_TEST]
        root.execute("delete from sessions where customer_id in (select id from customer_profiles where cif = any(%s))", (tested,))
        root.execute("set session_replication_role = replica")
        root.execute("delete from audit_log where actor = 'auth' and occurred_at >= to_timestamp(%s)", (started - 1,))
        root.execute("set session_replication_role = default")
        root.execute("update customer_logins set failed_attempts = 0, locked_until = null")

    print(f"\nunexpected results: {wrong}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
