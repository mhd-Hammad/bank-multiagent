# the BankClient interface
# it lists every question the tools may ask the bank and nothing else
# tools only call these methods so they never know if fineract or our own tables answer
# a fake bank can replace the real one in tests because it only has to match this shape

from datetime import date
from typing import Protocol

from .models import AccountBalance, AddressOnFile, Proposal, RequestReceipt, TransactionItem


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

    # the three changes below only prepare a pending action and change nothing until the customer confirms
    # prepares a new address
    def propose_change_address(self, cif: str, line: str, city: str, postcode: str) -> Proposal: ...

    # prepares a cheque book order to the address on file
    def propose_cheque_book(self, cif: str, leaves: int, account_no: str | None = None) -> Proposal: ...

    # prepares a kyc document update and only the type is asked because the number is typed into a masked field on the card
    def propose_kyc(self, cif: str, document_type: str) -> Proposal: ...

    # runs a prepared change after the customer pressed confirm and the model never calls this
    # a document number comes only with the click and only for a kyc update
    def execute_pending(self, cif: str, action_id: str, document_number: str | None = None) -> RequestReceipt: ...
