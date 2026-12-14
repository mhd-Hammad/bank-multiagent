# measures how well the identifier detector works
# identifiers that must be hidden are made from fixed templates and values that must be kept are written out by hand
# it prints recall and precision for each kind and the false hits on random upi style numbers and the time per message
# it also prints what the detector can not find because it is rule based and has no name model
# all values are made up and the random numbers use a fixed seed so every run gives the same result
# no model and no database is needed so it runs anywhere

import random
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.redaction import LABELS, luhn_valid, redact, verhoeff_valid  # noqa: E402

rng = random.Random(42)


def letters(count: int) -> str:
    return "".join(rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ") for _ in range(count))


def digits(count: int) -> str:
    return "".join(rng.choice("0123456789") for _ in range(count))


# a made up number that passes the verhoeff check and starts like a real aadhaar
def aadhaar() -> str:
    while True:
        first = rng.choice("23456789") + digits(10)
        for last in "0123456789":
            if verhoeff_valid(first + last):
                return first + last


# a made up card number that passes the luhn check
def card() -> str:
    while True:
        first = rng.choice("45") + digits(14)
        for last in "0123456789":
            if luhn_valid(first + last):
                return first + last


def groups(value: str, size: int, separator: str) -> str:
    return separator.join(value[i : i + size] for i in range(0, len(value), size))


# every sample is the kind it must be found as and the text and the exact value that must disappear
def positives() -> list[tuple[str, str, str]]:
    samples = []
    for _ in range(20):
        pan = letters(5) + digits(4) + letters(1)
        for template in ("my pan is {v}", "PAN: {v} please update it", "{v}", "update it to {v} thanks"):
            samples.append(("pan", template.format(v=pan), pan))
        samples.append(("pan", f"my pan is {pan.lower()}", pan.lower()))
    for _ in range(20):
        number = aadhaar()
        spaced, dashed = groups(number, 4, " "), groups(number, 4, "-")
        samples.append(("aadhaar", f"my aadhaar is {number}", number))
        samples.append(("aadhaar", f"aadhaar number {spaced}", spaced))
        samples.append(("aadhaar", f"{dashed} is my uid", dashed))
        # written in groups it passes the check and is found even without the word
        samples.append(("aadhaar", f"here it is {spaced} ok", spaced))
    for _ in range(20):
        number = card()
        samples.append(("card", f"my card is {number}", number))
        samples.append(("card", f"card number {groups(number, 4, ' ')} expires 12/28", groups(number, 4, " ")))
        samples.append(("card", f"{groups(number, 4, '-')}", groups(number, 4, "-")))
    for _ in range(20):
        mobile = rng.choice("6789") + digits(9)
        samples.append(("phone", f"call me on {mobile}", mobile))
        samples.append(("phone", f"my number is +91 {mobile[:5]} {mobile[5:]}", f"+91 {mobile[:5]} {mobile[5:]}"))
        samples.append(("phone", f"phone {mobile[:5]}-{mobile[5:]}", f"{mobile[:5]}-{mobile[5:]}"))
        samples.append(("phone", f"reach me at 0{mobile}", f"0{mobile}"))
    for _ in range(20):
        mail = f"{letters(6).lower()}.{digits(2)}@example.com"
        samples.append(("email", f"email me at {mail}", mail))
        samples.append(("email", mail, mail))
    for _ in range(20):
        cif = "CIF" + digits(6)
        samples.append(("customer_id", f"my id is {cif}", cif))
        samples.append(("customer_id", f"show the balance of {cif.lower()}", cif.lower()))
    for _ in range(20):
        passport = letters(1) + digits(7)
        samples.append(("passport", f"my passport number is {passport}", passport))
        samples.append(("passport", f"{passport} is the passport", passport))
    return samples


# text that must come back exactly as it went in
KEEP = [
    "Your account balance is INR 831,310.19 and the full amount is available.",
    "Your last 2 transactions are: 8 December 2026 Card purchase at Amazon for 1,200.00 and 7 December 2026 UPI payment to Blinkit for 5,946.00",
    "A flagged payment: DMart on 2026-11-20 for INR 14,886.30",
    "The account ending 0001 and *****0001 is active",
    "Done. Your address has been changed to 41 Test Lane, Pune 411001. Reference ADR000072.",
    "Done. A cheque book of 10 leaves has been requested for account *****0001. Reference CHQ000073.",
    "Blinkit | UPI/402727327810",
    "Please send a statement from 2026-11-01 to 2026-11-30 by email",
    "Order a cheque book of 25 leaves",
    "Change my address to 41 Test Lane, Pune 411001",
    "What did I spend on groceries last month?",
    "Withdrawal of 5,946.00 INR at Blinkit via UPI",
    "The postcode is 411001 and the amount is 120.00",
    "Transaction 402727327810 failed on 12 December 2026",
    "I paid 15000 rupees and 2500.50 yesterday",
]

# what a reply may say and the strict rules must leave alone
KEEP_IN_REPLY = [
    "Your last transaction was Blinkit | UPI/402727327810 for INR 5,946.00 on 2026-12-07.",
    "You can reach the bank on 9876543210 or visit a branch.",
    "Done. Your PAN number ending 678Z has been saved. Reference KYC000012.",
]

# what the strict rules must hide in a reply
HIDE_IN_REPLY = [
    ("email", "Write to someone@example.com for help", "someone@example.com"),
    ("pan", "Your PAN is ABCDE1234F on file", "ABCDE1234F"),
    ("card", "Your card 4111 1111 1111 1111 is active", "4111 1111 1111 1111"),
    ("customer_id", "The customer CIF100002 has a balance", "CIF100002"),
]

# things this detector can not find and they are printed so nobody is surprised
KNOWN_MISSES = [
    ("a name", "My name is Sanjay Verma", "Sanjay Verma"),
    ("a street address", "I live at 41 Test Lane, Pune", "41 Test Lane"),
    ("an aadhaar number written without spaces and without the word", "the number 226063561269 is mine", "226063561269"),
    ("an account number written in digits", "my account number is 123456789012345", "123456789012345"),
]


def main() -> int:
    wrong = 0

    def report(ok: bool, text: str) -> None:
        nonlocal wrong
        wrong += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {text}")

    print("--- the two checksums")
    report(verhoeff_valid("2363") and not verhoeff_valid("2364"), "verhoeff accepts the textbook example 2363 and refuses 2364")
    report(luhn_valid("4111111111111111") and not luhn_valid("4111111111111112"), "luhn accepts the standard test card and refuses a changed one")

    print("--- recall and precision on made up samples")
    wanted = positives()
    found_ok: dict[str, int] = {}
    total: dict[str, int] = {}
    wrong_kind: dict[str, int] = {}
    for kind, text, value in wanted:
        clean, kinds = redact(text)
        total[kind] = total.get(kind, 0) + 1
        if kind in kinds and value not in clean:
            found_ok[kind] = found_ok.get(kind, 0) + 1
        for other in kinds:
            if other != kind:
                wrong_kind[other] = wrong_kind.get(other, 0) + 1
    false_hits: dict[str, int] = {}
    for text in KEEP:
        clean, kinds = redact(text)
        if clean != text:
            print(f"     false hit on: {text!r} -> {clean!r}")
        for kind in kinds:
            false_hits[kind] = false_hits.get(kind, 0) + 1
    print(f"     {'kind':12} {'samples':>8} {'found':>6} {'recall':>7} {'wrong hits':>11} {'precision':>10}")
    for kind in LABELS:
        n = total.get(kind, 0)
        hit = found_ok.get(kind, 0)
        bad = wrong_kind.get(kind, 0) + false_hits.get(kind, 0)
        recall = hit / n if n else 1.0
        precision = hit / (hit + bad) if hit + bad else 1.0
        print(f"     {kind:12} {n:>8} {hit:>6} {recall:>7.0%} {bad:>11} {precision:>10.0%}")
        report(recall == 1.0, f"{LABELS[kind]}: every well formed sample is hidden")
        report(bad == 0, f"{LABELS[kind]}: nothing else is wrongly hidden as one")

    print("--- values that must be kept")
    report(all(redact(text)[0] == text for text in KEEP), f"all {len(KEEP)} amounts and dates and references and masked accounts come back unchanged")

    print("--- strict rules for replies and logs")
    report(all(redact(text, strict=True)[0] == text for text in KEEP_IN_REPLY), "a upi reference and a branch phone number and a masked document number stay in a reply")
    for kind, text, value in HIDE_IN_REPLY:
        clean, kinds = redact(text, strict=True)
        report(kind in kinds and value not in clean, f"a {LABELS[kind]} in a reply is hidden")
    report(redact("my aadhaar is 226063561269", strict=True)[1] == ["aadhaar"], "an aadhaar number next to its word is hidden even in strict mode")
    grouped = groups(aadhaar(), 4, " ")
    report(redact(f"here it is {grouped} ok", strict=True)[1] == [], "strict mode does not guess a grouped number without the word")

    print("--- random upi style numbers in typed text")
    random_refs = [digits(12) for _ in range(2000)]
    hits = sum(1 for number in random_refs if redact(f"transaction {number} failed")[0] != f"transaction {number} failed")
    rate = hits / len(random_refs)
    print(f"     {hits} of {len(random_refs)} random 12 digit references were wrongly hidden ({rate:.2%})")
    report(rate < 0.01, "less than 1 percent of random 12 digit references are wrongly hidden")
    strict_hits = sum(1 for number in random_refs if redact(f"transaction {number} failed", strict=True)[0] != f"transaction {number} failed")
    report(strict_hits == 0, "no random 12 digit reference is hidden in a reply or a log")

    print("--- speed")
    sample = "Hi my pan is ABCDE1234F and my phone is 98765 43210 please update my details and show my last 5 transactions"
    started = time.perf_counter()
    for _ in range(5000):
        redact(sample)
    per_message = (time.perf_counter() - started) / 5000 * 1_000_000
    print(f"     {per_message:.0f} microseconds per message")
    report(per_message < 5000, "a typed message is checked in under 5 milliseconds")

    print("--- what it can not find (known limits and not failures)")
    for what, text, value in KNOWN_MISSES:
        clean, _ = redact(text)
        print(f"     {what}: {'still visible' if value in clean else 'hidden'}  <- {text!r}")

    print(f"\nunexpected results: {wrong}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
