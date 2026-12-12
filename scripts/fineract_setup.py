# one time setup for a fresh fineract
# it is safe to run again because every step checks before it changes anything
# steps are login then currency then addresses then code values then savings product

from fineract_api import connect

ADDRESS_TYPES = ["Home", "Office"]
IDENTIFIER_TYPES = ["PAN", "Aadhaar"]
PRODUCT_SHORT_NAME = "SAV"
# channels a transaction can come through
PAYMENT_TYPES = ["UPI", "Card", "ATM", "NEFT", "IMPS", "Cheque", "Cash", "Salary"]


# makes inr the only currency so balances show in rupees
def set_currency(fin) -> None:
    current = fin.get("/currencies")
    selected = [c["code"] for c in current["selectedCurrencyOptions"]]
    if selected == ["INR"]:
        print("currency already inr")
        return
    fin.put("/currencies", {"currencies": ["INR"]})
    print("currency set to inr")


# turns on the client address feature
def enable_addresses(fin) -> None:
    config = next(c for c in fin.get("/configurations")["globalConfiguration"] if c["name"] == "enable-address")
    if config["enabled"]:
        print("addresses already enabled")
        return
    fin.put(f"/configurations/{config['id']}", {"enabled": True})
    print("addresses enabled")


# adds missing values to a code list like address types or identifier types
def ensure_code_values(fin, code_name: str, wanted: list[str]) -> None:
    code = next(c for c in fin.get("/codes") if c["name"] == code_name)
    have = {v["name"] for v in fin.get(f"/codes/{code['id']}/codevalues")}
    for position, name in enumerate(wanted, start=10):
        if name not in have:
            fin.post(f"/codes/{code['id']}/codevalues", {"name": name, "position": position, "isActive": True})
            print(f"added {name} to {code_name}")
    if set(wanted) <= have:
        print(f"{code_name} already has {', '.join(wanted)}")


# adds the transaction channels like upi and card
def ensure_payment_types(fin) -> None:
    have = {p["name"] for p in fin.get("/paymenttypes")}
    for position, name in enumerate(PAYMENT_TYPES, start=10):
        if name not in have:
            fin.post("/paymenttypes", {"name": name, "description": name, "isCashPayment": name == "Cash", "position": position})
            print(f"added payment type {name}")
    if set(PAYMENT_TYPES) <= have:
        print("payment types already added")


# creates the one savings product every account uses
def ensure_savings_product(fin) -> None:
    for p in fin.get("/savingsproducts"):
        if p["shortName"] == PRODUCT_SHORT_NAME:
            print("savings product already exists id", p["id"])
            return
    created = fin.post(
        "/savingsproducts",
        {
            "name": "Savings Account",
            "shortName": PRODUCT_SHORT_NAME,
            "currencyCode": "INR",
            "digitsAfterDecimal": 2,
            "inMultiplesOf": 0,
            # zero so no interest is ever posted and balances stay equal to the generated data
            "nominalAnnualInterestRate": 0,
            "interestCompoundingPeriodType": 4,
            "interestPostingPeriodType": 4,
            "interestCalculationType": 1,
            "interestCalculationDaysInYearType": 365,
            "accountingRule": 1,
            "allowOverdraft": False,
            "locale": "en",
        },
    )
    print("savings product created id", created["resourceId"])


def main() -> None:
    fin = connect()
    set_currency(fin)
    enable_addresses(fin)
    ensure_code_values(fin, "ADDRESS_TYPE", ADDRESS_TYPES)
    ensure_code_values(fin, "Customer Identifier", IDENTIFIER_TYPES)
    ensure_payment_types(fin)
    ensure_savings_product(fin)


if __name__ == "__main__":
    main()
