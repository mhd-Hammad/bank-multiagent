# what each tool does once the model has called it
# the local langchain tools and the mcp servers both call these same functions
# each one takes the bank to use as its first argument and returns the json text the model reads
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


def change_address(bank: BankClient, customer_id: str, address_line: str, city: str, postcode: str, confirmed: bool) -> str:
    if not confirmed:
        return needs_confirmation({"new_address": f"{address_line}, {city} {postcode}"})
    return respond(lambda: bank.change_address(customer_id, address_line, city, postcode))


def request_cheque_book(bank: BankClient, customer_id: str, leaves: int, account_ending: str | None, confirmed_address: bool) -> str:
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


def update_kyc_document(bank: BankClient, customer_id: str, document_type: str, document_number: str, confirmed: bool) -> str:
    if not confirmed:
        return needs_confirmation({"document_type": document_type, "number_ending": document_number.strip()[-4:]})
    return respond(lambda: bank.update_kyc(customer_id, document_type, document_number))
