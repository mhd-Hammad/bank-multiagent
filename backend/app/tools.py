# the local tools the agent can call when it runs the bank code inside its own process
# each one is a thin wrapper over a function in bank/tool_logic.py and the model reads its description from bank/tool_text.py
# the mcp servers use the same logic and the same descriptions so the model sees the same tools either way
# the bank is built only when local mode asks for it so an agent in mcp mode never loads a bank password
# no tool takes a customer id from the model
# the id of the signed in customer comes from the run config that the api filled in after it checked the token
# the three write tools only prepare a change for the customer to confirm and none of these tools can run one

from functools import lru_cache

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from .bank import tool_logic as logic
from .bank.tool_text import DESCRIPTIONS
from .context import customer_of


# the one bank of local mode and it is built on first use so an agent in mcp mode never loads a bank password
# the api uses it too to run a change after the customer pressed confirm
@lru_cache
def local_bank():
    from .bank.service import BankService

    return BankService()


# builds every local tool around one bank and groups them by team
# each domain agent gets only its own tools and the three that change data are in the service list only
def local_toolset() -> dict[str, list]:
    bank = local_bank()

    @tool(description=DESCRIPTIONS["get_balance"])
    def get_balance(config: RunnableConfig) -> str:
        return logic.get_balance(bank, customer_of(config))

    @tool(description=DESCRIPTIONS["get_transactions"])
    def get_transactions(config: RunnableConfig, limit: int = 5, account_ending: str | None = None, flagged_only: bool = False) -> str:
        return logic.get_transactions(bank, customer_of(config), limit, account_ending, flagged_only)

    @tool(description=DESCRIPTIONS["request_statement"])
    def request_statement(config: RunnableConfig, from_date: str, to_date: str, delivery: str = "email", account_ending: str | None = None) -> str:
        return logic.request_statement(bank, customer_of(config), from_date, to_date, delivery, account_ending)

    @tool(description=DESCRIPTIONS["change_address"])
    def change_address(config: RunnableConfig, address_line: str, city: str, postcode: str) -> str:
        return logic.change_address(bank, customer_of(config), address_line, city, postcode)

    @tool(description=DESCRIPTIONS["request_cheque_book"])
    def request_cheque_book(config: RunnableConfig, leaves: int = 25, account_ending: str | None = None) -> str:
        return logic.request_cheque_book(bank, customer_of(config), leaves, account_ending)

    @tool(description=DESCRIPTIONS["update_kyc_document"])
    def update_kyc_document(config: RunnableConfig, document_type: str, document_number: str) -> str:
        return logic.update_kyc_document(bank, customer_of(config), document_type, document_number)

    return {
        "accounts": [get_balance],
        "transactions": [get_transactions, request_statement],
        "service": [change_address, request_cheque_book, update_kyc_document],
    }
