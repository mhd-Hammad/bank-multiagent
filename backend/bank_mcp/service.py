# the service server
# the only one that changes anything so address changes cheque books and kyc updates all live here
# its logins can update addresses and identifiers but cannot move money or read other customers' flags

from app.bank import tool_logic as logic
from app.bank.tool_text import DESCRIPTIONS
from bank_mcp.common import make_server, serve

server, bank, cfg = make_server("service")


@server.tool(description=DESCRIPTIONS["change_address"])
def change_address(customer_id: str, address_line: str, city: str, postcode: str, confirmed: bool = False) -> str:
    return logic.change_address(bank, customer_id, address_line, city, postcode, confirmed)


@server.tool(description=DESCRIPTIONS["request_cheque_book"])
def request_cheque_book(customer_id: str, leaves: int = 25, account_ending: str | None = None, confirmed_address: bool = False) -> str:
    return logic.request_cheque_book(bank, customer_id, leaves, account_ending, confirmed_address)


@server.tool(description=DESCRIPTIONS["update_kyc_document"])
def update_kyc_document(customer_id: str, document_type: str, document_number: str, confirmed: bool = False) -> str:
    return logic.update_kyc_document(bank, customer_id, document_type, document_number, confirmed)


if __name__ == "__main__":
    serve(server, cfg)
