# the fineract side of the bank
# it holds customers accounts balances transactions addresses and kyc ids
# the bank service calls this and never talks to fineract directly

from datetime import date

import httpx

from ..config import settings
from .client import BankError


# fineract sends dates as [year, month, day]
def to_date(value) -> date:
    return date(value[0], value[1], value[2])


class FineractApi:
    def __init__(self) -> None:
        self.http = httpx.Client(
            base_url=settings.fineract_url,
            auth=(settings.fineract_api_user, settings.fineract_api_password.get_secret_value()),
            headers={"Fineract-Platform-TenantId": "default"},
            verify=settings.fineract_verify_tls,
            timeout=30,
        )

    # sends a request and turns every failure into a BankError the tools understand
    def _send(self, method: str, path: str, **kwargs):
        try:
            response = self.http.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            raise BankError("bank_unavailable", "The core banking system is not reachable right now.") from error
        if response.status_code == 404:
            raise BankError("not_found", "That record was not found.")
        if response.is_error:
            raise BankError("bank_rejected", "The core banking system rejected the request.")
        return response.json()

    def get(self, path: str, **params):
        return self._send("GET", path, params=params)

    def post(self, path: str, body: dict):
        return self._send("POST", path, json=body)

    def put(self, path: str, body: dict):
        return self._send("PUT", path, json=body)

    # every savings account of a client sorted by creation so the order never changes
    def accounts(self, client_id: int) -> list[dict]:
        found = self.get(f"/clients/{client_id}/accounts").get("savingsAccounts", [])
        return sorted(found, key=lambda a: a["id"])

    # one account with its summary and optionally all its transactions
    def account(self, account_id: int, with_transactions: bool = False) -> dict:
        if with_transactions:
            return self.get(f"/savingsaccounts/{account_id}", associations="transactions")
        return self.get(f"/savingsaccounts/{account_id}")

    def addresses(self, client_id: int) -> list[dict]:
        return self.get(f"/client/{client_id}/addresses")

    def identifiers(self, client_id: int) -> list[dict]:
        return self.get(f"/clients/{client_id}/identifiers")

    # lookup values like address types and kyc document types
    def code_values(self, code_name: str) -> dict[str, int]:
        codes = {c["name"]: c["id"] for c in self.get("/codes")}
        return {v["name"]: v["id"] for v in self.get(f"/codes/{codes[code_name]}/codevalues")}
