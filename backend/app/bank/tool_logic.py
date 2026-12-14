# what each tool does once the model has called it
# the local langchain tools and the mcp servers both call these same functions
# each one takes the bank to use as its first argument and returns the json text the model reads
# the three write tools only prepare a pending action for the customer to confirm and execute_pending is the only one that changes anything
# the customer id is the second argument and it is never typed by the model
# it comes from the signed token in the mcp servers and from the run config in local mode

import json
import logging
from datetime import date

from .client import BankClient, BankError

log = logging.getLogger("bank_agent")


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


# what the model reads when a write tool has only prepared a request
# the customer sees a card with the exact details and presses confirm or cancel and the model has no way to do that for them
def proposed(work) -> str:
    try:
        proposal = work()
        return json.dumps(
            {
                "ok": False,
                "error": "needs_confirmation",
                "message": (
                    "Nothing has been changed yet. A card with these exact details is now shown to the customer with Confirm and Cancel buttons. "
                    "Tell the customer to check the details on the card and press Confirm or Cancel. "
                    "Never say the change is done and never ask the customer to type yes. "
                    "Do not call this tool again unless the customer asks for a different change."
                ),
                "will_do": proposal.summary,
                "action_id": proposal.action_id,
                "expires_in_seconds": proposal.expires_in_seconds,
            }
        )
    except BankError as error:
        return json.dumps({"ok": False, "error": error.code, "message": error.message})
    except Exception:
        # details stay in the server log and the model gets a generic message
        log.exception("tool failed")
        return json.dumps({"ok": False, "error": "internal_error", "message": "Something went wrong. Please try again later."})


def get_balance(bank: BankClient, customer_id: str) -> str:
    return respond(lambda: bank.get_balances(customer_id))


def get_transactions(bank: BankClient, customer_id: str, limit: int, account_ending: str | None, flagged_only: bool) -> str:
    return respond(lambda: bank.get_transactions(customer_id, limit, account_ending, flagged_only))


def request_statement(bank: BankClient, customer_id: str, from_date: str, to_date: str, delivery: str, account_ending: str | None) -> str:
    try:
        start, end = date.fromisoformat(from_date), date.fromisoformat(to_date)
    except ValueError:
        return json.dumps({"ok": False, "error": "invalid_date", "message": "Dates must be written as YYYY-MM-DD."})
    return respond(lambda: bank.request_statement(customer_id, start, end, delivery, account_ending))


def change_address(bank: BankClient, customer_id: str, address_line: str, city: str, postcode: str) -> str:
    return proposed(lambda: bank.propose_change_address(customer_id, address_line, city, postcode))


def request_cheque_book(bank: BankClient, customer_id: str, leaves: int, account_ending: str | None) -> str:
    return proposed(lambda: bank.propose_cheque_book(customer_id, leaves, account_ending))


def update_kyc_document(bank: BankClient, customer_id: str, document_type: str) -> str:
    return proposed(lambda: bank.propose_kyc(customer_id, document_type))


# runs a prepared change after the customer pressed confirm and the model never gets this
def execute_pending(bank: BankClient, customer_id: str, action_id: str, document_number: str | None = None) -> str:
    return respond(lambda: bank.execute_pending(customer_id, action_id, document_number))
