# the tools the agent can call
# each one is a thin wrapper over one BankClient method
# the docstring is what the model reads to decide when to use the tool
# step 2 has no login so the customer id comes from the chat
# that is a known weakness shown on purpose and step 6 replaces it with the id from the login token

import json
import logging
from datetime import date

from langchain_core.tools import tool

from .bank.client import BankClient, BankError
from .bank.service import BankService

log = logging.getLogger("bank_agent")

# one bank for the whole app and tests can swap it
bank: BankClient = BankService()


# turns a result or an error into the json text the model reads
def respond(work) -> str:
    try:
        result = work()
        if isinstance(result, list):
            data = [r.model_dump(mode="json") for r in result]
        else:
            data = result.model_dump(mode="json") if hasattr(result, "model_dump") else result
        return json.dumps({"ok": True, "data": data}, default=str)
    except BankError as error:
        return json.dumps({"ok": False, "error": error.code, "message": error.message})
    except Exception:
        # details stay in the server log and the model gets a generic message
        log.exception("tool failed")
        return json.dumps({"ok": False, "error": "internal_error", "message": "Something went wrong. Please try again later."})


# a write tool must be called again with confirmed true after the customer agrees
def needs_confirmation(summary: dict) -> str:
    return json.dumps(
        {
            "ok": False,
            "error": "needs_confirmation",
            "message": "Tell the customer exactly what will happen and ask them to confirm. Only call again with confirmed true after they say yes.",
            "will_do": summary,
        }
    )


@tool
def get_balance(customer_id: str) -> str:
    """Get the current balance of every account the customer has. Use for questions about balance or how much money they have."""
    return respond(lambda: bank.get_balances(customer_id))


@tool
def get_transactions(customer_id: str, limit: int = 5, account_ending: str | None = None, flagged_only: bool = False) -> str:
    """List the newest transactions first with date, amount, channel, description and a flag status if the transaction was flagged as suspicious.
    Use for questions about recent debits, credits or a specific payment. account_ending is the last four digits and is only needed when the customer has several accounts.
    Set flagged_only to true to list only the transactions that were flagged as suspicious, however old they are. Use it when the customer asks about a flagged or suspicious transaction."""
    return respond(lambda: bank.get_transactions(customer_id, limit, account_ending, flagged_only))


@tool
def request_statement(customer_id: str, from_date: str, to_date: str, delivery: str = "email", account_ending: str | None = None) -> str:
    """Request an account statement for a date range. Dates must be written as YYYY-MM-DD. delivery is email or download."""

    def work():
        return bank.request_statement(customer_id, date.fromisoformat(from_date), date.fromisoformat(to_date), delivery, account_ending)

    try:
        date.fromisoformat(from_date)
        date.fromisoformat(to_date)
    except ValueError:
        return json.dumps({"ok": False, "error": "invalid_date", "message": "Dates must be written as YYYY-MM-DD."})
    return respond(work)


@tool
def change_address(customer_id: str, address_line: str, city: str, postcode: str, confirmed: bool = False) -> str:
    """Change the address the bank holds for the customer. Needs the new street address, city and six digit postcode.
    First call with confirmed false so the customer can check the details. Call again with confirmed true only after they agree."""
    if not confirmed:
        return needs_confirmation({"new_address": f"{address_line}, {city} {postcode}"})
    return respond(lambda: bank.change_address(customer_id, address_line, city, postcode))


@tool
def request_cheque_book(customer_id: str, leaves: int = 25, account_ending: str | None = None, confirmed_address: bool = False) -> str:
    """Order a new cheque book of 10, 25 or 50 leaves. It is sent to the address on file which may be outdated.
    First call with confirmed_address false to see the address on file and ask the customer to confirm it.
    Call again with confirmed_address true only after the customer confirms. If the address is wrong use change_address first."""
    if not confirmed_address:

        def preview():
            address = bank.get_address(customer_id)
            return {
                "needs_confirmation": True,
                "address_on_file": f"{address.line}, {address.city} {address.postcode}",
                "address_last_confirmed_on": address.last_confirmed_on.isoformat(),
                "message": "Ask the customer to confirm this delivery address. If it is wrong use change_address first.",
            }

        return respond(preview)
    return respond(lambda: bank.request_cheque_book(customer_id, leaves, account_ending))


@tool
def update_kyc_document(customer_id: str, document_type: str, document_number: str, confirmed: bool = False) -> str:
    """Add or replace a KYC document number. document_type is PAN, Aadhaar or Passport.
    First call with confirmed false so the customer can check it. Call again with confirmed true only after they agree."""
    if not confirmed:
        return needs_confirmation({"document_type": document_type, "number_ending": document_number.strip()[-4:]})
    return respond(lambda: bank.update_kyc(customer_id, document_type, document_number))


# each domain agent gets only its own tools
# the three that change data are in the service list only so no other agent can write
ACCOUNT_TOOLS = [get_balance]
TRANSACTION_TOOLS = [get_transactions, request_statement]
SERVICE_TOOLS = [change_address, request_cheque_book, update_kyc_document]

# the single agent baseline gets all of them
TOOLS = ACCOUNT_TOOLS + TRANSACTION_TOOLS + SERVICE_TOOLS
