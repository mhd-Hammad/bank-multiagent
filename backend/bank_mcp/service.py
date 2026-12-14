# the service server
# the only one that changes anything so address changes cheque books and kyc updates all live here
# its logins can update addresses and identifiers but cannot move money or read other customers' flags
# the three tools the model can call only prepare a pending action and change nothing
# execute_pending_action is the only one that runs a change and it needs a token with the confirm scope which only the api signs after the customer pressed confirm

from app.bank import tool_logic as logic
from app.bank.tool_text import DESCRIPTIONS
import json

from bank_mcp.common import customer_id, has_scope, make_server, serve

server, bank, cfg = make_server("service")


@server.tool(description=DESCRIPTIONS["change_address"])
def change_address(address_line: str, city: str, postcode: str) -> str:
    return logic.change_address(bank, customer_id(), address_line, city, postcode)


@server.tool(description=DESCRIPTIONS["request_cheque_book"])
def request_cheque_book(leaves: int = 25, account_ending: str | None = None) -> str:
    return logic.request_cheque_book(bank, customer_id(), leaves, account_ending)


@server.tool(description=DESCRIPTIONS["update_kyc_document"])
def update_kyc_document(document_type: str) -> str:
    return logic.update_kyc_document(bank, customer_id(), document_type)





@server.tool(description=DESCRIPTIONS["execute_pending_action"])
def execute_pending_action(action_id: str, document_number: str | None = None) -> str:
    # the model has no such tool and its tokens carry no confirm scope so this refusal is the second lock
    if not has_scope("confirm"):
        return json.dumps({"ok": False, "error": "not_allowed", "message": "Only a customer pressing confirm can run this."})
    return logic.execute_pending(bank, customer_id(), action_id, document_number)


if __name__ == "__main__":
    serve(server, cfg)
