# the accounts server
# it can only read balances and its logins can only read so it cannot change anything even if it were asked to

from app.bank import tool_logic as logic
from app.bank.tool_text import DESCRIPTIONS
from bank_mcp.common import make_server, serve

server, bank, cfg = make_server("accounts")


@server.tool(description=DESCRIPTIONS["get_balance"])
def get_balance(customer_id: str) -> str:
    return logic.get_balance(bank, customer_id)


if __name__ == "__main__":
    serve(server, cfg)
