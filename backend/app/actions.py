# the confirm and cancel buttons of the web api
# a write tool only prepares a change and the customer's click here is what decides
# post /api/actions/ID/confirm runs the prepared change and post /api/actions/ID/cancel drops it
# the model is not involved in either one and the text the customer sees afterwards is written by code
# the change is always found through the customer of the login session so one customer can never touch another's
# in mcp mode the change runs on the service server with a token that has the confirm scope and in local mode it runs in this process

import json
import logging
import uuid

from fastapi import APIRouter, HTTPException

from .auth import Caller, SignedIn
from .chat_store import ChatStore
from .config import settings

log = logging.getLogger("bank_agent")

router = APIRouter(prefix="/api/actions")
chats = ChatStore()


# runs a prepared change and returns the json text of the result
def execute_action(cif: str, action_id: str) -> str:
    if settings.tools_mode == "mcp":
        from .mcp_client import execute_pending

        return execute_pending(cif, action_id)
    from .bank import tool_logic
    from .tools import local_bank

    return tool_logic.execute_pending(local_bank(), cif, action_id)


# the sentence the customer sees after a change was made and it is built from the card the customer confirmed
def done_text(kind: str, summary: dict, receipt: dict) -> str:
    ref = receipt.get("reference", "")
    if kind == "change_of_address":
        return f"Done. Your address has been changed to {summary.get('new_address')}. Reference {ref}."
    if kind == "cheque_book":
        return (
            f"Done. A cheque book of {summary.get('leaves')} leaves has been requested for account {summary.get('account')} "
            f"and will be sent to {summary.get('delivery_address')}. Reference {ref}."
        )
    return f"Done. Your {summary.get('document_type')} number ending {summary.get('number_ending')} has been saved. Reference {ref}."


# the sentence after Cancel and it says which request was dropped and what stays as it was
def cancelled_text(kind: str, summary: dict) -> str:
    if kind == "change_of_address":
        return f"Address change to {summary.get('new_address')} was cancelled. Nothing was changed and your current address stays."
    if kind == "cheque_book":
        return f"Cheque book order of {summary.get('leaves')} leaves for account {summary.get('account')} was cancelled. Nothing was ordered."
    return f"{summary.get('document_type')} update (number ending {summary.get('number_ending')}) was cancelled. Nothing was changed and the number on file stays."


# the action as the customer of this session sees it and a wrong id or somebody else's gives the same not found
def load_action(caller: Caller, action_id: str) -> dict:
    try:
        action_id = str(uuid.UUID(action_id))
    except ValueError:
        raise HTTPException(404, "There is no such request.")
    # a change that ran out of time is closed first so the state below is the real one
    chats.purge(settings.session_idle_minutes, settings.session_max_hours)
    row = chats.action_for_session(caller.session_id, action_id)
    if row is None:
        raise HTTPException(404, "There is no such request.")
    return {**row, "id": action_id}


def check_waiting(row: dict) -> None:
    if row["status"] == "expired":
        raise HTTPException(410, "That request ran out of time. Nothing was changed. Please ask again.")
    if row["status"] != "pending":
        raise HTTPException(409, f"That request is already {row['status']}.")


@router.post("/{action_id}/confirm")
def confirm(action_id: str, caller: Caller = SignedIn) -> dict:
    row = load_action(caller, action_id)
    check_waiting(row)
    result = json.loads(execute_action(caller.cif, row["id"]))
    if result.get("ok"):
        text = done_text(row["kind"], row["summary"], result.get("data") or {})
        chats.add_note(caller.session_id, text, "done")
        return {"status": "done", "message": text}
    code = result.get("error")
    if code == "action_expired":
        raise HTTPException(410, "That request ran out of time. Nothing was changed. Please ask again.")
    if code in ("action_already_decided", "action_not_found"):
        raise HTTPException(409 if code == "action_already_decided" else 404, result.get("message", "That request cannot be confirmed."))
    if code in ("tool_unavailable", "tool_timeout"):
        # the call may not have reached the bank so the card stays and the customer can press again
        raise HTTPException(502, "Could not reach the bank just now. Please try again.")
    text = f"That could not be completed. {result.get('message', '')} Nothing was changed.".replace("  ", " ")
    chats.add_note(caller.session_id, text, "failed")
    return {"status": "failed", "message": text}


@router.post("/{action_id}/cancel")
def cancel(action_id: str, caller: Caller = SignedIn) -> dict:
    row = load_action(caller, action_id)
    check_waiting(row)
    if not chats.cancel_pending(caller.session_id, row["id"]):
        # somebody decided it a moment ago
        raise HTTPException(409, "That request is already decided.")
    text = cancelled_text(row["kind"], row["summary"])
    chats.add_note(caller.session_id, text, "cancelled")
    return {"status": "cancelled", "message": text}
