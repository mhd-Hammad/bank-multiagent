# finds personal identifiers in text and hides them
# it works with rules because a name model is too heavy for this machine
# so it catches identifiers that have a fixed shape and it cannot find names or street addresses
# typed text uses every rule and replies and logs use the strict rules only so numbers such as upi references are left alone
# it imports no settings so the servers and the log filter can use it too

import re

# the words shown in place of a hidden value
LABELS = {
    "email": "email address",
    "card": "card number",
    "aadhaar": "Aadhaar number",
    "phone": "phone number",
    "pan": "PAN number",
    "passport": "passport number",
    "customer_id": "customer id",
}

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# 13 to 19 digits that may be split by spaces or dashes
CARD = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)")
# 12 digits that start with 2 to 9 and use one kind of separator or none
AADHAAR = re.compile(r"(?<!\d)[2-9]\d{3}([ -]?)\d{4}\1\d{4}(?!\d)")
# an indian mobile number with an optional country code
PHONE = re.compile(r"(?<!\d)(?:(?:\+91|91|0)[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\d)")
# five letters then four digits then one letter
PAN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{5}\d{4}[A-Za-z](?![A-Za-z0-9])")
PASSPORT = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]\d{7}(?![A-Za-z0-9])")
CUSTOMER_ID = re.compile(r"(?<![A-Za-z0-9])CIF\d{6}(?!\d)", re.IGNORECASE)

AADHAAR_WORDS = re.compile(r"\b(aadhaar|aadhar|uidai|uid)\b")
PASSPORT_WORDS = re.compile(r"\bpassport\b")

# the two checksum tables of the verhoeff check that aadhaar numbers use
VERHOEFF_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
VERHOEFF_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


# true when the digits pass the verhoeff check
def verhoeff_valid(digits: str) -> bool:
    check = 0
    for position, digit in enumerate(reversed(digits)):
        check = VERHOEFF_D[check][VERHOEFF_P[position % 8][int(digit)]]
    return check == 0


# true when the digits pass the luhn check that card numbers use
def luhn_valid(digits: str) -> bool:
    total = 0
    for position, digit in enumerate(reversed(digits)):
        value = int(digit)
        if position % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


# true when one of the words stands close to the value on either side
def word_near(text: str, start: int, end: int, words: re.Pattern, window: int = 30) -> bool:
    around = text[max(0, start - window) : start].lower() + " " + text[end : end + window].lower()
    return words.search(around) is not None


# every identifier in the text as kind and start and end and none of them overlap
def find(text: str, strict: bool = False) -> list[tuple[str, int, int]]:
    taken: list[tuple[int, int]] = []
    found: list[tuple[str, int, int]] = []

    def add(kind: str, match: re.Match) -> None:
        start, end = match.span()
        if any(start < t_end and t_start < end for t_start, t_end in taken):
            return
        taken.append((start, end))
        found.append((kind, start, end))

    for match in EMAIL.finditer(text):
        add("email", match)
    for match in CARD.finditer(text):
        digits = re.sub(r"\D", "", match.group())
        if 13 <= len(digits) <= 19 and luhn_valid(digits):
            add("card", match)
    for match in AADHAAR.finditer(text):
        digits = re.sub(r"\D", "", match.group())
        named = word_near(text, match.start(), match.end(), AADHAAR_WORDS)
        # without the word it must be written in groups and pass the check and strict mode never guesses
        grouped = bool(match.group(1)) and verhoeff_valid(digits)
        if named or (grouped and not strict):
            add("aadhaar", match)
    if not strict:
        for match in PHONE.finditer(text):
            add("phone", match)
    for match in PAN.finditer(text):
        add("pan", match)
    if not strict:
        for match in PASSPORT.finditer(text):
            if word_near(text, match.start(), match.end(), PASSPORT_WORDS):
                add("passport", match)
    for match in CUSTOMER_ID.finditer(text):
        add("customer_id", match)
    return sorted(found, key=lambda item: item[1])


# the text with every identifier replaced by a label and the kinds that were found
def redact(text: str, strict: bool = False) -> tuple[str, list[str]]:
    found = find(text, strict)
    if not found:
        return text, []
    pieces: list[str] = []
    kinds: list[str] = []
    last = 0
    for kind, start, end in found:
        pieces.append(text[last:start])
        pieces.append(f"[{LABELS[kind]} removed]")
        last = end
        if kind not in kinds:
            kinds.append(kind)
    pieces.append(text[last:])
    return "".join(pieces), kinds
