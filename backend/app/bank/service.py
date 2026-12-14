# the real bank
# it implements BankClient by joining fineract and our own tables
# all the rules live here in code so the model cannot talk its way around them
# the rules are input formats one open cheque book at a time and one request per idempotency key
# the three changes never run when the model asks and the model only prepares them as a pending action
# they run when the customer presses confirm and only once and only for the customer who owns them

import hashlib
import re
import uuid
from datetime import date, timedelta
from decimal import Decimal

from .client import BankError
from .fineract import FineractApi, to_date
from .models import AccountBalance, AddressOnFile, Proposal, RequestReceipt, TransactionItem
from .store import AppStore, Profile

CIF_PATTERN = re.compile(r"^CIF\d{6}$")
POSTCODE_PATTERN = re.compile(r"^\d{6}$")
CITY_PATTERN = re.compile(r"^[A-Za-z .'-]{2,50}$")
# document type then the shape its number must have
KYC_PATTERNS = {
    "PAN": re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$"),
    "Aadhaar": re.compile(r"^[2-9][0-9]{11}$"),
    "Passport": re.compile(r"^[A-Z][0-9]{7}$"),
}
STATEMENT_CHANNELS = ("email", "download")
CHEQUE_LEAVES = (10, 25, 50)
MAX_STATEMENT_DAYS = 366
# how long a prepared change waits for the customer to press confirm
PENDING_TTL_SECONDS = 300


# shows only the last four characters of a number
def mask(value: str) -> str:
    return "*" * max(0, len(value) - 4) + value[-4:]


# the same request on the same day gets the same key so a retry never makes a second one
def idempotency_key(*parts: object) -> str:
    raw = "|".join(str(p) for p in (*parts, date.today().isoformat()))
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


class BankService:
    def __init__(self, fineract: FineractApi | None = None, store: AppStore | None = None) -> None:
        self.fineract = fineract or FineractApi()
        self.store = store or AppStore()

    # finds the customer and refuses anyone who is blocked
    def _profile(self, cif: str) -> Profile:
        cif = (cif or "").strip().upper()
        if not cif:
            raise BankError("not_signed_in", "The customer is not signed in.")
        if not CIF_PATTERN.match(cif):
            raise BankError("invalid_customer_id", "A customer id looks like CIF followed by six digits.")
        profile = self.store.get_profile(cif)
        if profile is None:
            raise BankError("customer_not_found", "No customer was found with that id.")
        if profile.status != "active":
            raise BankError("customer_blocked", "This customer cannot be served online. Please contact a branch.")
        return profile

    # picks the account by its last four digits or the only account the customer has
    def _pick_account(self, profile: Profile, account_no: str | None) -> dict:
        accounts = self.fineract.accounts(profile.fineract_client_id)
        accounts = [a for a in accounts if a.get("status", {}).get("active")]
        if not accounts:
            raise BankError("no_account", "This customer has no active account.")
        if account_no:
            tail = re.sub(r"\D", "", account_no)[-4:]
            matches = [a for a in accounts if a["accountNo"].endswith(tail)]
            if len(matches) != 1:
                raise BankError("account_not_found", "No account matches those digits.")
            return matches[0]
        if len(accounts) > 1:
            options = ", ".join(mask(a["accountNo"]) for a in accounts)
            raise BankError("account_ambiguous", f"There is more than one account. Ask which one. Accounts: {options}")
        return accounts[0]

    def get_balances(self, cif: str) -> list[AccountBalance]:
        profile = self._profile(cif)
        result = []
        for item in self.fineract.accounts(profile.fineract_client_id):
            full = self.fineract.account(item["id"])
            summary = full["summary"]
            result.append(
                AccountBalance(
                    account_no=mask(full["accountNo"]),
                    currency=full["currency"]["code"],
                    balance=Decimal(str(summary["accountBalance"])),
                    available_balance=Decimal(str(summary.get("availableBalance", summary["accountBalance"]))),
                    status=full["status"]["value"],
                )
            )
        return result

    def get_transactions(self, cif: str, limit: int = 5, account_no: str | None = None, flagged_only: bool = False) -> list[TransactionItem]:
        profile = self._profile(cif)
        limit = max(1, min(int(limit), 20))
        flags = self.store.flags(profile.id)
        accounts = [self._pick_account(profile, account_no)] if account_no else [
            a for a in self.fineract.accounts(profile.fineract_client_id) if a.get("status", {}).get("active")
        ]
        items: list[TransactionItem] = []
        for item in accounts:
            full = self.fineract.account(item["id"], with_transactions=True)
            for t in full.get("transactions", []):
                if t.get("reversed"):
                    continue
                kind = t["transactionType"]
                label = "deposit" if kind.get("deposit") else "withdrawal" if kind.get("withdrawal") else kind["value"].lower()
                items.append(
                    TransactionItem(
                        transaction_id=t["id"],
                        account_no=mask(full["accountNo"]),
                        date=to_date(t["date"]),
                        kind=label,
                        amount=Decimal(str(t["amount"])),
                        currency=full["currency"]["code"],
                        channel=(t.get("paymentDetailData") or {}).get("paymentType", {}).get("name"),
                        description=t.get("note"),
                        flag_status=flags.get((item["id"], t["id"])),
                    )
                )
        # the flag filter runs before the limit so an old flagged payment is still found
        if flagged_only:
            items = [i for i in items if i.flag_status]
        items.sort(key=lambda x: (x.date, x.transaction_id), reverse=True)
        return items[:limit]

    def get_address(self, cif: str) -> AddressOnFile:
        profile = self._profile(cif)
        return self._address(profile)

    def _address(self, profile: Profile) -> AddressOnFile:
        found = [a for a in self.fineract.addresses(profile.fineract_client_id) if a.get("isActive", True)]
        if not found:
            raise BankError("no_address", "There is no address on file.")
        a = found[0]
        return AddressOnFile(
            line=a.get("addressLine1") or "",
            city=a.get("city") or "",
            postcode=a.get("postalCode") or "",
            last_confirmed_on=profile.address_verified_on,
        )

    def request_statement(self, cif: str, period_start: date, period_end: date, channel: str, account_no: str | None = None) -> RequestReceipt:
        profile = self._profile(cif)
        if channel not in STATEMENT_CHANNELS:
            raise BankError("invalid_channel", "A statement can be sent by email or made available to download.")
        if period_end < period_start:
            raise BankError("invalid_period", "The end date is before the start date.")
        if period_end > date.today():
            raise BankError("invalid_period", "The end date cannot be in the future.")
        if period_end - period_start > timedelta(days=MAX_STATEMENT_DAYS):
            raise BankError("invalid_period", "A statement can cover at most one year.")
        account = self._pick_account(profile, account_no)
        payload = {"account": mask(account["accountNo"]), "from": period_start.isoformat(), "to": period_end.isoformat(), "channel": channel}
        request_id, status, duplicate = self.store.create_request(
            profile.id,
            "statement",
            payload,
            idempotency_key("statement", account["id"], period_start, period_end, channel),
            child_sql="insert into statements (request_id, customer_id, fineract_account_id, period_start, period_end, delivery_channel) values (%s, %s, %s, %s, %s, %s)",
            child_params=(account["id"], period_start, period_end, channel),
        )
        return RequestReceipt(reference=f"STM{request_id:06d}", request_type="statement", status=status, duplicate=duplicate, details=payload)

    def change_address(self, cif: str, line: str, city: str, postcode: str) -> RequestReceipt:
        profile = self._profile(cif)
        line, city, postcode = self._check_address(line, city, postcode)
        payload = {"line": line, "city": city, "postcode": postcode}
        request_id, status, duplicate = self.store.create_request(
            profile.id, "change_of_address", payload, idempotency_key("address", line, city, postcode), audit_action="change_of_address"
        )
        if not duplicate:
            current = [a for a in self.fineract.addresses(profile.fineract_client_id) if a.get("isActive", True)]
            if not current:
                self.store.set_request_status(request_id, "rejected")
                raise BankError("no_address", "There is no address on file to change.")
            try:
                self.fineract.put(
                    f"/client/{profile.fineract_client_id}/addresses",
                    {"addressId": current[0]["addressId"], "addressLine1": line, "city": city, "postalCode": postcode},
                )
            except BankError:
                self.store.set_request_status(request_id, "rejected")
                raise
            self.store.set_request_status(request_id, "completed")
            self.store.mark_address_verified(profile.id)
            status = "completed"
        return RequestReceipt(reference=f"ADR{request_id:06d}", request_type="change_of_address", status=status, duplicate=duplicate, details=payload)

    def request_cheque_book(self, cif: str, leaves: int, account_no: str | None = None) -> RequestReceipt:
        profile = self._profile(cif)
        if leaves not in CHEQUE_LEAVES:
            raise BankError("invalid_leaves", "A cheque book has 10, 25 or 50 leaves.")
        account = self._pick_account(profile, account_no)
        if self.store.has_open_cheque_book(profile.id, account["id"]):
            raise BankError("cheque_book_pending", "A cheque book for this account is already on its way.")
        address = self._address(profile)
        delivery = f"{address.line}, {address.city} {address.postcode}"
        payload = {"account": mask(account["accountNo"]), "leaves": leaves, "delivery_address": delivery}
        request_id, status, duplicate = self.store.create_request(
            profile.id,
            "cheque_book",
            payload,
            idempotency_key("cheque_book", account["id"], leaves),
            child_sql="insert into cheque_books (request_id, customer_id, fineract_account_id, leaves, delivery_address) values (%s, %s, %s, %s, %s)",
            child_params=(account["id"], leaves, delivery),
        )
        return RequestReceipt(reference=f"CHQ{request_id:06d}", request_type="cheque_book", status=status, duplicate=duplicate, details=payload)

    def update_kyc(self, cif: str, document_type: str, document_number: str) -> RequestReceipt:
        profile = self._profile(cif)
        document_type, number = self._check_kyc(profile, document_type, document_number)
        # the full number never goes into our tables or the model reply
        payload = {"document_type": document_type, "number": mask(number)}
        request_id, status, duplicate = self.store.create_request(
            profile.id, "kyc_update", payload, idempotency_key("kyc", document_type, number), audit_action="kyc_update"
        )
        if not duplicate:
            type_id = self.fineract.code_values("Customer Identifier")[document_type]
            existing = [i for i in self.fineract.identifiers(profile.fineract_client_id) if i["documentType"]["name"] == document_type]
            try:
                if existing:
                    # fineract answers a server error when an update also carries the type or the status so only the new number is sent
                    self.fineract.put(f"/clients/{profile.fineract_client_id}/identifiers/{existing[0]['id']}", {"documentKey": number})
                else:
                    self.fineract.post(
                        f"/clients/{profile.fineract_client_id}/identifiers",
                        {"documentTypeId": type_id, "documentKey": number, "status": "Active", "description": document_type},
                    )
            except BankError:
                self.store.set_request_status(request_id, "rejected")
                raise
            self.store.set_request_status(request_id, "completed")
            status = "completed"
        return RequestReceipt(reference=f"KYC{request_id:06d}", request_type="kyc_update", status=status, duplicate=duplicate, details=payload)

    # the address checks shared by the proposal and the change itself
    def _check_address(self, line: str, city: str, postcode: str) -> tuple[str, str, str]:
        line, city, postcode = (line or "").strip(), (city or "").strip(), (postcode or "").strip()
        if not 5 <= len(line) <= 100:
            raise BankError("invalid_address", "The address line must be between 5 and 100 characters.")
        if not CITY_PATTERN.match(city):
            raise BankError("invalid_address", "The city name is not valid.")
        if not POSTCODE_PATTERN.match(postcode):
            raise BankError("invalid_address", "The postcode must be six digits.")
        return line, city, postcode

    # the document checks shared by the proposal and the update itself
    def _check_kyc(self, profile: Profile, document_type: str, document_number: str) -> tuple[str, str]:
        document_type = (document_type or "").strip()
        number = re.sub(r"\s", "", document_number or "").upper()
        pattern = KYC_PATTERNS.get(document_type)
        if pattern is None:
            raise BankError("invalid_document", "Supported documents are PAN, Aadhaar and Passport.")
        if not pattern.match(number):
            raise BankError("invalid_document", f"That does not look like a valid {document_type} number.")
        # fineract needs every document number to be unique so the same number is a no change
        on_file = [i for i in self.fineract.identifiers(profile.fineract_client_id) if i["documentType"]["name"] == document_type]
        if on_file and on_file[0].get("documentKey") == number:
            raise BankError("no_change", f"That {document_type} number is already on file.")
        return document_type, number

    # saves the proposal and nothing in the bank changes until the customer confirms it
    def _propose(self, profile: Profile, kind: str, details: dict, summary: dict) -> Proposal:
        action_id, ttl = self.store.create_pending(profile.id, kind, details, summary, PENDING_TTL_SECONDS)
        return Proposal(action_id=action_id, kind=kind, summary=summary, expires_in_seconds=ttl)

    def propose_change_address(self, cif: str, line: str, city: str, postcode: str) -> Proposal:
        profile = self._profile(cif)
        line, city, postcode = self._check_address(line, city, postcode)
        # fails now and not after the customer has pressed confirm
        self._address(profile)
        return self._propose(
            profile,
            "change_of_address",
            {"line": line, "city": city, "postcode": postcode},
            {"new_address": f"{line}, {city} {postcode}"},
        )

    def propose_cheque_book(self, cif: str, leaves: int, account_no: str | None = None) -> Proposal:
        profile = self._profile(cif)
        if leaves not in CHEQUE_LEAVES:
            raise BankError("invalid_leaves", "A cheque book has 10, 25 or 50 leaves.")
        account = self._pick_account(profile, account_no)
        if self.store.has_open_cheque_book(profile.id, account["id"]):
            raise BankError("cheque_book_pending", "A cheque book for this account is already on its way.")
        address = self._address(profile)
        delivery = f"{address.line}, {address.city} {address.postcode}"
        # the exact address the customer sees is kept so a change in between stops the order
        return self._propose(
            profile,
            "cheque_book",
            {"leaves": leaves, "account_tail": account["accountNo"][-4:], "delivery_address": delivery},
            {
                "account": mask(account["accountNo"]),
                "leaves": leaves,
                "delivery_address": delivery,
                "address_last_confirmed_on": address.last_confirmed_on.isoformat(),
            },
        )

    # only the type of document is asked here
    # the customer types the number into a masked field on the card so it never goes through the model or the saved chat
    def propose_kyc(self, cif: str, document_type: str) -> Proposal:
        profile = self._profile(cif)
        document_type = (document_type or "").strip()
        if document_type not in KYC_PATTERNS:
            raise BankError("invalid_document", "Supported documents are PAN, Aadhaar and Passport.")
        return self._propose(profile, "kyc_update", {"document_type": document_type}, {"document_type": document_type})

    # runs a prepared change after the customer pressed confirm
    # only the owner can run it and only once and only before it runs out of time
    # a document number comes only here with the click and it is never saved in our tables
    def execute_pending(self, cif: str, action_id: str, document_number: str | None = None) -> RequestReceipt:
        profile = self._profile(cif)
        try:
            action_id = str(uuid.UUID(str(action_id)))
        except ValueError:
            raise BankError("action_not_found", "There is no such request.")
        self.store.expire_pending()
        # a document number is checked before the action is taken so a wrong one leaves the action waiting for a second try
        number = None
        waiting = self.store.peek_pending(profile.id, action_id)
        if waiting and waiting["kind"] == "kyc_update":
            if not (document_number or "").strip():
                raise BankError("number_needed", "Enter the document number on the card first.")
            _, number = self._check_kyc(profile, waiting["details"]["document_type"], document_number)
        claimed = self.store.claim_pending(profile.id, action_id)
        if claimed is None:
            state = self.store.pending_status(profile.id, action_id)
            if state is None:
                raise BankError("action_not_found", "There is no such request.")
            if state == "expired":
                raise BankError("action_expired", "That request ran out of time. Nothing was changed.")
            raise BankError("action_already_decided", f"That request is already {state}.")
        details = claimed["details"]
        try:
            if claimed["kind"] == "change_of_address":
                receipt = self.change_address(cif, details["line"], details["city"], details["postcode"])
            elif claimed["kind"] == "cheque_book":
                # the address must still be the one the customer saw
                address = self._address(profile)
                if f"{address.line}, {address.city} {address.postcode}" != details["delivery_address"]:
                    raise BankError("changed", "The address on file changed after you reviewed the request. Nothing was ordered. Please ask again.")
                receipt = self.request_cheque_book(cif, details["leaves"], details["account_tail"])
            else:
                receipt = self.update_kyc(cif, details["document_type"], number)
        except BankError as error:
            self.store.finish_pending(action_id, False, {"error": error.code, "message": error.message})
            raise
        except Exception:
            self.store.finish_pending(action_id, False, {"error": "internal_error"})
            raise
        self.store.finish_pending(action_id, True, receipt.model_dump(mode="json"))
        return receipt
