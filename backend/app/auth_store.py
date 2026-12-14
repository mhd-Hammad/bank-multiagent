# the database side of login
# it reads and writes only the login tables with a login that can reach nothing else
# every rule is one sql statement so two requests at the same time cannot slip through between a check and an update
# values always go in as parameters and never into the query text

import json
import logging
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row

from .config import settings

log = logging.getLogger("bank_agent")


class AuthStore:
    # a short lived connection with dict rows
    @contextmanager
    def _connection(self):
        conn = psycopg.connect(
            host=settings.auth_db_host,
            port=settings.auth_db_port,
            dbname=settings.auth_db_name,
            user=settings.auth_db_user,
            password=settings.auth_db_password.get_secret_value(),
            row_factory=dict_row,
            connect_timeout=5,
        )
        try:
            yield conn
        finally:
            conn.close()

    # the login row of one customer with the lock state and the customer status or nothing when the id is unknown
    def get_login(self, cif: str) -> dict | None:
        with self._connection() as conn:
            return conn.execute(
                """select p.id as customer_id, p.status, l.password_hash,
                          (l.locked_until is not null and l.locked_until > now()) as locked
                   from customer_profiles p join customer_logins l on l.customer_id = p.id
                   where p.cif = %s""",
                (cif,),
            ).fetchone()

    # counts one wrong password and locks the id when the limit is reached
    # a lock that has run out starts the count again from one
    def record_failure(self, customer_id: int, max_failures: int, lock_minutes: int) -> None:
        with self._connection() as conn:
            conn.execute(
                """update customer_logins set
                     failed_attempts = case when locked_until is not null and locked_until <= now() then 1 else failed_attempts + 1 end,
                     locked_until = case
                       when (case when locked_until is not null and locked_until <= now() then 1 else failed_attempts + 1 end) >= %s
                       then now() + make_interval(mins => %s) else null end,
                     updated_at = now()
                   where customer_id = %s""",
                (max_failures, lock_minutes, customer_id),
            )
            conn.commit()

    def clear_failures(self, customer_id: int) -> None:
        with self._connection() as conn:
            conn.execute("update customer_logins set failed_attempts = 0, locked_until = null where customer_id = %s", (customer_id,))
            conn.commit()

    # starts a session and returns its id
    def create_session(self, customer_id: int, refresh_hash: str) -> str:
        with self._connection() as conn:
            row = conn.execute(
                "insert into sessions (customer_id, refresh_hash) values (%s, %s) returning id",
                (customer_id, refresh_hash),
            ).fetchone()
            conn.commit()
        return str(row["id"])

    # one request from a signed in customer
    # the session must be open and not idle and not past the cap and the customer must still be active
    # when it is all true the activity time moves forward and the customer id comes back and otherwise nothing does
    def touch_session(self, session_id: str, idle_minutes: int, max_hours: int) -> str | None:
        with self._connection() as conn:
            row = conn.execute(
                """update sessions s set last_activity_at = now()
                   from customer_profiles p
                   where s.id = %s and p.id = s.customer_id and p.status = 'active'
                     and s.revoked_at is null
                     and s.last_activity_at > now() - make_interval(mins => %s)
                     and s.started_at > now() - make_interval(hours => %s)
                   returning p.cif""",
                (session_id, idle_minutes, max_hours),
            ).fetchone()
            conn.commit()
        return row["cif"] if row else None

    # swaps the refresh token for a new one when the session is still allowed to live
    # the old hash is kept as prev_refresh_hash so a second use of it can be spotted
    def rotate_refresh(self, old_hash: str, new_hash: str, idle_minutes: int, max_hours: int) -> tuple[str, str] | None:
        with self._connection() as conn:
            row = conn.execute(
                """update sessions s set prev_refresh_hash = s.refresh_hash, refresh_hash = %s, last_activity_at = now()
                   from customer_profiles p
                   where s.refresh_hash = %s and p.id = s.customer_id and p.status = 'active'
                     and s.revoked_at is null
                     and s.last_activity_at > now() - make_interval(mins => %s)
                     and s.started_at > now() - make_interval(hours => %s)
                   returning s.id, p.cif""",
                (new_hash, old_hash, idle_minutes, max_hours),
            ).fetchone()
            conn.commit()
        return (str(row["id"]), row["cif"]) if row else None

    # an old refresh token used again means it was copied so the whole session is ended
    def revoke_if_reused(self, refresh_hash: str) -> int | None:
        with self._connection() as conn:
            row = conn.execute(
                "update sessions set revoked_at = now() where prev_refresh_hash = %s and revoked_at is null returning customer_id",
                (refresh_hash,),
            ).fetchone()
            conn.commit()
        return row["customer_id"] if row else None

    # logout ends the session that holds this refresh token whether it is the current one or the one before
    # it returns the customer and the session that ended
    def revoke_by_refresh(self, refresh_hash: str) -> tuple[int, str] | None:
        with self._connection() as conn:
            row = conn.execute(
                """update sessions set revoked_at = now()
                   where (refresh_hash = %s or prev_refresh_hash = %s) and revoked_at is null
                   returning customer_id, id""",
                (refresh_hash, refresh_hash),
            ).fetchone()
            conn.commit()
        return (row["customer_id"], str(row["id"])) if row else None

    # one line in the append only audit log and a failure here is logged and never stops the request
    def audit(self, action: str, customer_id: int | None, details: dict | None = None) -> None:
        try:
            with self._connection() as conn:
                conn.execute(
                    "insert into audit_log (actor, customer_id, action, details) values ('auth', %s, %s, %s::jsonb)",
                    (customer_id, action, json.dumps(details or {})),
                )
                conn.commit()
        except Exception:
            log.exception("audit write failed for %s", action)
