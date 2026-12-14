# the shapes of what the bank gives back
# tools turn these into json for the model so only fields listed here can leak out

from datetime import date
from decimal import Decimal

from pydantic import BaseModel


# a savings account and what is in it
class AccountBalance(BaseModel):
    account_no: str
    currency: str
    balance: Decimal
    available_balance: Decimal
    status: str


# one line of an account statement
class TransactionItem(BaseModel):
    transaction_id: int
    account_no: str
    date: date
    kind: str  # deposit or withdrawal
    amount: Decimal
    currency: str
    channel: str | None
    description: str | None
    # shown when the customer or the bank flagged it as suspicious
    flag_status: str | None = None


# the address the bank holds for the customer
class AddressOnFile(BaseModel):
    line: str
    city: str
    postcode: str
    last_confirmed_on: date


# what comes back when a write tool only prepared a request that the customer must confirm
# nothing in the bank has changed yet
class Proposal(BaseModel):
    action_id: str
    kind: str
    # what the customer sees on the card
    summary: dict
    expires_in_seconds: int


# what comes back after a service request is raised
class RequestReceipt(BaseModel):
    reference: str
    request_type: str
    status: str
    # true when the same request was already made so nothing new was created
    duplicate: bool = False
    details: dict = {}
