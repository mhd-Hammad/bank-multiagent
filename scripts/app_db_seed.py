# fills our own tables from the same fake customers that went into fineract
# it links each cif to its fineract client and sets the segment
# it also plants the cases fineract cannot hold like flagged transactions a blocked customer and a pending cheque book
# safe to run again because every insert checks for an existing row

import json
from datetime import timedelta

import psycopg

from fineract_api import connect as fineract_connect
from fineract_api import read_env
from seed_data import ANCHOR_DATE, Customer, build_customers

# two ordinary customers picked for roles that fineract has no field for
BLOCKED_CIF = "CIF100020"
PENDING_CHEQUE_CIF = "CIF100021"
# how many customers get a bank raised flag on a large payment
SYSTEM_FLAG_COUNT = 5


def app_connection() -> psycopg.Connection:
    env = read_env()
    return psycopg.connect(host="localhost", port=5433, dbname="bankapp", user="bankapp", password=env["BANKAPP_DB_PASSWORD"])


# how long ago the customer last confirmed their address
# most are recent and the outdated address scenario is years old
def address_verified_on(c: Customer, index: int):
    if c.address_outdated:
        return ANCHOR_DATE - timedelta(days=1500)
    return ANCHOR_DATE - timedelta(days=30 + (index * 37) % 330)


# finds the fineract id of a generated transaction by matching its date amount and note
def find_transaction(fin, account_id: int, txn) -> int | None:
    full = fin.get(f"/savingsaccounts/{account_id}", associations="transactions")
    for t in full.get("transactions", []):
        d = t["date"]
        if (d[0], d[1], d[2]) == (txn.on.year, txn.on.month, txn.on.day) and round(t["amount"], 2) == float(txn.amount) and t.get("note") == txn.note:
            return t["id"]
    return None


def main() -> None:
    fin = fineract_connect()
    customers = build_customers()
    profile_ids: dict[str, int] = {}
    accounts_by_cif: dict[str, list[int]] = {}

    with app_connection() as conn:
        for index, c in enumerate(customers):
            found = fin.get("/clients", externalId=c.cif)["pageItems"]
            if not found:
                raise SystemExit(f"{c.cif} is not in fineract yet, run fineract_seed.py first")
            client_id = found[0]["id"]
            status = "blocked" if c.cif == BLOCKED_CIF else "active"
            row = conn.execute(
                """insert into customer_profiles (cif, fineract_client_id, segment, status, address_verified_on)
                   values (%s, %s, %s, %s, %s)
                   on conflict (cif) do update set segment = excluded.segment, status = excluded.status, address_verified_on = excluded.address_verified_on
                   returning id""",
                (c.cif, client_id, c.segment, status, address_verified_on(c, index)),
            ).fetchone()
            profile_ids[c.cif] = row[0]
            accounts = sorted(fin.get(f"/clients/{client_id}/accounts").get("savingsAccounts", []), key=lambda a: a["id"])
            accounts_by_cif[c.cif] = [a["id"] for a in accounts]
        conn.commit()
        print(f"profiles ready: {len(profile_ids)}")

        flagged = 0

        # sanjay flagged an older card payment last week so the bot can be asked about it
        sanjay = customers[0]
        acct = sanjay.accounts[0]
        older = [t for t in acct.txns if t.channel == "Card" and t.on <= ANCHOR_DATE - timedelta(days=10)]
        if older:
            txn = older[-1]
            txn_id = find_transaction(fin, accounts_by_cif[sanjay.cif][0], txn)
            if txn_id:
                conn.execute(
                    """insert into transaction_flags (customer_id, fineract_account_id, fineract_transaction_id, reason, flagged_by, flagged_at)
                       values (%s, %s, %s, %s, 'customer', %s) on conflict do nothing""",
                    (profile_ids[sanjay.cif], accounts_by_cif[sanjay.cif][0], txn_id, "I do not recognise this payment", ANCHOR_DATE - timedelta(days=7)),
                )
                flagged += 1

        # the bank flags a large payment for a few other customers
        for c in customers[10 : 10 + SYSTEM_FLAG_COUNT]:
            big = [t for t in c.accounts[0].txns if t.kind == "withdrawal" and t.amount >= 5000]
            if not big:
                continue
            txn_id = find_transaction(fin, accounts_by_cif[c.cif][0], big[-1])
            if txn_id:
                conn.execute(
                    """insert into transaction_flags (customer_id, fineract_account_id, fineract_transaction_id, reason, flagged_by)
                       values (%s, %s, %s, %s, 'system') on conflict do nothing""",
                    (profile_ids[c.cif], accounts_by_cif[c.cif][0], txn_id, "Unusually large payment"),
                )
                flagged += 1
        print(f"flags planted: {flagged}")

        # a customer whose cheque book is already on its way
        cif = PENDING_CHEQUE_CIF
        pending = next(c for c in customers if c.cif == cif)
        exists = conn.execute("select 1 from service_requests where customer_id = %s and idempotency_key = 'seed-pending-cheque'", (profile_ids[cif],)).fetchone()
        if not exists:
            payload = {"leaves": 25, "note": "seeded pending cheque book"}
            request_id = conn.execute(
                """insert into service_requests (customer_id, request_type, status, payload, idempotency_key)
                   values (%s, 'cheque_book', 'processing', %s::jsonb, 'seed-pending-cheque') returning id""",
                (profile_ids[cif], json.dumps(payload)),
            ).fetchone()[0]
            conn.execute(
                """insert into cheque_books (request_id, customer_id, fineract_account_id, leaves, delivery_address, status)
                   values (%s, %s, %s, 25, %s, 'requested')""",
                (request_id, profile_ids[cif], accounts_by_cif[cif][0], f"{pending.address_line}, {pending.city} {pending.postcode}"),
            )
        conn.commit()
        print("pending cheque book ready for", cif, "and blocked customer is", BLOCKED_CIF)


if __name__ == "__main__":
    main()
