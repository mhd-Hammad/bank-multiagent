# our own tables
# they hold what fineract has no place for like the customer segment flags and service requests
# every function opens a short connection and uses plain parameterised sql so values are never glued into queries

import json
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date

import psycopg
from psycopg.rows import dict_row

from .settings import BankLogins, endpoints


# the row from customer_profiles
@dataclass
class Profile:
    id: int
    cif: str
    fineract_client_id: int
    segment: str
    status: str
    address_verified_on: date


class AppStore:
    # an mcp server passes its own database address and small login and local mode passes nothing and gets the all powerful one
    def __init__(
        self,
        user: str | None = None,
        password: str | None = None,
        host: str | None = None,
        port: int | None = None,
        dbname: str | None = None,
    ) -> None:
        if user is None or password is None:
            logins = BankLogins()
            user, password = logins.bankapp_db_user, logins.bankapp_db_password.get_secret_value()
        self._user, self._password = user, password
        self._host = host or endpoints.bankapp_db_host
        self._port = port or endpoints.bankapp_db_port
        self._dbname = dbname or endpoints.bankapp_db_name

    # a short lived connection with dict rows
    @contextmanager
    def _connection(self):
        conn = psycopg.connect(
            host=self._host,
            port=self._port,
            dbname=self._dbname,
            user=self._user,
            password=self._password,
            row_factory=dict_row,
            connect_timeout=5,
        )
        try:
            yield conn
        finally:
            conn.close()

    def get_profile(self, cif: str) -> Profile | None:
        with self._connection() as conn:
            row = conn.execute(
                "select id, cif, fineract_client_id, segment, status, address_verified_on from customer_profiles where cif = %s",
                (cif,),
            ).fetchone()
        return Profile(**row) if row else None

    # open flags for a customer keyed by account and transaction id
    def flags(self, profile_id: int) -> dict[tuple[int, int], str]:
        with self._connection() as conn:
            rows = conn.execute(
                "select fineract_account_id, fineract_transaction_id, status from transaction_flags where customer_id = %s",
                (profile_id,),
            ).fetchall()
        return {(r["fineract_account_id"], r["fineract_transaction_id"]): r["status"] for r in rows}

    # makes a request and its detail row in one transaction
    # the same idempotency key returns the first request and makes no second one
    def create_request(
        self,
        profile_id: int,
        request_type: str,
        payload: dict,
        idempotency_key: str,
        child_sql: str | None = None,
        child_params: tuple = (),
        audit_action: str | None = None,
    ) -> tuple[int, str, bool]:
        with self._connection() as conn, conn.transaction():
            row = conn.execute(
                """insert into service_requests (customer_id, request_type, payload, idempotency_key)
                   values (%s, %s, %s::jsonb, %s)
                   on conflict (customer_id, idempotency_key) do nothing
                   returning id, status""",
                (profile_id, request_type, json.dumps(payload), idempotency_key),
            ).fetchone()
            if row is None:
                existing = conn.execute(
                    "select id, status from service_requests where customer_id = %s and idempotency_key = %s",
                    (profile_id, idempotency_key),
                ).fetchone()
                # a rejected request may be tried again so a short outage never locks the customer out
                # only for requests without a detail row because those cannot be made twice
                if existing["status"] == "rejected" and child_sql is None:
                    conn.execute("update service_requests set status = 'received', updated_at = now() where id = %s", (existing["id"],))
                    return existing["id"], "received", False
                return existing["id"], existing["status"], True
            if child_sql:
                conn.execute(child_sql, (row["id"], profile_id, *child_params))
            conn.execute(
                "insert into audit_log (actor, customer_id, action, target, details) values (%s, %s, %s, %s, %s::jsonb)",
                ("agent", profile_id, audit_action or request_type, f"service_request:{row['id']}", json.dumps(payload)),
            )
            return row["id"], row["status"], False

    # moves a request to its next state
    def set_request_status(self, request_id: int, status: str) -> None:
        with self._connection() as conn:
            conn.execute("update service_requests set status = %s, updated_at = now() where id = %s", (status, request_id))
            conn.commit()

    # true when a cheque book for this account is still on its way
    def has_open_cheque_book(self, profile_id: int, fineract_account_id: int) -> bool:
        with self._connection() as conn:
            row = conn.execute(
                "select 1 from cheque_books where customer_id = %s and fineract_account_id = %s and status in ('requested', 'dispatched')",
                (profile_id, fineract_account_id),
            ).fetchone()
        return row is not None

    # records that the customer confirmed the address today
    def mark_address_verified(self, profile_id: int) -> None:
        with self._connection() as conn:
            conn.execute("update customer_profiles set address_verified_on = current_date where id = %s", (profile_id,))
            conn.commit()

    # saves what a write tool wants to do and a newer one of the same kind replaces the older one that is still waiting
    # the details of a replaced action are wiped
    def create_pending(self, profile_id: int, kind: str, details: dict, summary: dict, ttl_seconds: int) -> tuple[str, int]:
        with self._connection() as conn, conn.transaction():
            conn.execute(
                """update pending_actions set status = 'superseded', decided_at = now(), details = '{}'::jsonb
                   where customer_id = %s and kind = %s and status = 'pending'""",
                (profile_id, kind),
            )
            row = conn.execute(
                """insert into pending_actions (customer_id, kind, details, summary, expires_at)
                   values (%s, %s, %s::jsonb, %s::jsonb, now() + make_interval(secs => %s))
                   returning id""",
                (profile_id, kind, json.dumps(details), json.dumps(summary), ttl_seconds),
            ).fetchone()
            conn.execute(
                "insert into audit_log (actor, customer_id, action, target, details) values ('agent', %s, 'action_proposed', %s, %s::jsonb)",
                (profile_id, f"pending_action:{row['id']}", json.dumps(summary)),
            )
        return str(row["id"]), ttl_seconds

    # marks the actions that ran out of time and wipes their details
    def expire_pending(self) -> None:
        with self._connection() as conn:
            conn.execute("update pending_actions set status = 'expired', details = '{}'::jsonb where status = 'pending' and expires_at <= now()")
            conn.commit()

    # looks at an action that still waits without taking it
    # it is used to check a typed value first so a wrong value leaves the action waiting and the customer can try again
    def peek_pending(self, profile_id: int, action_id: str) -> dict | None:
        with self._connection() as conn:
            return conn.execute(
                """select kind, details from pending_actions
                   where id = %s and customer_id = %s and status = 'pending' and expires_at > now()""",
                (action_id, profile_id),
            ).fetchone()

    # takes an action for running and only one caller can ever get it
    # it must belong to this customer and still be waiting and not out of time
    def claim_pending(self, profile_id: int, action_id: str) -> dict | None:
        with self._connection() as conn, conn.transaction():
            row = conn.execute(
                """update pending_actions set status = 'executing', decided_at = now()
                   where id = %s and customer_id = %s and status = 'pending' and expires_at > now()
                   returning kind, details, summary""",
                (action_id, profile_id),
            ).fetchone()
            if row:
                conn.execute(
                    "insert into audit_log (actor, customer_id, action, target) values ('customer', %s, 'action_confirmed', %s)",
                    (profile_id, f"pending_action:{action_id}"),
                )
        return row

    # the state of an action of this customer or nothing when it is not theirs
    def pending_status(self, profile_id: int, action_id: str) -> str | None:
        with self._connection() as conn:
            row = conn.execute("select status from pending_actions where id = %s and customer_id = %s", (action_id, profile_id)).fetchone()
        return row["status"] if row else None

    # ends a claimed action and wipes its details
    def finish_pending(self, action_id: str, ok: bool, result: dict) -> None:
        with self._connection() as conn:
            conn.execute(
                "update pending_actions set status = %s, result = %s::jsonb, details = '{}'::jsonb where id = %s",
                ("done" if ok else "failed", json.dumps(result), action_id),
            )
            conn.commit()
