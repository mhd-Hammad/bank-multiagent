# the BankClient interface
# it lists every question the tools may ask the bank and nothing else
# tools only call these methods so they never know if fineract or our own tables answer
# a fake bank can replace the real one in tests because it only has to match this shape

from datetime import date
from typing import Protocol

from .models import AccountBalance, AddressOnFile, RequestReceipt, TransactionItem


# the one error type tools catch
# code is short and stable and message is safe to show the customer
class BankError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class BankClient(Protocol):
    # every savings account the customer has with its balance
    def get_balances(self, cif: str) -> list[AccountBalance]: ...

    # newest transactions first
    def get_transactions(self, cif: str, limit: int = 5, account_no: str | None = None, flagged_only: bool = False) -> list[TransactionItem]: ...

    # the address on file and when it was last confirmed
    def get_address(self, cif: str) -> AddressOnFile: ...

    # raises a statement request for a date range
    def request_statement(self, cif: str, period_start: date, period_end: date, channel: str, account_no: str | None = None) -> RequestReceipt: ...

    # replaces the address on file
    def change_address(self, cif: str, line: str, city: str, postcode: str) -> RequestReceipt: ...

    # orders a cheque book to the address on file
    def request_cheque_book(self, cif: str, leaves: int, account_no: str | None = None) -> RequestReceipt: ...

    # adds or replaces a kyc document number like pan or aadhaar
    def update_kyc(self, cif: str, document_type: str, document_number: str) -> RequestReceipt: ...
