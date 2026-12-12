# loads the fake customers into fineract
# per customer it makes the client then the address and ids then the savings accounts then the transactions
# it can stop and start again because the data is the same every run
# on a rerun it counts what is already posted and carries on from there
# usage python fineract_seed.py then optionally --limit 5

import argparse
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from fineract_api import connect
from seed_data import Account, Customer, build_customers

DATE_FORMAT = "dd MMMM yyyy"
LOCALE = "en"
OFFICE_ID = 1
PRODUCT_ID = 1


# fineract wants dates like 11 December 2026
def fdate(d) -> str:
    return d.strftime("%d %B %Y")


# the ids of lookup values we need are read once at the start
class Lookups:
    def __init__(self, fin) -> None:
        codes = {c["name"]: c["id"] for c in fin.get("/codes")}
        self.address_types = {v["name"]: v["id"] for v in fin.get(f"/codes/{codes['ADDRESS_TYPE']}/codevalues")}
        self.identifier_types = {v["name"]: v["id"] for v in fin.get(f"/codes/{codes['Customer Identifier']}/codevalues")}
        self.payment_types = {p["name"]: p["id"] for p in fin.get("/paymenttypes")}


# finds the client by its cif number or makes it
def ensure_client(fin, look: Lookups, c: Customer) -> int:
    found = fin.get("/clients", externalId=c.cif)["pageItems"]
    if found:
        return found[0]["id"]
    created = fin.post(
        "/clients",
        {
            "officeId": OFFICE_ID,
            "legalFormId": 1,
            "firstname": c.first_name,
            "lastname": c.last_name,
            "externalId": c.cif,
            "mobileNo": c.mobile,
            "emailAddress": c.email,
            "dateOfBirth": fdate(c.date_of_birth),
            "active": True,
            "activationDate": fdate(c.opened_on),
            "submittedOnDate": fdate(c.opened_on),
            "dateFormat": DATE_FORMAT,
            "locale": LOCALE,
            "address": [
                {
                    "addressTypeId": look.address_types["Home"],
                    "addressLine1": c.address_line[:50],
                    "city": c.city,
                    "postalCode": c.postcode,
                    "isActive": True,
                }
            ],
        },
    )
    return created["clientId"]


# adds the pan and aadhaar records if they are not there yet
def ensure_identifiers(fin, look: Lookups, client_id: int, c: Customer) -> None:
    have = {i["documentKey"] for i in fin.get(f"/clients/{client_id}/identifiers")}
    for kind, number in (("PAN", c.pan), ("Aadhaar", c.aadhaar)):
        if number not in have:
            fin.post(
                f"/clients/{client_id}/identifiers",
                {"documentTypeId": look.identifier_types[kind], "documentKey": number, "status": "Active", "description": kind},
            )


# makes any missing savings account then approves and activates it
def ensure_account(fin, client_id: int, existing: list[dict], position: int, c: Customer, acct: Account) -> int:
    if position < len(existing):
        saving_id = existing[position]["id"]
    else:
        created = fin.post(
            "/savingsaccounts",
            {
                "clientId": client_id,
                "productId": PRODUCT_ID,
                "externalId": f"{c.cif}-{position + 1}",
                "submittedOnDate": fdate(acct.opened_on),
                "dateFormat": DATE_FORMAT,
                "locale": LOCALE,
            },
        )
        saving_id = created["savingsId"]
    status = fin.get(f"/savingsaccounts/{saving_id}")["status"]
    if status["submittedAndPendingApproval"]:
        fin.post(f"/savingsaccounts/{saving_id}?command=approve", {"approvedOnDate": fdate(acct.opened_on), "dateFormat": DATE_FORMAT, "locale": LOCALE})
        status = fin.get(f"/savingsaccounts/{saving_id}")["status"]
    if status["approved"] and not status["active"]:
        fin.post(f"/savingsaccounts/{saving_id}?command=activate", {"activatedOnDate": fdate(acct.opened_on), "dateFormat": DATE_FORMAT, "locale": LOCALE})
    return saving_id


# posts the transactions in date order and skips the ones already posted
def post_transactions(fin, look: Lookups, saving_id: int, acct: Account) -> int:
    done = len(fin.get(f"/savingsaccounts/{saving_id}", associations="transactions").get("transactions", []))
    posted = 0
    for txn in acct.txns[done:]:
        command = "deposit" if txn.kind == "deposit" else "withdrawal"
        fin.post(
            f"/savingsaccounts/{saving_id}/transactions?command={command}",
            {
                "transactionDate": fdate(txn.on),
                "transactionAmount": float(txn.amount),
                "paymentTypeId": look.payment_types[txn.channel],
                "note": txn.note,
                "dateFormat": DATE_FORMAT,
                "locale": LOCALE,
            },
        )
        posted += 1
    return posted


def seed_customer(fin, look: Lookups, c: Customer) -> int:
    client_id = ensure_client(fin, look, c)
    ensure_identifiers(fin, look, client_id, c)
    existing = sorted(fin.get(f"/clients/{client_id}/accounts").get("savingsAccounts", []), key=lambda a: a["id"])
    posted = 0
    for position, acct in enumerate(c.accounts):
        saving_id = ensure_account(fin, client_id, existing, position, c, acct)
        posted += post_transactions(fin, look, saving_id, acct)
    return posted


# runs one customer and reports how long it took
def timed(fin, look: Lookups, c: Customer) -> tuple[str, int, float]:
    t0 = time.time()
    return c.cif, seed_customer(fin, look, c), time.time() - t0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None, help="only seed the first n customers")
    parser.add_argument("--workers", type=int, default=1, help="customers to load at the same time, 4 at most")
    args = parser.parse_args()

    fin = connect()
    look = Lookups(fin)
    customers = build_customers()[: args.limit]
    started = time.time()
    total = 0
    failed: list[str] = []

    # customers are independent so they can load side by side
    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 4))) as pool:
        futures = {pool.submit(timed, fin, look, c): c for c in customers}
        for number, future in enumerate(as_completed(futures), start=1):
            c = futures[future]
            try:
                cif, posted, seconds = future.result()
                total += posted
                print(f"{number}/{len(customers)} {cif} posted {posted} in {seconds:.1f}s", flush=True)
            except Exception as error:
                # a rerun carries on from where this customer stopped
                failed.append(c.cif)
                print(f"{number}/{len(customers)} {c.cif} FAILED {str(error)[:200]}", flush=True)

    print(f"done, {total} transactions in {time.time() - started:.0f}s, failed {len(failed)}: {failed}")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
