# the transactions server
# it reads payments and flags and it can only add a statement request and nothing else in our database

from app.bank import tool_logic as logic
from app.bank.tool_text import DESCRIPTIONS
from bank_mcp.common import make_server, serve

server, bank, cfg = make_server("transactions")


@server.tool(description=DESCRIPTIONS["get_transactions"])
def get_transactions(customer_id: str, limit: int = 5, account_ending: str | None = None, flagged_only: bool = False) -> str:
    return logic.get_transactions(bank, customer_id, limit, account_ending, flagged_only)


@server.tool(description=DESCRIPTIONS["request_statement"])
def request_statement(customer_id: str, from_date: str, to_date: str, delivery: str = "email", account_ending: str | None = None) -> str:
    return logic.request_statement(bank, customer_id, from_date, to_date, delivery, account_ending)


if __name__ == "__main__":
    serve(server, cfg)
