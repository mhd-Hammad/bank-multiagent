# makes the fake bank customers and their transactions
# nothing here talks to fineract so it can be run and tested alone
# the same seed and anchor date always give the same data
# later scripts import build_customers from here so every table agrees on who exists

import hashlib
import json
import random
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from faker import Faker

SEED = 42
CUSTOMER_COUNT = 120
# fixed so the data never changes between runs
ANCHOR_DATE = date(2026, 12, 11)
HISTORY_DAYS = 185
# newest transaction is a day old so fineract never sees a future date
LAST_TXN_DATE = ANCHOR_DATE - timedelta(days=1)
MIN_BALANCE = Decimal("100")

# one entry per customer segment
# salary and rent are monthly rupee ranges and spend_scale stretches the daily spending
SEGMENTS = {
    "standard": {"weight": 60, "salary": (28000, 55000), "rent": (6000, 12000), "spend_scale": 1.0, "spends": (9, 14), "sip": False},
    "premium": {"weight": 30, "salary": (70000, 140000), "rent": (15000, 32000), "spend_scale": 2.5, "spends": (11, 16), "sip": True},
    "privileged": {"weight": 10, "salary": (180000, 420000), "rent": (40000, 90000), "spend_scale": 6.0, "spends": (12, 18), "sip": True},
}

# merchant name then the usual amount range in rupees
SPEND_CATEGORIES = {
    "food": [("Swiggy", 180, 650), ("Zomato", 200, 700), ("Cafe Coffee Day", 150, 500), ("Dominos", 300, 900)],
    "grocery": [("BigBasket", 400, 2500), ("Blinkit", 250, 1200), ("DMart", 600, 3500), ("Local Kirana", 80, 600)],
    "shopping": [("Amazon", 300, 4500), ("Flipkart", 300, 4000), ("Myntra", 500, 3500), ("Croma", 1500, 9000)],
    "travel": [("Uber", 120, 600), ("Ola", 100, 550), ("IRCTC", 400, 2800), ("MakeMyTrip", 2500, 9000)],
    "bills": [("Netflix", 199, 649), ("Spotify", 119, 199), ("Airtel Broadband", 499, 1199)],
    "health": [("Apollo Pharmacy", 150, 1800), ("Practo", 300, 900)],
}
# how often each category is picked
CATEGORY_WEIGHTS = {"food": 30, "grocery": 22, "shopping": 18, "travel": 14, "bills": 6, "health": 10}
EMPLOYERS = ["Infosys Ltd", "TCS", "Wipro Ltd", "HDFC Life", "Reliance Retail", "Tech Mahindra", "Flipkart Pvt Ltd", "Local Employer"]
FRIENDS = ["Rahul", "Neha", "Vikram", "Anjali", "Suresh", "Pooja", "Arjun", "Divya"]
ATM_PLACES = ["MG Road", "Station Road", "City Mall", "Main Market", "Airport"]

# people we place on purpose so the tests have known cases
SCENARIOS = [
    {"key": "sanjay", "first": "Sanjay", "last": "Verma", "segment": "privileged", "last_debit": ("Amazon", 1200)},
    {"key": "john", "first": "John", "last": "Mathew", "segment": "standard"},
    {"key": "old_address", "first": "Meera", "last": "Nair", "segment": "premium", "old_address": True},
    {"key": "twin_a", "first": "Amit", "last": "Sharma", "segment": "standard"},
    {"key": "twin_b", "first": "Amit", "last": "Sharma", "segment": "premium"},
    {"key": "new_account", "first": "Riya", "last": "Kapoor", "segment": "standard", "new_account": True},
    {"key": "low_balance", "first": "Karan", "last": "Malhotra", "segment": "standard", "low_balance": True},
    {"key": "two_accounts", "first": "Priya", "last": "Iyer", "segment": "premium", "accounts": 2},
]


# one deposit or withdrawal on an account
@dataclass
class Txn:
    on: date
    kind: str  # deposit or withdrawal
    amount: Decimal
    channel: str  # matches a fineract payment type
    note: str


# one savings account with its history
@dataclass
class Account:
    opened_on: date
    txns: list[Txn] = field(default_factory=list)

    # balance after the last transaction
    def balance(self) -> Decimal:
        total = Decimal(0)
        for t in self.txns:
            total += t.amount if t.kind == "deposit" else -t.amount
        return total


# one person with details accounts and the scenario tag if any
@dataclass
class Customer:
    cif: str
    first_name: str
    last_name: str
    date_of_birth: date
    mobile: str
    email: str
    segment: str
    address_line: str
    city: str
    state: str
    postcode: str
    pan: str
    aadhaar: str
    opened_on: date
    accounts: list[Account]
    scenario: str | None = None
    # the address the bank still has on file is out of date for this customer
    address_outdated: bool = False


def rupees(rng: random.Random, low: int, high: int, scale: float = 1.0) -> Decimal:
    # whole rupee amount in range stretched by the segment scale
    return Decimal(int(rng.randint(low, high) * scale // 1))


def paise(rng: random.Random, low: int, high: int, scale: float = 1.0) -> Decimal:
    # amount with paise like a card payment
    cents = rng.randint(int(low * 100 * scale), int(high * 100 * scale))
    return (Decimal(cents) / 100).quantize(Decimal("0.01"))


def pick_category(rng: random.Random) -> tuple[str, int, int]:
    category = rng.choices(list(CATEGORY_WEIGHTS), weights=list(CATEGORY_WEIGHTS.values()))[0]
    return rng.choice(SPEND_CATEGORIES[category])


# lists every event of one month before balances are checked
def month_events(rng: random.Random, cfg: dict, month_start: date) -> list[tuple[date, int, Txn]]:
    events: list[tuple[date, int, Txn]] = []

    def put(day: int, order: int, kind: str, amount: Decimal, channel: str, note: str) -> None:
        on = month_start + timedelta(days=day - 1)
        # skip days that fall into the next month
        if on.month == month_start.month:
            events.append((on, order, Txn(on, kind, amount, channel, note)))

    salary = rupees(rng, *cfg["salary"])
    put(rng.randint(1, 3), 0, "deposit", salary, "Salary", f"Salary credit | {rng.choice(EMPLOYERS)}")
    put(5, 1, "withdrawal", rupees(rng, *cfg["rent"]), rng.choice(["UPI", "NEFT"]), "House rent")
    put(rng.randint(6, 9), 1, "withdrawal", rupees(rng, 700, 3500, cfg["spend_scale"] ** 0.5), "UPI", "Electricity bill | BESCOM")
    put(rng.randint(10, 14), 1, "withdrawal", rupees(rng, 299, 799), "UPI", "Mobile recharge | Jio")
    if cfg["sip"]:
        put(7, 1, "withdrawal", rupees(rng, 3000, 15000, cfg["spend_scale"] ** 0.5), "NEFT", "Mutual fund SIP")

    for _ in range(rng.randint(*cfg["spends"])):
        merchant, low, high = pick_category(rng)
        day = rng.randint(1, 28)
        if rng.random() < 0.7:
            ref = rng.randrange(10**11, 10**12)
            put(day, 2, "withdrawal", rupees(rng, low, high, cfg["spend_scale"]), "UPI", f"{merchant} | UPI/{ref}")
        else:
            put(day, 2, "withdrawal", paise(rng, low, high, cfg["spend_scale"]), "Card", f"{merchant} | Card POS")

    for _ in range(rng.randint(1, 3)):
        amount = rupees(rng, 500, 10000, cfg["spend_scale"] ** 0.5) // 500 * 500 or Decimal(500)
        put(rng.randint(1, 28), 2, "withdrawal", amount, "ATM", f"ATM cash withdrawal | {rng.choice(ATM_PLACES)}")
    for _ in range(rng.randint(0, 2)):
        put(rng.randint(1, 28), 2, "deposit", rupees(rng, 500, 5000, cfg["spend_scale"] ** 0.5), "UPI", f"UPI from {rng.choice(FRIENDS)}")
    if rng.random() < 0.08:
        put(rng.randint(1, 28), 2, "deposit", rupees(rng, 2000, 20000, cfg["spend_scale"]), "Cheque", "Cheque deposit")
    return events


# builds a whole account history and drops debits the balance cannot cover
def build_account(rng: random.Random, cfg: dict, opened_on: date) -> Account:
    account = Account(opened_on=opened_on)
    opening = rupees(rng, *cfg["salary"]) * Decimal("1.5")
    account.txns.append(Txn(opened_on, "deposit", opening.quantize(Decimal("0.01")), "Cheque", "Account opening deposit"))
    balance = account.balance()

    events: list[tuple[date, int, Txn]] = []
    month = opened_on.replace(day=1)
    while month <= LAST_TXN_DATE:
        events.extend(e for e in month_events(rng, cfg, month) if opened_on < e[0] <= LAST_TXN_DATE)
        month = (month + timedelta(days=32)).replace(day=1)

    # credits come before debits on the same day
    events.sort(key=lambda e: (e[0], e[1]))
    for _, _, txn in events:
        if txn.kind == "withdrawal":
            if balance - txn.amount < MIN_BALANCE:
                continue
            balance -= txn.amount
        else:
            balance += txn.amount
        account.txns.append(txn)
    return account


# the single entry point that makes every customer
def build_customers() -> list[Customer]:
    Faker.seed(SEED)
    fake = Faker("en_IN")
    rng = random.Random(SEED)
    customers: list[Customer] = []

    for index in range(CUSTOMER_COUNT):
        scenario = SCENARIOS[index] if index < len(SCENARIOS) else {}
        segment = scenario.get("segment") or rng.choices(list(SEGMENTS), weights=[s["weight"] for s in SEGMENTS.values()])[0]
        cfg = SEGMENTS[segment]

        first = scenario.get("first") or fake.first_name()
        last = scenario.get("last") or fake.last_name()
        earliest = ANCHOR_DATE - timedelta(days=HISTORY_DAYS)
        if scenario.get("new_account"):
            opened_on = ANCHOR_DATE - timedelta(days=5)
        elif rng.random() < 0.12:
            opened_on = ANCHOR_DATE - timedelta(days=rng.randint(40, 150))
        else:
            opened_on = earliest + timedelta(days=rng.randint(0, 20))

        accounts = [build_account(rng, cfg, opened_on)]
        want_second = scenario.get("accounts", 2 if rng.random() < 0.08 else 1) == 2
        if want_second and not scenario.get("new_account"):
            accounts.append(build_account(rng, cfg, ANCHOR_DATE - timedelta(days=rng.randint(30, 90))))

        if scenario.get("new_account"):
            accounts[0].txns = accounts[0].txns[:1]
        if scenario.get("last_debit"):
            merchant, amount = scenario["last_debit"]
            acct = accounts[0]
            acct.txns = [t for t in acct.txns if t.on < ANCHOR_DATE - timedelta(days=3)]
            acct.txns.append(Txn(ANCHOR_DATE - timedelta(days=3), "withdrawal", Decimal(amount), "Card", f"{merchant} | Card POS"))
        if scenario.get("low_balance"):
            acct = accounts[0]
            leave = Decimal("120")
            drain = acct.balance() - leave
            if drain > 0:
                acct.txns.append(Txn(LAST_TXN_DATE, "withdrawal", drain, "UPI", "Rent and bills | UPI"))

        letters = "ABCDEFGHJKLMNPQRSTUVWXYZ"
        pan = "".join(rng.choice(letters) for _ in range(3)) + "P" + last[0].upper() + f"{rng.randrange(10000):04d}" + rng.choice(letters)
        handle = f"{first}.{last}".lower().replace(" ", "")
        customers.append(
            Customer(
                cif=f"CIF{100001 + index}",
                first_name=first,
                last_name=last,
                date_of_birth=date(rng.randint(1961, 2003), rng.randint(1, 12), rng.randint(1, 28)),
                mobile=f"{rng.choice('6789')}{rng.randrange(10**8, 10**9)}",
                email=f"{handle}{index + 1}@example.com",
                segment=segment,
                address_line=fake.street_address().replace("\n", ", "),
                city=fake.city(),
                state=fake.state(),
                postcode=str(fake.postcode()),
                pan=pan,
                aadhaar=f"{rng.randrange(2, 10)}{rng.randrange(10**10, 10**11)}",
                opened_on=opened_on,
                accounts=accounts,
                scenario=scenario.get("key"),
                address_outdated=bool(scenario.get("old_address")),
            )
        )
    return customers


# a short hash of everything so two runs can be compared
def fingerprint(customers: list[Customer]) -> str:
    payload = json.dumps([asdict(c) for c in customers], default=str, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:12]


if __name__ == "__main__":
    people = build_customers()
    accounts = [a for c in people for a in c.accounts]
    txns = [t for a in accounts for t in a.txns]
    print("customers:", len(people), "| accounts:", len(accounts), "| transactions:", len(txns))
    print("segments:", {s: sum(1 for c in people if c.segment == s) for s in SEGMENTS})
    print("fingerprint:", fingerprint(people))
