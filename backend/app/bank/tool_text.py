# what the model reads to decide when to use each tool
# the local tools and the mcp servers both take their descriptions from here
# so the model sees the same words whichever way the tools are served

DESCRIPTIONS = {
    "get_balance": (
        "Get the current balance of every account the customer has. "
        "Use for questions about balance or how much money they have."
    ),
    "get_transactions": (
        "List the newest transactions first with date, amount, channel, description and a flag status if the transaction was flagged as suspicious. "
        "Use for questions about recent debits, credits or a specific payment. "
        "account_ending is the last four digits and is only needed when the customer has several accounts. "
        "Set flagged_only to true to list only the transactions that were flagged as suspicious, however old they are. "
        "Use it when the customer asks about a flagged or suspicious transaction."
    ),
    "request_statement": "Request an account statement for a date range. Dates must be written as YYYY-MM-DD. delivery is email or download.",
    "change_address": (
        "Prepare a change of the address the bank holds for the customer. Needs the new street address, city and six digit postcode. "
        "This changes nothing by itself. It shows the customer a card with the exact new address and they press Confirm or Cancel. "
        "Tell the customer to check the card and never say the address is changed."
    ),
    "request_cheque_book": (
        "Prepare an order for a new cheque book of 10, 25 or 50 leaves. It would be sent to the address on file which may be outdated. "
        "This orders nothing by itself. It shows the customer a card with the account and the delivery address and they press Confirm or Cancel. "
        "If the address on the card is wrong they cancel and the address is changed first. "
        "account_ending is the last four digits and is only needed when the customer has several accounts."
    ),
    "update_kyc_document": (
        "Prepare an update of a KYC document. document_type is PAN, Aadhaar or Passport. "
        "Only the type is needed. The customer types the number into a masked field on the card, so never ask for the number in the chat and never pass one. "
        "This changes nothing by itself. The customer presses Confirm or Cancel on the card."
    ),
    "execute_pending_action": (
        "Runs a change that the customer confirmed with a button. This is not a tool for the model and a server refuses it unless the call is signed by the api after the customer pressed Confirm."
    ),
}
